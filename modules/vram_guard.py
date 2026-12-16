"""Módulo 3 de Ailand: guardián de VRAM/RAM y telemetría estilo Adrenalin.

Consulta la VRAM física y presupuesto de la GPU principal vía DXGI
(``IDXGIAdapter3::QueryVideoMemoryInfo``), la RAM del sistema vía
``GlobalMemoryStatusEx``, y telemetría de GPU/CPU/FPS vía AMD ADLX
(``amdadlx64.dll``) + ``pdh.dll`` + ``dwmapi.dll``. Permanece 100% dormido
en escritorio (``set_active(False)``) y al superar los umbrales de alerta en
juego identifica el proceso secundario que más RAM consume mediante
``CreateToolhelp32Snapshot`` + ``psapi.GetProcessMemoryInfo``.
"""

from __future__ import annotations

import atexit
import ctypes
import logging
import os
import signal
import sys
import time
from ctypes import wintypes
from typing import Optional

from PySide6.QtCore import QCoreApplication, QObject, Qt, QTimer, Signal, Slot

log = logging.getLogger("ailand.vram_guard")

# ---------------------------------------------------------------------------
# Constantes de configuración y umbrales
# ---------------------------------------------------------------------------

ACTIVE_POLL_MS = 2500
IDLE_WATCH_POLL_MS = 12_000
LIVE_HUD_POLL_MS = 1500
DEFAULT_VRAM_ALERT_PERCENT = 90.0
DEFAULT_RAM_ALERT_PERCENT = 85.0
DEFAULT_CPU_ALERT_PERCENT = 95.0
DEFAULT_GPU_TEMP_ALERT_C = 85.0
DEFAULT_GPU_HOTSPOT_ALERT_C = 98.0
DEFAULT_CPU_TEMP_ALERT_C = 88.0
DEFAULT_ALERT_COOLDOWN_SEC = 15.0

_BYTES_PER_MB = 1024.0 * 1024.0
_INVALID_HANDLE_VALUE = wintypes.HANDLE(-1).value
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_PROCESS_VM_READ = 0x0010
_TH32CS_SNAPPROCESS = 0x00000002
_DXGI_ADAPTER_FLAG_SOFTWARE = 0x2
_DXGI_MEMORY_SEGMENT_GROUP_LOCAL = 0
_PDH_FMT_DOUBLE = 0x00000200

_CRITICAL_PROCESS_NAMES: frozenset[str] = frozenset(
    {
        "system",
        "registry",
        "memory compression",
        "idle",
        "smss.exe",
        "csrss.exe",
        "wininit.exe",
        "winlogon.exe",
        "services.exe",
        "lsass.exe",
        "svchost.exe",
        "dwm.exe",
        "explorer.exe",
        "audiodg.exe",
        "fontdrvhost.exe",
        "sihost.exe",
        "ctfmon.exe",
        "taskhostw.exe",
        "runtimebroker.exe",
        "searchhost.exe",
        "startmenuexperiencehost.exe",
        "shellexperiencehost.exe",
        "conhost.exe",
        "amdrsserv.exe",
        "radeonsoftware.exe",
        "amdow.exe",
        "atiesrxx.exe",
        "atieclxx.exe",
    }
)

# ---------------------------------------------------------------------------
# Estructuras Win32 / COM / DXGI / DWM / PDH
# ---------------------------------------------------------------------------


class _GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", wintypes.DWORD),
        ("Data2", wintypes.WORD),
        ("Data3", wintypes.WORD),
        ("Data4", ctypes.c_ubyte * 8),
    ]


def _make_guid(d1: int, d2: int, d3: int, d4_hex: str) -> _GUID:
    return _GUID(d1, d2, d3, (ctypes.c_ubyte * 8)(*bytes.fromhex(d4_hex)))


_IID_IDXGIFactory1 = _make_guid(0x770AAE78, 0xF26F, 0x4DBA, "A829253C83D1B387")
_IID_IDXGIAdapter3 = _make_guid(0x645967A4, 0x1392, 0x4310, "A7988053CE3E93FD")


class _LUID(ctypes.Structure):
    _fields_ = [
        ("LowPart", wintypes.DWORD),
        ("HighPart", wintypes.LONG),
    ]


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


class _MEMORYSTATUSEX(ctypes.Structure):
    _fields_ = [
        ("dwLength", wintypes.DWORD),
        ("dwMemoryLoad", wintypes.DWORD),
        ("ullTotalPhys", ctypes.c_uint64),
        ("ullAvailPhys", ctypes.c_uint64),
        ("ullTotalPageFile", ctypes.c_uint64),
        ("ullAvailPageFile", ctypes.c_uint64),
        ("ullTotalVirtual", ctypes.c_uint64),
        ("ullAvailVirtual", ctypes.c_uint64),
        ("ullAvailExtendedVirtual", ctypes.c_uint64),
    ]


class _PROCESSENTRY32W(ctypes.Structure):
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


class _PROCESS_MEMORY_COUNTERS_EX(ctypes.Structure):
    _fields_ = [
        ("cb", wintypes.DWORD),
        ("PageFaultCount", wintypes.DWORD),
        ("PeakWorkingSetSize", ctypes.c_size_t),
        ("WorkingSetSize", ctypes.c_size_t),
        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
        ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
        ("PagefileUsage", ctypes.c_size_t),
        ("PeakPagefileUsage", ctypes.c_size_t),
        ("PrivateUsage", ctypes.c_size_t),
    ]


class _FILETIME(ctypes.Structure):
    _fields_ = [
        ("dwLowDateTime", wintypes.DWORD),
        ("dwHighDateTime", wintypes.DWORD),
    ]


class _PDH_FMT_COUNTERVALUE(ctypes.Structure):
    _fields_ = [
        ("CStatus", wintypes.DWORD),
        ("doubleValue", ctypes.c_double),
    ]


class _PDH_FMT_COUNTERVALUE_ITEM_W(ctypes.Structure):
    _fields_ = [
        ("szName", wintypes.LPWSTR),
        ("FmtValue", _PDH_FMT_COUNTERVALUE),
    ]


class _UNSIGNED_RATIO(ctypes.Structure):
    _fields_ = [
        ("uiNumerator", wintypes.UINT),
        ("uiDenominator", wintypes.UINT),
    ]


class _DWM_TIMING_INFO(ctypes.Structure):
    _pack_ = 1
    _fields_ = [
        ("cbSize", wintypes.UINT),
        ("rateRefresh", _UNSIGNED_RATIO),
        ("qpcRefreshPeriod", ctypes.c_uint64),
        ("rateCompose", _UNSIGNED_RATIO),
        ("qpcVBlank", ctypes.c_uint64),
        ("cRefresh", ctypes.c_uint64),
        ("cDXRefresh", wintypes.UINT),
        ("qpcCompose", ctypes.c_uint64),
        ("cFrame", ctypes.c_uint64),
        ("cDXPresent", wintypes.UINT),
        ("cRefreshFrame", ctypes.c_uint64),
        ("cFrameSubmitted", ctypes.c_uint64),
        ("cDXPresentSubmitted", wintypes.UINT),
        ("cFrameConfirmed", ctypes.c_uint64),
        ("cDXPresentConfirmed", wintypes.UINT),
        ("cRefreshConfirmed", ctypes.c_uint64),
        ("cDXRefreshConfirmed", wintypes.UINT),
        ("cFramesLate", ctypes.c_uint64),
        ("cFramesOutstanding", wintypes.UINT),
        ("cFrameDisplayed", ctypes.c_uint64),
        ("qpcFrameDisplayed", ctypes.c_uint64),
        ("cRefreshFrameDisplayed", ctypes.c_uint64),
        ("cFrameComplete", ctypes.c_uint64),
        ("qpcFrameComplete", ctypes.c_uint64),
        ("cFramePending", ctypes.c_uint64),
        ("qpcFramePending", ctypes.c_uint64),
        ("cFramesDisplayed", ctypes.c_uint64),
        ("cFramesComplete", ctypes.c_uint64),
        ("cFramesPending", ctypes.c_uint64),
        ("cFramesAvailable", ctypes.c_uint64),
        ("cFramesDropped", ctypes.c_uint64),
        ("cFramesMissed", ctypes.c_uint64),
        ("cRefreshNextDisplayed", ctypes.c_uint64),
        ("cRefreshNextPresented", ctypes.c_uint64),
        ("cRefreshesDisplayed", ctypes.c_uint64),
        ("cRefreshesPresented", ctypes.c_uint64),
        ("cRefreshStarted", ctypes.c_uint64),
        ("cPixelsReceived", ctypes.c_uint64),
        ("cPixelsDrawn", ctypes.c_uint64),
        ("cBuffersEmpty", ctypes.c_uint64),
    ]


# ---------------------------------------------------------------------------
# DLLs Win32 aisladas
# ---------------------------------------------------------------------------

_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_user32 = ctypes.WinDLL("user32", use_last_error=True)
_psapi = ctypes.WinDLL("psapi", use_last_error=True)
_dxgi = ctypes.WinDLL("dxgi", use_last_error=True)

try:
    _pdh: Optional[ctypes.WinDLL] = ctypes.WinDLL("pdh", use_last_error=True)
except OSError:
    _pdh = None

try:
    _dwmapi: Optional[ctypes.WinDLL] = ctypes.WinDLL("dwmapi", use_last_error=True)
except OSError:
    _dwmapi = None

_kernel32.GlobalMemoryStatusEx.argtypes = [ctypes.POINTER(_MEMORYSTATUSEX)]
_kernel32.GlobalMemoryStatusEx.restype = wintypes.BOOL

_kernel32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
_kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE

_kernel32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_PROCESSENTRY32W)]
_kernel32.Process32FirstW.restype = wintypes.BOOL

_kernel32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_PROCESSENTRY32W)]
_kernel32.Process32NextW.restype = wintypes.BOOL

_kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
_kernel32.OpenProcess.restype = wintypes.HANDLE

_kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
_kernel32.CloseHandle.restype = wintypes.BOOL

_kernel32.GetSystemTimes.argtypes = [
    ctypes.POINTER(_FILETIME),
    ctypes.POINTER(_FILETIME),
    ctypes.POINTER(_FILETIME),
]
_kernel32.GetSystemTimes.restype = wintypes.BOOL

_user32.GetForegroundWindow.argtypes = []
_user32.GetForegroundWindow.restype = wintypes.HWND

_user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
_user32.GetWindowThreadProcessId.restype = wintypes.DWORD

_psapi.GetProcessMemoryInfo.argtypes = [
    wintypes.HANDLE,
    ctypes.POINTER(_PROCESS_MEMORY_COUNTERS_EX),
    wintypes.DWORD,
]
_psapi.GetProcessMemoryInfo.restype = wintypes.BOOL

_dxgi.CreateDXGIFactory1.argtypes = [ctypes.POINTER(_GUID), ctypes.POINTER(ctypes.c_void_p)]
_dxgi.CreateDXGIFactory1.restype = ctypes.c_long

if _pdh is not None:
    _pdh.PdhOpenQueryW.argtypes = [
        wintypes.LPCWSTR,
        ctypes.c_void_p,
        ctypes.POINTER(wintypes.HANDLE),
    ]
    _pdh.PdhOpenQueryW.restype = wintypes.LONG

    _pdh.PdhAddEnglishCounterW.argtypes = [
        wintypes.HANDLE,
        wintypes.LPCWSTR,
        ctypes.c_void_p,
        ctypes.POINTER(wintypes.HANDLE),
    ]
    _pdh.PdhAddEnglishCounterW.restype = wintypes.LONG

    _pdh.PdhCollectQueryData.argtypes = [wintypes.HANDLE]
    _pdh.PdhCollectQueryData.restype = wintypes.LONG

    _pdh.PdhGetFormattedCounterArrayW.argtypes = [
        wintypes.HANDLE,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
        ctypes.POINTER(wintypes.DWORD),
        ctypes.c_void_p,
    ]
    _pdh.PdhGetFormattedCounterArrayW.restype = wintypes.LONG

    _pdh.PdhCloseQuery.argtypes = [wintypes.HANDLE]
    _pdh.PdhCloseQuery.restype = wintypes.LONG

if _dwmapi is not None:
    _dwmapi.DwmGetCompositionTimingInfo.argtypes = [
        wintypes.HWND,
        ctypes.POINTER(_DWM_TIMING_INFO),
    ]
    _dwmapi.DwmGetCompositionTimingInfo.restype = ctypes.c_long


def _is_valid_handle(handle: Optional[int]) -> bool:
    return bool(handle) and handle != _INVALID_HANDLE_VALUE


def _vtbl_fn(obj_ptr: ctypes.c_void_p, index: int, restype: object, *argtypes: object):
    vtable = ctypes.cast(obj_ptr, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    return ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)(vtable[index])


# ---------------------------------------------------------------------------
# Lector DXGI (IDXGIAdapter3::QueryVideoMemoryInfo)
# ---------------------------------------------------------------------------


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

        # IDXGIFactory1 vtable: 0..2 IUnknown, 3..6 IDXGIObject, 7..11 IDXGIFactory, 12 EnumAdapters1
        enum_adapters1 = _vtbl_fn(
            factory, 12, ctypes.c_long, wintypes.UINT, ctypes.POINTER(ctypes.c_void_p)
        )
        release_factory = _vtbl_fn(factory, 2, wintypes.ULONG)

        best_adapter3: Optional[ctypes.c_void_p] = None
        best_ded_bytes = -1
        best_name = "GPU Desconocida"
        best_luid = ""

        try:
            idx = 0
            while True:
                ad1 = ctypes.c_void_p()
                hr_enum = enum_adapters1(factory, idx, ctypes.byref(ad1))
                if hr_enum != 0 or not ad1.value:
                    break
                idx += 1

                # IDXGIAdapter1 vtable: 0 QueryInterface, 2 Release, 10 GetDesc1
                qi = _vtbl_fn(
                    ad1,
                    0,
                    ctypes.c_long,
                    ctypes.POINTER(_GUID),
                    ctypes.POINTER(ctypes.c_void_p),
                )
                release_ad1 = _vtbl_fn(ad1, 2, wintypes.ULONG)
                get_desc1 = _vtbl_fn(
                    ad1, 10, ctypes.c_long, ctypes.POINTER(_DXGI_ADAPTER_DESC1)
                )
                try:
                    desc = _DXGI_ADAPTER_DESC1()
                    if get_desc1(ad1, ctypes.byref(desc)) != 0:
                        continue
                    if desc.Flags & _DXGI_ADAPTER_FLAG_SOFTWARE:
                        continue

                    ded_bytes = int(desc.DedicatedVideoMemory)
                    if ded_bytes <= best_ded_bytes:
                        continue

                    ad3 = ctypes.c_void_p()
                    hr_qi = qi(ad1, ctypes.byref(_IID_IDXGIAdapter3), ctypes.byref(ad3))
                    if hr_qi != 0 or not ad3.value:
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
        """Devuelve (process_usage_mb, budget_mb) de IDXGIAdapter3::QueryVideoMemoryInfo."""
        if self._adapter3 is None or not self._adapter3.value:
            return 0.0, 0.0

        # IDXGIAdapter3 vtable: 14 = QueryVideoMemoryInfo(NodeIndex, SegmentGroup, pInfo)
        qvmi = _vtbl_fn(
            self._adapter3,
            14,
            ctypes.c_long,
            wintypes.UINT,
            wintypes.UINT,
            ctypes.POINTER(_DXGI_QUERY_VIDEO_MEMORY_INFO),
        )
        info = _DXGI_QUERY_VIDEO_MEMORY_INFO()
        hr = qvmi(self._adapter3, 0, _DXGI_MEMORY_SEGMENT_GROUP_LOCAL, ctypes.byref(info))
        if hr != 0:
            return 0.0, 0.0
        return (
            float(info.CurrentUsage) / _BYTES_PER_MB,
            float(info.Budget) / _BYTES_PER_MB,
        )

    def close(self) -> None:
        if self._adapter3 is not None and self._adapter3.value:
            _vtbl_fn(self._adapter3, 2, wintypes.ULONG)(self._adapter3)
            self._adapter3 = None


# ---------------------------------------------------------------------------
# Lector AMD ADLX (amdadlx64.dll) — GPU temp/hotspot/clocks/wattage/VRAM/FPS
# ---------------------------------------------------------------------------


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
        # IADLXSystem: 1 = GetGPUs, 9 = GetPerformanceMonitoringServices
        r_gpus = _vtbl_fn(
            sys_ptr, 1, ctypes.c_int, ctypes.POINTER(ctypes.c_void_p)
        )(sys_ptr, ctypes.byref(gpus))
        r_perf = _vtbl_fn(
            sys_ptr, 9, ctypes.c_int, ctypes.POINTER(ctypes.c_void_p)
        )(sys_ptr, ctypes.byref(perf))
        if r_gpus != 0 or not gpus.value or r_perf != 0 or not perf.value:
            if gpus.value:
                _vtbl_fn(gpus, 1, ctypes.c_long)(gpus)
            if perf.value:
                _vtbl_fn(perf, 1, ctypes.c_long)(perf)
            self.close()
            return

        self._gpus = gpus
        self._perf = perf

        # IADLXGPUList: 3 = Size, 11 = At_GPUList
        count = int(_vtbl_fn(gpus, 3, wintypes.UINT)(gpus))
        if count <= 0:
            self.close()
            return

        gpu = ctypes.c_void_p()
        if _vtbl_fn(
            gpus, 11, ctypes.c_int, wintypes.UINT, ctypes.POINTER(ctypes.c_void_p)
        )(gpus, 0, ctypes.byref(gpu)) == 0 and gpu.value:
            self._gpu = gpu
        else:
            self.close()

    def set_tracking(self, enabled: bool) -> None:
        if not self.available or self._perf is None:
            return
        if enabled and not self._tracking:
            # 11 = StartPerformanceMetricsTracking
            if _vtbl_fn(self._perf, 11, ctypes.c_int)(self._perf) == 0:
                self._tracking = True
        elif not enabled and self._tracking:
            # 12 = StopPerformanceMetricsTracking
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
        # 18 = GetCurrentGPUMetrics
        if (
            _vtbl_fn(
                self._perf, 18, ctypes.c_int, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)
            )(self._perf, self._gpu, ctypes.byref(gm))
            == 0
            and gm.value
        ):
            try:
                d_val = ctypes.c_double()
                i_val = ctypes.c_int()

                def _get_d(idx: int) -> Optional[float]:
                    if _vtbl_fn(gm, idx, ctypes.c_int, ctypes.POINTER(ctypes.c_double))(
                        gm, ctypes.byref(d_val)
                    ) == 0:
                        v = float(d_val.value)
                        return round(v, 1) if v >= 0.0 else None
                    return None

                def _get_i(idx: int) -> Optional[int]:
                    if _vtbl_fn(gm, idx, ctypes.c_int, ctypes.POINTER(ctypes.c_int))(
                        gm, ctypes.byref(i_val)
                    ) == 0:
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
        # 19 = GetCurrentSystemMetrics
        if (
            _vtbl_fn(self._perf, 19, ctypes.c_int, ctypes.POINTER(ctypes.c_void_p))(
                self._perf, ctypes.byref(sm)
            )
            == 0
            and sm.value
        ):
            try:
                cu = ctypes.c_double()
                if _vtbl_fn(sm, 4, ctypes.c_int, ctypes.POINTER(ctypes.c_double))(
                    sm, ctypes.byref(cu)
                ) == 0 and cu.value >= 0.0:
                    out["cpu_usage_percent"] = round(float(cu.value), 1)
            finally:
                _vtbl_fn(sm, 1, ctypes.c_long)(sm)

        fm = ctypes.c_void_p()
        # 20 = GetCurrentFPS
        if (
            _vtbl_fn(self._perf, 20, ctypes.c_int, ctypes.POINTER(ctypes.c_void_p))(
                self._perf, ctypes.byref(fm)
            )
            == 0
            and fm.value
        ):
            try:
                fps_v = ctypes.c_int()
                if _vtbl_fn(fm, 4, ctypes.c_int, ctypes.POINTER(ctypes.c_int))(
                    fm, ctypes.byref(fps_v)
                ) == 0 and fps_v.value >= 0:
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


# ---------------------------------------------------------------------------
# Consultas PDH / DWM / RAM / Procesos
# ---------------------------------------------------------------------------


def _read_pdh_gpu_vram_and_cpu_temp(
    luid_prefix: str,
) -> tuple[Optional[float], Optional[float]]:
    """Consulta puntual PDH (cierra siempre el query handle) para VRAM/Temp CPU."""
    if _pdh is None:
        return None, None

    query = wintypes.HANDLE()
    if _pdh.PdhOpenQueryW(None, None, ctypes.byref(query)) != 0 or not query.value:
        return None, None

    vram_mb: Optional[float] = None
    cpu_temp_c: Optional[float] = None
    try:
        c_vram = wintypes.HANDLE()
        c_temp = wintypes.HANDLE()
        has_vram = (
            _pdh.PdhAddEnglishCounterW(
                query, r"\GPU Adapter Memory(*)\Dedicated Usage", None, ctypes.byref(c_vram)
            )
            == 0
        )
        has_temp = (
            _pdh.PdhAddEnglishCounterW(
                query, r"\Thermal Zone Information(*)\Temperature", None, ctypes.byref(c_temp)
            )
            == 0
        )
        if not has_vram and not has_temp:
            return None, None

        if _pdh.PdhCollectQueryData(query) != 0:
            return None, None

        if has_vram:
            for name, val in _read_pdh_array(c_vram):
                if (not luid_prefix or luid_prefix in name.lower()) and val > 0.0:
                    vram_mb = round(val / _BYTES_PER_MB, 1)
                    break

        if has_temp:
            valid_temps: list[float] = []
            for _name, kelvin in _read_pdh_array(c_temp):
                celsius = float(kelvin) - 273.15
                # Descarta sensores ACPI ficticios estáticos (p. ej. 16.9 °C sin SMU).
                if 20.0 <= celsius <= 125.0:
                    valid_temps.append(round(celsius, 1))
            if valid_temps:
                cpu_temp_c = max(valid_temps)
    finally:
        _pdh.PdhCloseQuery(query)

    return vram_mb, cpu_temp_c


def _read_pdh_array(counter: wintypes.HANDLE) -> list[tuple[str, float]]:
    if _pdh is None or not counter.value:
        return []
    buf_size = wintypes.DWORD(0)
    count = wintypes.DWORD(0)
    _pdh.PdhGetFormattedCounterArrayW(
        counter, _PDH_FMT_DOUBLE, ctypes.byref(buf_size), ctypes.byref(count), None
    )
    if buf_size.value == 0:
        return []

    buf = (ctypes.c_ubyte * buf_size.value)()
    res = _pdh.PdhGetFormattedCounterArrayW(
        counter, _PDH_FMT_DOUBLE, ctypes.byref(buf_size), ctypes.byref(count), buf
    )
    if res != 0 or count.value == 0:
        return []

    items = ctypes.cast(buf, ctypes.POINTER(_PDH_FMT_COUNTERVALUE_ITEM_W))
    out: list[tuple[str, float]] = []
    for i in range(int(count.value)):
        if items[i].FmtValue.CStatus == 0:
            out.append((str(items[i].szName or ""), float(items[i].FmtValue.doubleValue)))
    return out


def _read_dwm_refresh_hz() -> Optional[float]:
    if _dwmapi is None:
        return None
    ti = _DWM_TIMING_INFO()
    ti.cbSize = ctypes.sizeof(_DWM_TIMING_INFO)
    if _dwmapi.DwmGetCompositionTimingInfo(None, ctypes.byref(ti)) != 0:
        return None
    den = int(ti.rateRefresh.uiDenominator)
    num = int(ti.rateRefresh.uiNumerator)
    if den <= 0 or num <= 0:
        return None
    return round(num / den, 1)


def read_system_ram() -> dict[str, float]:
    """Consulta memoria física del sistema mediante GlobalMemoryStatusEx."""
    st = _MEMORYSTATUSEX()
    st.dwLength = ctypes.sizeof(_MEMORYSTATUSEX)
    if not _kernel32.GlobalMemoryStatusEx(ctypes.byref(st)):
        return {"ram_total_mb": 0.0, "ram_avail_mb": 0.0, "ram_used_mb": 0.0, "ram_percent": 0.0}

    total_mb = float(st.ullTotalPhys) / _BYTES_PER_MB
    avail_mb = float(st.ullAvailPhys) / _BYTES_PER_MB
    used_mb = max(0.0, total_mb - avail_mb)
    pct = (used_mb / total_mb * 100.0) if total_mb > 0.0 else float(st.dwMemoryLoad)
    return {
        "ram_total_mb": round(total_mb, 1),
        "ram_avail_mb": round(avail_mb, 1),
        "ram_used_mb": round(used_mb, 1),
        "ram_percent": round(pct, 1),
    }


def _get_foreground_pid() -> int:
    hwnd = _user32.GetForegroundWindow()
    if not hwnd:
        return 0
    pid = wintypes.DWORD(0)
    _user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return int(pid.value)


def find_top_background_ram_process(
    exclude_pids: Optional[set[int]] = None,
) -> Optional[dict[str, object]]:
    """Encuentra el proceso en segundo plano que más RAM consume (Snapshot + PSAPI)."""
    ignored_pids = {os.getpid()}
    fg_pid = _get_foreground_pid()
    if fg_pid > 0:
        ignored_pids.add(fg_pid)
    if exclude_pids:
        ignored_pids.update(exclude_pids)

    snap = _kernel32.CreateToolhelp32Snapshot(_TH32CS_SNAPPROCESS, 0)
    if not _is_valid_handle(snap):
        return None

    top_proc: Optional[dict[str, object]] = None
    top_ws_bytes = 0
    try:
        entry = _PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(_PROCESSENTRY32W)
        if not _kernel32.Process32FirstW(snap, ctypes.byref(entry)):
            return None

        while True:
            pid = int(entry.th32ProcessID)
            exe_name = entry.szExeFile.strip()
            if (
                pid > 4
                and pid not in ignored_pids
                and exe_name
                and exe_name.lower() not in _CRITICAL_PROCESS_NAMES
            ):
                h_proc = _kernel32.OpenProcess(
                    _PROCESS_QUERY_LIMITED_INFORMATION | _PROCESS_VM_READ,
                    False,
                    pid,
                )
                if not _is_valid_handle(h_proc):
                    h_proc = _kernel32.OpenProcess(
                        _PROCESS_QUERY_LIMITED_INFORMATION, False, pid
                    )
                if _is_valid_handle(h_proc):
                    try:
                        pmc = _PROCESS_MEMORY_COUNTERS_EX()
                        pmc.cb = ctypes.sizeof(_PROCESS_MEMORY_COUNTERS_EX)
                        if _psapi.GetProcessMemoryInfo(
                            h_proc, ctypes.byref(pmc), pmc.cb
                        ):
                            ws = int(pmc.WorkingSetSize)
                            if ws > top_ws_bytes:
                                top_ws_bytes = ws
                                top_proc = {
                                    "name": exe_name,
                                    "pid": pid,
                                    "ram_mb": round(ws / _BYTES_PER_MB, 1),
                                }
                    finally:
                        _kernel32.CloseHandle(h_proc)

            if not _kernel32.Process32NextW(snap, ctypes.byref(entry)):
                break
    finally:
        _kernel32.CloseHandle(snap)

    return top_proc


# ---------------------------------------------------------------------------
# VramGuard (QObject)
# ---------------------------------------------------------------------------


class VramGuard(QObject):
    """Guardián de VRAM/RAM/CPU/Temperaturas con vigilancia idle y modo HUD en vivo."""

    resource_alert = Signal(dict)
    metrics_updated = Signal(dict)

    def __init__(
        self,
        vram_threshold: float = DEFAULT_VRAM_ALERT_PERCENT,
        ram_threshold: float = DEFAULT_RAM_ALERT_PERCENT,
        poll_interval_ms: int = ACTIVE_POLL_MS,
        alert_cooldown_sec: float = DEFAULT_ALERT_COOLDOWN_SEC,
        parent: Optional[QObject] = None,
    ) -> None:
        super().__init__(parent)
        self._vram_threshold = float(vram_threshold)
        self._ram_threshold = float(ram_threshold)
        self._cpu_threshold = DEFAULT_CPU_ALERT_PERCENT
        self._gpu_temp_threshold = DEFAULT_GPU_TEMP_ALERT_C
        self._gpu_hotspot_threshold = DEFAULT_GPU_HOTSPOT_ALERT_C
        self._cpu_temp_threshold = DEFAULT_CPU_TEMP_ALERT_C
        self._poll_interval_ms = max(500, int(poll_interval_ms))
        self._alert_cooldown_sec = max(1.0, float(alert_cooldown_sec))

        self._active = False
        self._idle_watch = False
        self._live_hud = False
        self._high_cpu_streak = 0
        self._dxgi: Optional[_DxgiVramReader] = None
        self._adlx: Optional[_AdlxReader] = None
        self._prev_cpu_times: Optional[tuple[int, int, int]] = None
        self._last_alert_time = 0.0

        self._poll_timer = QTimer(self)
        self._poll_timer.setTimerType(Qt.TimerType.CoarseTimer)
        self._poll_timer.setInterval(self._poll_interval_ms)
        self._poll_timer.timeout.connect(self._on_poll_tick)

    @property
    def is_active(self) -> bool:
        return self._active

    @property
    def poll_interval_ms(self) -> int:
        return self._poll_timer.interval()

    @property
    def vram_threshold(self) -> float:
        return self._vram_threshold

    @property
    def ram_threshold(self) -> float:
        return self._ram_threshold

    def _ensure_backends(self) -> None:
        if self._dxgi is None:
            self._dxgi = _DxgiVramReader()
        if self._adlx is None:
            self._adlx = _get_shared_adlx()

    def _sync_polling_state(self, immediate: bool = False) -> None:
        if self._live_hud:
            target_ms = LIVE_HUD_POLL_MS
            ttype = Qt.TimerType.CoarseTimer
        elif self._active:
            target_ms = self._poll_interval_ms
            ttype = Qt.TimerType.CoarseTimer
        elif self._idle_watch:
            target_ms = IDLE_WATCH_POLL_MS
            ttype = Qt.TimerType.VeryCoarseTimer
        else:
            self._poll_timer.stop()
            if self._adlx is not None:
                self._adlx.set_tracking(False)
            self._high_cpu_streak = 0
            return

        self._ensure_backends()
        if self._adlx is not None:
            self._adlx.set_tracking(bool(self._active or self._live_hud or self._idle_watch))
        if self._prev_cpu_times is None:
            self._prev_cpu_times = self._sample_cpu_times()
        self._poll_timer.setTimerType(ttype)
        if not self._poll_timer.isActive() or self._poll_timer.interval() != target_ms:
            self._poll_timer.start(target_ms)
        if immediate:
            QTimer.singleShot(180, self, self._on_poll_tick)

    @Slot(bool)
    def set_active(self, enabled: bool) -> None:
        """Activa vigilancia intensa en juego (2500 ms) o vuelve a idle/dormido."""
        enabled_bool = bool(enabled)
        if self._active == enabled_bool:
            return
        self._active = enabled_bool
        if not enabled_bool:
            self._last_alert_time = 0.0
            self._high_cpu_streak = 0
        self._sync_polling_state(immediate=enabled_bool)

    @Slot(bool)
    def set_idle_watch(self, enabled: bool) -> None:
        """Activa vigilancia pasiva de salud (12s) para la mascota en escritorio."""
        enabled_bool = bool(enabled)
        if self._idle_watch == enabled_bool:
            return
        self._idle_watch = enabled_bool
        self._sync_polling_state(immediate=False)

    @Slot(bool)
    def set_live_hud(self, enabled: bool) -> None:
        """Activa refresco rápido (1.5s) solo mientras el Gamer Hub esté abierto."""
        enabled_bool = bool(enabled)
        if self._live_hud == enabled_bool:
            return
        self._live_hud = enabled_bool
        self._sync_polling_state(immediate=enabled_bool)

    @Slot()
    def stop(self) -> None:
        """Detiene el guardián y libera limpiamente DXGI, ADLX y recursos Win32."""
        self._active = False
        self._idle_watch = False
        self._live_hud = False
        self._last_alert_time = 0.0
        self._high_cpu_streak = 0
        self._poll_timer.stop()
        if self._adlx is not None:
            self._adlx.set_tracking(False)
            self._adlx = None
        if self._dxgi is not None:
            self._dxgi.close()
            self._dxgi = None

    def _sample_cpu_times(self) -> Optional[tuple[int, int, int]]:
        idle_ft, kernel_ft, user_ft = _FILETIME(), _FILETIME(), _FILETIME()
        if not _kernel32.GetSystemTimes(
            ctypes.byref(idle_ft), ctypes.byref(kernel_ft), ctypes.byref(user_ft)
        ):
            return None
        idle = (idle_ft.dwHighDateTime << 32) | idle_ft.dwLowDateTime
        kernel = (kernel_ft.dwHighDateTime << 32) | kernel_ft.dwLowDateTime
        user = (user_ft.dwHighDateTime << 32) | user_ft.dwLowDateTime
        return idle, kernel, user

    def _compute_cpu_usage_fallback(self) -> Optional[float]:
        cur = self._sample_cpu_times()
        if cur is None:
            return None
        prev = self._prev_cpu_times
        self._prev_cpu_times = cur
        if prev is None:
            return None
        d_idle = cur[0] - prev[0]
        d_total = (cur[1] - prev[1]) + (cur[2] - prev[2])
        if d_total <= 0:
            return None
        pct = max(0.0, min(100.0, (1.0 - (d_idle / d_total)) * 100.0))
        return round(pct, 1)

    def read_metrics(self) -> dict[str, object]:
        """Lee VRAM (DXGI + ADLX/PDH), RAM y telemetría estilo Adrenalin sin emitir alertas."""
        self._ensure_backends()
        assert self._dxgi is not None

        proc_vram_mb, budget_mb = self._dxgi.query_memory_info()
        total_vram_mb = self._dxgi.dedicated_mb
        ram = read_system_ram()

        adlx_data: dict[str, Optional[float | int]] = {}
        if self._adlx is not None and self._adlx.available:
            adlx_data = self._adlx.read()

        adlx_vram = adlx_data.get("adlx_vram_mb")
        pdh_vram_mb: Optional[float] = None
        cpu_temp_c: Optional[float] = None

        need_pdh_vram = adlx_vram is None
        pdh_vram_mb, cpu_temp_c = _read_pdh_gpu_vram_and_cpu_temp(
            self._dxgi.adapter_luid_prefix if need_pdh_vram else "__skip__"
        )

        if isinstance(adlx_vram, (int, float)) and adlx_vram > 0:
            vram_used_mb = float(adlx_vram)
        elif pdh_vram_mb is not None and pdh_vram_mb > 0.0:
            vram_used_mb = pdh_vram_mb
        else:
            vram_used_mb = max(proc_vram_mb, max(0.0, total_vram_mb - budget_mb))

        denom_mb = budget_mb if budget_mb > 0.0 else total_vram_mb
        vram_percent = round(min(100.0, (vram_used_mb / denom_mb) * 100.0), 1) if denom_mb > 0.0 else 0.0

        cpu_usage = adlx_data.get("cpu_usage_percent")
        if cpu_usage is None:
            cpu_usage = self._compute_cpu_usage_fallback()

        return {
            "gpu_name": self._dxgi.gpu_name,
            "vram_used_mb": round(vram_used_mb, 1),
            "vram_budget_mb": round(budget_mb, 1),
            "vram_total_mb": round(total_vram_mb, 1),
            "vram_process_mb": round(proc_vram_mb, 1),
            "vram_percent": vram_percent,
            "ram_used_mb": ram["ram_used_mb"],
            "ram_avail_mb": ram["ram_avail_mb"],
            "ram_total_mb": ram["ram_total_mb"],
            "ram_percent": ram["ram_percent"],
            "gpu_usage_percent": adlx_data.get("gpu_usage_percent"),
            "gpu_temp_c": adlx_data.get("gpu_temp_c"),
            "gpu_hotspot_temp_c": adlx_data.get("gpu_hotspot_temp_c"),
            "gpu_clock_mhz": adlx_data.get("gpu_clock_mhz"),
            "vram_clock_mhz": adlx_data.get("vram_clock_mhz"),
            "gpu_power_w": adlx_data.get("gpu_power_w"),
            "gpu_fan_rpm": adlx_data.get("gpu_fan_rpm"),
            "gpu_voltage_mv": adlx_data.get("gpu_voltage_mv"),
            "fps": adlx_data.get("fps"),
            "refresh_rate_hz": _read_dwm_refresh_hz(),
            "cpu_usage_percent": cpu_usage,
            "cpu_temp_c": cpu_temp_c,
        }

    def _evaluate_and_alert(
        self,
        metrics: dict[str, object],
        now: Optional[float] = None,
    ) -> Optional[dict[str, object]]:
        """Evalúa VRAM, RAM, CPU sostenido y temperaturas; emite resource_alert completo."""
        vram_pct = float(metrics.get("vram_percent") or 0.0)
        ram_pct = float(metrics.get("ram_percent") or 0.0)
        cpu_pct_raw = metrics.get("cpu_usage_percent")
        cpu_pct = float(cpu_pct_raw) if cpu_pct_raw is not None else None
        gpu_temp_raw = metrics.get("gpu_temp_c")
        gpu_temp = float(gpu_temp_raw) if gpu_temp_raw is not None else None
        gpu_hot_raw = metrics.get("gpu_hotspot_temp_c")
        gpu_hot = float(gpu_hot_raw) if gpu_hot_raw is not None else None
        cpu_temp_raw = metrics.get("cpu_temp_c")
        cpu_temp = float(cpu_temp_raw) if cpu_temp_raw is not None else None

        if cpu_pct is not None and cpu_pct >= self._cpu_threshold:
            self._high_cpu_streak += 1
        else:
            self._high_cpu_streak = 0

        vram_high = vram_pct > self._vram_threshold
        ram_high = ram_pct > self._ram_threshold
        cpu_high = self._high_cpu_streak >= 2
        gpu_temp_high = gpu_temp is not None and gpu_temp >= self._gpu_temp_threshold
        gpu_hot_high = gpu_hot is not None and gpu_hot >= self._gpu_hotspot_threshold
        cpu_temp_high = cpu_temp is not None and cpu_temp >= self._cpu_temp_threshold

        reasons: list[str] = []
        if vram_high:
            reasons.append(f"VRAM {vram_pct:.0f}%")
        if ram_high:
            reasons.append(f"RAM {ram_pct:.0f}%")
        if cpu_high and cpu_pct is not None:
            reasons.append(f"CPU {cpu_pct:.0f}%")
        if gpu_hot_high and gpu_hot is not None:
            reasons.append(f"Hotspot GPU {gpu_hot:.0f}°C")
        elif gpu_temp_high and gpu_temp is not None:
            reasons.append(f"Temp GPU {gpu_temp:.0f}°C")
        if cpu_temp_high and cpu_temp is not None:
            reasons.append(f"Temp CPU {cpu_temp:.0f}°C")

        if not reasons:
            self._last_alert_time = 0.0
            return None

        ts = time.monotonic() if now is None else now
        if self._last_alert_time > 0.0 and (ts - self._last_alert_time) < self._alert_cooldown_sec:
            return None

        self._last_alert_time = ts
        if vram_high and ram_high:
            alert_type = "vram_and_ram"
            percent = max(vram_pct, ram_pct)
        elif vram_high:
            alert_type = "vram"
            percent = vram_pct
        elif ram_high:
            alert_type = "ram"
            percent = ram_pct
        elif gpu_temp_high or gpu_hot_high or cpu_temp_high:
            alert_type = "thermal"
            percent = max(
                gpu_hot or 0.0,
                gpu_temp or 0.0,
                cpu_temp or 0.0,
            )
        else:
            alert_type = "cpu"
            percent = cpu_pct or 0.0

        top_proc = find_top_background_ram_process()
        alert_payload: dict[str, object] = {
            "type": alert_type,
            "reasons": reasons,
            "percent": round(percent, 1),
            "vram_percent": round(vram_pct, 1),
            "ram_percent": round(ram_pct, 1),
            "vram_used_mb": metrics.get("vram_used_mb"),
            "vram_budget_mb": metrics.get("vram_budget_mb"),
            "ram_used_mb": metrics.get("ram_used_mb"),
            "ram_total_mb": metrics.get("ram_total_mb"),
            "cpu_usage_percent": metrics.get("cpu_usage_percent"),
            "cpu_temp_c": metrics.get("cpu_temp_c"),
            "gpu_usage_percent": metrics.get("gpu_usage_percent"),
            "gpu_temp_c": metrics.get("gpu_temp_c"),
            "gpu_hotspot_temp_c": metrics.get("gpu_hotspot_temp_c"),
            "fps": metrics.get("fps"),
            "refresh_rate_hz": metrics.get("refresh_rate_hz"),
            "gpu_power_w": metrics.get("gpu_power_w"),
            "top_process": top_proc,
        }
        self.resource_alert.emit(alert_payload)
        return alert_payload

    @Slot()
    def _on_poll_tick(self) -> None:
        if not (self._active or self._idle_watch or self._live_hud):
            self._poll_timer.stop()
            return
        metrics = self.read_metrics()
        self.metrics_updated.emit(metrics)
        self._evaluate_and_alert(metrics)


# ---------------------------------------------------------------------------
# Banco de pruebas en consola (__main__)
# ---------------------------------------------------------------------------


def _fmt_opt(value: object, suffix: str = "") -> str:
    if value is None:
        return "N/D"
    return f"{value}{suffix}"


def _print_dashboard(m: dict[str, object], top_bg: Optional[dict[str, object]]) -> None:
    print("=== Ailand VramGuard (Módulo 3 — Lectura real de tu PC) ===")
    print(f"GPU Principal    : {m['gpu_name']}")
    print(
        f"VRAM (DXGI/ADLX) : {m['vram_used_mb']:.1f} MB usados / "
        f"{m['vram_budget_mb']:.1f} MB presupuesto DXGI "
        f"({m['vram_total_mb']:.0f} MB físicos) -> {m['vram_percent']:.1f}%"
    )
    print(
        f"RAM Sistema      : {m['ram_used_mb']:.1f} MB usados / "
        f"{m['ram_total_mb']:.1f} MB totales -> {m['ram_percent']:.1f}%"
    )
    print(
        f"GPU Adrenalin    : Uso {_fmt_opt(m['gpu_usage_percent'], '%')} | "
        f"Core {_fmt_opt(m['gpu_clock_mhz'], ' MHz')} | "
        f"VRAM {_fmt_opt(m['vram_clock_mhz'], ' MHz')} | "
        f"Voltaje {_fmt_opt(m['gpu_voltage_mv'], ' mV')}"
    )
    print(
        f"GPU Temp/Energía : Edge {_fmt_opt(m['gpu_temp_c'], ' °C')} | "
        f"Hotspot {_fmt_opt(m['gpu_hotspot_temp_c'], ' °C')} | "
        f"Consumo {_fmt_opt(m['gpu_power_w'], ' W')} | "
        f"Fan {_fmt_opt(m['gpu_fan_rpm'], ' RPM')}"
    )
    fps_txt = (
        f"{m['fps']} FPS"
        if m["fps"] is not None
        else f"Sin juego 3D activo (Refresco escritorio: {_fmt_opt(m['refresh_rate_hz'], ' Hz')})"
    )
    cpu_temp_txt = (
        f"{m['cpu_temp_c']} °C"
        if m["cpu_temp_c"] is not None
        else "N/D (Windows sin sensor SMU expuesto sin driver admin)"
    )
    print(
        f"CPU y FPS        : Uso CPU {_fmt_opt(m['cpu_usage_percent'], '%')} | "
        f"Temp CPU {cpu_temp_txt} | FPS: {fps_txt}"
    )
    if top_bg:
        print(
            f"Mayor RAM 2º pl. : {top_bg['name']} (PID {top_bg['pid']}) -> {top_bg['ram_mb']:.1f} MB"
        )


if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )

    app = QCoreApplication(sys.argv)
    guard = VramGuard()

    def _on_alert(payload: dict) -> None:
        proc = payload.get("top_process")
        proc_txt = (
            f"{proc['name']} (PID {proc['pid']}, {proc['ram_mb']} MB)"
            if proc
            else "ninguno"
        )
        print(
            f"[SIGNAL resource_alert] tipo={payload['type']} | "
            f"nivel={payload['percent']}% (VRAM={payload['vram_percent']}%, "
            f"RAM={payload['ram_percent']}%) | sugerencia cerrar: {proc_txt}"
        )

    guard.resource_alert.connect(_on_alert)
    app.aboutToQuit.connect(guard.stop)

    signal.signal(signal.SIGINT, lambda *_: app.quit())
    sig_pump = QTimer()
    sig_pump.setInterval(250)
    sig_pump.timeout.connect(lambda: None)
    sig_pump.start()

    guard.set_active(True)

    def _initial_report() -> None:
        metrics = guard.read_metrics()
        top_bg = find_top_background_ram_process()
        _print_dashboard(metrics, top_bg)
        print(
            f"Watchdog activo cada {guard.poll_interval_ms} ms "
            f"(alertas > {guard.vram_threshold:.0f}% VRAM o > {guard.ram_threshold:.0f}% RAM). "
            "Silencioso mientras todo esté estable. Ctrl+C para salir."
        )
        if "--once" in sys.argv:
            app.quit()

    QTimer.singleShot(400, _initial_report)
    sys.exit(app.exec())
