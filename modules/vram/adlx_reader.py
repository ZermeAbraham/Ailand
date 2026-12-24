"""Lector de telemetría AMD ADLX (amdadlx64.dll) compartido con cierre en atexit."""

from __future__ import annotations

import atexit
import ctypes
import logging
from ctypes import wintypes
from typing import Optional

from app.services.win32_common import vtbl_fn as _vtbl_fn

log = logging.getLogger("ailand.vram_guard")


class _AdlxReader:
    """Telemetría nativa AMD Adrenalin (ADLX) sin librerías externas."""

    def __init__(self) -> None:
        self._dll: Optional[ctypes.WinDLL] = None
        self._initialized = False
        self._tracking = False
        self._gpus: Optional[ctypes.c_void_p] = None
        self._gpu: Optional[ctypes.c_void_p] = None
        self._perf: Optional[ctypes.c_void_p] = None
        self._init_adlx()

    @property
    def available(self) -> bool:
        return bool(self._initialized and self._gpu and self._perf)

    def _init_adlx(self) -> None:
        try:
            dll = ctypes.WinDLL("amdadlx64")
        except OSError:
            return

        dll.ADLXQueryFullVersion.argtypes = [ctypes.POINTER(ctypes.c_uint64)]
        dll.ADLXQueryFullVersion.restype = ctypes.c_int
        dll.ADLXInitialize.argtypes = [ctypes.c_uint64, ctypes.POINTER(ctypes.c_void_p)]
        dll.ADLXInitialize.restype = ctypes.c_int
        dll.ADLXTerminate.argtypes = []
        dll.ADLXTerminate.restype = ctypes.c_int
        self._dll = dll

        ver = ctypes.c_uint64(0)
        if dll.ADLXQueryFullVersion(ctypes.byref(ver)) != 0:
            return

        sys_ptr = ctypes.c_void_p()
        try:
            init_rc = dll.ADLXInitialize(ver.value, ctypes.byref(sys_ptr))
        except OSError as exc:
            log.debug("ADLXInitialize no disponible: %s", exc)
            return
        if init_rc != 0 or not sys_ptr.value:
            return
        self._initialized = True

        gpus = ctypes.c_void_p()
        perf = ctypes.c_void_p()
        r_gpus = _vtbl_fn(sys_ptr, 1, ctypes.c_int, ctypes.POINTER(ctypes.c_void_p))(sys_ptr, ctypes.byref(gpus))
        r_perf = _vtbl_fn(sys_ptr, 9, ctypes.c_int, ctypes.POINTER(ctypes.c_void_p))(sys_ptr, ctypes.byref(perf))
        if r_gpus != 0 or not gpus.value or r_perf != 0 or not perf.value:
            if gpus.value:
                _vtbl_fn(gpus, 1, ctypes.c_long)(gpus)
            if perf.value:
                _vtbl_fn(perf, 1, ctypes.c_long)(perf)
            self.close()
            return

        self._gpus = gpus
        self._perf = perf
        if int(_vtbl_fn(gpus, 3, wintypes.UINT)(gpus)) <= 0:
            self.close()
            return

        gpu = ctypes.c_void_p()
        if (
            _vtbl_fn(gpus, 11, ctypes.c_int, wintypes.UINT, ctypes.POINTER(ctypes.c_void_p))(
                gpus, 0, ctypes.byref(gpu)
            )
            == 0
            and gpu.value
        ):
            self._gpu = gpu
        else:
            self.close()

    def set_tracking(self, enabled: bool) -> None:
        if not self.available or self._perf is None:
            return
        if enabled and not self._tracking:
            if _vtbl_fn(self._perf, 11, ctypes.c_int)(self._perf) == 0:
                self._tracking = True
        elif not enabled and self._tracking:
            _vtbl_fn(self._perf, 12, ctypes.c_int)(self._perf)
            self._tracking = False

    def read(self) -> dict[str, Optional[float | int]]:
        out: dict[str, Optional[float | int]] = {
            "gpu_usage_percent": None,
            "gpu_temp_c": None,
            "gpu_hotspot_temp_c": None,
            "gpu_clock_mhz": None,
            "vram_clock_mhz": None,
            "gpu_power_w": None,
            "gpu_fan_rpm": None,
            "gpu_voltage_mv": None,
            "adlx_vram_mb": None,
            "cpu_usage_percent": None,
            "fps": None,
        }
        if not self.available or self._perf is None or self._gpu is None:
            return out

        gm = ctypes.c_void_p()
        if (
            _vtbl_fn(self._perf, 18, ctypes.c_int, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p))(
                self._perf, self._gpu, ctypes.byref(gm)
            )
            == 0
            and gm.value
        ):
            try:
                d_val = ctypes.c_double()
                i_val = ctypes.c_int()

                def _get_d(idx: int) -> Optional[float]:
                    if _vtbl_fn(gm, idx, ctypes.c_int, ctypes.POINTER(ctypes.c_double))(gm, ctypes.byref(d_val)) == 0:
                        v = float(d_val.value)
                        return round(v, 1) if v >= 0.0 else None
                    return None

                def _get_i(idx: int) -> Optional[int]:
                    if _vtbl_fn(gm, idx, ctypes.c_int, ctypes.POINTER(ctypes.c_int))(gm, ctypes.byref(i_val)) == 0:
                        v = int(i_val.value)
                        return v if v >= 0 else None
                    return None

                out["gpu_usage_percent"] = _get_d(4)
                out["gpu_clock_mhz"] = _get_i(5)
                out["vram_clock_mhz"] = _get_i(6)
                out["gpu_temp_c"] = _get_d(7)
                out["gpu_hotspot_temp_c"] = _get_d(8)
                tbp = _get_d(10)
                out["gpu_power_w"] = tbp if tbp is not None else _get_d(9)
                out["gpu_fan_rpm"] = _get_i(11)
                out["adlx_vram_mb"] = _get_i(12)
                out["gpu_voltage_mv"] = _get_i(13)
            finally:
                _vtbl_fn(gm, 1, ctypes.c_long)(gm)

        sm = ctypes.c_void_p()
        if (
            _vtbl_fn(self._perf, 19, ctypes.c_int, ctypes.POINTER(ctypes.c_void_p))(self._perf, ctypes.byref(sm)) == 0
            and sm.value
        ):
            try:
                cu = ctypes.c_double()
                if _vtbl_fn(sm, 4, ctypes.c_int, ctypes.POINTER(ctypes.c_double))(sm, ctypes.byref(cu)) == 0 and cu.value >= 0.0:
                    out["cpu_usage_percent"] = round(float(cu.value), 1)
            finally:
                _vtbl_fn(sm, 1, ctypes.c_long)(sm)

        fm = ctypes.c_void_p()
        if (
            _vtbl_fn(self._perf, 20, ctypes.c_int, ctypes.POINTER(ctypes.c_void_p))(self._perf, ctypes.byref(fm)) == 0
            and fm.value
        ):
            try:
                fps_v = ctypes.c_int()
                if _vtbl_fn(fm, 4, ctypes.c_int, ctypes.POINTER(ctypes.c_int))(fm, ctypes.byref(fps_v)) == 0 and fps_v.value >= 0:
                    out["fps"] = int(fps_v.value)
            finally:
                _vtbl_fn(fm, 1, ctypes.c_long)(fm)
        return out

    def close(self) -> None:
        if self._tracking and self._perf is not None and self._perf.value:
            _vtbl_fn(self._perf, 12, ctypes.c_int)(self._perf)
            self._tracking = False
        for ptr_name in ("_gpu", "_perf", "_gpus"):
            ptr = getattr(self, ptr_name)
            if ptr is not None and ptr.value:
                _vtbl_fn(ptr, 1, ctypes.c_long)(ptr)
            setattr(self, ptr_name, None)
        if self._initialized and self._dll is not None:
            self._dll.ADLXTerminate()
            self._initialized = False


_SHARED_ADLX: Optional[_AdlxReader] = None


def _get_shared_adlx() -> _AdlxReader:
    global _SHARED_ADLX
    if _SHARED_ADLX is None:
        _SHARED_ADLX = _AdlxReader()
    return _SHARED_ADLX


def _shutdown_shared_adlx() -> None:
    global _SHARED_ADLX
    if _SHARED_ADLX is not None:
        try:
            _SHARED_ADLX.close()
        except Exception:
            pass
        _SHARED_ADLX = None


atexit.register(_shutdown_shared_adlx)
