"""Paquete modular OTP: extracción pura, IMAP IDLE, portapapeles seguro y automatización de entrada."""

from modules.otp.clipboard_win32 import (
    CLIPBOARD_EXCLUSION_FORMATS,
    is_clipboard_excluded_from_monitor,
    read_clipboard_text_win32,
    restore_clipboard_text_win32,
    write_clipboard_excluded_from_history,
)
from modules.otp.extractor import (
    diagnose_otp_extraction,
    extract_otp_code,
    is_allowed_otp_source,
)
from modules.otp.imap_watcher import (
    GMAIL_APP_PASSWORD_URL,
    IMAP_PRESETS,
    IMAP_UNAVAILABLE_PROVIDERS,
    ImapOtpWatcher,
    is_imap_provider_available,
    test_imap_connection,
)
from modules.otp.input_automation import (
    focus_window_win32,
    get_foreground_hwnd_win32,
    is_browser_or_login_foreground,
    send_ctrl_v_win32,
)

__all__ = [
    "CLIPBOARD_EXCLUSION_FORMATS",
    "GMAIL_APP_PASSWORD_URL",
    "IMAP_PRESETS",
    "IMAP_UNAVAILABLE_PROVIDERS",
    "ImapOtpWatcher",
    "diagnose_otp_extraction",
    "extract_otp_code",
    "focus_window_win32",
    "get_foreground_hwnd_win32",
    "is_allowed_otp_source",
    "is_browser_or_login_foreground",
    "is_clipboard_excluded_from_monitor",
    "is_imap_provider_available",
    "read_clipboard_text_win32",
    "restore_clipboard_text_win32",
    "send_ctrl_v_win32",
    "test_imap_connection",
    "write_clipboard_excluded_from_history",
]
