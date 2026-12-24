"""Política unificada de exclusión Win+V y operaciones Win32 seguras sobre el portapapeles."""

from __future__ import annotations

import ctypes
import logging
import time
from ctypes import wintypes
from typing import Optional

log = logging.getLogger("ailand.otp.clipboard")

_CF_UNICODETEXT = 13
_GMEM_MOVEABLE = 0x0002

CLIPBOARD_EXCLUSION_FORMATS: tuple[tuple[str, bytes], ...] = (
    ("CanIncludeInClipboardHistory", b"\x00\x00\x00\x00"),
    ("CanUploadToCloudClipboard", b"\x00\x00\x00\x00"),
    ("ExcludeClipboardContentFromMonitorProcessing", b"\x01\x00\x00\x00"),
)

_MONITOR_EXCLUSION_FORMAT_NAMES: tuple[str, ...] = (
    "ExcludeClipboardContentFromMonitorProcessing",
    "Clipboard Viewer Ignore",
)

_user32 = ctypes.WinDLL("user32", use_last_error=True)
_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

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

_kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
_kernel32.GlobalAlloc.restype = wintypes.HGLOBAL
_kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
_kernel32.GlobalLock.restype = ctypes.c_void_p
_kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
_kernel32.GlobalUnlock.restype = wintypes.BOOL
_kernel32.GlobalFree.argtypes = [wintypes.HGLOBAL]
_kernel32.GlobalFree.restype = wintypes.HGLOBAL


def is_clipboard_excluded_from_monitor() -> bool:
    """Devuelve True si el portapapeles actual está marcado como sensible / excluido de historial."""
    for fmt_name in _MONITOR_EXCLUSION_FORMAT_NAMES:
        try:
            fmt = _user32.RegisterClipboardFormatW(fmt_name)
            if fmt and _user32.IsClipboardFormatAvailable(fmt):
                return True
        except Exception as exc:
            log.debug("No se pudo verificar %s: %s", fmt_name, exc)
    return False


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


def _apply_exclusion_flags() -> None:
    """Aplica formatos oficiales de Windows 10/11 para excluir contenido de Win+V y nube."""
    for fmt_name, val_bytes in CLIPBOARD_EXCLUSION_FORMATS:
        fmt = _user32.RegisterClipboardFormatW(fmt_name)
        if fmt:
            h_flag = _alloc_clipboard_bytes(val_bytes)
            if h_flag and not _user32.SetClipboardData(fmt, h_flag):
                _kernel32.GlobalFree(h_flag)


def _open_clipboard_retry(attempts: int = 12, delay_sec: float = 0.008) -> bool:
    """Reintenta OpenClipboard ante contención breve de Windows 11 (cbdhsvc / Win+V)."""
    for i in range(max(1, attempts)):
        if _user32.OpenClipboard(None):
            return True
        if i + 1 < attempts:
            time.sleep(delay_sec)
    return False


def read_clipboard_text_win32() -> Optional[str]:
    if not _open_clipboard_retry():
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
    if not _open_clipboard_retry():
        return False
    try:
        _user32.EmptyClipboard()
        h_txt = _alloc_clipboard_bytes(raw_txt)
        if not h_txt or not _user32.SetClipboardData(_CF_UNICODETEXT, h_txt):
            if h_txt:
                _kernel32.GlobalFree(h_txt)
            return False
        _apply_exclusion_flags()
        return True
    finally:
        _user32.CloseClipboard()


def restore_clipboard_text_win32(prev_text: Optional[str]) -> bool:
    """Restaura texto previo del portapapeles evitando contaminar Win+V o la nube."""
    if not _open_clipboard_retry():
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
            _apply_exclusion_flags()
        return True
    finally:
        _user32.CloseClipboard()
