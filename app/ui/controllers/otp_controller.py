"""Controlador de OTP (notificaciones Windows, IMAP IDLE, DPAPI y atajo global de pegado)."""

from __future__ import annotations

import ctypes
import logging
from ctypes import wintypes
from typing import TYPE_CHECKING, Optional

from PySide6.QtCore import QObject

from app.config import DEFAULT_OTP_PASTE_HOTKEY, HOTKEY_ID_OTP_PASTE, parse_hotkey_spec
from app.crypto import dpapi_decrypt_b64, dpapi_encrypt_b64
from modules.otp_reader import (
    OTP_TTL_MS,
    is_imap_provider_available,
    test_imap_connection,
)

if TYPE_CHECKING:
    from app.ui.island_window import IslandWindow

log = logging.getLogger("ailand.otp")


class OtpController(QObject):
    """Gestiona lectura OTP/IMAP, credenciales DPAPI, foco de ventana destino y atajo global."""

    def __init__(self, window: IslandWindow) -> None:
        super().__init__(window)
        self._win = window
        storage = window.storage

        self.otp_reader_enabled = bool(storage.get_setting("otp_reader_enabled", False))
        self.otp_allow_any_app = bool(storage.get_setting("otp_allow_any_app", False))
        self.otp_paste_hotkey = str(
            storage.get_setting("otp_paste_hotkey", DEFAULT_OTP_PASTE_HOTKEY) or DEFAULT_OTP_PASTE_HOTKEY
        )
        self.otp_paste_hotkey_registered = False
        self.last_external_hwnd = 0

    def init_reader_state(self) -> None:
        w = self._win
        w.otp_reader.set_allow_any_app(self.otp_allow_any_app)
        if self.otp_reader_enabled and not w.notifications.listener_enabled:
            w.notifications.set_listener_enabled(True)
        w.notifications.set_fast_poll(self.otp_reader_enabled)
        w.otp_reader.set_notification_permission(w.notifications.access_status_label)
        self.apply_stored_imap_config()

    def on_raw_toast_for_otp(self, aumid: str, app_name: str, title: str, body: str) -> None:
        if not self.otp_reader_enabled:
            return
        self._win.otp_reader.on_notification(aumid, app_name, title, body)

    def set_notif_listener_enabled(self, enabled: bool) -> None:
        w = self._win
        enabled = bool(enabled)
        w.notifications.set_listener_enabled(enabled)
        if w._settings_window is not None:
            w._settings_window.settings_tab.sync_privacy_switches(
                w.notifications.listener_enabled,
                self.otp_reader_enabled,
            )

    def set_otp_reader_enabled(self, enabled: bool) -> None:
        w = self._win
        enabled = bool(enabled)
        self.otp_reader_enabled = enabled
        w.storage.set_setting("otp_reader_enabled", enabled)
        if enabled and not w.notifications.listener_enabled:
            w.notifications.set_listener_enabled(True)
        w.notifications.set_fast_poll(enabled)
        if not enabled:
            w.otp_reader.expire_and_wipe()
        self.apply_stored_imap_config()
        if w._settings_window is not None:
            w._settings_window.settings_tab.sync_privacy_switches(
                w.notifications.listener_enabled,
                self.otp_reader_enabled,
            )

    def set_otp_allow_any_app(self, enabled: bool) -> None:
        w = self._win
        enabled = bool(enabled)
        self.otp_allow_any_app = enabled
        w.storage.set_setting("otp_allow_any_app", enabled)
        w.otp_reader.set_allow_any_app(enabled)

    def test_otp_notification_demo(self) -> None:
        w = self._win
        if not self.otp_reader_enabled:
            self.set_otp_reader_enabled(True)
        w.otp_reader._recent_codes.pop(w.otp_reader._code_dedup_key("482910"), None)
        w.otp_reader.on_notification(
            "Microsoft.YourPhone_8wekyb3d8bbwe!App",
            "Enlace Móvil (Prueba)",
            "Verificación de seguridad",
            "Tu código de verificación de un solo uso es 482-910. Válido por 10 minutos.",
        )

    def get_otp_imap_config_summary(self) -> dict:
        w = self._win
        watcher = w.otp_reader.imap_watcher
        return {
            "enabled": bool(w.storage.get_setting("otp_imap_enabled", False)),
            "provider": str(w.storage.get_setting("otp_imap_provider", "gmail") or "gmail"),
            "host": str(w.storage.get_setting("otp_imap_host", "") or ""),
            "port": int(w.storage.get_setting("otp_imap_port", 993) or 993),
            "email": str(w.storage.get_setting("otp_imap_email", "") or ""),
            "has_password": bool(w.storage.get_setting("otp_imap_password_dpapi", "")),
            "status_text": watcher.status_text if watcher is not None else "Sin cuenta configurada",
            "connected": bool(watcher.is_connected) if watcher is not None else False,
        }

    def apply_stored_imap_config(self) -> None:
        w = self._win
        imap_enabled = bool(w.storage.get_setting("otp_imap_enabled", False))
        prov = str(w.storage.get_setting("otp_imap_provider", "gmail") or "gmail").strip().lower()
        host = str(w.storage.get_setting("otp_imap_host", "") or "").strip()
        port = int(w.storage.get_setting("otp_imap_port", 993) or 993)
        email_addr = str(w.storage.get_setting("otp_imap_email", "") or "").strip()
        pwd_blob = str(w.storage.get_setting("otp_imap_password_dpapi", "") or "")
        pwd = dpapi_decrypt_b64(pwd_blob) if pwd_blob else ""
        active = bool(self.otp_reader_enabled and imap_enabled and host and email_addr and pwd)
        if active and not is_imap_provider_available(prov, host)[0]:
            active = False
        w.otp_reader.configure_imap(active, host, email_addr, pwd, port=port, provider=prov)

    def configure_otp_imap(self, cfg: dict) -> bool:
        w = self._win
        prov = str(cfg.get("provider") or "gmail").strip().lower()
        host = str(cfg.get("host") or "").strip()
        port = max(1, min(65535, int(cfg.get("port") or 993)))
        email_addr = str(cfg.get("email") or "").strip()
        enabled = bool(cfg.get("enabled", True))
        ok_prov, _err = is_imap_provider_available(prov, host)
        if not ok_prov or not enabled:
            self.clear_otp_imap_account()
            return False

        raw_pwd = str(cfg.get("password") or "").strip()
        keep_existing = bool(cfg.get("keep_existing_password", False))
        if raw_pwd:
            blob = dpapi_encrypt_b64(raw_pwd, description="AilandImapAppPassword")
            if not blob:
                log.warning("Fallo cifrado DPAPI para contraseña IMAP; no se sobrescribió el secreto existente.")
                self.on_imap_status_changed("Error cifrando contraseña con DPAPI", False)
                return False
            w.storage.set_setting("otp_imap_password_dpapi", blob)
        elif not keep_existing:
            w.storage.set_setting("otp_imap_password_dpapi", "")

        w.storage.set_setting("otp_imap_enabled", True)
        w.storage.set_setting("otp_imap_provider", prov)
        w.storage.set_setting("otp_imap_host", host)
        w.storage.set_setting("otp_imap_port", port)
        w.storage.set_setting("otp_imap_email", email_addr)

        if not self.otp_reader_enabled:
            self.otp_reader_enabled = True
            w.storage.set_setting("otp_reader_enabled", True)
        if not w.notifications.listener_enabled:
            w.notifications.set_listener_enabled(True)
        w.notifications.set_fast_poll(True)
        if w._settings_window is not None:
            w._settings_window.settings_tab.sync_privacy_switches(
                w.notifications.listener_enabled,
                self.otp_reader_enabled,
            )

        self.apply_stored_imap_config()
        return True

    def clear_otp_imap_account(self) -> None:
        w = self._win
        w.storage.set_setting("otp_imap_enabled", False)
        w.storage.set_setting("otp_imap_host", "")
        w.storage.set_setting("otp_imap_email", "")
        w.storage.set_setting("otp_imap_password_dpapi", "")
        w.otp_reader.configure_imap(False, "", "", "", port=993, provider="")

    def test_otp_imap_connection(
        self,
        provider: str,
        host: str,
        port: int,
        email_addr: str,
        password: str,
    ) -> tuple[bool, str]:
        w = self._win
        pwd = (password or "").strip()
        if not pwd:
            if w.storage.is_closed:
                return False, "Almacenamiento cerrado"
            blob = str(w.storage.get_setting("otp_imap_password_dpapi", "") or "")
            pwd = dpapi_decrypt_b64(blob) if blob else ""
        return test_imap_connection(host, email_addr, pwd, port=port, provider=provider)

    def own_hwnds(self) -> set[int]:
        w = self._win
        own: set[int] = set()
        for win in (w, w._settings_window, w._perf_overlay):
            if win is not None:
                try:
                    own.add(int(win.winId()))
                except Exception:
                    pass
        return own

    def capture_external_foreground_hwnd(self) -> int:
        own = self.own_hwnds()
        try:
            fg = int(ctypes.windll.user32.GetForegroundWindow() or 0)
            if fg and fg not in own:
                self.last_external_hwnd = fg
                return fg
        except Exception:
            pass
        if self.last_external_hwnd and self.last_external_hwnd not in own:
            try:
                if ctypes.windll.user32.IsWindow(wintypes.HWND(self.last_external_hwnd)):
                    return int(self.last_external_hwnd)
            except Exception:
                pass
        return 0

    def register_otp_paste_hotkey(self, hwnd: Optional[int] = None) -> tuple[bool, str]:
        w = self._win
        target_hwnd = int(hwnd if hwnd is not None else w.winId())
        self.unregister_otp_paste_hotkey(target_hwnd)
        parsed = parse_hotkey_spec(self.otp_paste_hotkey)
        if parsed is None:
            return False, "Atajo inválido"
        mods, vk, canonical = parsed
        self.otp_paste_hotkey = canonical
        if vk == 0:
            return True, "Desactivado"
        try:
            ok = bool(ctypes.windll.user32.RegisterHotKey(target_hwnd, HOTKEY_ID_OTP_PASTE, mods, vk))
        except Exception:
            ok = False
        self.otp_paste_hotkey_registered = ok
        return ok, (canonical if ok else f"Ocupado en Windows ({canonical})")

    def unregister_otp_paste_hotkey(self, hwnd: Optional[int] = None) -> None:
        w = self._win
        target_hwnd = int(hwnd if hwnd is not None else w.winId())
        if self.otp_paste_hotkey_registered:
            try:
                ctypes.windll.user32.UnregisterHotKey(target_hwnd, HOTKEY_ID_OTP_PASTE)
            except Exception:
                pass
            self.otp_paste_hotkey_registered = False

    def set_otp_paste_hotkey(self, spec: str) -> tuple[bool, str]:
        w = self._win
        parsed = parse_hotkey_spec(spec)
        if parsed is None:
            return False, "Usa modificador + tecla (ej. Ctrl+Alt+Shift+V)"
        _mods, vk, canonical = parsed
        prev_hotkey = self.otp_paste_hotkey
        was_registered = self.otp_paste_hotkey_registered
        self.otp_paste_hotkey = canonical
        ok, msg = self.register_otp_paste_hotkey()
        if vk != 0 and not ok and was_registered:
            # Rollback para no perder un atajo que sí funcionaba si Windows rechazó el nuevo
            self.otp_paste_hotkey = prev_hotkey
            self.register_otp_paste_hotkey()
            return False, f"{msg}; se mantuvo {prev_hotkey}"
        w.storage.set_setting("otp_paste_hotkey", canonical)
        if vk == 0:
            return True, "Atajo desactivado"
        return ok, (f"Activo: {msg}" if ok else msg)

    def paste_active_otp_by_hotkey(self) -> bool:
        w = self._win
        if w._gamer_isolated or w._gaming_mode_active or w._paused_for_game:
            return False
        if not w.otp_reader.has_active_otp:
            return False
        target_hwnd = self.capture_external_foreground_hwnd()
        ok = w.otp_reader.paste_active_otp(target_hwnd=target_hwnd)
        if ok:
            w._toast_timer.stop()
            if w._state == "toast":
                w.collapse()
        return ok

    def on_imap_status_changed(self, text: str, connected: bool) -> None:
        w = self._win
        if w._settings_window is not None:
            w._settings_window.settings_tab.set_imap_status(text, connected)

    def on_otp_diagnostic_updated(self, diag: dict) -> None:
        w = self._win
        if w._settings_window is not None:
            w._settings_window.settings_tab.update_otp_diagnostic(diag)

    def apply_privacy_preferences(self, notif_enabled: bool, otp_enabled: bool) -> None:
        self.set_notif_listener_enabled(bool(notif_enabled))
        self.set_otp_reader_enabled(bool(otp_enabled))

    def on_otp_detected(self, code: str, app_label: str, _target_hwnd: int = 0) -> None:
        w = self._win
        if w._gamer_isolated or w._gaming_mode_active or w._paused_for_game:
            return
        self.capture_external_foreground_hwnd()
        ttl_sec = max(5, OTP_TTL_MS // 1000)
        hk = self.otp_paste_hotkey
        hk_hint = f" o {hk}" if hk and hk.lower() != "desactivado" else ""
        w.show_toast(
            f"Código {code}",
            f"Origen: {app_label} • Clic{hk_hint} ({ttl_sec}s)",
            duration_ms=OTP_TTL_MS,
            category="otp",
            badge_text="Pegar",
        )

    def on_otp_expired(self) -> None:
        w = self._win
        if w._state == "toast" and w._toast_category == "otp":
            w.collapse()

    def shutdown(self) -> None:
        try:
            self.unregister_otp_paste_hotkey()
        except Exception as exc:
            log.warning("Error liberando atajo OTP: %s", exc)
