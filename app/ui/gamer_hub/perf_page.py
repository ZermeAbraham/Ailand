"""Pestaña Rendimiento del Gamer Hub."""

from __future__ import annotations

from typing import Callable, Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from app.icons import get_icon
from app.themes import SEMANTIC_HIGH, SEMANTIC_LOW, SEMANTIC_MEDIUM, SEMANTIC_PROGRESS
from app.ui.design_widgets import make_h_divider, make_v_divider
from app.ui.gamer_hub.widgets import (
    _FLAT_SECTION_QSS,
    _THERMAL_CARD_QSS,
    _apply_cached_style,
    _fmt_opt,
)


class PerfPage(QWidget):
    """Telemetría CPU/GPU/VRAM/RAM/FPS/Hz y controles de Overlay/Playnite."""

    def __init__(
        self,
        on_open_playnite: Callable[[], None],
        on_toggle_perf_overlay: Optional[Callable[[], None]] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._on_open_playnite = on_open_playnite
        self._on_toggle_perf_overlay = on_toggle_perf_overlay
        self._last_thermo_col: Optional[str] = None

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 2, 0, 0)
        outer.setSpacing(8)

        self.perf_scroll = QScrollArea(self)
        self.perf_scroll.setWidgetResizable(True)
        self.perf_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        sc_body = QWidget(self.perf_scroll)
        sc_body.setStyleSheet("background: transparent;")
        vl = QVBoxLayout(sc_body)
        vl.setContentsMargins(0, 0, 4, 2)
        vl.setSpacing(8)

        thermals_row = QHBoxLayout()
        thermals_row.setSpacing(10)
        self._temp_badges: dict[str, QLabel] = {}
        self._temp_status_lbls: dict[str, QLabel] = {}
        self._temp_detail_lbls: dict[str, QLabel] = {}
        self._temp_cards: dict[str, QFrame] = {}
        self.gpu_thermo_icon: Optional[QLabel] = None

        for key, hdr_txt, sub_init in (
            ("gpu", "TÉRMICA GPU", "Hotspot --°C · --W"),
            ("cpu", "CPU Y MEMORIA", "RAM --%"),
        ):
            tcard = QFrame(sc_body)
            tcard.setObjectName("Card")
            tcard.setStyleSheet(_THERMAL_CARD_QSS)
            tcl = QVBoxLayout(tcard)
            tcl.setContentsMargins(6, 6, 6, 6)
            tcl.setSpacing(4)

            top_t = QHBoxLayout()
            hlbl = QLabel(hdr_txt, tcard)
            hlbl.setStyleSheet("color: rgba(255,255,255,120); font-size: 10px; font-weight: 700; letter-spacing: 0.6px; background: transparent;")
            st_lbl = QLabel("● Óptima" if key == "gpu" else "Normal", tcard)
            st_lbl.setStyleSheet(
                f"background: rgba(111, 207, 151, 24); color: {SEMANTIC_LOW}; "
                "border: none; border-radius: 9px; padding: 2px 8px; font-weight: 600; font-size: 10px;"
            )
            top_t.addWidget(hlbl)
            top_t.addStretch()
            top_t.addWidget(st_lbl)
            tcl.addLayout(top_t)

            big_lbl = QLabel("--°C" if key == "gpu" else "Carga --%", tcard)
            big_lbl.setStyleSheet("font-size: 26px; font-weight: 600; color: #F5F5F7; background: transparent;")
            if key == "gpu":
                val_row = QHBoxLayout()
                val_row.setSpacing(7)
                self.gpu_thermo_icon = QLabel(tcard)
                self.gpu_thermo_icon.setFixedSize(16, 16)
                self.gpu_thermo_icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
                self.gpu_thermo_icon.setPixmap(get_icon("thermometer", 15, SEMANTIC_LOW).pixmap(15, 15))
                val_row.addWidget(self.gpu_thermo_icon)
                val_row.addWidget(big_lbl)
                val_row.addStretch()
                tcl.addLayout(val_row)
            else:
                tcl.addWidget(big_lbl)
            det_lbl = QLabel(sub_init, tcard)
            det_lbl.setStyleSheet("color: rgba(255,255,255,118); font-size: 11px; background: transparent;")
            tcl.addWidget(det_lbl)

            self._temp_cards[key] = tcard
            self._temp_badges[key] = big_lbl
            self._temp_status_lbls[key] = st_lbl
            self._temp_detail_lbls[key] = det_lbl
            if key == "cpu":
                thermals_row.addWidget(make_v_divider(sc_body, margin_y=8))
            thermals_row.addWidget(tcard, 1)

        vl.addLayout(thermals_row)
        vl.addWidget(make_h_divider(sc_body, margin_x=4))

        mem_card = QFrame(sc_body)
        mem_card.setStyleSheet(_FLAT_SECTION_QSS)
        ml = QVBoxLayout(mem_card)
        ml.setContentsMargins(6, 6, 6, 6)
        ml.setSpacing(8)

        self._metric_rows: dict[str, tuple[QLabel, QProgressBar, QLabel]] = {}
        for key, title in (("gpu", "Uso GPU"), ("cpu", "Uso CPU"), ("vram", "VRAM"), ("ram", "RAM")):
            row_l = QVBoxLayout()
            row_l.setSpacing(3)
            hdr_r = QHBoxLayout()
            lbl = QLabel(title, mem_card)
            lbl.setStyleSheet("color: rgba(255,255,255,180); font-size: 12px; background: transparent;")
            val = QLabel("0%", mem_card)
            val.setStyleSheet("color: #F5F5F7; font-size: 12px; font-weight: 600; background: transparent;")
            hdr_r.addWidget(lbl)
            hdr_r.addStretch()
            hdr_r.addWidget(val)
            bar = QProgressBar(mem_card)
            bar.setRange(0, 100)
            bar.setValue(0)
            bar.setTextVisible(False)
            bar.setFixedHeight(4)
            bar.setStyleSheet(
                "QProgressBar { background: rgba(255,255,255,22); border: none; border-radius: 2px; }"
                f"QProgressBar::chunk {{ background: {SEMANTIC_PROGRESS}; border-radius: 2px; }}"
            )
            row_l.addLayout(hdr_r)
            row_l.addWidget(bar)
            ml.addLayout(row_l)
            self._metric_rows[key] = (lbl, bar, val)

        vl.addWidget(mem_card)
        vl.addStretch()
        self.perf_scroll.setWidget(sc_body)
        outer.addWidget(self.perf_scroll, 1)
        outer.addWidget(make_h_divider(self, margin_x=2))

        footer_card = QFrame(self)
        footer_card.setStyleSheet(_FLAT_SECTION_QSS)
        fl = QHBoxLayout(footer_card)
        fl.setContentsMargins(6, 6, 4, 4)
        fl.setSpacing(8)

        stat_col = QVBoxLayout()
        stat_col.setSpacing(1)
        self.perf_fps_lbl = QLabel("-- FPS • -- Hz", footer_card)
        self.perf_fps_lbl.setStyleSheet("font-size: 14px; font-weight: 700; color: #F5F5F7; background: transparent;")
        self.perf_footer_lbl = QLabel("GPU • Clocks & Energía", footer_card)
        self.perf_footer_lbl.setStyleSheet("color: rgba(255,255,255,118); font-size: 11px; background: transparent;")
        stat_col.addWidget(self.perf_fps_lbl)
        stat_col.addWidget(self.perf_footer_lbl)

        self.btn_perf_overlay = QPushButton("Overlay (Ctrl+Alt+O)", footer_card)
        self.btn_perf_overlay.setCheckable(True)
        self.btn_perf_overlay.setFixedHeight(28)
        self.btn_perf_overlay.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.btn_perf_overlay.setCursor(Qt.CursorShape.PointingHandCursor)
        if self._on_toggle_perf_overlay is not None:
            self.btn_perf_overlay.clicked.connect(self._on_toggle_perf_overlay)
        else:
            self.btn_perf_overlay.setVisible(False)

        self.btn_playnite = QPushButton("Playnite", footer_card)
        self.btn_playnite.setFixedHeight(28)
        self.btn_playnite.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.btn_playnite.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_playnite.clicked.connect(self._on_open_playnite)

        fl.addLayout(stat_col, 1)
        fl.addWidget(self.btn_perf_overlay)
        fl.addWidget(self.btn_playnite)
        outer.addWidget(footer_card)

    def nav_entries(self) -> list[tuple[QPushButton, Callable[[], None]]]:
        nav: list[tuple[QPushButton, Callable[[], None]]] = []
        if self._on_toggle_perf_overlay is not None:
            nav.append((self.btn_perf_overlay, self._on_toggle_perf_overlay))
        nav.append((self.btn_playnite, self._on_open_playnite))
        return nav

    def set_perf_overlay_active(self, active: bool) -> None:
        is_on = bool(active)
        self.btn_perf_overlay.setChecked(is_on)
        self.btn_perf_overlay.setText("Overlay ON (Ctrl+Alt+O)" if is_on else "Overlay (Ctrl+Alt+O)")

    def update_metrics(self, m: dict) -> None:
        cpu_p = float(m.get("cpu_usage_percent") or 0.0)
        cpu_t = m.get("cpu_temp_c")
        gpu_p = float(m.get("gpu_usage_percent") or 0.0)
        gpu_t = m.get("gpu_temp_c")
        gpu_hot = m.get("gpu_hotspot_temp_c")
        vram_p = float(m.get("vram_percent") or 0.0)
        ram_p = float(m.get("ram_percent") or 0.0)
        vram_used = m.get("vram_used_mb")
        vram_tot = m.get("vram_total_mb")
        ram_used = m.get("ram_used_mb")
        ram_tot = m.get("ram_total_mb")
        fan_rpm = m.get("gpu_fan_rpm")
        gpu_clk = m.get("gpu_clock_mhz")
        pwr = m.get("gpu_power_w")

        vram_txt = (
            f"{float(vram_used) / 1024.0:.1f} / {float(vram_tot) / 1024.0:.0f} GB ({vram_p:.0f}%)"
            if isinstance(vram_used, (int, float)) and isinstance(vram_tot, (int, float)) and float(vram_tot) > 0
            else f"{vram_p:.0f}%"
        )
        ram_txt = (
            f"{float(ram_used) / 1024.0:.1f} / {float(ram_tot) / 1024.0:.0f} GB ({ram_p:.0f}%)"
            if isinstance(ram_used, (int, float)) and isinstance(ram_tot, (int, float)) and float(ram_tot) > 0
            else f"{ram_p:.0f}%"
        )
        for key, (pct, txt) in {
            "cpu": (cpu_p, f"{cpu_p:.0f}%"),
            "gpu": (gpu_p, f"{gpu_p:.0f}%"),
            "vram": (vram_p, vram_txt),
            "ram": (ram_p, ram_txt),
        }.items():
            _lbl, bar, val = self._metric_rows[key]
            clamped = max(0, min(100, int(round(pct))))
            if bar.value() != clamped:
                bar.setValue(clamped)
            if val.text() != txt:
                val.setText(txt)
            bar_col = SEMANTIC_HIGH if pct >= 95 else (SEMANTIC_MEDIUM if pct >= 78 else ("#E5E7EE" if key in ("gpu", "cpu") else SEMANTIC_PROGRESS))
            _apply_cached_style(
                bar,
                bar_col,
                "QProgressBar { background: rgba(255,255,255,22); border: none; border-radius: 2px; }"
                f"QProgressBar::chunk {{ background: {bar_col}; border-radius: 2px; }}",
            )

        def _update_thermal_card(key: str, temp_val: object, warn_t: float, crit_t: float, detail_txt: str) -> None:
            big = self._temp_badges.get(key)
            st = self._temp_status_lbls.get(key)
            det = self._temp_detail_lbls.get(key)
            card = self._temp_cards.get(key)
            if det is not None and det.text() != detail_txt:
                det.setText(detail_txt)
            if card is not None:
                _apply_cached_style(card, "thermal_card_neutral", _THERMAL_CARD_QSS)
            if temp_val is None:
                if big is not None:
                    if big.text() != "N/D °C":
                        big.setText("N/D °C")
                    _apply_cached_style(big, "temp_none", "font-size: 24px; font-weight: 600; color: rgba(255,255,255,148); background: transparent;")
                if st is not None:
                    if st.text() != "Sin sensor":
                        st.setText("Sin sensor")
                    _apply_cached_style(
                        st,
                        "badge_none",
                        "background: rgba(255,255,255,14); color: rgba(255,255,255,148); "
                        "border: none; border-radius: 9px; padding: 2px 8px; font-weight: 600; font-size: 10px;",
                    )
                return
            tf = float(temp_val)
            if tf >= crit_t:
                tier_key, dot_fg, num_fg, st_txt, bg_badge = "crit", SEMANTIC_HIGH, "#FDE8E8", "● ALTA", "rgba(229,115,115,32)"
            elif tf >= warn_t:
                tier_key, dot_fg, num_fg, st_txt, bg_badge = "warn", SEMANTIC_MEDIUM, "#FBF0DC", "● Cálida", "rgba(234,179,101,32)"
            else:
                tier_key, dot_fg, num_fg, st_txt, bg_badge = "ok", SEMANTIC_LOW, "#DCEFE3", "● Óptima", "rgba(111,207,151,26)"
            if big is not None:
                big_txt = f"{tf:.0f}°C"
                if big.text() != big_txt:
                    big.setText(big_txt)
                _apply_cached_style(big, f"temp_{tier_key}", f"font-size: 26px; font-weight: 600; color: {num_fg}; background: transparent;")
            if st is not None:
                if st.text() != st_txt:
                    st.setText(st_txt)
                _apply_cached_style(
                    st,
                    f"badge_{tier_key}",
                    f"background: {bg_badge}; color: {dot_fg}; "
                    "border: none; border-radius: 9px; padding: 2px 8px; font-weight: 600; font-size: 10px;",
                )

        gpu_parts = [f"Hotspot {_fmt_opt(gpu_hot, '°C')}"]
        if pwr is not None:
            gpu_parts.append(f"{float(pwr):.0f}W")
        if fan_rpm is not None:
            gpu_parts.append(f"{int(fan_rpm)} RPM")
        _update_thermal_card("gpu", gpu_t, 72.0, 85.0, " · ".join(gpu_parts))
        if self.gpu_thermo_icon is not None:
            th_col = "#9E9EA8" if gpu_t is None else (SEMANTIC_HIGH if float(gpu_t) >= 85.0 else (SEMANTIC_MEDIUM if float(gpu_t) >= 72.0 else SEMANTIC_LOW))
            if th_col != self._last_thermo_col:
                self._last_thermo_col = th_col
                self.gpu_thermo_icon.setPixmap(get_icon("thermometer", 15, th_col).pixmap(15, 15))

        if cpu_t is None:
            cpu_big, cpu_st, cpu_det, cpu_card = (
                self._temp_badges.get("cpu"),
                self._temp_status_lbls.get("cpu"),
                self._temp_detail_lbls.get("cpu"),
                self._temp_cards.get("cpu"),
            )
            if cpu_card is not None:
                _apply_cached_style(cpu_card, "thermal_card_neutral", _THERMAL_CARD_QSS)
            if cpu_big is not None:
                cpu_big_txt = f"Carga {cpu_p:.0f}%"
                if cpu_big.text() != cpu_big_txt:
                    cpu_big.setText(cpu_big_txt)
                _apply_cached_style(cpu_big, "cpu_load", "font-size: 26px; font-weight: 600; color: #F5F5F7; background: transparent;")
            if cpu_det is not None:
                cpu_det_txt = f"RAM {ram_txt}"
                if cpu_det.text() != cpu_det_txt:
                    cpu_det.setText(cpu_det_txt)
            if cpu_st is not None:
                if cpu_p >= 85.0:
                    if cpu_st.text() != "● Alta":
                        cpu_st.setText("● Alta")
                    _apply_cached_style(
                        cpu_st,
                        "cpu_badge_high",
                        f"background: rgba(229,115,115,32); color: {SEMANTIC_HIGH}; "
                        "border: none; border-radius: 9px; padding: 2px 8px; font-weight: 600; font-size: 10px;",
                    )
                else:
                    if cpu_st.text() != "Normal":
                        cpu_st.setText("Normal")
                    _apply_cached_style(
                        cpu_st,
                        "cpu_badge_normal",
                        "background: rgba(255,255,255,14); color: rgba(255,255,255,172); "
                        "border: none; border-radius: 9px; padding: 2px 8px; font-weight: 600; font-size: 10px;",
                    )
        else:
            _update_thermal_card("cpu", cpu_t, 75.0, 90.0, f"Carga {cpu_p:.0f}% • RAM {ram_txt}")

        fps = m.get("fps")
        hz = m.get("refresh_rate_hz")
        self.perf_fps_lbl.setText(
            f"{f'{float(fps):.0f} FPS' if fps is not None else '-- FPS'} • {f'{float(hz):.0f} Hz' if hz is not None else '-- Hz'}"
        )
        gname = str(m.get("gpu_name") or "GPU")
        clk_s = f" • {int(gpu_clk)} MHz" if gpu_clk is not None else ""
        pwr_s = f" • {float(pwr):.0f}W" if pwr is not None else ""
        self.perf_footer_lbl.setText(f"{gname[:26]}{clk_s}{pwr_s}")
