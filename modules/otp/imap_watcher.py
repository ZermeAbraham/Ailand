"""Cliente IMAP IDLE (RFC 2177) y parseo MIME/HTML para detección instantánea de OTP por correo."""

from __future__ import annotations

import email
import email.header
import email.utils
import html as _html_mod
import imaplib
import logging
import re
import select
import socket
import ssl
import threading
import time
from collections import OrderedDict
from datetime import datetime, timedelta, timezone
from typing import Optional

from PySide6.QtCore import QObject, Signal

from modules.otp.extractor import extract_otp_code
from modules.otp.input_automation import (
    _LOGIN_TITLE_HINTS,
    get_window_title_win32,
    is_browser_or_login_foreground,
)

log = logging.getLogger("ailand.otp.imap")

IMAP_UNAVAILABLE_PROVIDERS: dict[str, str] = {
    "outlook": "Outlook / Hotmail retiró contraseñas por IMAP; requiere OAuth 2.0 (aún no disponible).",
}

IMAP_PRESETS: dict[str, tuple[str, str]] = {
    "gmail": ("Gmail (imap.gmail.com)", "imap.gmail.com"),
    "icloud": ("iCloud Mail (imap.mail.me.com)", "imap.mail.me.com"),
    "yahoo": ("Yahoo Mail (imap.mail.yahoo.com)", "imap.mail.yahoo.com"),
    "custom": ("Otro servidor IMAP", ""),
    "outlook": ("Outlook / Hotmail (No disponible — requiere OAuth)", "outlook.office365.com"),
}

GMAIL_APP_PASSWORD_URL = "https://myaccount.google.com/apppasswords"


def is_imap_provider_available(provider: str, host: str = "") -> tuple[bool, str]:
    """Valida si el proveedor/host IMAP admite contraseña de aplicación sin OAuth."""
    prov = (provider or "").strip().lower()
    h = (host or "").strip().lower()
    if prov in IMAP_UNAVAILABLE_PROVIDERS:
        return False, IMAP_UNAVAILABLE_PROVIDERS[prov]
    if "office365.com" in h or "outlook." in h or "hotmail." in h or "live.com" in h:
        return False, IMAP_UNAVAILABLE_PROVIDERS["outlook"]
    return True, ""


def _sanitize_imap_error(exc: Exception, password: str = "") -> str:
    msg = str(exc or "").strip()
    if password and password in msg:
        msg = msg.replace(password, "***")
    return msg


def _decode_mime_header(val: str) -> str:
    if not val:
        return ""
    parts = []
    for chunk, enc in email.header.decode_header(val):
        if isinstance(chunk, bytes):
            parts.append(chunk.decode(enc or "utf-8", errors="ignore"))
        else:
            parts.append(str(chunk))
    return "".join(parts).strip()


def _clean_html_fragment(raw_html: str) -> str:
    cleaned = re.sub(r"<!--.*?-->", " ", raw_html, flags=re.DOTALL)
    cleaned = re.sub(r"<head[^>]*>.*?</head>", " ", cleaned, flags=re.IGNORECASE | re.DOTALL)
    cleaned = re.sub(r"<style[^>]*>.*?</style>", " ", cleaned, flags=re.IGNORECASE | re.DOTALL)
    cleaned = re.sub(r"<script[^>]*>.*?</script>", " ", cleaned, flags=re.IGNORECASE | re.DOTALL)
    cleaned = re.sub(r"<[^>]+>", " ", cleaned)
    cleaned = _html_mod.unescape(cleaned)
    return re.sub(r"\s+", " ", cleaned).strip()


def _extract_email_body(msg: email.message.Message) -> str:
    plain_parts: list[str] = []
    html_parts: list[str] = []
    for part in msg.walk() if msg.is_multipart() else [msg]:
        ctype = (part.get_content_type() or "").lower()
        if ctype not in ("text/plain", "text/html"):
            continue
        payload = part.get_payload(decode=True)
        if not payload:
            continue
        charset = part.get_content_charset() or "utf-8"
        try:
            decoded = payload.decode(charset, errors="ignore")
        except LookupError:
            decoded = payload.decode("utf-8", errors="ignore")
        if ctype == "text/plain":
            plain_parts.append(decoded)
        else:
            html_parts.append(decoded)

    plain_text = "\n".join(plain_parts).strip() if plain_parts else ""
    html_text = "\n".join(
        cleaned for h in html_parts if h and (cleaned := _clean_html_fragment(h))
    ).strip()
    if plain_text:
        if html_text and not extract_otp_code("", plain_text):
            return f"{html_text}\n{plain_text}"[:16000]
        return plain_text[:16000]
    if html_text:
        return html_text[:16000]
    return ""


_INTERNALDATE_RE = re.compile(
    r'(\d{1,2})-([A-Za-z]{3})-(\d{4})\s+(\d{2}):(\d{2}):(\d{2})\s+([+-])(\d{2})(\d{2})'
)
_MONTH_MAP = {
    "jan": 1,
    "feb": 2,
    "mar": 3,
    "apr": 4,
    "may": 5,
    "jun": 6,
    "jul": 7,
    "aug": 8,
    "sep": 9,
    "oct": 10,
    "nov": 11,
    "dec": 12,
}


def _parse_internaldate_utc(internaldate_raw: bytes) -> Optional[datetime]:
    """Parsea INTERNALDATE IMAP directamente a datetime UTC sin pasar por time.mktime local."""
    text = internaldate_raw.decode("ascii", errors="ignore")
    m = _INTERNALDATE_RE.search(text)
    if m:
        day, mon_s, year, hour, minute, sec, sign, tz_h, tz_m = m.groups()
        month = _MONTH_MAP.get(mon_s.lower())
        if month is not None:
            offset = timedelta(hours=int(tz_h), minutes=int(tz_m))
            if sign == "-":
                offset = -offset
            tz = timezone(offset)
            try:
                return datetime(
                    int(year), month, int(day), int(hour), int(minute), int(sec), tzinfo=tz
                ).astimezone(timezone.utc)
            except ValueError:
                return None
    try:
        tt = imaplib.Internaldate2tuple(internaldate_raw)
        if tt is not None:
            return datetime(*tt[:6], tzinfo=timezone.utc)
    except Exception:
        pass
    return None


def _parse_imap_message_age_seconds(
    internaldate_raw: Optional[bytes],
    date_hdr: str,
    now_utc: Optional[datetime] = None,
) -> Optional[float]:
    """Devuelve antigüedad en segundos usando INTERNALDATE o Date header (UTC puro, sin DST local)."""
    ref = now_utc or datetime.now(timezone.utc)
    if internaldate_raw:
        dt_int = _parse_internaldate_utc(internaldate_raw)
        if dt_int is not None:
            return (ref - dt_int).total_seconds()
    if date_hdr:
        try:
            dt = email.utils.parsedate_to_datetime(date_hdr)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return (ref - dt.astimezone(timezone.utc)).total_seconds()
        except Exception:
            pass
    return None


def _extract_fetch_payload(fdata: object) -> bytes:
    """Extrae el bloque de bytes principal de una respuesta IMAP FETCH."""
    if not isinstance(fdata, (list, tuple)):
        return b""
    chunks: list[bytes] = []
    for item in fdata:
        if isinstance(item, tuple) and len(item) >= 2 and isinstance(item[1], (bytes, bytearray)):
            chunks.append(bytes(item[1]))
    return b"\r\n".join(chunks)


def _extract_internaldate_bytes(fdata: object) -> Optional[bytes]:
    if not isinstance(fdata, (list, tuple)):
        return None
    for item in fdata:
        head = item[0] if isinstance(item, tuple) and item else item
        if isinstance(head, (bytes, bytearray)) and b"INTERNALDATE" in bytes(head).upper():
            return bytes(head)
    return None


def _imap_source_label(host: str) -> str:
    hl = (host or "").lower()
    if "gmail" in hl:
        return "Gmail"
    if "mail.me.com" in hl or "icloud" in hl:
        return "iCloud"
    if "yahoo" in hl:
        return "Yahoo"
    return "Correo"


def test_imap_connection(
    host: str,
    email_addr: str,
    password: str,
    port: int = 993,
    provider: str = "",
) -> tuple[bool, str]:
    """Prueba la conexión IMAP SSL sin marcar ni descargar correos."""
    h = (host or "").strip()
    u = (email_addr or "").strip()
    p = (password or "").strip()
    ok_prov, prov_err = is_imap_provider_available(provider, h)
    if not ok_prov:
        return False, prov_err
    if not h or not u or not p:
        return False, "Completa servidor IMAP, correo y contraseña de aplicación."
    ctx = ssl.create_default_context()
    conn = None
    try:
        conn = imaplib.IMAP4_SSL(h, int(port or 993), ssl_context=ctx, timeout=8)
        conn.login(u, p)
        typ, data = conn.select("INBOX", readonly=True)
        if typ != "OK":
            return False, "Autenticado, pero no se pudo abrir INBOX."
        count = data[0].decode("ascii", errors="ignore") if data and data[0] else "?"
        caps = {
            (c.decode("ascii", "ignore") if isinstance(c, bytes) else str(c)).upper()
            for c in getattr(conn, "capabilities", ())
        }
        idle_tag = "IDLE activo" if "IDLE" in caps else "sin IDLE"
        return True, f"Conexión OK ({h} • {count} mensajes • {idle_tag})"
    except imaplib.IMAP4.error as exc:
        return False, f"Credenciales o IMAP rechazados: {_sanitize_imap_error(exc, p)}"
    except Exception as exc:
        return False, f"Error de red IMAP: {_sanitize_imap_error(exc, p)}"
    finally:
        if conn is not None:
            try:
                conn.logout()
            except Exception:
                pass


class _PeekableSockFile:
    """Reemplaza conn.file con buffer explícito sin lock bloqueante para IDLE + FETCH."""

    def __init__(self, sock) -> None:
        self._sock = sock
        self._buf = bytearray()

    def has_pending(self) -> bool:
        if self._buf:
            return True
        pending_fn = getattr(self._sock, "pending", None)
        if callable(pending_fn):
            try:
                return int(pending_fn()) > 0
            except Exception:
                return False
        return False

    def _fill(self, min_bytes: int = 1) -> bool:
        while len(self._buf) < min_bytes:
            chunk = self._sock.recv(8192)
            if not chunk:
                return False
            self._buf.extend(chunk)
        return True

    def readline(self, limit: int = -1) -> bytes:
        while True:
            nl = self._buf.find(b"\n")
            if nl >= 0:
                end = nl + 1 if limit < 0 else min(nl + 1, limit)
                out = bytes(self._buf[:end])
                del self._buf[:end]
                return out
            if limit >= 0 and len(self._buf) >= limit:
                out = bytes(self._buf[:limit])
                del self._buf[:limit]
                return out
            chunk = self._sock.recv(4096)
            if not chunk:
                out = bytes(self._buf)
                self._buf.clear()
                return out
            self._buf.extend(chunk)

    def read(self, size: int = -1) -> bytes:
        if size == 0:
            return b""
        if size < 0:
            while True:
                chunk = self._sock.recv(8192)
                if not chunk:
                    break
                self._buf.extend(chunk)
            out = bytes(self._buf)
            self._buf.clear()
            return out
        while len(self._buf) < size:
            chunk = self._sock.recv(max(4096, size - len(self._buf)))
            if not chunk:
                break
            self._buf.extend(chunk)
        take = min(size, len(self._buf))
        out = bytes(self._buf[:take])
        del self._buf[:take]
        return out

    def close(self) -> None:
        self._buf.clear()


class ImapOtpWatcher(QObject):
    """Cliente IMAP IDLE (RFC 2177) persistente en un hilo único; 0 conexiones sin cuenta."""

    otp_email_arrived = Signal(str, str, str)  # source_label, subject, body
    status_changed = Signal(str, bool)  # status_text, is_connected

    _IDLE_RENEW_SEC = 22 * 60  # < 29 min límite RFC 2177
    _IDLE_BROWSER_SEC = 4.0
    _IDLE_LOGIN_SEC = 1.5
    _FALLBACK_WAIT_SEC = 10.0
    _BACKOFF_STEPS = (2, 5, 15, 30, 60)
    _MAX_EMAIL_AGE_SEC = 600.0
    _MAX_BODY_BYTES = 262144
    _MAX_EXTRACTED_BODY_CHARS = 16000
    _MAX_SEEN_UIDS = 2048
    _MAX_UID_RETRIES = 3
    _BATCH_CHUNK_SIZE = 50
    _INITIAL_LOOKBACK_UIDS = 10

    def __init__(self, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self._lock = threading.RLock()
        self._wake_event = threading.Event()
        self._wake_r: Optional[socket.socket] = None
        self._wake_w: Optional[socket.socket] = None
        self._ensure_wake_socks_locked()
        self._stop_flag = False
        self._enabled = False
        self._suspended = False
        self._provider = ""
        self._host = ""
        self._port = 993
        self._email = ""
        self._password = ""
        self._config_gen = 0
        self._force_reconnect = False
        self._reset_backoff = False
        self._instant_check_requested = False
        self._instant_followup_deadlines: list[float] = []
        self._last_instant_trigger_mono = 0.0
        self._last_uid = 0
        self._uid_validity = ""
        self._seen_uids: OrderedDict[tuple[str, int], None] = OrderedDict()
        self._failed_uid_retries: dict[int, int] = {}
        self._thread: Optional[threading.Thread] = None
        self._worker_active = False
        self._active_conn: Optional[imaplib.IMAP4_SSL] = None
        self._connected = False
        self._status_text = "Sin cuenta configurada"

    def _ensure_wake_socks_locked(self) -> None:
        if self._wake_r is not None and self._wake_w is not None:
            return
        self._close_wake_socks()
        try:
            r_sock, w_sock = socket.socketpair()
            r_sock.setblocking(False)
            w_sock.setblocking(False)
            self._wake_r = r_sock
            self._wake_w = w_sock
        except OSError as exc:
            log.debug("Socketpair de despertar IMAP no disponible: %s", exc)

    def _signal_wake(self) -> None:
        self._wake_event.set()
        ws = self._wake_w
        if ws is not None:
            try:
                ws.send(b"\x01")
            except (BlockingIOError, OSError):
                pass

    def _drain_wake_sock(self) -> None:
        rs = self._wake_r
        if rs is None:
            return
        while True:
            try:
                chunk = rs.recv(256)
                if not chunk:
                    break
            except (BlockingIOError, OSError):
                break

    def _close_wake_socks(self) -> None:
        for attr in ("_wake_r", "_wake_w"):
            s = getattr(self, attr, None)
            setattr(self, attr, None)
            if s is not None:
                try:
                    s.close()
                except OSError:
                    pass

    def trigger_instant_check(self, reason: str = "") -> bool:
        """Despierta IDLE en <1ms para consultar correo nuevo de inmediato."""
        with self._lock:
            if not self._is_ready_locked():
                return False
            now_m = time.monotonic()
            if (now_m - self._last_instant_trigger_mono) < 0.35:
                return True
            self._last_instant_trigger_mono = now_m
            self._instant_check_requested = True
            self._instant_followup_deadlines = [now_m + 0.45, now_m + 1.1, now_m + 2.2]
            log.debug("Consulta instantánea IMAP solicitada (%s)", reason or "manual")
            self._signal_wake()
            return True

    @classmethod
    def _compute_idle_window_sec(cls) -> float:
        try:
            is_login, hwnd = is_browser_or_login_foreground()
            if not hwnd:
                return float(cls._IDLE_RENEW_SEC)
            if is_login:
                tl = get_window_title_win32(hwnd).lower()
                if any(h in tl for h in _LOGIN_TITLE_HINTS):
                    return cls._IDLE_LOGIN_SEC
                return cls._IDLE_BROWSER_SEC
        except Exception as exc:
            log.debug("Error calculando ventana adaptativa IMAP: %s", exc)
        return float(cls._IDLE_RENEW_SEC)

    @property
    def is_running(self) -> bool:
        return bool(self._worker_active or (self._thread is not None and self._thread.is_alive()))

    @property
    def is_connected(self) -> bool:
        return self._connected

    @property
    def status_text(self) -> str:
        return self._status_text

    def _set_status(self, text: str, connected: bool) -> None:
        clean = str(text or "").strip()
        conn_b = bool(connected)
        if clean != self._status_text or conn_b != self._connected:
            self._status_text = clean
            self._connected = conn_b
            try:
                self.status_changed.emit(clean, conn_b)
            except RuntimeError:
                pass

    def _is_ready_locked(self) -> bool:
        return bool(
            not self._stop_flag
            and self._enabled
            and not self._suspended
            and self._host
            and self._email
            and self._password
        )

    def _ensure_worker_locked(self) -> None:
        if not self._is_ready_locked():
            return
        if not self._worker_active:
            self._worker_active = True
            self._thread = threading.Thread(
                target=self._worker_loop,
                name="AilandImapIdle",
                daemon=True,
            )
            self._thread.start()

    def _abort_conn_socket(self, conn: Optional[imaplib.IMAP4_SSL]) -> None:
        """Despierta un recv/select bloqueante sin tocar BufferedReader desde otro hilo."""
        if conn is None:
            return
        raw_sock = getattr(conn, "sock", None)
        if raw_sock is not None:
            try:
                raw_sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

    def _close_conn_quiet(self, conn: Optional[imaplib.IMAP4_SSL], send_logout: bool = False) -> None:
        if conn is None:
            return
        if send_logout:
            try:
                conn.logout()
            except Exception:
                pass
        self._abort_conn_socket(conn)
        for attr in ("file", "sock"):
            obj = getattr(conn, attr, None)
            if obj is not None:
                try:
                    obj.close()
                except Exception:
                    pass
        try:
            conn.shutdown()
        except Exception:
            pass

    def configure(
        self,
        enabled: bool,
        host: str,
        email_addr: str,
        password: str,
        port: int = 993,
        provider: str = "",
    ) -> None:
        ok_prov, prov_err = is_imap_provider_available(provider, host)
        with self._lock:
            self._config_gen += 1
            self._last_uid = 0
            self._uid_validity = ""
            self._seen_uids.clear()
            self._failed_uid_retries.clear()
            self._force_reconnect = True
            self._reset_backoff = True

            if not ok_prov:
                self._enabled = False
                self._provider = (provider or "").strip().lower()
                self._host = ""
                self._email = ""
                self._password = ""
                self._stop_flag = False
                self._signal_wake()
                self._abort_conn_socket(self._active_conn)
                self._set_status(prov_err, False)
                return

            self._enabled = bool(enabled)
            self._provider = (provider or "").strip().lower()
            self._host = (host or "").strip()
            self._email = (email_addr or "").strip()
            self._password = (password or "").strip() if self._enabled else ""
            self._port = max(1, int(port or 993))
            self._stop_flag = False
            self._ensure_wake_socks_locked()
            self._signal_wake()

            if self._is_ready_locked():
                self._abort_conn_socket(self._active_conn)
                self._set_status(f"Conectando a {self._host}...", False)
                self._ensure_worker_locked()
            else:
                self._abort_conn_socket(self._active_conn)
                if self._enabled and self._suspended:
                    self._set_status("Pausado (Modo Juego)", False)
                elif self._enabled:
                    self._set_status("Completa correo y contraseña de aplicación", False)
                else:
                    self._set_status("Sin cuenta configurada", False)

    def set_suspended(self, suspended: bool) -> None:
        with self._lock:
            sus = bool(suspended)
            if sus == self._suspended:
                return
            self._suspended = sus
            self._signal_wake()
            if sus:
                self._abort_conn_socket(self._active_conn)
                if self._enabled and self._host:
                    self._set_status("Pausado (Modo Juego)", False)
            elif self._is_ready_locked():
                self._reset_backoff = True
                self._set_status(f"Reconectando a {self._host}...", False)
                self._ensure_worker_locked()

    def notify_system_resume(self) -> None:
        """Fuerza reconexión inmediata tras suspensión de Windows o cambio de red."""
        with self._lock:
            if not self._is_ready_locked():
                return
            self._force_reconnect = True
            self._reset_backoff = True
            self._signal_wake()
            self._abort_conn_socket(self._active_conn)
            self._ensure_worker_locked()

    def stop(self) -> None:
        with self._lock:
            self._stop_flag = True
            self._enabled = False
            self._instant_check_requested = False
            self._instant_followup_deadlines.clear()
            if self._password:
                self._password = ""
            self._signal_wake()
            conn = self._active_conn
            th = self._thread
        self._abort_conn_socket(conn)
        if th is not None and th.is_alive() and th is not threading.current_thread():
            th.join(timeout=1.5)
        with self._lock:
            if not self._worker_active:
                self._close_wake_socks()
        self._set_status("Desconectado", False)

    def _connect_and_login(self, host: str, port: int, user: str, pwd: str) -> imaplib.IMAP4_SSL:
        ctx = ssl.create_default_context()
        conn = imaplib.IMAP4_SSL(host, port, ssl_context=ctx, timeout=15)
        try:
            raw_sock = getattr(conn, "sock", None)
            if raw_sock is not None:
                try:
                    raw_sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
                except OSError:
                    pass
                old_file = getattr(conn, "file", None)
                if old_file is not None:
                    try:
                        old_file.close()
                    except Exception:
                        pass
                conn.file = _PeekableSockFile(raw_sock)
            conn.login(user, pwd)
            typ, _ = conn.select("INBOX", readonly=True)
            if typ != "OK":
                raise imaplib.IMAP4.error("No se pudo abrir INBOX en modo solo lectura")
            return conn
        except Exception:
            self._close_conn_quiet(conn, send_logout=False)
            raise

    def _read_uidvalidity_and_uidnext(self, conn: imaplib.IMAP4_SSL) -> tuple[str, int]:
        uidv = ""
        uidnext = 0
        try:
            _t, vdata = conn.response("UIDVALIDITY")
            if vdata and vdata[0]:
                uidv = vdata[0].decode("ascii", errors="ignore").strip()
        except Exception:
            pass
        try:
            _t, ndata = conn.response("UIDNEXT")
            if ndata and ndata[0]:
                uidnext = int(ndata[0].decode("ascii", errors="ignore").strip())
        except Exception:
            pass
        return uidv, uidnext

    def _mark_uid_seen(self, uid_int: int) -> bool:
        key = (self._uid_validity, int(uid_int))
        if key in self._seen_uids:
            self._seen_uids.move_to_end(key)
            return False
        self._seen_uids[key] = None
        while len(self._seen_uids) > self._MAX_SEEN_UIDS:
            self._seen_uids.popitem(last=False)
        return True

    def _is_uid_seen(self, uid_int: int) -> bool:
        return (self._uid_validity, int(uid_int)) in self._seen_uids

    def _sync_mailbox_baseline(self, conn: imaplib.IMAP4_SSL, host: str) -> None:
        uidv, uidnext = self._read_uidvalidity_and_uidnext(conn)
        if uidv and uidv != self._uid_validity:
            self._uid_validity = uidv
            self._last_uid = 0
            self._seen_uids.clear()
            self._failed_uid_retries.clear()

        if self._last_uid == 0:
            if uidnext > 1:
                max_uid = uidnext - 1
            else:
                typ, data = conn.uid("SEARCH", None, "ALL")
                max_uid = 0
                if typ == "OK" and data and data[0]:
                    nums = [int(x) for x in data[0].split() if x.isdigit()]
                    if nums:
                        max_uid = max(nums)
            # Revisar los últimos mensajes recientes por si llegó un OTP segundos antes de conectar
            self._last_uid = max(0, max_uid - self._INITIAL_LOOKBACK_UIDS)
        self._fetch_new_uids(conn, host)

    def _fetch_new_uids(self, conn: imaplib.IMAP4_SSL, host: str) -> int:
        start_uid = max(1, self._last_uid + 1)
        typ, data = conn.uid("SEARCH", None, f"UID {start_uid}:*")
        candidate_set: set[int] = set(self._failed_uid_retries.keys())
        if typ == "OK" and data and data[0]:
            for tok in data[0].split():
                if tok.isdigit():
                    uid_val = int(tok)
                    if uid_val > self._last_uid:
                        candidate_set.add(uid_val)
        if not candidate_set:
            return 0

        uids = sorted(candidate_set)
        processed = 0
        contiguous_ok = True

        for chunk_start in range(0, len(uids), self._BATCH_CHUNK_SIZE):
            if self._stop_flag or self._force_reconnect or self._suspended:
                break
            chunk = uids[chunk_start : chunk_start + self._BATCH_CHUNK_SIZE]
            for uid_int in chunk:
                if self._stop_flag or self._force_reconnect or self._suspended:
                    break
                if self._is_uid_seen(uid_int):
                    self._failed_uid_retries.pop(uid_int, None)
                    if contiguous_ok and uid_int > self._last_uid:
                        self._last_uid = uid_int
                    continue

                outcome = self._process_single_uid(conn, uid_int, host)
                if outcome == "transient_error":
                    retries = self._failed_uid_retries.get(uid_int, 0) + 1
                    if retries >= self._MAX_UID_RETRIES:
                        self._failed_uid_retries.pop(uid_int, None)
                        self._mark_uid_seen(uid_int)
                        log.warning(
                            "IMAP UID %d agotó reintentos de FETCH (%d); omitiendo para no bloquear cola.",
                            uid_int,
                            self._MAX_UID_RETRIES,
                        )
                        if contiguous_ok and uid_int > self._last_uid:
                            self._last_uid = uid_int
                    else:
                        self._failed_uid_retries[uid_int] = retries
                        contiguous_ok = False
                else:
                    self._failed_uid_retries.pop(uid_int, None)
                    self._mark_uid_seen(uid_int)
                    if contiguous_ok and uid_int > self._last_uid:
                        self._last_uid = uid_int
                    processed += 1
        return processed

    def _process_single_uid(self, conn: imaplib.IMAP4_SSL, uid_int: int, host: str) -> str:
        uid_s = str(uid_int)
        ftyp, hdata = conn.uid(
            "FETCH",
            uid_s,
            "(INTERNALDATE BODY.PEEK[HEADER.FIELDS (SUBJECT FROM DATE CONTENT-TYPE CONTENT-TRANSFER-ENCODING MIME-VERSION)])",
        )
        if ftyp != "OK" or not hdata:
            return "transient_error"
        hdr_bytes = _extract_fetch_payload(hdata)
        if not hdr_bytes:
            return "transient_error"
        hdr_msg = email.message_from_bytes(hdr_bytes)
        age_sec = _parse_imap_message_age_seconds(
            _extract_internaldate_bytes(hdata),
            hdr_msg.get("Date", ""),
        )
        if age_sec is not None and age_sec > self._MAX_EMAIL_AGE_SEC:
            return "skipped_old"

        subject = _decode_mime_header(hdr_msg.get("Subject", ""))
        label = _imap_source_label(host)
        if extract_otp_code(subject, ""):
            self.otp_email_arrived.emit(label, subject, "")
            return "ok_otp"

        body = ""
        btyp, bdata = conn.uid(
            "FETCH",
            uid_s,
            f"(BODY.PEEK[TEXT]<0.{self._MAX_BODY_BYTES}>)",
        )
        if btyp != "OK":
            return "transient_error"
        if bdata:
            text_bytes = _extract_fetch_payload(bdata)
            if text_bytes:
                full_partial = hdr_bytes.rstrip(b"\r\n") + b"\r\n\r\n" + text_bytes
                body = _extract_email_body(email.message_from_bytes(full_partial))

        if extract_otp_code(subject, body):
            self.otp_email_arrived.emit(label, subject, body)
            return "ok_otp"
        return "ok_no_otp"

    def _idle_step(self, conn: imaplib.IMAP4_SSL, gen: int) -> str:
        caps = {
            (c.decode("ascii", "ignore") if isinstance(c, bytes) else str(c)).upper()
            for c in getattr(conn, "capabilities", ())
        }
        raw_sock = getattr(conn, "sock", None)
        if "IDLE" not in caps or raw_sock is None or not hasattr(conn, "_new_tag"):
            deadline = time.monotonic() + min(self._FALLBACK_WAIT_SEC, self._compute_idle_window_sec())
            while time.monotonic() < deadline:
                with self._lock:
                    if (
                        self._stop_flag
                        or not self._enabled
                        or self._suspended
                        or self._force_reconnect
                        or self._config_gen != gen
                    ):
                        return "wake"
                    if self._instant_check_requested:
                        self._instant_check_requested = False
                        self._drain_wake_sock()
                        return "instant"
                self._wake_event.wait(timeout=0.25)
                self._wake_event.clear()
                self._drain_wake_sock()
            conn.noop()
            return "pulse"

        # Revisar antes de entrar en IDLE si ya llegó una solicitud instantánea
        with self._lock:
            if self._instant_check_requested:
                self._instant_check_requested = False
                self._drain_wake_sock()
                return "instant"

        tag = conn._new_tag()
        conn.send(tag + b" IDLE\r\n")

        def _has_stream_data() -> bool:
            fobj = getattr(conn, "file", None)
            has_pend = getattr(fobj, "has_pending", None)
            if callable(has_pend) and has_pend():
                return True
            return getattr(raw_sock, "pending", lambda: 0)() > 0

        # Esperar confirmación '+' del servidor antes de entrar en espera pasiva
        ack_deadline = time.monotonic() + 8.0
        got_ack = False
        while time.monotonic() < ack_deadline:
            if not _has_stream_data():
                readable, _, _ = select.select([raw_sock], [], [], 0.5)
                if not readable:
                    with self._lock:
                        if (
                            self._stop_flag
                            or not self._enabled
                            or self._suspended
                            or self._force_reconnect
                            or self._config_gen != gen
                        ):
                            try:
                                conn.send(b"DONE\r\n")
                            except Exception:
                                pass
                            return "wake"
                    continue
            line = conn.readline()
            if not line:
                raise EOFError("Conexión IMAP cerrada durante IDLE")
            if line.startswith(b"+"):
                got_ack = True
                break
            if line.startswith(tag):
                raise imaplib.IMAP4.error("El servidor rechazó IDLE")
        if not got_ack:
            raise TimeoutError("Timeout esperando confirmación IDLE del servidor")

        now_m = time.monotonic()
        with self._lock:
            next_followup = None
            while self._instant_followup_deadlines and self._instant_followup_deadlines[0] <= now_m:
                self._instant_followup_deadlines.pop(0)
            if self._instant_followup_deadlines:
                next_followup = self._instant_followup_deadlines[0]
        idle_deadline = now_m + self._compute_idle_window_sec()
        if next_followup is not None:
            idle_deadline = min(idle_deadline, next_followup)
        last_adaptive_eval = now_m

        reason = "pulse"
        while True:
            now_m = time.monotonic()
            with self._lock:
                if (
                    self._stop_flag
                    or not self._enabled
                    or self._suspended
                    or self._force_reconnect
                    or self._config_gen != gen
                ):
                    reason = "wake"
                    break
                if self._instant_check_requested:
                    self._instant_check_requested = False
                    self._drain_wake_sock()
                    reason = "instant"
                    break
            if now_m >= idle_deadline:
                reason = "pulse"
                break
            # Re-evaluar ventana adaptativa cada ~0.75s para acelerar si el usuario abre Chrome/login
            if (now_m - last_adaptive_eval) >= 0.75:
                last_adaptive_eval = now_m
                adaptive_dl = now_m + self._compute_idle_window_sec()
                idle_deadline = min(idle_deadline, adaptive_dl)
                if now_m >= idle_deadline:
                    reason = "pulse"
                    break
            if not _has_stream_data():
                wait_t = min(1.0, max(0.05, idle_deadline - now_m))
                wake_r = self._wake_r
                rlist = [raw_sock, wake_r] if wake_r is not None else [raw_sock]
                try:
                    readable, _, _ = select.select(rlist, [], [], wait_t)
                except (OSError, ValueError):
                    readable = []
                if not readable:
                    continue
                if wake_r is not None and wake_r in readable:
                    self._drain_wake_sock()
                    with self._lock:
                        if self._instant_check_requested:
                            self._instant_check_requested = False
                            reason = "instant"
                            break
                        if (
                            self._stop_flag
                            or not self._enabled
                            or self._suspended
                            or self._force_reconnect
                            or self._config_gen != gen
                        ):
                            reason = "wake"
                            break
                    if raw_sock not in readable:
                        continue
            line = conn.readline()
            if not line:
                raise EOFError("Conexión IMAP cerrada en IDLE")
            up = line.upper()
            if up.startswith(b"* BYE"):
                raise EOFError("Servidor cerró sesión IMAP (BYE)")
            if up.startswith(b"* ") and (b" EXISTS" in up or b" RECENT" in up or b" FETCH" in up):
                reason = "activity"
                break

        if reason == "wake":
            # Abortar IDLE sin bloquear hasta 8s en DONE ante suspensión/resume o stop.
            try:
                conn.send(b"DONE\r\n")
            except Exception:
                pass
            return "wake"

        conn.send(b"DONE\r\n")
        done_deadline = time.monotonic() + 8.0
        got_done = False
        while time.monotonic() < done_deadline:
            with self._lock:
                if (
                    self._stop_flag
                    or not self._enabled
                    or self._suspended
                    or self._force_reconnect
                    or self._config_gen != gen
                ):
                    return "wake"
            if not _has_stream_data():
                readable, _, _ = select.select([raw_sock], [], [], 0.25)
                if not readable:
                    continue
            line = conn.readline()
            if not line:
                raise EOFError("Conexión IMAP cerrada tras DONE")
            if line.startswith(tag):
                got_done = True
                break
        if not got_done:
            raise TimeoutError("Timeout esperando cierre de IDLE (DONE)")
        return reason

    def _worker_loop(self) -> None:
        backoff_idx = 0
        try:
            while True:
                with self._lock:
                    if not self._is_ready_locked():
                        self._active_conn = None
                        self._worker_active = False
                        self._thread = None
                        return
                    gen = self._config_gen
                    host = self._host
                    port = self._port
                    user = self._email
                    pwd = self._password
                    self._force_reconnect = False
                    if self._reset_backoff:
                        backoff_idx = 0
                        self._reset_backoff = False
                    self._wake_event.clear()
                    self._drain_wake_sock()

                conn: Optional[imaplib.IMAP4_SSL] = None
                auth_failed = False
                try:
                    conn = self._connect_and_login(host, port, user, pwd)
                    with self._lock:
                        if self._stop_flag or not self._enabled or self._suspended or self._config_gen != gen:
                            self._close_conn_quiet(conn, send_logout=True)
                            continue
                        self._active_conn = conn
                    backoff_idx = 0
                    self._set_status(f"Conectado (IDLE) • {host}", True)
                    self._sync_mailbox_baseline(conn, host)

                    while True:
                        with self._lock:
                            if (
                                self._stop_flag
                                or not self._enabled
                                or self._suspended
                                or self._force_reconnect
                                or self._config_gen != gen
                            ):
                                break
                        outcome = self._idle_step(conn, gen)
                        if outcome == "wake":
                            break
                        found = self._fetch_new_uids(conn, host)
                        if found > 0:
                            with self._lock:
                                self._instant_followup_deadlines.clear()
                        elif outcome == "pulse":
                            now_p = time.monotonic()
                            with self._lock:
                                while self._instant_followup_deadlines and self._instant_followup_deadlines[0] <= now_p:
                                    self._instant_followup_deadlines.pop(0)
                except imaplib.IMAP4.error as exc:
                    safe_err = _sanitize_imap_error(exc, pwd)
                    log.info("IMAP OTP error: %s", safe_err)
                    auth_failed = "AUTH" in safe_err.upper() or "LOGIN" in safe_err.upper() or "CRED" in safe_err.upper()
                    self._set_status(
                        "Credenciales rechazadas en IMAP" if auth_failed else f"Error IMAP: {safe_err[:80]}",
                        False,
                    )
                except Exception as exc:
                    safe_err = _sanitize_imap_error(exc, pwd)
                    log.debug("IMAP OTP reconectando: %s", safe_err)
                    with self._lock:
                        if self._is_ready_locked():
                            self._set_status("Reconectando IMAP...", False)
                finally:
                    with self._lock:
                        if self._active_conn is conn:
                            self._active_conn = None
                    self._close_conn_quiet(conn, send_logout=False)

                with self._lock:
                    if not self._is_ready_locked():
                        self._worker_active = False
                        self._thread = None
                        return
                    if self._force_reconnect or self._config_gen != gen:
                        continue

                wait_s = 60 if auth_failed else self._BACKOFF_STEPS[min(backoff_idx, len(self._BACKOFF_STEPS) - 1)]
                backoff_idx = min(backoff_idx + 1, len(self._BACKOFF_STEPS) - 1)
                self._wake_event.wait(timeout=wait_s)
                self._wake_event.clear()
        finally:
            with self._lock:
                self._worker_active = False
                self._thread = None
                if self._stop_flag:
                    self._close_wake_socks()
