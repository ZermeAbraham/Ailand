"""Píldora discreta de alerta térmica en juego (ResourceAlertWidget)."""

from __future__ import annotations

from typing import Callable, Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from app.icons import get_icon
from app.themes import SEMANTIC_HIGH, ThemeSpec
from app.ui.design_widgets import ElidedLabel
from app.ui.gamer_hub.widgets import _fmt_opt


class ResourceAlertWidget(QWidget):
    """Píldora discreta (504x110) OLED Obsidian para avisos térmicos en juego."""

    def __init__(
        self,
        on_kill_process: Callable[[], None],
        on_dismiss: Callable[[], None],
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._on_kill_process = on_kill_process
        self._on_dismiss = on_dismiss
        self._theme: Optional[ThemeSpec] = None
        self._payload: dict = {}

        root = QVBoxLayout(self)
        root.setContentsMargins(14, 10, 14, 10)
        root.setSpacing(8)

        top_row = QHBoxLayout()
        top_row.setSpacing(8)
        self.metric_badge = QLabel("ALERTA", self)

        text_col = QVBoxLayout()
        text_col.setSpacing(1)
        self.proc_lbl = ElidedLabel("Proceso en segundo plano", Qt.TextElideMode.ElideRight, self)
        self.proc_lbl.setStyleSheet("font-size: 13px; font-weight: 600; color: #F5F5F7; background: transparent;")
        self.detail_lbl = QLabel("Toca Cerrar o [A] para liberar memoria", self)
        self.detail_lbl.setStyleSheet("font-size: 11px; color: rgba(255,255,255,122); background: transparent;")
        text_col.addWidget(self.proc_lbl)
        text_col.addWidget(self.detail_lbl)

        self.btn_close_proc = QPushButton("Cerrar [A]", self)
        self.btn_close_proc.setFixedHeight(26)
        self.btn_close_proc.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_close_proc.clicked.connect(self._on_kill_process)

        self.btn_dismiss = QPushButton(self)
        self.btn_dismiss.setObjectName("GhostBtn")
        self.btn_dismiss.setFixedSize(24, 24)
        self.btn_dismiss.setStyleSheet("border-radius: 12px; padding: 0px;")
        self.btn_dismiss.setIcon(get_icon("close", 12, "#C8CDD8"))
        self.btn_dismiss.setToolTip("Descartar alerta [B]")
        self.btn_dismiss.clicked.connect(self._on_dismiss)

        top_row.addWidget(self.metric_badge)
        top_row.addLayout(text_col, 1)
        top_row.addWidget(self.btn_close_proc)
        top_row.addWidget(self.btn_dismiss)
        root.addLayout(top_row)

        chips_row = QHBoxLayout()
        chips_row.setSpacing(6)
        self.chip_cpu = QLabel("CPU --%", self)
        self.chip_gpu = QLabel("GPU --%", self)
        self.chip_vram = QLabel("VRAM --%", self)
        self.chip_ram = QLabel("RAM --%", self)
        self.chip_fps = QLabel("-- FPS", self)
        for ch in (self.chip_cpu, self.chip_gpu, self.chip_vram, self.chip_ram, self.chip_fps):
            ch.setAlignment(Qt.AlignmentFlag.AlignCenter)
            chips_row.addWidget(ch, 1)
        root.addLayout(chips_row)

    def set_alert(self, payload: dict) -> None:
        self._payload = dict(payload or {})
        reasons = payload.get("reasons")
        if isinstance(reasons, list) and reasons:
            badge_txt = " · ".join(str(r) for r in reasons[:2])
        else:
            atype = str(payload.get("type") or "thermal")
            if atype == "thermal":
                g_t = payload.get("gpu_temp_c")
                c_t = payload.get("cpu_temp_c")
                badge_txt = f"Temp GPU {_fmt_opt(g_t, '°C')} · CPU {_fmt_opt(c_t, '°C')}" if c_t is not None else f"Temp GPU {_fmt_opt(g_t, '°C')}"
            else:
                badge_txt = f"VRAM {float(payload.get('vram_percent') or 0.0):.0f}% · RAM {float(payload.get('ram_percent') or 0.0):.0f}%"
        self.metric_badge.setText(badge_txt)

        cpu_p, cpu_t = payload.get("cpu_usage_percent"), payload.get("cpu_temp_c")
        gpu_p, gpu_t = payload.get("gpu_usage_percent"), payload.get("gpu_temp_c")
        vram_p, ram_p = float(payload.get("vram_percent") or 0.0), float(payload.get("ram_percent") or 0.0)
        fps, hz = payload.get("fps"), payload.get("refresh_rate_hz")

        self.chip_cpu.setText(f"CPU {_fmt_opt(cpu_p, '%')} · {_fmt_opt(cpu_t, '°')}" if cpu_t is not None else f"CPU {_fmt_opt(cpu_p, '%')}")
        self.chip_gpu.setText(f"GPU {_fmt_opt(gpu_p, '%')} · {_fmt_opt(gpu_t, '°')}")
        self.chip_vram.setText(f"VRAM {vram_p:.0f}%")
        self.chip_ram.setText(f"RAM {ram_p:.0f}%")
        self.chip_fps.setText(f"{float(fps):.0f} FPS" if fps is not None else (f"{float(hz):.0f} Hz" if hz is not None else "-- FPS"))

        top = payload.get("top_process")
        if isinstance(top, dict) and top.get("name"):
            self.proc_lbl.setText(f"{str(top.get('name'))} ({float(top.get('ram_mb') or 0.0):,.0f} MB)")
            self.detail_lbl.setText("Mayor consumo en segundo plano · Cerrar [A]")
            self.btn_close_proc.setEnabled(True)
            self.btn_close_proc.setVisible(True)
        else:
            self.proc_lbl.setText("Temperatura elevada detectada")
            self.detail_lbl.setText("Revisa ventilación o limita FPS [B]")
            self.btn_close_proc.setEnabled(False)
            self.btn_close_proc.setVisible(False)

    def set_status(self, message: str) -> None:
        self.detail_lbl.setText(message)
        self.btn_close_proc.setEnabled(False)

    def apply_theme(self, theme: ThemeSpec) -> None:
        self._theme = theme
        self.metric_badge.setStyleSheet(
            f"background-color: rgba(229, 115, 115, 36); color: {SEMANTIC_HIGH}; "
            "border: none; border-radius: 9px; padding: 3px 9px; font-weight: 700; font-size: 11px;"
        )
        self.btn_close_proc.setStyleSheet(
            "QPushButton { background-color: #FFFFFF; color: #0A0A0D; "
            "border: none; border-radius: 13px; padding: 3px 12px; font-weight: 700; font-size: 11px; }"
            "QPushButton:hover { background-color: #E5E7EE; }"
        )
        chip_css = (
            "background-color: #141418; color: rgba(255,255,255,190); "
            "border: none; border-radius: 8px; padding: 4px 4px; font-size: 11px; font-weight: 600;"
        )
        for ch in (self.chip_cpu, self.chip_gpu, self.chip_vram, self.chip_ram, self.chip_fps):
            ch.setStyleSheet(chip_css)
