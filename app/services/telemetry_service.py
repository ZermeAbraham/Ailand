"""Telemetría ligera en vivo del proceso actual de Ailand y compactación de memoria."""

from __future__ import annotations

import ctypes
import gc
import os
import sys
import time
from ctypes import wintypes
from dataclasses import dataclass
from pathlib import Path


@dataclass
class ProcessMetrics:
    pid: int
    process_name: str
    ram_mb: float
    private_mb: float
    cpu_percent: float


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
    _fields_ = [("dwLowDateTime", wintypes.DWORD), ("dwHighDateTime", wintypes.DWORD)]


def _filetime_to_sec(ft: _FILETIME) -> float:
    ticks = (ft.dwHighDateTime << 32) | ft.dwLowDateTime
    return ticks / 10_000_000.0


class ProcessTelemetry:
    """Mide PID, memoria RAM (Working Set y Privada) y % CPU del propio proceso."""

    def __init__(self) -> None:
        self._pid = os.getpid()
        self._proc_name = Path(sys.executable).name
        self._cpus = max(1, os.cpu_count() or 1)
        self._last_wall = time.monotonic()
        self._last_cpu_s = self._read_cpu_seconds()

    def _read_cpu_seconds(self) -> float:
        try:
            ctypes.windll.kernel32.GetCurrentProcess.restype = wintypes.HANDLE
            handle = ctypes.windll.kernel32.GetCurrentProcess()
            creation, exit_t, kernel_t, user_t = _FILETIME(), _FILETIME(), _FILETIME(), _FILETIME()
            ok = ctypes.windll.kernel32.GetProcessTimes(
                wintypes.HANDLE(handle),
                ctypes.byref(creation),
                ctypes.byref(exit_t),
                ctypes.byref(kernel_t),
                ctypes.byref(user_t),
            )
            if ok:
                return _filetime_to_sec(kernel_t) + _filetime_to_sec(user_t)
        except Exception:
            pass
        return 0.0

    def sample(self) -> ProcessMetrics:
        ram_mb = 0.0
        priv_mb = 0.0
        try:
            ctypes.windll.kernel32.GetCurrentProcess.restype = wintypes.HANDLE
            handle = ctypes.windll.kernel32.GetCurrentProcess()
            pmc = _PROCESS_MEMORY_COUNTERS_EX()
            pmc.cb = ctypes.sizeof(_PROCESS_MEMORY_COUNTERS_EX)
            fn = getattr(ctypes.windll.kernel32, "K32GetProcessMemoryInfo", None)
            if fn is None:
                fn = ctypes.windll.psapi.GetProcessMemoryInfo
            if fn(wintypes.HANDLE(handle), ctypes.byref(pmc), pmc.cb):
                ram_mb = pmc.WorkingSetSize / (1024.0 * 1024.0)
                priv_mb = pmc.PrivateUsage / (1024.0 * 1024.0)
        except Exception:
            pass

        now_wall = time.monotonic()
        now_cpu = self._read_cpu_seconds()
        dt_wall = max(0.05, now_wall - self._last_wall)
        dt_cpu = max(0.0, now_cpu - self._last_cpu_s)
        cpu_pct = min(100.0, (dt_cpu / (dt_wall * self._cpus)) * 100.0)
        self._last_wall = now_wall
        self._last_cpu_s = now_cpu

        return ProcessMetrics(
            pid=self._pid,
            process_name=self._proc_name,
            ram_mb=round(ram_mb, 1),
            private_mb=round(priv_mb, 1),
            cpu_percent=round(cpu_pct, 2),
        )

    @staticmethod
    def trim_memory() -> None:
        """Recolecta basura Python, compacta el heap C/Win32 y libera páginas inactivas."""
        try:
            gc.collect()
            try:
                from PySide6.QtGui import QPixmapCache

                QPixmapCache.clear()
            except Exception:
                pass
            try:
                from app.icons import draw_icon_pixmap

                draw_icon_pixmap.cache_clear()
            except Exception:
                pass
            try:
                ctypes.CDLL("ucrtbase")._heapmin()
            except Exception:
                pass
            k32 = ctypes.windll.kernel32
            try:
                k32.GetProcessHeap.restype = wintypes.HANDLE
                k32.HeapCompact.argtypes = [wintypes.HANDLE, wintypes.DWORD]
                heap = k32.GetProcessHeap()
                if heap:
                    k32.HeapCompact(heap, 0)
            except Exception:
                pass
            k32.GetCurrentProcess.restype = wintypes.HANDLE
            handle = k32.GetCurrentProcess()
            fn = getattr(k32, "K32EmptyWorkingSet", None)
            if fn is None:
                fn = ctypes.windll.psapi.EmptyWorkingSet
            fn(wintypes.HANDLE(handle))
            try:
                k32.SetProcessWorkingSetSize.argtypes = [
                    wintypes.HANDLE,
                    ctypes.c_size_t,
                    ctypes.c_size_t,
                ]
                k32.SetProcessWorkingSetSize.restype = wintypes.BOOL
                k32.SetProcessWorkingSetSize(
                    wintypes.HANDLE(handle),
                    ctypes.c_size_t(-1),
                    ctypes.c_size_t(-1),
                )
            except Exception:
                pass
        except Exception:
            pass

    @staticmethod
    def powershell_measure_command() -> str:
        return (
            "Get-CimInstance Win32_Process | "
            "Where-Object { $_.CommandLine -like '*main.py*' } | "
            "ForEach-Object { Get-Process -Id $_.ProcessId | "
            "Select-Object Id, ProcessName, @{N='RAM_MB';E={[math]::Round($_.WorkingSet64/1MB,1)}}, "
            "@{N='Priv_MB';E={[math]::Round($_.PrivateMemorySize64/1MB,1)}}, CPU }"
        )
