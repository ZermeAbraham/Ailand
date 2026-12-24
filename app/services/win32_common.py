"""Estructuras y helpers Win32/COM compartidos (64-bit safe) para evitar duplicación."""

from __future__ import annotations

import ctypes
import uuid
from ctypes import wintypes
from typing import Optional

INVALID_HANDLE_VALUE = wintypes.HANDLE(-1).value


class GUID(ctypes.Structure):
    """Estructura GUID estándar de Windows / COM (16 bytes)."""

    _fields_ = [
        ("Data1", wintypes.DWORD),
        ("Data2", wintypes.WORD),
        ("Data3", wintypes.WORD),
        ("Data4", ctypes.c_ubyte * 8),
    ]

    @classmethod
    def from_str(cls, s: str) -> GUID:
        return cls.from_buffer_copy(uuid.UUID(s).bytes_le)


class LUID(ctypes.Structure):
    """Locally Unique Identifier de Windows (8 bytes)."""

    _fields_ = [
        ("LowPart", wintypes.DWORD),
        ("HighPart", wintypes.LONG),
    ]


class PROCESSENTRY32W(ctypes.Structure):
    """Entrada de proceso de CreateToolhelp32Snapshot (Unicode, 64-bit safe)."""

    _fields_ = [
        ("dwSize", wintypes.DWORD),
        ("cntUsage", wintypes.DWORD),
        ("th32ProcessID", wintypes.DWORD),
        ("th32DefaultHeapID", ctypes.c_size_t),
        ("th32ModuleID", wintypes.DWORD),
        ("cntThreads", wintypes.DWORD),
        ("th32ParentProcessID", wintypes.DWORD),
        ("pcPriClassBase", wintypes.LONG),
        ("dwFlags", wintypes.DWORD),
        ("szExeFile", wintypes.WCHAR * 260),
    ]


def make_guid(d1: int, d2: int, d3: int, d4_hex: str) -> GUID:
    """Construye un GUID a partir de sus campos hexadecimales."""
    return GUID(d1, d2, d3, (ctypes.c_ubyte * 8)(*bytes.fromhex(d4_hex)))


def is_valid_handle(handle: Optional[int]) -> bool:
    """Comprueba si un HANDLE Win32 es válido (no nulo ni INVALID_HANDLE_VALUE)."""
    return bool(handle) and handle != INVALID_HANDLE_VALUE


def vtbl_fn(obj_ptr: ctypes.c_void_p, index: int, restype: object, *argtypes: object):
    """Obtiene una función tipada de la vtable de un objeto COM."""
    vtable = ctypes.cast(obj_ptr, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    return ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)(vtable[index])


IDLE_SLEEP_SEC = 180.0


class LASTINPUTINFO(ctypes.Structure):
    """Estructura LASTINPUTINFO de Win32 para medir inactividad global."""

    _fields_ = [
        ("cbSize", wintypes.UINT),
        ("dwTime", wintypes.DWORD),
    ]


_LASTINPUTINFO = LASTINPUTINFO

_user32_idle = ctypes.WinDLL("user32", use_last_error=False)
_kernel32_idle = ctypes.WinDLL("kernel32", use_last_error=False)
_user32_idle.GetLastInputInfo.argtypes = [ctypes.POINTER(LASTINPUTINFO)]
_user32_idle.GetLastInputInfo.restype = wintypes.BOOL
_kernel32_idle.GetTickCount64.argtypes = []
_kernel32_idle.GetTickCount64.restype = ctypes.c_uint64


def get_idle_seconds() -> float:
    """Devuelve segundos sin actividad de mouse o teclado en Windows."""
    try:
        lii = LASTINPUTINFO()
        lii.cbSize = ctypes.sizeof(LASTINPUTINFO)
        if not _user32_idle.GetLastInputInfo(ctypes.byref(lii)):
            return 0.0
        tick_now = int(_kernel32_idle.GetTickCount64()) & 0xFFFFFFFF
        elapsed_ms = (tick_now - int(lii.dwTime)) & 0xFFFFFFFF
        return max(0.0, elapsed_ms / 1000.0)
    except Exception:
        return 0.0
