"""Cifrado local DPAPI de Windows para secretos del usuario actual (sin claves en texto plano)."""

from __future__ import annotations

import base64
import ctypes
from ctypes import wintypes


class _DATA_BLOB(ctypes.Structure):
    _fields_ = [
        ("cbData", wintypes.DWORD),
        ("pbData", ctypes.POINTER(ctypes.c_ubyte)),
    ]


_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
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


def dpapi_encrypt_b64(secret: str, description: str = "AilandSecret") -> str:
    """Cifra una cadena usando DPAPI del usuario actual de Windows."""
    if not secret:
        return ""
    raw = secret.encode("utf-8")
    buf = (ctypes.c_ubyte * len(raw)).from_buffer_copy(raw)
    blob_in = _DATA_BLOB(len(raw), buf)
    blob_out = _DATA_BLOB()
    if not _crypt32.CryptProtectData(
        ctypes.byref(blob_in), description, None, None, None, 0x01, ctypes.byref(blob_out)
    ):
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
    if not _crypt32.CryptUnprotectData(
        ctypes.byref(blob_in), None, None, None, None, 0x01, ctypes.byref(blob_out)
    ):
        return ""
    try:
        out_bytes = bytes(ctypes.string_at(blob_out.pbData, blob_out.cbData))
        return out_bytes.decode("utf-8", errors="ignore")
    finally:
        _kernel32.LocalFree(blob_out.pbData)
