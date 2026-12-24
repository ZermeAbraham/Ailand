"""Lectores PDH, DWM, RAM del sistema y proceso secundario con mayor RAM (con caché TTL)."""

from __future__ import annotations

import ctypes
import os
import time
from ctypes import wintypes
from typing import Optional

from app.services.win32_common import (
    PROCESSENTRY32W as _PROCESSENTRY32W,
    is_valid_handle as _is_valid_handle,
)

_BYTES_PER_MB = 1024.0 * 1024.0
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_PROCESS_VM_READ = 0x0010
_TH32CS_SNAPPROCESS = 0x00000002
_PDH_FMT_DOUBLE = 0x00000200

_TOP_PROC_CACHE_TTL_SEC = 1.5
_DENIED_PID_CACHE_TTL_SEC = 30.0
_DENIED_PID_CACHE_MAX = 256

_CRITICAL_PROCESS_NAMES: frozenset[str] = frozenset(
    {
        "system", "registry", "memory compression", "idle", "smss.exe", "csrss.exe",
        "wininit.exe", "winlogon.exe", "services.exe", "lsass.exe", "svchost.exe",
        "dwm.exe", "explorer.exe", "audiodg.exe", "fontdrvhost.exe", "sihost.exe",
        "ctfmon.exe", "taskhostw.exe", "runtimebroker.exe", "searchhost.exe",
        "startmenuexperiencehost.exe", "shellexperiencehost.exe", "conhost.exe",
        "amdrsserv.exe", "radeonsoftware.exe", "amdow.exe", "atiesrxx.exe", "atieclxx.exe",
    }
)


class _MEMORYSTATUSEX(ctypes.Structure):
    _fields_ = [
        ("dwLength", wintypes.DWORD), ("dwMemoryLoad", wintypes.DWORD),
        ("ullTotalPhys", ctypes.c_uint64), ("ullAvailPhys", ctypes.c_uint64),
        ("ullTotalPageFile", ctypes.c_uint64), ("ullAvailPageFile", ctypes.c_uint64),
        ("ullTotalVirtual", ctypes.c_uint64), ("ullAvailVirtual", ctypes.c_uint64),
        ("ullAvailExtendedVirtual", ctypes.c_uint64),
    ]


class _PROCESS_MEMORY_COUNTERS_EX(ctypes.Structure):
    _fields_ = [
        ("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD),
        ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t), ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
        ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t),
        ("PrivateUsage", ctypes.c_size_t),
    ]


class _FILETIME(ctypes.Structure):
    _fields_ = [("dwLowDateTime", wintypes.DWORD), ("dwHighDateTime", wintypes.DWORD)]


class _PDH_FMT_COUNTERVALUE(ctypes.Structure):
    _fields_ = [("CStatus", wintypes.DWORD), ("doubleValue", ctypes.c_double)]


class _PDH_FMT_COUNTERVALUE_ITEM_W(ctypes.Structure):
    _fields_ = [("szName", wintypes.LPWSTR), ("FmtValue", _PDH_FMT_COUNTERVALUE)]


class _UNSIGNED_RATIO(ctypes.Structure):
    _fields_ = [("uiNumerator", wintypes.UINT), ("uiDenominator", wintypes.UINT)]


class _DWM_TIMING_INFO(ctypes.Structure):
    _pack_ = 1
    _fields_ = [
        ("cbSize", wintypes.UINT), ("rateRefresh", _UNSIGNED_RATIO),
        ("qpcRefreshPeriod", ctypes.c_uint64), ("rateCompose", _UNSIGNED_RATIO),
        ("qpcVBlank", ctypes.c_uint64), ("cRefresh", ctypes.c_uint64),
        ("cDXRefresh", wintypes.UINT), ("qpcCompose", ctypes.c_uint64),
        ("cFrame", ctypes.c_uint64), ("cDXPresent", wintypes.UINT),
        ("cRefreshFrame", ctypes.c_uint64), ("cFrameSubmitted", ctypes.c_uint64),
        ("cDXPresentSubmitted", wintypes.UINT), ("cFrameConfirmed", ctypes.c_uint64),
        ("cDXPresentConfirmed", wintypes.UINT), ("cRefreshConfirmed", ctypes.c_uint64),
        ("cDXRefreshConfirmed", wintypes.UINT), ("cFramesLate", ctypes.c_uint64),
        ("cFramesOutstanding", wintypes.UINT), ("cFrameDisplayed", ctypes.c_uint64),
        ("qpcFrameDisplayed", ctypes.c_uint64), ("cRefreshFrameDisplayed", ctypes.c_uint64),
        ("cFrameComplete", ctypes.c_uint64), ("qpcFrameComplete", ctypes.c_uint64),
        ("cFramePending", ctypes.c_uint64), ("qpcFramePending", ctypes.c_uint64),
        ("cFramesDisplayed", ctypes.c_uint64), ("cFramesComplete", ctypes.c_uint64),
        ("cFramesPending", ctypes.c_uint64), ("cFramesAvailable", ctypes.c_uint64),
        ("cFramesDropped", ctypes.c_uint64), ("cFramesMissed", ctypes.c_uint64),
        ("cRefreshNextDisplayed", ctypes.c_uint64), ("cRefreshNextPresented", ctypes.c_uint64),
        ("cRefreshesDisplayed", ctypes.c_uint64), ("cRefreshesPresented", ctypes.c_uint64),
        ("cRefreshStarted", ctypes.c_uint64), ("cPixelsReceived", ctypes.c_uint64),
        ("cPixelsDrawn", ctypes.c_uint64), ("cBuffersEmpty", ctypes.c_uint64),
    ]


_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_user32 = ctypes.WinDLL("user32", use_last_error=True)
_psapi = ctypes.WinDLL("psapi", use_last_error=True)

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
_kernel32.GetSystemTimes.argtypes = [ctypes.POINTER(_FILETIME), ctypes.POINTER(_FILETIME), ctypes.POINTER(_FILETIME)]
_kernel32.GetSystemTimes.restype = wintypes.BOOL
_user32.GetForegroundWindow.argtypes = []
_user32.GetForegroundWindow.restype = wintypes.HWND
_user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
_user32.GetWindowThreadProcessId.restype = wintypes.DWORD
_psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(_PROCESS_MEMORY_COUNTERS_EX), wintypes.DWORD]
_psapi.GetProcessMemoryInfo.restype = wintypes.BOOL

if _pdh is not None:
    _pdh.PdhOpenQueryW.argtypes = [wintypes.LPCWSTR, ctypes.c_void_p, ctypes.POINTER(wintypes.HANDLE)]
    _pdh.PdhOpenQueryW.restype = wintypes.LONG
    _pdh.PdhAddEnglishCounterW.argtypes = [wintypes.HANDLE, wintypes.LPCWSTR, ctypes.c_void_p, ctypes.POINTER(wintypes.HANDLE)]
    _pdh.PdhAddEnglishCounterW.restype = wintypes.LONG
    _pdh.PdhCollectQueryData.argtypes = [wintypes.HANDLE]
    _pdh.PdhCollectQueryData.restype = wintypes.LONG
    _pdh.PdhGetFormattedCounterArrayW.argtypes = [
        wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p
    ]
    _pdh.PdhGetFormattedCounterArrayW.restype = wintypes.LONG
    _pdh.PdhCloseQuery.argtypes = [wintypes.HANDLE]
    _pdh.PdhCloseQuery.restype = wintypes.LONG

if _dwmapi is not None:
    _dwmapi.DwmGetCompositionTimingInfo.argtypes = [wintypes.HWND, ctypes.POINTER(_DWM_TIMING_INFO)]
    _dwmapi.DwmGetCompositionTimingInfo.restype = ctypes.c_long

_top_proc_cache: tuple[float, frozenset[int], Optional[dict[str, object]]] = (0.0, frozenset(), None)
_denied_pid_cache: dict[tuple[int, str], float] = {}


def _clear_top_process_cache() -> None:
    global _top_proc_cache
    _top_proc_cache = (0.0, frozenset(), None)
    _denied_pid_cache.clear()


def _read_pdh_array(counter: wintypes.HANDLE) -> list[tuple[str, float]]:
    if _pdh is None or not counter.value:
        return []
    buf_size = wintypes.DWORD(0)
    count = wintypes.DWORD(0)
    _pdh.PdhGetFormattedCounterArrayW(counter, _PDH_FMT_DOUBLE, ctypes.byref(buf_size), ctypes.byref(count), None)
    if buf_size.value == 0:
        return []
    buf = (ctypes.c_ubyte * buf_size.value)()
    if _pdh.PdhGetFormattedCounterArrayW(counter, _PDH_FMT_DOUBLE, ctypes.byref(buf_size), ctypes.byref(count), buf) != 0 or count.value == 0:
        return []
    items = ctypes.cast(buf, ctypes.POINTER(_PDH_FMT_COUNTERVALUE_ITEM_W))
    return [
        (str(items[i].szName or ""), float(items[i].FmtValue.doubleValue))
        for i in range(int(count.value))
        if items[i].FmtValue.CStatus == 0
    ]


def _read_pdh_gpu_vram_and_cpu_temp(luid_prefix: str) -> tuple[Optional[float], Optional[float]]:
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
        has_vram = _pdh.PdhAddEnglishCounterW(query, r"\GPU Adapter Memory(*)\Dedicated Usage", None, ctypes.byref(c_vram)) == 0
        has_temp = _pdh.PdhAddEnglishCounterW(query, r"\Thermal Zone Information(*)\Temperature", None, ctypes.byref(c_temp)) == 0
        if (not has_vram and not has_temp) or _pdh.PdhCollectQueryData(query) != 0:
            return None, None
        if has_vram:
            for name, val in _read_pdh_array(c_vram):
                if (not luid_prefix or luid_prefix in name.lower()) and val > 0.0:
                    vram_mb = round(val / _BYTES_PER_MB, 1)
                    break
        if has_temp:
            valid_temps = [
                round(float(k) - 273.15, 1)
                for _n, k in _read_pdh_array(c_temp)
                if 20.0 <= (float(k) - 273.15) <= 125.0
            ]
            if valid_temps:
                cpu_temp_c = max(valid_temps)
    finally:
        _pdh.PdhCloseQuery(query)
    return vram_mb, cpu_temp_c


def _read_dwm_refresh_hz() -> Optional[float]:
    if _dwmapi is None:
        return None
    ti = _DWM_TIMING_INFO()
    ti.cbSize = ctypes.sizeof(_DWM_TIMING_INFO)
    if _dwmapi.DwmGetCompositionTimingInfo(None, ctypes.byref(ti)) != 0:
        return None
    den = int(ti.rateRefresh.uiDenominator)
    num = int(ti.rateRefresh.uiNumerator)
    return round(num / den, 1) if den > 0 and num > 0 else None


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


def _sample_cpu_times() -> Optional[tuple[int, int, int]]:
    idle_ft, kernel_ft, user_ft = _FILETIME(), _FILETIME(), _FILETIME()
    if not _kernel32.GetSystemTimes(ctypes.byref(idle_ft), ctypes.byref(kernel_ft), ctypes.byref(user_ft)):
        return None
    return (
        (idle_ft.dwHighDateTime << 32) | idle_ft.dwLowDateTime,
        (kernel_ft.dwHighDateTime << 32) | kernel_ft.dwLowDateTime,
        (user_ft.dwHighDateTime << 32) | user_ft.dwLowDateTime,
    )


def find_top_background_ram_process(
    exclude_pids: Optional[set[int]] = None,
    *,
    force_refresh: bool = False,
) -> Optional[dict[str, object]]:
    """Encuentra el proceso en segundo plano que más RAM consume (con caché corta y PIDs denegados)."""
    global _top_proc_cache
    now = time.monotonic()
    ignored_pids = {os.getpid()}
    fg_pid = _get_foreground_pid()
    if fg_pid > 0:
        ignored_pids.add(fg_pid)
    if exclude_pids:
        ignored_pids.update(exclude_pids)
    cache_key = frozenset(ignored_pids)

    cached_ts, cached_key, cached_val = _top_proc_cache
    if not force_refresh and cached_ts > 0.0 and cached_key == cache_key and (now - cached_ts) < _TOP_PROC_CACHE_TTL_SEC:
        return dict(cached_val) if cached_val is not None else None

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
            low_name = exe_name.lower()
            if pid > 4 and pid not in ignored_pids and exe_name and low_name not in _CRITICAL_PROCESS_NAMES:
                pid_key = (pid, low_name)
                if _denied_pid_cache.get(pid_key, 0.0) <= now:
                    h_proc = _kernel32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION | _PROCESS_VM_READ, False, pid)
                    if not _is_valid_handle(h_proc):
                        h_proc = _kernel32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
                    if _is_valid_handle(h_proc):
                        try:
                            pmc = _PROCESS_MEMORY_COUNTERS_EX()
                            pmc.cb = ctypes.sizeof(_PROCESS_MEMORY_COUNTERS_EX)
                            if _psapi.GetProcessMemoryInfo(h_proc, ctypes.byref(pmc), pmc.cb):
                                ws = int(pmc.WorkingSetSize)
                                if ws > top_ws_bytes:
                                    top_ws_bytes = ws
                                    top_proc = {"name": exe_name, "pid": pid, "ram_mb": round(ws / _BYTES_PER_MB, 1)}
                        finally:
                            _kernel32.CloseHandle(h_proc)
                    else:
                        if len(_denied_pid_cache) >= _DENIED_PID_CACHE_MAX:
                            _denied_pid_cache.clear()
                        _denied_pid_cache[pid_key] = now + _DENIED_PID_CACHE_TTL_SEC

            if not _kernel32.Process32NextW(snap, ctypes.byref(entry)):
                break
    finally:
        _kernel32.CloseHandle(snap)

    _top_proc_cache = (now, cache_key, dict(top_proc) if top_proc is not None else None)
    return top_proc
