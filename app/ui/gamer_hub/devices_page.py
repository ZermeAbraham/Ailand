"""Pestaña Dispositivos (controles y Bluetooth) del Gamer Hub."""

from __future__ import annotations

from typing import Callable, Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QScrollArea, QVBoxLayout, QWidget

from app.icons import draw_battery_pixmap, get_icon
from app.ui.design_widgets import ElidedLabel, make_h_divider, make_hairline_sep, make_v_divider
from app.ui.gamer_hub.widgets import _FLAT_SECTION_QSS, _clear_layout_widgets


class DevicesPage(QWidget):
    """Lista de controles y periféricos Bluetooth con nivel de batería."""

    def __init__(
        self,
        on_close: Callable[[], None],
        on_open_desktop_hub: Optional[Callable[[], None]] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._on_close = on_close
        self._on_open_desktop_hub = on_open_desktop_hub
        self._last_batteries: dict = {}

        vl = QVBoxLayout(self)
        vl.setContentsMargins(0, 2, 0, 0)
        vl.setSpacing(8)

        sum_card = QFrame(self)
        sum_card.setStyleSheet(_FLAT_SECTION_QSS)
        sl = QHBoxLayout(sum_card)
        sl.setContentsMargins(6, 5, 6, 5)
        sl.setSpacing(10)

        gp_ico = QLabel(sum_card)
        gp_ico.setPixmap(get_icon("gamepad", 15, "#C8CDD8").pixmap(15, 15))
        self.ctrl_name_lbl = QLabel("Control: Sin detectar", sum_card)
        self.ctrl_name_lbl.setStyleSheet("color: #F5F5F7; font-size: 12px; font-weight: 600; background: transparent;")
        self.ctrl_pct_lbl = QLabel("--%", sum_card)
        self.ctrl_pct_lbl.setStyleSheet("color: #F5F5F7; font-size: 12px; font-weight: 600; background: transparent;")
        self.ctrl_bat_ico = QLabel(sum_card)
        self.ctrl_bat_ico.setPixmap(draw_battery_pixmap(None, "#C8CDD8"))

        sep_dot = QLabel("•", sum_card)
        sep_dot.setStyleSheet("color: rgba(255,255,255,80); background: transparent;")

        bt_ico = QLabel(sum_card)
        bt_ico.setPixmap(get_icon("bluetooth", 13, "#9BA2B2").pixmap(13, 13))
        self.bt_count_lbl = QLabel("0 BT", sum_card)
        self.bt_count_lbl.setStyleSheet("color: rgba(255,255,255,148); font-size: 11px; font-weight: 600; background: transparent;")

        hp_ico = QLabel(sum_card)
        hp_ico.setPixmap(get_icon("headphones", 14, "#C8CDD8").pixmap(14, 14))
        self.audio_name_lbl = QLabel("Bluetooth: Ninguno", sum_card)
        self.audio_name_lbl.setStyleSheet("color: #F5F5F7; font-size: 12px; font-weight: 600; background: transparent;")
        self.audio_pct_lbl = QLabel("--%", sum_card)
        self.audio_pct_lbl.setStyleSheet("color: rgba(255,255,255,180); font-size: 12px; font-weight: 600; background: transparent;")
        self.audio_bat_ico = QLabel(sum_card)
        self.audio_bat_ico.setPixmap(draw_battery_pixmap(None, "#C8CDD8"))

        for w, stretch in (
            (gp_ico, 0), (self.ctrl_name_lbl, 1), (self.ctrl_pct_lbl, 0), (self.ctrl_bat_ico, 0),
            (sep_dot, 0), (bt_ico, 0), (self.bt_count_lbl, 0),
        ):
            sl.addWidget(w, stretch)
        sl.addSpacing(4)
        for w, stretch in ((hp_ico, 0), (self.audio_name_lbl, 1), (self.audio_pct_lbl, 0), (self.audio_bat_ico, 0)):
            sl.addWidget(w, stretch)
        vl.addWidget(sum_card)
        vl.addWidget(make_h_divider(self, margin_x=2))

        cols = QHBoxLayout()
        cols.setSpacing(10)

        ctrl_card = QFrame(self)
        ctrl_card.setStyleSheet(_FLAT_SECTION_QSS)
        ccl = QVBoxLayout(ctrl_card)
        ccl.setContentsMargins(6, 6, 6, 6)
        ccl.setSpacing(6)
        c_hdr = QLabel("Controles conectados", ctrl_card)
        c_hdr.setStyleSheet("font-size: 13px; font-weight: 600; color: #F5F5F7; background: transparent;")
        ccl.addWidget(c_hdr)
        ctrl_scroll = QScrollArea(ctrl_card)
        ctrl_scroll.setWidgetResizable(True)
        ctrl_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._ctrl_scroll: Optional[QScrollArea] = ctrl_scroll
        self._ctrl_list_container = QWidget(ctrl_scroll)
        self._ctrl_list_container.setStyleSheet("background: transparent;")
        self._ctrl_list_lay = QVBoxLayout(self._ctrl_list_container)
        self._ctrl_list_lay.setContentsMargins(0, 0, 2, 0)
        self._ctrl_list_lay.setSpacing(0)
        self._ctrl_list_lay.addStretch()
        ctrl_scroll.setWidget(self._ctrl_list_container)
        ccl.addWidget(ctrl_scroll, 1)
        cols.addWidget(ctrl_card, 1)
        cols.addWidget(make_v_divider(self, margin_y=6))

        bt_card = QFrame(self)
        bt_card.setStyleSheet(_FLAT_SECTION_QSS)
        bcl = QVBoxLayout(bt_card)
        bcl.setContentsMargins(6, 6, 6, 6)
        bcl.setSpacing(6)
        b_hdr = QLabel("Dispositivos Bluetooth", bt_card)
        b_hdr.setStyleSheet("font-size: 13px; font-weight: 600; color: #F5F5F7; background: transparent;")
        bcl.addWidget(b_hdr)
        bt_scroll = QScrollArea(bt_card)
        bt_scroll.setWidgetResizable(True)
        bt_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._bt_scroll: Optional[QScrollArea] = bt_scroll
        self._bt_list_container = QWidget(bt_scroll)
        self._bt_list_container.setStyleSheet("background: transparent;")
        self._bt_list_lay = QVBoxLayout(self._bt_list_container)
        self._bt_list_lay.setContentsMargins(0, 0, 2, 0)
        self._bt_list_lay.setSpacing(0)
        self._bt_list_lay.addStretch()
        bt_scroll.setWidget(self._bt_list_container)
        bcl.addWidget(bt_scroll, 1)
        cols.addWidget(bt_card, 1)

        vl.addLayout(cols, 1)
        vl.addWidget(make_h_divider(self, margin_x=2))

        act_row = QHBoxLayout()
        act_row.setSpacing(10)
        self.btn_dev_desktop = QPushButton("Pasar a Modo Escritorio", self)
        self.btn_dev_desktop.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.btn_dev_desktop.setFixedHeight(32)
        self.btn_dev_desktop.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_dev_desktop.clicked.connect(
            self._on_open_desktop_hub if self._on_open_desktop_hub is not None else self._on_close
        )
        self.btn_dev_close = QPushButton("Cerrar HUD", self)
        self.btn_dev_close.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.btn_dev_close.setFixedHeight(32)
        self.btn_dev_close.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_dev_close.clicked.connect(self._on_close)
        act_row.addWidget(self.btn_dev_desktop, 1)
        act_row.addWidget(self.btn_dev_close)
        vl.addLayout(act_row)

        self._render_devices_lists({})

    def nav_entries(self) -> list[tuple[QPushButton, Callable[[], None]]]:
        return [
            (self.btn_dev_desktop, self._on_open_desktop_hub if self._on_open_desktop_hub is not None else self._on_close),
            (self.btn_dev_close, self._on_close),
        ]

    def _make_device_row(
        self, parent: QWidget, icon_name: str, title: str, subtitle: str, badge_text: str, percent: Optional[int]
    ) -> QFrame:
        row = QFrame(parent)
        row.setObjectName("FlatRow")
        rl = QHBoxLayout(row)
        rl.setContentsMargins(6, 7, 6, 7)
        rl.setSpacing(10)

        ico = QLabel(row)
        ico.setFixedSize(20, 20)
        ico.setAlignment(Qt.AlignmentFlag.AlignCenter)
        ico.setPixmap(get_icon(icon_name, 16, "#BFC5D2").pixmap(16, 16))
        rl.addWidget(ico)

        txt_col = QVBoxLayout()
        txt_col.setSpacing(1)
        t_lbl = ElidedLabel(title, Qt.TextElideMode.ElideRight, row)
        t_lbl.setStyleSheet("color: #F5F5F7; font-size: 12px; font-weight: 600; background: transparent;")
        s_lbl = QLabel(subtitle, row)
        s_lbl.setStyleSheet("color: rgba(255,255,255,112); font-size: 11px; background: transparent;")
        txt_col.addWidget(t_lbl)
        txt_col.addWidget(s_lbl)
        rl.addLayout(txt_col, 1)

        b_lbl = QLabel(badge_text, row)
        b_lbl.setStyleSheet("color: #F5F5F7; font-size: 12px; font-weight: 600; background: transparent;")
        rl.addWidget(b_lbl)
        if percent is not None:
            bat = QLabel(row)
            bat.setPixmap(draw_battery_pixmap(percent, "#F5F5F7"))
            rl.addWidget(bat)
        return row

    def _render_devices_lists(self, payload: dict) -> None:
        _clear_layout_widgets(self._ctrl_list_lay, keep_trailing_stretch=True)
        _clear_layout_widgets(self._bt_list_lay, keep_trailing_stretch=True)

        ctrls = payload.get("controllers") if isinstance(payload, dict) else None
        if not isinstance(ctrls, list) or not ctrls:
            ctrl_single = payload.get("controller") if isinstance(payload, dict) else None
            ctrls = [ctrl_single] if isinstance(ctrl_single, dict) else []

        if not ctrls:
            empty_c = QLabel("Ningún control conectado", self._ctrl_list_container)
            empty_c.setObjectName("Muted")
            empty_c.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self._ctrl_list_lay.insertWidget(0, empty_c)
        else:
            ins_c = 0
            for c in ctrls:
                if not isinstance(c, dict):
                    continue
                if ins_c > 0:
                    self._ctrl_list_lay.insertWidget(ins_c, make_hairline_sep(self._ctrl_list_container))
                    ins_c += 1
                name = str(c.get("name") or "Control")
                transport = str(c.get("transport") or c.get("connection") or "").upper()
                pct = c.get("percent")
                chg = bool(c.get("charging"))
                badge = f"{int(pct)}%{' ⚡' if chg else ''}" if pct is not None else ("USB ⚡" if transport == "USB" else ("XInput" if transport == "XINPUT" else "OK"))
                row = self._make_device_row(
                    self._ctrl_list_container, "gamepad", name, transport or "Activo", badge, int(pct) if pct is not None else None
                )
                self._ctrl_list_lay.insertWidget(ins_c, row)
                ins_c += 1

        bt_list = payload.get("bluetooth_devices") if isinstance(payload, dict) else None
        if not isinstance(bt_list, list):
            audio = payload.get("audio") if isinstance(payload, dict) else None
            bt_list = [audio] if isinstance(audio, dict) else []

        if not bt_list:
            empty_b = QLabel("Sin dispositivos Bluetooth activos", self._bt_list_container)
            empty_b.setObjectName("Muted")
            empty_b.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self._bt_list_lay.insertWidget(0, empty_b)
        else:
            ins_b = 0
            for b in bt_list:
                if not isinstance(b, dict):
                    continue
                if ins_b > 0:
                    self._bt_list_lay.insertWidget(ins_b, make_hairline_sep(self._bt_list_container))
                    ins_b += 1
                name = str(b.get("name") or "Dispositivo BT")
                kind = str(b.get("kind") or b.get("category") or "Bluetooth")
                pct = b.get("percent")
                badge = f"{int(pct)}%" if pct is not None else "BT"
                row = self._make_device_row(
                    self._bt_list_container,
                    "headphones" if "audio" in kind.lower() else "bluetooth",
                    name,
                    kind,
                    badge,
                    int(pct) if pct is not None else None,
                )
                self._bt_list_lay.insertWidget(ins_b, row)
                ins_b += 1

    def update_batteries(self, payload: dict) -> None:
        self._last_batteries = dict(payload or {}) if isinstance(payload, dict) else {}
        ctrls = self._last_batteries.get("controllers")
        ctrl = self._last_batteries.get("controller")
        if not isinstance(ctrl, dict) and isinstance(ctrls, list) and ctrls:
            ctrl = ctrls[0]

        if isinstance(ctrl, dict):
            name = str(ctrl.get("name") or "Control")
            pct = ctrl.get("percent")
            chg = bool(ctrl.get("charging"))
            count = len(ctrls) if isinstance(ctrls, list) and ctrls else 1
            self.ctrl_name_lbl.setText(f"{f'({count}) ' if count > 1 else ''}{name[:22]}")
            if pct is not None:
                self.ctrl_pct_lbl.setText(f"{int(pct)}%{' ⚡' if chg else ''}")
                self.ctrl_bat_ico.setPixmap(draw_battery_pixmap(int(pct), "#F5F5F7"))
            else:
                self.ctrl_pct_lbl.setText("USB" if chg else "OK")
                self.ctrl_bat_ico.setPixmap(draw_battery_pixmap(None, "#C8CDD8"))
        else:
            self.ctrl_name_lbl.setText("Control: Sin detectar")
            self.ctrl_pct_lbl.setText("--%")
            self.ctrl_bat_ico.setPixmap(draw_battery_pixmap(None, "#9BA2B2"))

        audio = self._last_batteries.get("audio")
        bt_list = self._last_batteries.get("bluetooth_devices")
        bt_count = len(bt_list) if isinstance(bt_list, list) else (1 if isinstance(audio, dict) else 0)
        self.bt_count_lbl.setText(f"{bt_count} BT")

        if isinstance(audio, dict):
            apct = audio.get("percent")
            self.audio_name_lbl.setText(str(audio.get("name") or "Audífonos BT")[:20])
            self.audio_pct_lbl.setText(f"{int(apct)}%" if apct is not None else "OK")
            self.audio_bat_ico.setPixmap(draw_battery_pixmap(int(apct) if apct is not None else None, "#F5F5F7"))
        elif isinstance(bt_list, list) and bt_list:
            first = bt_list[0]
            apct = first.get("percent")
            self.audio_name_lbl.setText(str(first.get("name") or "Bluetooth")[:20])
            self.audio_pct_lbl.setText(f"{int(apct)}%" if apct is not None else "BT")
            self.audio_bat_ico.setPixmap(draw_battery_pixmap(int(apct) if apct is not None else None, "#F5F5F7"))
        else:
            self.audio_name_lbl.setText("Bluetooth: Ninguno")
            self.audio_pct_lbl.setText("--%")
            self.audio_bat_ico.setPixmap(draw_battery_pixmap(None, "#9BA2B2"))

        self._render_devices_lists(self._last_batteries)
