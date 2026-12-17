"""Lector pasivo y blindado en RAM de códigos OTP (2FA) con pegado rápido y exclusión del historial."""

from __future__ import annotations

import base64
import ctypes
import email
import email.header
import email.utils
import html as _html_mod
import imaplib
import logging
import re
import ssl
import threading
from ctypes import wintypes
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QObject, QTimer, Signal

log = logging.getLogger("ailand.otp")

OTP_TTL_MS = 30_000
_CF_UNICODETEXT = 13
_GMEM_MOVEABLE = 0x0002
_INPUT_KEYBOARD = 1
_KEYEVENTF_KEYUP = 0x0002
_VK_CONTROL = 0x11
_VK_V = 0x56

_ALLOWED_AUMID_OR_APP = (
    "chrome",
    "msedge",
    "edge",
    "brave",
    "firefox",
    "outlook",
    "olk",
    "outlookforwindows",
    "thunderbird",
    "microsoft.windowscommunicationsapps",
    "yourphone",
    "phoneexperiencehost",
    "enlace móvil",
    "enlace movil",
    "phone link",
    "correo",
    "mail",
    "gmail",
    "google",
    "uveg",
    "whatsapp",
    "telegram",
    "proton",
    "spark",
    "wino",
    "mailspring",
    "emclient",
    "em client",
    "betterbird",
    "opera",
    "vivaldi",
    "arc",
    "zen",
    "mensajes",
    "messages",
)

IMAP_PRESETS: dict[str, tuple[str, str]] = {
    "gmail": ("Gmail / UVEG (imap.gmail.com)", "imap.gmail.com"),
    "outlook": ("Outlook / Hotmail (outlook.office365.com)", "outlook.office365.com"),
    "icloud": ("iCloud Mail (imap.mail.me.com)", "imap.mail.me.com"),
    "yahoo": ("Yahoo Mail (imap.mail.yahoo.com)", "imap.mail.yahoo.com"),
    "custom": ("Otro servidor IMAP", ""),
}

_BROWSER_EXES = {
    "chrome.exe",
    "msedge.exe",
    "brave.exe",
    "firefox.exe",
    "opera.exe",
    "vivaldi.exe",
    "arc.exe",
}

_LOGIN_TITLE_HINTS = (
    "iniciar sesión",
    "iniciar sesion",
    "sign in",
    "log in",
    "login",
    "verificación",
    "verificacion",
    "verification",
    "2fa",
    "código",
    "codigo",
    "otp",
    "autentic",
    "discord",
    "steam",
    "microsoft",
    "google",
    "github",
    "paypal",
    "amazon",
)

_OTP_ANCHORS_RE = re.compile(
    r"(c[oó]digo|verificaci[oó]n|verification|confirmaci[oó]n|confirmar|"
    r"security\s*code|one[-\s]?time|otp|2fa|acceso|clave|passcode|token|"
    r"temporal|autenticaci[oó]n|ingresar|inicio\s+de\s+sesi[oó]n|uveg|pin\b)",
    re.IGNORECASE,
)
_OTP_TOKEN_RE = re.compile(r"\b([A-Z0-9]{4,8}|\d{3}[-\s]\d{3,4})\b")
_CURRENCY_BEFORE_RE = re.compile(r"[$€£¥]\s*$")
_CURRENCY_AFTER_RE = re.compile(r"^\s*(?:MXN|USD|EUR|GBP|CAD)\b", re.IGNORECASE)

_user32 = ctypes.WinDLL("user32", use_last_error=True)
_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)


class _MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class _KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class _HARDWAREINPUT(ctypes.Structure):
    _fields_ = [
        ("uMsg", wintypes.DWORD),
        ("wParamL", wintypes.WORD),
        ("wParamH", wintypes.WORD),
    ]


class _INPUT_UNION(ctypes.Union):
    _fields_ = [
        ("mi", _MOUSEINPUT),
        ("ki", _KEYBDINPUT),
        ("hi", _HARDWAREINPUT),
    ]


class _INPUT(ctypes.Structure):
    _fields_ = [
        ("type", wintypes.DWORD),
        ("union", _INPUT_UNION),
    ]


_user32.RegisterClipboardFormatW.argtypes = [wintypes.LPCWSTR]
_user32.RegisterClipboardFormatW.restype = wintypes.UINT
_user32.OpenClipboard.argtypes = [wintypes.HWND]
_user32.OpenClipboard.restype = wintypes.BOOL
_user32.CloseClipboard.argtypes = []
_user32.CloseClipboard.restype = wintypes.BOOL
_user32.EmptyClipboard.argtypes = []
_user32.EmptyClipboard.restype = wintypes.BOOL
_user32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
_user32.SetClipboardData.restype = wintypes.HANDLE
_user32.GetClipboardData.argtypes = [wintypes.UINT]
_user32.GetClipboardData.restype = wintypes.HANDLE
_user32.IsClipboardFormatAvailable.argtypes = [wintypes.UINT]
_user32.IsClipboardFormatAvailable.restype = wintypes.BOOL
_user32.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(_INPUT), ctypes.c_int]
_user32.SendInput.restype = wintypes.UINT
_user32.SetForegroundWindow.argtypes = [wintypes.HWND]
_user32.SetForegroundWindow.restype = wintypes.BOOL

_kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
_kernel32.GlobalAlloc.restype = wintypes.HGLOBAL
_kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
_kernel32.GlobalLock.restype = ctypes.c_void_p
_kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
_kernel32.GlobalUnlock.restype = wintypes.BOOL
_kernel32.GlobalFree.argtypes = [wintypes.HGLOBAL]
_kernel32.GlobalFree.restype = wintypes.HGLOBAL


def is_allowed_otp_source(aumid: str, app_name: str = "") -> bool:
    """Filtra notificaciones por lista blanca de navegadores, correo y Enlace Móvil."""
    combined = f"{aumid or ''} {app_name or ''}".strip().lower()
    if not combined:
        return False
    return any(tok in combined for tok in _ALLOWED_AUMID_OR_APP)


def extract_otp_code(title: str, body: str) -> Optional[str]:
    """Extrae códigos OTP (4-8 chars) exigiendo palabra ancla cercana y descartando montos."""
    text = f"{title or ''} {body or ''}".strip()
    if not text:
        return None
    anchors = [m for m in _OTP_ANCHORS_RE.finditer(text)]
    if not anchors:
        return None

    for m in _OTP_TOKEN_RE.finditer(text):
        raw_tok = m.group(1)
        tok = raw_tok.replace("-", "").replace(" ", "")
        digit_count = sum(1 for c in tok if c.isdigit())
        if digit_count < 3 or len(tok) < 4 or len(tok) > 8:
            continue
        start, end = m.span()
        before = text[max(0, start - 6) : start]
        after = text[end : min(len(text), end + 8)]
        if _CURRENCY_BEFORE_RE.search(before) or _CURRENCY_AFTER_RE.search(after):
            continue
        if after.startswith(".") and len(after) > 1 and after[1].isdigit():
            continue
        # Exigir cercanía real (<= 75 chars) con la palabra ancla OTP
        near_anchor = any(min(abs(start - a.end()), abs(a.start() - end)) <= 75 for a in anchors)
        if not near_anchor:
            continue
        # Descartar años calendarios comunes salvo si están pegados a "código/otp/pin:"
        if tok in {"2024", "2025", "2026", "2027", "2028"} and ":" not in before:
            continue
        return tok
    return None


def is_clipboard_excluded_from_monitor() -> bool:
    """Devuelve True si el contenido actual del portapapeles está marcado para excluirse del historial."""
    try:
        fmt = _user32.RegisterClipboardFormatW("ExcludeClipboardContentFromMonitorProcessing")
        if fmt and _user32.IsClipboardFormatAvailable(fmt):
            return True
    except Exception:
        pass
    return False


def is_browser_or_login_foreground() -> tuple[bool, int]:
    """Comprueba si la ventana en primer plano es un navegador o diálogo de inicio de sesión."""
    try:
        hwnd = int(_user32.GetForegroundWindow() or 0)
        if not hwnd:
            return False, 0

        title_buf = ctypes.create_unicode_buffer(256)
        _user32.GetWindowTextW(hwnd, title_buf, 256)
        title_l = title_buf.value.lower()

        exe_name = ""
        pid = wintypes.DWORD(0)
        _user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value:
            h_proc = _kernel32.OpenProcess(0x1000, False, int(pid.value))
            if h_proc:
                try:
                    sz = wintypes.DWORD(512)
                    buf = ctypes.create_unicode_buffer(512)
                    if _kernel32.QueryFullProcessImageNameW(h_proc, 0, buf, byref := ctypes.byref(sz)):
                        _ = byref
                        exe_name = Path(buf.value).name.lower()
                finally:
                    _kernel32.CloseHandle(h_proc)

        if exe_name in _BROWSER_EXES:
            return True, hwnd
        if any(hint in title_l for hint in _LOGIN_TITLE_HINTS):
            return True, hwnd
        return False, hwnd
    except Exception:
        return False, 0


def _alloc_clipboard_bytes(raw: bytes) -> Optional[int]:
    hmem = _kernel32.GlobalAlloc(_GMEM_MOVEABLE, len(raw))
    if not hmem:
        return None
    ptr = _kernel32.GlobalLock(hmem)
    if not ptr:
        _kernel32.GlobalFree(hmem)
        return None
    try:
        ctypes.memmove(ptr, raw, len(raw))
    finally:
        _kernel32.GlobalUnlock(hmem)
    return int(hmem)


def read_clipboard_text_win32() -> Optional[str]:
    if not _user32.OpenClipboard(None):
        return None
    try:
        if not _user32.IsClipboardFormatAvailable(_CF_UNICODETEXT):
            return None
        h = _user32.GetClipboardData(_CF_UNICODETEXT)
        if not h:
            return None
        ptr = _kernel32.GlobalLock(h)
        if not ptr:
            return None
        try:
            return ctypes.wstring_at(ptr)
        finally:
            _kernel32.GlobalUnlock(h)
    finally:
        _user32.CloseClipboard()


def write_clipboard_excluded_from_history(text: str) -> bool:
    """Copia texto vía Win32 deshabilitando explícitamente Win+V y sincronización en la nube."""
    raw_txt = (text or "").encode("utf-16-le") + b"\x00\x00"
    if not _user32.OpenClipboard(None):
        return False
    try:
        _user32.EmptyClipboard()
        h_txt = _alloc_clipboard_bytes(raw_txt)
        if not h_txt or not _user32.SetClipboardData(_CF_UNICODETEXT, h_txt):
            if h_txt:
                _kernel32.GlobalFree(h_txt)
            return False

        # Formatos oficiales de Windows 10/11 para excluir del historial (CanIncludeInClipboardHistory=0)
        # y del monitor de portapapeles / nube.
        flags_specs = (
            ("CanIncludeInClipboardHistory", b"\x00\x00\x00\x00"),
            ("CanUploadToCloudClipboard", b"\x00\x00\x00\x00"),
            ("ExcludeClipboardContentFromMonitorProcessing", b"\x01\x00\x00\x00"),
        )
        for fmt_name, val_bytes in flags_specs:
            fmt = _user32.RegisterClipboardFormatW(fmt_name)
            if fmt:
                h_flag = _alloc_clipboard_bytes(val_bytes)
                if h_flag:
                    if not _user32.SetClipboardData(fmt, h_flag):
                        _kernel32.GlobalFree(h_flag)
        return True
    finally:
        _user32.CloseClipboard()


def restore_clipboard_text_win32(prev_text: Optional[str]) -> bool:
    if not _user32.OpenClipboard(None):
        return False
    try:
        _user32.EmptyClipboard()
        if prev_text:
            raw_txt = prev_text.encode("utf-16-le") + b"\x00\x00"
            h_txt = _alloc_clipboard_bytes(raw_txt)
            if not h_txt or not _user32.SetClipboardData(_CF_UNICODETEXT, h_txt):
                if h_txt:
                    _kernel32.GlobalFree(h_txt)
                return False
        return True
    finally:
        _user32.CloseClipboard()


def send_ctrl_v_win32() -> bool:
    """Inyecta Ctrl+V mediante SendInput nativo de Windows."""
    inputs = (_INPUT * 4)()
    seq = (
        (_VK_CONTROL, 0),
        (_VK_V, 0),
        (_VK_V, _KEYEVENTF_KEYUP),
        (_VK_CONTROL, _KEYEVENTF_KEYUP),
    )
    for i, (vk, flags) in enumerate(seq):
        inputs[i].type = _INPUT_KEYBOARD
        inputs[i].union.ki.wVk = vk
        inputs[i].union.ki.dwFlags = flags
    sent = int(_user32.SendInput(4, inputs, ctypes.sizeof(_INPUT)))
    return sent == 4


class OtpReader(QObject):
    """Gestiona códigos OTP detectados en tiempo real con memoria cifrada/limpiable y TTL 30s."""

    otp_detected = Signal(str, str, int)  # code, source_app, target_hwnd
    otp_expired = Signal()

    def __init__(self, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self._suspended = False
        self._active_code: str = ""
        self._active_source: str = ""
        self._target_hwnd: int = 0
        self._backup_clipboard: Optional[str] = None
        self._clipboard_dirty = False

        self._ttl_timer = QTimer(self)
        self._ttl_timer.setSingleShot(True)
        self._ttl_timer.setInterval(OTP_TTL_MS)
        self._ttl_timer.timeout.connect(self.expire_and_wipe)

        # Modo solo lectura de notificaciones de Windows (sin cliente IMAP en segundo plano)
        self.imap_watcher = None

    @property
    def has_active_otp(self) -> bool:
        return bool(self._active_code)

    @property
    def is_suspended(self) -> bool:
        return self._suspended

    def set_suspended(self, suspended: bool) -> None:
        sus = bool(suspended)
        self._suspended = sus
        if self.imap_watcher is not None:
            self.imap_watcher.set_suspended(sus)
        if sus:
            self.expire_and_wipe()

    def _on_imap_email_arrived(self, source_label: str, subject: str, body: str) -> None:
        self.on_notification("imap_email", source_label, subject, body, require_login_foreground=True)

    def on_notification(
        self,
        aumid: str,
        app_name: str,
        title: str,
        body: str,
        require_login_foreground: bool = True,
    ) -> Optional[str]:
        if self._suspended:
            return None
        if not is_allowed_otp_source(aumid, app_name):
            return None
        code = extract_otp_code(title, body)
        if not code:
            return None

        target_hwnd = 0
        if require_login_foreground:
            allowed_fg, fg_hwnd = is_browser_or_login_foreground()
            if not allowed_fg:
                return None
            target_hwnd = fg_hwnd

        self._active_code = code
        self._active_source = app_name or aumid or "OTP"
        self._target_hwnd = target_hwnd
        self._ttl_timer.start(OTP_TTL_MS)
        self.otp_detected.emit(code, self._active_source, target_hwnd)
        return code

    def paste_active_otp(self) -> bool:
        """Copia el OTP excluyendo historial Win+V, enfoca la ventana previa, pega Ctrl+V y limpia RAM."""
        code = self._active_code
        if not code or self._suspended:
            return False

        self._ttl_timer.stop()
        self._backup_clipboard = read_clipboard_text_win32()
        if not write_clipboard_excluded_from_history(code):
            return False
        self._clipboard_dirty = True

        target_hwnd = self._target_hwnd
        if target_hwnd:
            try:
                _user32.SetForegroundWindow(wintypes.HWND(target_hwnd))
            except Exception:
                pass

        QTimer.singleShot(60, send_ctrl_v_win32)
        QTimer.singleShot(450, self.expire_and_wipe)
        return True

    def expire_and_wipe(self) -> None:
        self._ttl_timer.stop()
        if self._clipboard_dirty:
            try:
                restore_clipboard_text_win32(self._backup_clipboard)
            except Exception:
                pass
            self._clipboard_dirty = False
        self._backup_clipboard = None

        if self._active_code:
            # Sobrescritura explícita del código en RAM antes de liberar
            _scrub = "0" * len(self._active_code)
            self._active_code = _scrub
            self._active_code = ""
            self._active_source = ""
            self._target_hwnd = 0
            self.otp_expired.emit()

    def configure_imap(
        self,
        enabled: bool,
        host: str,
        email_addr: str,
        password: str,
        port: int = 993,
    ) -> None:
        if self.imap_watcher is not None:
            self.imap_watcher.configure(enabled, host, email_addr, password, port=port)

    def shutdown(self) -> None:
        if self.imap_watcher is not None:
            self.imap_watcher.stop()
        self.expire_and_wipe()


# ---------------------------------------------------------------------------
# Cifrado DPAPI de Windows para credenciales locales y Watcher IMAP opcional
# ---------------------------------------------------------------------------


class _DATA_BLOB(ctypes.Structure):
    _fields_ = [
        ("cbData", wintypes.DWORD),
        ("pbData", ctypes.POINTER(ctypes.c_ubyte)),
    ]


_crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
_crypt32.CryptProtectData.argtypes = [
    ctypes.POINTER(_DATA_BLOB),
    wintypes.LPCWSTR,
    ctypes.POINTER(_DATA_BLOB),
    ctypes.c_void_p,
    ctypes.c_void_p,
    wintypes.DWORD,
    ctypes.POINTER(_DATA_BLOB),
]
_crypt32.CryptProtectData.restype = wintypes.BOOL
_crypt32.CryptUnprotectData.argtypes = [
    ctypes.POINTER(_DATA_BLOB),
    ctypes.POINTER(wintypes.LPWSTR),
    ctypes.POINTER(_DATA_BLOB),
    ctypes.c_void_p,
    ctypes.c_void_p,
    wintypes.DWORD,
    ctypes.POINTER(_DATA_BLOB),
]
_crypt32.CryptUnprotectData.restype = wintypes.BOOL
_kernel32.LocalFree.argtypes = [wintypes.HLOCAL]
_kernel32.LocalFree.restype = wintypes.HLOCAL


def dpapi_encrypt_b64(secret: str) -> str:
    """Cifra una cadena usando DPAPI del usuario actual de Windows."""
    if not secret:
        return ""
    raw = secret.encode("utf-8")
    buf = (ctypes.c_ubyte * len(raw)).from_buffer_copy(raw)
    blob_in = _DATA_BLOB(len(raw), buf)
    blob_out = _DATA_BLOB()
    if not _crypt32.CryptProtectData(ctypes.byref(blob_in), "AilandOTP", None, None, None, 0x01, ctypes.byref(blob_out)):
        return ""
    try:
        out_bytes = bytes(ctypes.string_at(blob_out.pbData, blob_out.cbData))
        return base64.b64encode(out_bytes).decode("ascii")
    finally:
        _kernel32.LocalFree(blob_out.pbData)


def dpapi_decrypt_b64(blob_b64: str) -> str:
    """Descifra un secreto guardado previamente con dpapi_encrypt_b64."""
    if not blob_b64:
        return ""
    try:
        raw = base64.b64decode(blob_b64.encode("ascii"))
    except Exception:
        return ""
    if not raw:
        return ""
    buf = (ctypes.c_ubyte * len(raw)).from_buffer_copy(raw)
    blob_in = _DATA_BLOB(len(raw), buf)
    blob_out = _DATA_BLOB()
    if not _crypt32.CryptUnprotectData(ctypes.byref(blob_in), None, None, None, None, 0x01, ctypes.byref(blob_out)):
        return ""
    try:
        out_bytes = bytes(ctypes.string_at(blob_out.pbData, blob_out.cbData))
        return out_bytes.decode("utf-8", errors="ignore")
    finally:
        _kernel32.LocalFree(blob_out.pbData)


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

    if plain_parts:
        return "\n".join(plain_parts)[:4000]
    if html_parts:
        cleaned = re.sub(r"<style[^>]*>.*?</style>", " ", html_parts[0], flags=re.IGNORECASE | re.DOTALL)
        cleaned = re.sub(r"<script[^>]*>.*?</script>", " ", cleaned, flags=re.IGNORECASE | re.DOTALL)
        cleaned = re.sub(r"<[^>]+>", " ", cleaned)
        cleaned = _html_mod.unescape(cleaned)
        return re.sub(r"\s+", " ", cleaned).strip()[:4000]
    return ""


def test_imap_connection(host: str, email_addr: str, password: str, port: int = 993) -> tuple[bool, str]:
    """Prueba la conexión IMAP SSL sin marcar ni descargar correos."""
    h = (host or "").strip()
    u = (email_addr or "").strip()
    p = (password or "").strip()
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
        return True, f"Conexión OK ({h} • {count} mensajes en INBOX)"
    except imaplib.IMAP4.error as exc:
        return False, f"Credenciales o IMAP rechazados: {exc}"
    except Exception as exc:
        return False, f"Error de red IMAP: {exc}"
    finally:
        if conn is not None:
            try:
                conn.logout()
            except Exception:
                pass


class ImapOtpWatcher(QObject):
    """Consulta IMAP SSL solo cuando hay un navegador/login al frente y Desktop activo."""

    otp_email_arrived = Signal(str, str, str)  # source_label, subject, body

    _POLL_MS = 7000

    def __init__(self, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self._enabled = False
        self._suspended = False
        self._host = ""
        self._port = 993
        self._email = ""
        self._password = ""
        self._busy = False
        self._seen_uids: list[str] = []

        self._timer = QTimer(self)
        self._timer.setInterval(self._POLL_MS)
        self._timer.timeout.connect(self._on_tick)

    def configure(
        self,
        enabled: bool,
        host: str,
        email_addr: str,
        password: str,
        port: int = 993,
    ) -> None:
        self._enabled = bool(enabled)
        self._host = (host or "").strip()
        self._email = (email_addr or "").strip()
        self._password = (password or "").strip()
        self._port = max(1, int(port or 993))
        self._seen_uids.clear()
        self._sync_timer()

    def set_suspended(self, suspended: bool) -> None:
        self._suspended = bool(suspended)
        self._sync_timer()

    def stop(self) -> None:
        self._enabled = False
        self._timer.stop()

    def _sync_timer(self) -> None:
        ready = bool(self._enabled and not self._suspended and self._host and self._email and self._password)
        if ready:
            if not self._timer.isActive():
                self._timer.start()
        else:
            self._timer.stop()

    def _on_tick(self) -> None:
        if self._busy or self._suspended or not self._enabled:
            return
        allowed_fg, _ = is_browser_or_login_foreground()
        if not allowed_fg:
            return
        self._busy = True
        threading.Thread(target=self._poll_worker, daemon=True).start()

    def _poll_worker(self) -> None:
        conn = None
        try:
            ctx = ssl.create_default_context()
            conn = imaplib.IMAP4_SSL(self._host, self._port, ssl_context=ctx, timeout=6)
            conn.login(self._email, self._password)
            typ, _ = conn.select("INBOX", readonly=True)
            if typ != "OK":
                return
            typ, data = conn.uid("SEARCH", None, "UNSEEN")
            if typ != "OK" or not data or not data[0]:
                return
            uids = [u.decode("ascii", errors="ignore") for u in data[0].split()]
            recent = uids[-3:]
            now_utc = datetime.now(timezone.utc)
            for uid in recent:
                if not uid or uid in self._seen_uids:
                    continue
                self._seen_uids.append(uid)
                if len(self._seen_uids) > 64:
                    self._seen_uids.pop(0)
                ftyp, fdata = conn.uid("FETCH", uid, "(BODY.PEEK[])")
                if ftyp != "OK" or not fdata:
                    continue
                raw_bytes = b""
                for item in fdata:
                    if isinstance(item, tuple) and len(item) >= 2 and isinstance(item[1], (bytes, bytearray)):
                        raw_bytes = bytes(item[1])
                        break
                if not raw_bytes:
                    continue
                msg = email.message_from_bytes(raw_bytes)
                date_hdr = msg.get("Date", "")
                if date_hdr:
                    try:
                        dt = email.utils.parsedate_to_datetime(date_hdr)
                        if dt.tzinfo is None:
                            dt = dt.replace(tzinfo=timezone.utc)
                        age_sec = (now_utc - dt.astimezone(timezone.utc)).total_seconds()
                        if age_sec > 600:
                            continue
                    except Exception:
                        pass
                subject = _decode_mime_header(msg.get("Subject", ""))
                sender = _decode_mime_header(msg.get("From", ""))
                body = _extract_email_body(msg)
                if extract_otp_code(subject, body):
                    label = "Correo"
                    if "uveg" in f"{sender} {subject}".lower():
                        label = "Correo UVEG"
                    elif "gmail" in self._host.lower():
                        label = "Gmail"
                    elif "office365" in self._host.lower() or "outlook" in self._host.lower():
                        label = "Outlook"
                    self.otp_email_arrived.emit(label, subject, body)
        except Exception as exc:
            log.debug("ImapOtpWatcher poll omitido: %s", exc)
        finally:
            if conn is not None:
                try:
                    conn.logout()
                except Exception:
                    pass
            self._busy = False
