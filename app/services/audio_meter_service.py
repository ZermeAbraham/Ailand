"""Medidor ligero de pico de audio del sistema vía Windows WASAPI COM (puro ctypes, 0 dependencias)."""

from __future__ import annotations

import ctypes
import time
import uuid
from ctypes import POINTER, Structure, byref, c_float, c_long, c_uint32, c_ulong, c_void_p, wintypes


class _GUID(Structure):
    _fields_ = [
        ("Data1", c_ulong),
        ("Data2", wintypes.WORD),
        ("Data3", wintypes.WORD),
        ("Data4", ctypes.c_ubyte * 8),
    ]

    @classmethod
    def from_str(cls, s: str) -> "_GUID":
        return cls.from_buffer_copy(uuid.UUID(s).bytes_le)


_CLSID_MMDeviceEnumerator = _GUID.from_str("{BCDE0395-E52F-467C-8E3D-C4579291692E}")
_IID_IMMDeviceEnumerator = _GUID.from_str("{A95664D2-9614-4F35-A746-DE8DB63617E6}")
_IID_IAudioMeterInformation = _GUID.from_str("{C02216F6-8C67-4B5B-9D00-D008E73E0064}")

_COINIT_APARTMENTTHREADED = 0x2
_CLSCTX_ALL = 23


def _release_com(ptr: c_void_p) -> None:
    if not ptr or not ptr.value:
        return
    try:
        vt = ctypes.cast(ctypes.cast(ptr, POINTER(c_void_p))[0], POINTER(c_void_p))
        release_fn = ctypes.WINFUNCTYPE(c_ulong, c_void_p)(vt[2])
        release_fn(ptr)
    except Exception:
        pass
    ptr.value = None


class AudioMeterService:
    """Lee el pico de audio maestro (0.0..1.0) desde WASAPI sin hilos ni timers propios."""

    def __init__(self) -> None:
        self._meter = c_void_p()
        self._get_peak_fn = None
        self._com_inited = False
        self._last_init_try = 0.0

    def _ensure_meter(self) -> bool:
        if self._meter and self._meter.value and self._get_peak_fn is not None:
            return True
        now = time.monotonic()
        if (now - self._last_init_try) < 4.0:
            return False
        self._last_init_try = now

        p_enum = c_void_p()
        p_dev = c_void_p()
        p_meter = c_void_p()
        try:
            ole32 = ctypes.windll.ole32
            if not self._com_inited:
                ole32.CoInitializeEx(None, _COINIT_APARTMENTTHREADED)
                self._com_inited = True

            hr = ole32.CoCreateInstance(
                byref(_CLSID_MMDeviceEnumerator),
                None,
                _CLSCTX_ALL,
                byref(_IID_IMMDeviceEnumerator),
                byref(p_enum),
            )
            if hr != 0 or not p_enum.value:
                return False

            vt_enum = ctypes.cast(ctypes.cast(p_enum, POINTER(c_void_p))[0], POINTER(c_void_p))
            get_default = ctypes.WINFUNCTYPE(c_long, c_void_p, c_uint32, c_uint32, POINTER(c_void_p))(vt_enum[4])
            if get_default(p_enum, 0, 0, byref(p_dev)) != 0 or not p_dev.value:
                return False

            vt_dev = ctypes.cast(ctypes.cast(p_dev, POINTER(c_void_p))[0], POINTER(c_void_p))
            activate = ctypes.WINFUNCTYPE(
                c_long, c_void_p, POINTER(_GUID), c_uint32, c_void_p, POINTER(c_void_p)
            )(vt_dev[3])
            if activate(p_dev, byref(_IID_IAudioMeterInformation), _CLSCTX_ALL, None, byref(p_meter)) != 0:
                return False
            if not p_meter.value:
                return False

            vt_meter = ctypes.cast(ctypes.cast(p_meter, POINTER(c_void_p))[0], POINTER(c_void_p))
            self._get_peak_fn = ctypes.WINFUNCTYPE(c_long, c_void_p, POINTER(c_float))(vt_meter[3])
            self._meter = p_meter
            p_meter = c_void_p()
            return True
        except Exception:
            return False
        finally:
            _release_com(p_meter)
            _release_com(p_dev)
            _release_com(p_enum)

    def sample_peak(self) -> float:
        """Devuelve el pico instantáneo normalizado [0.0, 1.0]."""
        if not self._ensure_meter():
            return 0.0
        try:
            peak = c_float(0.0)
            hr = self._get_peak_fn(self._meter, byref(peak))
            if hr != 0:
                self.release()
                return 0.0
            val = float(peak.value)
            return max(0.0, min(1.0, val))
        except Exception:
            self.release()
            return 0.0

    def release(self) -> None:
        self._get_peak_fn = None
        _release_com(self._meter)
