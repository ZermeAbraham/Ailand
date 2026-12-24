"""Lector DXGI (IDXGIAdapter3::QueryVideoMemoryInfo) para VRAM de la GPU principal."""

from __future__ import annotations

import ctypes
import logging
from ctypes import wintypes
from typing import Optional

from app.services.win32_common import (
    GUID as _GUID,
    LUID as _LUID,
    make_guid as _make_guid,
    vtbl_fn as _vtbl_fn,
)

log = logging.getLogger("ailand.vram_guard")

_BYTES_PER_MB = 1024.0 * 1024.0
_DXGI_ADAPTER_FLAG_SOFTWARE = 0x2
_DXGI_MEMORY_SEGMENT_GROUP_LOCAL = 0

_IID_IDXGIFactory1 = _make_guid(0x770AAE78, 0xF26F, 0x4DBA, "A829253C83D1B387")
_IID_IDXGIAdapter3 = _make_guid(0x645967A4, 0x1392, 0x4310, "A7988053CE3E93FD")


class _DXGI_ADAPTER_DESC1(ctypes.Structure):
    _fields_ = [
        ("Description", wintypes.WCHAR * 128),
        ("VendorId", wintypes.UINT),
        ("DeviceId", wintypes.UINT),
        ("SubSysId", wintypes.UINT),
        ("Revision", wintypes.UINT),
        ("DedicatedVideoMemory", ctypes.c_size_t),
        ("DedicatedSystemMemory", ctypes.c_size_t),
        ("SharedSystemMemory", ctypes.c_size_t),
        ("AdapterLuid", _LUID),
        ("Flags", wintypes.UINT),
    ]


class _DXGI_QUERY_VIDEO_MEMORY_INFO(ctypes.Structure):
    _fields_ = [
        ("Budget", ctypes.c_uint64),
        ("CurrentUsage", ctypes.c_uint64),
        ("AvailableForReservation", ctypes.c_uint64),
        ("CurrentReservation", ctypes.c_uint64),
    ]


_dxgi = ctypes.WinDLL("dxgi", use_last_error=True)
_dxgi.CreateDXGIFactory1.argtypes = [ctypes.POINTER(_GUID), ctypes.POINTER(ctypes.c_void_p)]
_dxgi.CreateDXGIFactory1.restype = ctypes.c_long


class _DxgiVramReader:
    """Consulta la GPU física principal y su presupuesto/uso VRAM vía IDXGIAdapter3."""

    def __init__(self) -> None:
        self._adapter3: Optional[ctypes.c_void_p] = None
        self.gpu_name = "GPU Desconocida"
        self.dedicated_mb = 0.0
        self.adapter_luid_prefix = ""
        self._init_adapter()

    def _init_adapter(self) -> None:
        factory = ctypes.c_void_p()
        hr = _dxgi.CreateDXGIFactory1(ctypes.byref(_IID_IDXGIFactory1), ctypes.byref(factory))
        if hr != 0 or not factory.value:
            log.warning("CreateDXGIFactory1 falló (hr=0x%08X)", hr & 0xFFFFFFFF)
            return

        enum_adapters1 = _vtbl_fn(factory, 12, ctypes.c_long, wintypes.UINT, ctypes.POINTER(ctypes.c_void_p))
        release_factory = _vtbl_fn(factory, 2, wintypes.ULONG)
        best_adapter3: Optional[ctypes.c_void_p] = None
        best_ded_bytes = -1
        best_name = "GPU Desconocida"
        best_luid = ""

        try:
            idx = 0
            while True:
                ad1 = ctypes.c_void_p()
                if enum_adapters1(factory, idx, ctypes.byref(ad1)) != 0 or not ad1.value:
                    break
                idx += 1
                qi = _vtbl_fn(ad1, 0, ctypes.c_long, ctypes.POINTER(_GUID), ctypes.POINTER(ctypes.c_void_p))
                release_ad1 = _vtbl_fn(ad1, 2, wintypes.ULONG)
                get_desc1 = _vtbl_fn(ad1, 10, ctypes.c_long, ctypes.POINTER(_DXGI_ADAPTER_DESC1))
                try:
                    desc = _DXGI_ADAPTER_DESC1()
                    if get_desc1(ad1, ctypes.byref(desc)) != 0 or (desc.Flags & _DXGI_ADAPTER_FLAG_SOFTWARE):
                        continue
                    ded_bytes = int(desc.DedicatedVideoMemory)
                    if ded_bytes <= best_ded_bytes:
                        continue
                    ad3 = ctypes.c_void_p()
                    if qi(ad1, ctypes.byref(_IID_IDXGIAdapter3), ctypes.byref(ad3)) != 0 or not ad3.value:
                        continue
                    if best_adapter3 is not None and best_adapter3.value:
                        _vtbl_fn(best_adapter3, 2, wintypes.ULONG)(best_adapter3)
                    best_adapter3 = ad3
                    best_ded_bytes = ded_bytes
                    best_name = desc.Description.strip() or "GPU"
                    low = int(desc.AdapterLuid.LowPart) & 0xFFFFFFFF
                    high = int(desc.AdapterLuid.HighPart) & 0xFFFFFFFF
                    best_luid = f"luid_0x{high:08x}_0x{low:08x}"
                finally:
                    release_ad1(ad1)
        finally:
            release_factory(factory)

        if best_adapter3 is not None and best_adapter3.value:
            self._adapter3 = best_adapter3
            self.gpu_name = best_name
            self.dedicated_mb = round(best_ded_bytes / _BYTES_PER_MB, 1)
            self.adapter_luid_prefix = best_luid

    def query_memory_info(self) -> tuple[float, float]:
        if self._adapter3 is None or not self._adapter3.value:
            return 0.0, 0.0
        qvmi = _vtbl_fn(
            self._adapter3,
            14,
            ctypes.c_long,
            wintypes.UINT,
            wintypes.UINT,
            ctypes.POINTER(_DXGI_QUERY_VIDEO_MEMORY_INFO),
        )
        info = _DXGI_QUERY_VIDEO_MEMORY_INFO()
        if qvmi(self._adapter3, 0, _DXGI_MEMORY_SEGMENT_GROUP_LOCAL, ctypes.byref(info)) != 0:
            return 0.0, 0.0
        return float(info.CurrentUsage) / _BYTES_PER_MB, float(info.Budget) / _BYTES_PER_MB

    def close(self) -> None:
        if self._adapter3 is not None and self._adapter3.value:
            _vtbl_fn(self._adapter3, 2, wintypes.ULONG)(self._adapter3)
            self._adapter3 = None
