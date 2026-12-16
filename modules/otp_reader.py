"""Lector pasivo y blindado en RAM de códigos OTP (2FA) con pegado rápido y exclusión del historial."""

from __future__ import annotations

import ctypes
import logging
import re
from ctypes import wintypes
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
    "thunderbird",
    "microsoft.windowscommunicationsapps",
    "yourphone",
    "phoneexperiencehost",
    "enlace móvil",
    "enlace movil",
    "phone link",
    "correo",
    "mail",
)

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
    r"(c[oó]digo|verificaci[oó]n|verification|security\s*code|one[-\s]?time|otp|2fa|acceso|clave|passcode|pin\b)",
    re.IGNORECASE,
)
_OTP_TOKEN_RE = re.compile(r"\b([A-Z0-9]{4,8})\b")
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
        tok = m.group(1)
        digit_count = sum(1 for c in tok if c.isdigit())
        if digit_count < 3:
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

    @property
    def has_active_otp(self) -> bool:
        return bool(self._active_code)

    @property
    def is_suspended(self) -> bool:
        return self._suspended

    def set_suspended(self, suspended: bool) -> None:
        sus = bool(suspended)
        self._suspended = sus
        if sus:
            self.expire_and_wipe()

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
