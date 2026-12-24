"""Paquete modular VramGuard (lectores DXGI, ADLX, PDH y orquestador de alertas)."""

from modules.vram.adlx_reader import _AdlxReader, _get_shared_adlx, _shutdown_shared_adlx
from modules.vram.dxgi_reader import _DxgiVramReader
from modules.vram.monitor import (
    ACTIVE_POLL_MS,
    DEFAULT_ALERT_COOLDOWN_SEC,
    DEFAULT_CPU_ALERT_PERCENT,
    DEFAULT_CPU_TEMP_ALERT_C,
    DEFAULT_GPU_HOTSPOT_ALERT_C,
    DEFAULT_GPU_TEMP_ALERT_C,
    DEFAULT_RAM_ALERT_PERCENT,
    DEFAULT_VRAM_ALERT_PERCENT,
    IDLE_WATCH_POLL_MS,
    LIVE_HUD_POLL_MS,
    VramGuard,
)
from modules.vram.pdh_reader import (
    _read_dwm_refresh_hz,
    _read_pdh_gpu_vram_and_cpu_temp,
    find_top_background_ram_process,
    read_system_ram,
)

__all__ = [
    "ACTIVE_POLL_MS",
    "DEFAULT_ALERT_COOLDOWN_SEC",
    "DEFAULT_CPU_ALERT_PERCENT",
    "DEFAULT_CPU_TEMP_ALERT_C",
    "DEFAULT_GPU_HOTSPOT_ALERT_C",
    "DEFAULT_GPU_TEMP_ALERT_C",
    "DEFAULT_RAM_ALERT_PERCENT",
    "DEFAULT_VRAM_ALERT_PERCENT",
    "IDLE_WATCH_POLL_MS",
    "LIVE_HUD_POLL_MS",
    "VramGuard",
    "_AdlxReader",
    "_DxgiVramReader",
    "_get_shared_adlx",
    "_read_dwm_refresh_hz",
    "_read_pdh_gpu_vram_and_cpu_temp",
    "_shutdown_shared_adlx",
    "find_top_background_ram_process",
    "read_system_ram",
]
