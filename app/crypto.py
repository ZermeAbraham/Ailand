"""Cifrado local DPAPI de Windows para secretos del usuario actual (sin claves en texto plano)."""

from __future__ import annotations

import base64
import ctypes
from ctypes import wintypes
from dataclasses import dataclass


class DpapiError(RuntimeError):
    """Error explícito en operaciones DPAPI de Windows."""


@dataclass(frozen=True)
class DpapiResult:
    """Resultado verificable de descifrado DPAPI (distingue vacío de error)."""

    ok: bool
    value: str = ""
    error: str = ""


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


def dpapi_encrypt_strict(secret: str, description: str = "AilandSecret") -> str:
    """Cifra una cadena con DPAPI; devuelve '' solo si secret es vacío y lanza DpapiError en fallo."""
    if not secret:
        return ""
    raw = secret.encode("utf-8")
    buf = (ctypes.c_ubyte * len(raw)).from_buffer_copy(raw)
    blob_in = _DATA_BLOB(len(raw), buf)
    blob_out = _DATA_BLOB()
    if not _crypt32.CryptProtectData(
        ctypes.byref(blob_in), description, None, None, None, 0x01, ctypes.byref(blob_out)
    ):
        err = ctypes.get_last_error()
        raise DpapiError(f"DPAPI CryptProtectData failed (winerr={err})")
    try:
        out_bytes = bytes(ctypes.string_at(blob_out.pbData, blob_out.cbData))
        return base64.b64encode(out_bytes).decode("ascii")
    finally:
        _kernel32.LocalFree(blob_out.pbData)


def dpapi_encrypt_b64(secret: str, description: str = "AilandSecret") -> str:
    """Cifra una cadena usando DPAPI del usuario actual de Windows (compatible: '' en fallo)."""
    try:
        return dpapi_encrypt_strict(secret, description=description)
    except DpapiError:
        return ""


def dpapi_decrypt_result(blob_b64: str) -> DpapiResult:
    """Descifra un secreto DPAPI distinguiendo entrada vacía de corrupción o error de Win32."""
    if not blob_b64:
        return DpapiResult(ok=True, value="")
    try:
        raw = base64.b64decode(blob_b64.encode("ascii"), validate=True)
    except Exception:
        return DpapiResult(ok=False, error="invalid_base64")
    if not raw:
        return DpapiResult(ok=False, error="empty_payload")
    buf = (ctypes.c_ubyte * len(raw)).from_buffer_copy(raw)
    blob_in = _DATA_BLOB(len(raw), buf)
    blob_out = _DATA_BLOB()
    if not _crypt32.CryptUnprotectData(
        ctypes.byref(blob_in), None, None, None, None, 0x01, ctypes.byref(blob_out)
    ):
        err = ctypes.get_last_error()
        return DpapiResult(ok=False, error=f"winerr={err}")
    try:
        out_bytes = bytes(ctypes.string_at(blob_out.pbData, blob_out.cbData))
        return DpapiResult(ok=True, value=out_bytes.decode("utf-8", errors="ignore"))
    finally:
        _kernel32.LocalFree(blob_out.pbData)


def dpapi_decrypt_b64(blob_b64: str) -> str:
    """Descifra un secreto guardado previamente con dpapi_encrypt_b64 (compatible: '' en fallo)."""
    res = dpapi_decrypt_result(blob_b64)
    return res.value if res.ok else ""
