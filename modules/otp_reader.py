"""Fachada compatible de lectura pasiva de OTP (2FA) respaldada por modules/otp/."""

from __future__ import annotations

import hashlib
import logging
import os
import time
from datetime import datetime
from typing import Optional

from PySide6.QtCore import QObject, QTimer, Signal

from app.crypto import (
    dpapi_decrypt_b64 as dpapi_decrypt_b64,
    dpapi_encrypt_b64 as dpapi_encrypt_b64,
)
from modules.otp.clipboard_win32 import (
    CLIPBOARD_EXCLUSION_FORMATS as CLIPBOARD_EXCLUSION_FORMATS,
    _alloc_clipboard_bytes as _alloc_clipboard_bytes,
    _open_clipboard_retry as _open_clipboard_retry,
    is_clipboard_excluded_from_monitor as is_clipboard_excluded_from_monitor,
    read_clipboard_text_win32 as read_clipboard_text_win32,
    restore_clipboard_text_win32 as restore_clipboard_text_win32,
    write_clipboard_excluded_from_history as write_clipboard_excluded_from_history,
)
from modules.otp.extractor import (
    _OTP_ANCHORS_RE,
    _normalize_otp_text as _normalize_otp_text,
    diagnose_otp_extraction as diagnose_otp_extraction,
    extract_otp_code as extract_otp_code,
    is_allowed_otp_source as is_allowed_otp_source,
)
from modules.otp.imap_watcher import (
    GMAIL_APP_PASSWORD_URL as GMAIL_APP_PASSWORD_URL,
    IMAP_PRESETS as IMAP_PRESETS,
    IMAP_UNAVAILABLE_PROVIDERS as IMAP_UNAVAILABLE_PROVIDERS,
    ImapOtpWatcher as ImapOtpWatcher,
    _PeekableSockFile as _PeekableSockFile,
    _clean_html_fragment as _clean_html_fragment,
    _decode_mime_header as _decode_mime_header,
    _extract_email_body as _extract_email_body,
    _extract_fetch_payload as _extract_fetch_payload,
    _extract_internaldate_bytes as _extract_internaldate_bytes,
    _imap_source_label as _imap_source_label,
    _parse_imap_message_age_seconds as _parse_imap_message_age_seconds,
    _sanitize_imap_error as _sanitize_imap_error,
    is_imap_provider_available as is_imap_provider_available,
    test_imap_connection as test_imap_connection,
)
from modules.otp.input_automation import (
    focus_window_win32 as focus_window_win32,
    get_foreground_hwnd_win32 as get_foreground_hwnd_win32,
    is_browser_or_login_foreground as is_browser_or_login_foreground,
    send_ctrl_v_win32 as send_ctrl_v_win32,
)

log = logging.getLogger("ailand.otp")

OTP_TTL_MS = 30_000


class OtpReader(QObject):
    """Gestiona códigos OTP detectados en tiempo real con memoria limpiable y TTL 30s."""

    otp_detected = Signal(str, str, int)  # code, source_app, target_hwnd
    otp_expired = Signal()
    diagnostic_updated = Signal(dict)  # metadatos seguros sin contenido ni códigos

    _DEDUP_TTL_SEC = 60.0
    _MAX_RECENT_CODES = 512

    def __init__(self, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self._suspended = False
        self._active_code: str = ""
        self._active_source: str = ""
        self._target_hwnd: int = 0
        self._backup_clipboard: Optional[str] = None
        self._backup_image = None
        self._clipboard_dirty = False
        self._paste_in_progress = False
        self._recent_salt = os.urandom(16)
        self._recent_codes: dict[str, float] = {}
        self._allow_any_app = False
        self._notification_permission = "Desactivado"
        self._last_diagnostic: dict = {
            "permission": self._notification_permission,
            "channel": "",
            "source_app": "—",
            "aumid": "",
            "allowed_source": None,
            "outcome": "Sin eventos aún",
            "timestamp": "",
        }

        self._ttl_timer = QTimer(self)
        self._ttl_timer.setSingleShot(True)
        self._ttl_timer.setInterval(OTP_TTL_MS)
        self._ttl_timer.timeout.connect(self.expire_and_wipe)

        self._paste_timer = QTimer(self)
        self._paste_timer.setSingleShot(True)
        self._paste_timer.timeout.connect(self._dispatch_paste)

        self._wipe_after_paste_timer = QTimer(self)
        self._wipe_after_paste_timer.setSingleShot(True)
        self._wipe_after_paste_timer.timeout.connect(self.expire_and_wipe)

        self.imap_watcher = ImapOtpWatcher(parent=self)
        self.imap_watcher.otp_email_arrived.connect(self._on_imap_email_arrived)

    @property
    def has_active_otp(self) -> bool:
        return bool(self._active_code)

    @property
    def allow_any_app(self) -> bool:
        return self._allow_any_app

    def set_allow_any_app(self, enabled: bool) -> None:
        self._allow_any_app = bool(enabled)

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

    def notify_system_resume(self) -> None:
        if self.imap_watcher is not None:
            self.imap_watcher.notify_system_resume()

    def set_notification_permission(self, label: str) -> None:
        clean = str(label or "").strip() or "Desactivado"
        self._notification_permission = clean
        self._last_diagnostic["permission"] = clean
        self.diagnostic_updated.emit(dict(self._last_diagnostic))

    def get_diagnostic_snapshot(self) -> dict:
        return dict(self._last_diagnostic)

    def _record_diagnostic(
        self,
        channel: str,
        source_app: str,
        allowed_source: Optional[bool],
        outcome: str,
        aumid: str = "",
    ) -> None:
        self._last_diagnostic = {
            "permission": self._notification_permission,
            "channel": channel,
            "source_app": (source_app or "Desconocida")[:64],
            "aumid": (aumid or "")[:64],
            "allowed_source": allowed_source,
            "outcome": outcome,
            "timestamp": datetime.now().strftime("%H:%M:%S"),
        }
        self.diagnostic_updated.emit(dict(self._last_diagnostic))

    def _code_dedup_key(self, code: str) -> str:
        return hashlib.sha256(self._recent_salt + code.encode("utf-8")).hexdigest()

    def _prune_recent_codes(self, now_m: Optional[float] = None) -> None:
        ref = time.monotonic() if now_m is None else now_m
        expired_keys = [k for k, ts in self._recent_codes.items() if (ref - ts) >= self._DEDUP_TTL_SEC]
        for k in expired_keys:
            self._recent_codes.pop(k, None)
        if len(self._recent_codes) > self._MAX_RECENT_CODES:
            overflow = len(self._recent_codes) - self._MAX_RECENT_CODES
            oldest = sorted(self._recent_codes.items(), key=lambda kv: kv[1])[:overflow]
            for k, _ts in oldest:
                self._recent_codes.pop(k, None)

    def _on_imap_email_arrived(self, source_label: str, subject: str, body: str) -> None:
        self.on_notification("imap_email", source_label, subject, body, require_login_foreground=False)

    def on_notification(
        self,
        aumid: str,
        app_name: str,
        title: str,
        body: str,
        require_login_foreground: bool = False,
    ) -> Optional[str]:
        channel = "imap" if aumid == "imap_email" else "notification"
        src_label = (app_name or aumid or "Desconocida").strip()
        if self._suspended:
            self._record_diagnostic(channel, src_label, None, "Suspendido por Modo Juego", aumid=aumid)
            return None
        allowed = True if self._allow_any_app else is_allowed_otp_source(aumid, app_name)
        if not allowed:
            self._record_diagnostic(channel, src_label, False, "App fuera de la lista permitida", aumid=aumid)
            return None
        code, reason = diagnose_otp_extraction(title, body)
        if not code:
            if (
                channel == "notification"
                and self.imap_watcher is not None
                and self.imap_watcher.is_connected
            ):
                combined = f"{aumid or ''} {app_name or ''}".lower()
                is_mail_or_bridge = any(
                    k in combined
                    for k in (
                        "outlook",
                        "olk",
                        "mail",
                        "correo",
                        "gmail",
                        "chrome",
                        "edge",
                        "firefox",
                        "brave",
                        "yourphone",
                        "phone",
                        "enlace",
                        "thunderbird",
                        "wino",
                        "spark",
                        "proton",
                        "icloud",
                        "yahoo",
                    )
                )
                if is_mail_or_bridge or _OTP_ANCHORS_RE.search(f"{title or ''} {body or ''}"):
                    if self.imap_watcher.trigger_instant_check(reason="notif_bridge"):
                        reason = f"{reason} • Consultando correo IMAP al instante"
            self._record_diagnostic(channel, src_label, True, reason, aumid=aumid)
            return None

        now_m = time.monotonic()
        self._prune_recent_codes(now_m)
        dedup_key = self._code_dedup_key(code)
        if dedup_key in self._recent_codes:
            self._record_diagnostic(channel, src_label, True, "Duplicado reciente (ya avisado)", aumid=aumid)
            return None

        target_hwnd = 0
        if require_login_foreground:
            allowed_fg, fg_hwnd = is_browser_or_login_foreground()
            if not allowed_fg:
                self._record_diagnostic(channel, src_label, True, "Ventana de destino no activa", aumid=aumid)
                return None
            target_hwnd = fg_hwnd

        self._recent_codes[dedup_key] = now_m
        self._active_code = code
        self._active_source = app_name or aumid or "OTP"
        self._target_hwnd = target_hwnd
        self._ttl_timer.start(OTP_TTL_MS)
        self._record_diagnostic(channel, src_label, True, "Código extraído", aumid=aumid)
        self.otp_detected.emit(code, self._active_source, target_hwnd)
        return code

    def paste_active_otp(self, target_hwnd: int = 0) -> bool:
        """Copia el OTP excluyendo historial Win+V, enfoca la ventana activa y pega Ctrl+V bajo acción del usuario."""
        code = self._active_code
        if not code or self._suspended or self._paste_in_progress:
            return False

        backup = read_clipboard_text_win32()
        backup_img = None
        if backup is None:
            try:
                from PySide6.QtGui import QGuiApplication

                cb_q = QGuiApplication.clipboard()
                if cb_q is not None and cb_q.mimeData() is not None and cb_q.mimeData().hasImage():
                    img = cb_q.image()
                    if img is not None and not img.isNull():
                        backup_img = img.copy()
            except Exception:
                backup_img = None
        if not write_clipboard_excluded_from_history(code):
            return False
        self._paste_in_progress = True
        self._ttl_timer.stop()
        self._backup_clipboard = backup
        self._backup_image = backup_img
        self._clipboard_dirty = True

        fg_now = get_foreground_hwnd_win32()
        eff_hwnd = int(target_hwnd or 0) or self._target_hwnd or fg_now
        already_focused = not eff_hwnd or eff_hwnd == fg_now
        if eff_hwnd and eff_hwnd != fg_now:
            focus_window_win32(eff_hwnd)

        self._paste_timer.start(20 if already_focused else 60)
        self._wipe_after_paste_timer.start(400 if already_focused else 450)
        return True

    def _dispatch_paste(self) -> None:
        if self._suspended or not self._paste_in_progress:
            return
        send_ctrl_v_win32()

    def expire_and_wipe(self) -> None:
        self._ttl_timer.stop()
        self._paste_timer.stop()
        self._wipe_after_paste_timer.stop()
        self._paste_in_progress = False
        self._prune_recent_codes()
        if self._clipboard_dirty:
            try:
                if self._backup_image is not None:
                    from PySide6.QtGui import QGuiApplication

                    cb_q = QGuiApplication.clipboard()
                    if cb_q is not None:
                        cb_q.setImage(self._backup_image)
                else:
                    restore_clipboard_text_win32(self._backup_clipboard)
            except Exception as exc:
                log.debug("No se pudo restaurar el portapapeles tras OTP: %s", exc)
            self._clipboard_dirty = False
        self._backup_clipboard = None
        self._backup_image = None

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
        provider: str = "",
    ) -> None:
        if self.imap_watcher is not None:
            self.imap_watcher.configure(
                enabled, host, email_addr, password, port=port, provider=provider
            )

    def shutdown(self) -> None:
        self._paste_timer.stop()
        self._wipe_after_paste_timer.stop()
        if self.imap_watcher is not None:
            self.imap_watcher.stop()
        self._recent_codes.clear()
        self.expire_and_wipe()
