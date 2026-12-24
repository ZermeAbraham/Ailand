"""Fachada compatible de VramGuard respaldada por modules/vram/."""

from __future__ import annotations

import logging
import signal
import sys
from typing import Optional

from PySide6.QtCore import QCoreApplication, QTimer

from modules.vram.adlx_reader import (
    _AdlxReader as _AdlxReader,
    _get_shared_adlx as _get_shared_adlx,
    _shutdown_shared_adlx as _shutdown_shared_adlx,
)
from modules.vram.dxgi_reader import _DxgiVramReader as _DxgiVramReader
from modules.vram.monitor import (
    ACTIVE_POLL_MS as ACTIVE_POLL_MS,
    DEFAULT_ALERT_COOLDOWN_SEC as DEFAULT_ALERT_COOLDOWN_SEC,
    DEFAULT_CPU_ALERT_PERCENT as DEFAULT_CPU_ALERT_PERCENT,
    DEFAULT_CPU_TEMP_ALERT_C as DEFAULT_CPU_TEMP_ALERT_C,
    DEFAULT_GPU_HOTSPOT_ALERT_C as DEFAULT_GPU_HOTSPOT_ALERT_C,
    DEFAULT_GPU_TEMP_ALERT_C as DEFAULT_GPU_TEMP_ALERT_C,
    DEFAULT_RAM_ALERT_PERCENT as DEFAULT_RAM_ALERT_PERCENT,
    DEFAULT_VRAM_ALERT_PERCENT as DEFAULT_VRAM_ALERT_PERCENT,
    IDLE_WATCH_POLL_MS as IDLE_WATCH_POLL_MS,
    LIVE_HUD_POLL_MS as LIVE_HUD_POLL_MS,
    VramGuard as VramGuard,
)
from modules.vram.pdh_reader import (
    _read_dwm_refresh_hz as _read_dwm_refresh_hz,
    _read_pdh_gpu_vram_and_cpu_temp as _read_pdh_gpu_vram_and_cpu_temp,
    find_top_background_ram_process as find_top_background_ram_process,
    read_system_ram as read_system_ram,
)


def _fmt_opt(value: object, suffix: str = "") -> str:
    return "N/D" if value is None else f"{value}{suffix}"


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
        print(f"Mayor RAM 2º pl. : {top_bg['name']} (PID {top_bg['pid']}) -> {top_bg['ram_mb']:.1f} MB")


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
    app = QCoreApplication(sys.argv)
    guard = VramGuard()

    def _on_alert(payload: dict) -> None:
        proc = payload.get("top_process")
        proc_txt = f"{proc['name']} (PID {proc['pid']}, {proc['ram_mb']} MB)" if proc else "ninguno"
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
        _print_dashboard(metrics, find_top_background_ram_process())
        print(
            f"Watchdog activo cada {guard.poll_interval_ms} ms "
            f"(alertas > {guard.vram_threshold:.0f}% VRAM o > {guard.ram_threshold:.0f}% RAM). "
            "Silencioso mientras todo esté estable. Ctrl+C para salir."
        )
        if "--once" in sys.argv:
            app.quit()

    QTimer.singleShot(400, _initial_report)
    sys.exit(app.exec())
