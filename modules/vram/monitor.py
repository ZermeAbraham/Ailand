"""Orquestador VramGuard (DXGI + ADLX + PDH + alertas térmicas en juego)."""

from __future__ import annotations

import time
from typing import Optional

from PySide6.QtCore import QObject, Qt, QTimer, Signal, Slot

from modules.vram.adlx_reader import _AdlxReader, _get_shared_adlx
from modules.vram.dxgi_reader import _DxgiVramReader
from modules.vram.pdh_reader import (
    _read_dwm_refresh_hz,
    _read_pdh_gpu_vram_and_cpu_temp,
    _sample_cpu_times,
    find_top_background_ram_process,
    read_system_ram,
)

ACTIVE_POLL_MS = 2500
IDLE_WATCH_POLL_MS = 12_000
LIVE_HUD_POLL_MS = 1500
DEFAULT_VRAM_ALERT_PERCENT = 90.0
DEFAULT_RAM_ALERT_PERCENT = 85.0
DEFAULT_CPU_ALERT_PERCENT = 95.0
DEFAULT_GPU_TEMP_ALERT_C = 85.0
DEFAULT_GPU_HOTSPOT_ALERT_C = 98.0
DEFAULT_CPU_TEMP_ALERT_C = 90.0
DEFAULT_ALERT_COOLDOWN_SEC = 15.0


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
        self._high_temp_streak = 0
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
            self._high_temp_streak = 0
            return

        if self._active or self._live_hud:
            self._ensure_backends()
            if self._adlx is not None:
                self._adlx.set_tracking(True)
        if self._prev_cpu_times is None:
            self._prev_cpu_times = _sample_cpu_times()
        self._poll_timer.setTimerType(ttype)
        if not self._poll_timer.isActive() or self._poll_timer.interval() != target_ms:
            self._poll_timer.start(target_ms)
        if immediate:
            QTimer.singleShot(180, self, self._on_poll_tick)

    @Slot(bool)
    def set_active(self, enabled: bool) -> None:
        enabled_bool = bool(enabled)
        if self._active == enabled_bool:
            return
        self._active = enabled_bool
        if not enabled_bool:
            self._last_alert_time = 0.0
            self._high_cpu_streak = 0
            self._high_temp_streak = 0
        self._sync_polling_state(immediate=enabled_bool)

    @Slot(bool)
    def set_idle_watch(self, enabled: bool) -> None:
        enabled_bool = bool(enabled)
        if self._idle_watch == enabled_bool:
            return
        self._idle_watch = enabled_bool
        self._sync_polling_state(immediate=False)

    @Slot(bool)
    def set_live_hud(self, enabled: bool) -> None:
        enabled_bool = bool(enabled)
        if self._live_hud == enabled_bool:
            return
        self._live_hud = enabled_bool
        self._sync_polling_state(immediate=enabled_bool)

    @Slot()
    def stop(self) -> None:
        self._active = False
        self._idle_watch = False
        self._live_hud = False
        self._last_alert_time = 0.0
        self._high_cpu_streak = 0
        self._high_temp_streak = 0
        self._poll_timer.stop()
        if self._adlx is not None:
            self._adlx.set_tracking(False)
            self._adlx = None
        if self._dxgi is not None:
            self._dxgi.close()
            self._dxgi = None

    def _compute_cpu_usage_fallback(self) -> Optional[float]:
        cur = _sample_cpu_times()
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
        return round(max(0.0, min(100.0, (1.0 - (d_idle / d_total)) * 100.0)), 1)

    def read_metrics(self) -> dict[str, object]:
        self._ensure_backends()
        if self._adlx is not None and (self._active or self._live_hud or self._idle_watch):
            self._adlx.set_tracking(True)
        assert self._dxgi is not None

        proc_vram_mb, budget_mb = self._dxgi.query_memory_info()
        total_vram_mb = self._dxgi.dedicated_mb
        ram = read_system_ram()
        adlx_data = self._adlx.read() if (self._adlx is not None and self._adlx.available) else {}
        adlx_vram = adlx_data.get("adlx_vram_mb")
        pdh_vram_mb, cpu_temp_c = _read_pdh_gpu_vram_and_cpu_temp(
            self._dxgi.adapter_luid_prefix if adlx_vram is None else "__skip__"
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
        vram_pct = float(metrics.get("vram_percent") or 0.0)
        ram_pct = float(metrics.get("ram_percent") or 0.0)
        gpu_temp = float(metrics["gpu_temp_c"]) if metrics.get("gpu_temp_c") is not None else None
        gpu_hot = float(metrics["gpu_hotspot_temp_c"]) if metrics.get("gpu_hotspot_temp_c") is not None else None
        cpu_temp = float(metrics["cpu_temp_c"]) if metrics.get("cpu_temp_c") is not None else None

        reasons: list[str] = []
        if gpu_hot is not None and gpu_hot >= self._gpu_hotspot_threshold:
            reasons.append(f"Hotspot GPU {gpu_hot:.0f}°C")
        elif gpu_temp is not None and gpu_temp >= self._gpu_temp_threshold:
            reasons.append(f"Temp GPU {gpu_temp:.0f}°C")
        if cpu_temp is not None and cpu_temp >= self._cpu_temp_threshold:
            reasons.append(f"Temp CPU {cpu_temp:.0f}°C")

        if not reasons:
            self._high_temp_streak = 0
            self._last_alert_time = 0.0
            return None

        critical_temp = bool(
            (gpu_temp is not None and gpu_temp >= self._gpu_temp_threshold + 6.0)
            or (gpu_hot is not None and gpu_hot >= self._gpu_hotspot_threshold + 6.0)
            or (cpu_temp is not None and cpu_temp >= self._cpu_temp_threshold + 5.0)
        )
        self._high_temp_streak += 1
        if self._high_temp_streak < 2 and not critical_temp:
            return None

        ts = time.monotonic() if now is None else now
        if self._last_alert_time > 0.0 and (ts - self._last_alert_time) < self._alert_cooldown_sec:
            return None

        self._last_alert_time = ts
        alert_payload: dict[str, object] = {
            "type": "thermal",
            "reasons": reasons,
            "percent": round(max(gpu_hot or 0.0, gpu_temp or 0.0, cpu_temp or 0.0), 1),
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
            "top_process": find_top_background_ram_process(),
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
        if self._active:
            self._evaluate_and_alert(metrics)
