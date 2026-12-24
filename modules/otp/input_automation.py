"""Automatización de entrada Win32 (SendInput Ctrl+V) y detección de ventana de login en primer plano."""

from __future__ import annotations

import ctypes
import logging
from ctypes import wintypes
from pathlib import Path

log = logging.getLogger("ailand.otp.input")

_INPUT_KEYBOARD = 1
_KEYEVENTF_KEYUP = 0x0002
_VK_CONTROL = 0x11
_VK_V = 0x56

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
    "universidad",
    "university",
    "campus",
    "portal",
    "sso",
    "okta",
    "canvas",
    "moodle",
    "blackboard",
    "entra",
    "microsoft",
    "outlook",
    "siiau",
    "alumno",
    "estudiante",
    "banorte",
    "bbva",
    "santander",
    "banamex",
    "hsbc",
    "nubank",
    "mercado",
    "discord",
    "steam",
    "google",
    "github",
    "paypal",
    "amazon",
)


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


_user32 = ctypes.WinDLL("user32", use_last_error=True)
_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

_user32.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(_INPUT), ctypes.c_int]
_user32.SendInput.restype = wintypes.UINT
_user32.GetForegroundWindow.argtypes = []
_user32.GetForegroundWindow.restype = wintypes.HWND
_user32.SetForegroundWindow.argtypes = [wintypes.HWND]
_user32.SetForegroundWindow.restype = wintypes.BOOL
_user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
_user32.GetAsyncKeyState.restype = wintypes.SHORT
_user32.IsWindow.argtypes = [wintypes.HWND]
_user32.IsWindow.restype = wintypes.BOOL
_user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
_user32.GetWindowTextW.restype = ctypes.c_int
_user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
_user32.GetWindowThreadProcessId.restype = wintypes.DWORD

_kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
_kernel32.OpenProcess.restype = wintypes.HANDLE
_kernel32.QueryFullProcessImageNameW.argtypes = [
    wintypes.HANDLE,
    wintypes.DWORD,
    wintypes.LPWSTR,
    ctypes.POINTER(wintypes.DWORD),
]
_kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
_kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
_kernel32.CloseHandle.restype = wintypes.BOOL


def get_foreground_hwnd_win32() -> int:
    try:
        return int(_user32.GetForegroundWindow() or 0)
    except Exception:
        return 0


def get_window_title_win32(hwnd: int) -> str:
    if not hwnd:
        return ""
    try:
        title_buf = ctypes.create_unicode_buffer(256)
        _user32.GetWindowTextW(wintypes.HWND(int(hwnd)), title_buf, 256)
        return title_buf.value
    except Exception:
        return ""


def focus_window_win32(hwnd: int) -> bool:
    if not hwnd:
        return False
    try:
        return bool(_user32.SetForegroundWindow(wintypes.HWND(int(hwnd))))
    except Exception as exc:
        log.debug("SetForegroundWindow falló: %s", exc)
        return False


def is_browser_or_login_foreground() -> tuple[bool, int]:
    """Comprueba si la ventana en primer plano es un navegador o diálogo de inicio de sesión."""
    try:
        hwnd = get_foreground_hwnd_win32()
        if not hwnd:
            return False, 0

        title_l = get_window_title_win32(hwnd).lower()
        exe_name = ""
        pid = wintypes.DWORD(0)
        _user32.GetWindowThreadProcessId(wintypes.HWND(hwnd), ctypes.byref(pid))
        if pid.value:
            h_proc = _kernel32.OpenProcess(0x1000, False, int(pid.value))
            if h_proc:
                try:
                    sz = wintypes.DWORD(512)
                    buf = ctypes.create_unicode_buffer(512)
                    if _kernel32.QueryFullProcessImageNameW(h_proc, 0, buf, ctypes.byref(sz)):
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


def send_ctrl_v_win32() -> bool:
    """Inyecta Ctrl+V mediante SendInput nativo liberando antes modificadores L/R residuales."""
    events: list[tuple[int, int]] = []
    # Si el usuario aún sostiene Shift/Alt/Win (izq. o der.) tras pulsar el atajo, soltarlos antes de Ctrl+V
    for mod_vk in (0xA0, 0xA1, 0xA4, 0xA5, 0x5B, 0x5C, 0x10, 0x12):
        try:
            if int(_user32.GetAsyncKeyState(mod_vk)) & 0x8000:
                events.append((mod_vk, _KEYEVENTF_KEYUP))
        except Exception:
            pass
    events.extend(
        (
            (_VK_CONTROL, 0),
            (_VK_V, 0),
            (_VK_V, _KEYEVENTF_KEYUP),
            (_VK_CONTROL, _KEYEVENTF_KEYUP),
        )
    )
    inputs = (_INPUT * len(events))()
    for i, (vk, flags) in enumerate(events):
        inputs[i].type = _INPUT_KEYBOARD
        inputs[i].union.ki.wVk = vk
        inputs[i].union.ki.dwFlags = flags
    sent = int(_user32.SendInput(len(events), inputs, ctypes.sizeof(_INPUT)))
    return sent == len(events)
