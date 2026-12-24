"""Pestaña Pantallas (perfiles EDID, HDR y volumen) del Gamer Hub."""

from __future__ import annotations

from typing import Callable, Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QGridLayout, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from app.ui.design_widgets import make_h_divider
from app.ui.gamer_hub.widgets import _FLAT_SECTION_QSS


class DisplayPage(QWidget):
    """Perfiles dinámicos de pantalla/audio, conmutador HDR y audio rápido."""

    def __init__(
        self,
        on_select_profile: Callable[[str], None],
        on_volume_action: Callable[[str], None],
        on_toggle_hdr: Optional[Callable[[Optional[int]], None]] = None,
        on_quick_capture_profile: Optional[Callable[[], None]] = None,
        on_open_display_settings: Optional[Callable[[], None]] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._on_select_profile = on_select_profile
        self._on_volume_action = on_volume_action
        self._on_toggle_hdr = on_toggle_hdr
        self._on_quick_capture_profile = on_quick_capture_profile
        self._on_open_display_settings = on_open_display_settings
        self._hdr_entries: list[tuple[QPushButton, Callable[[], None], bool]] = []
        self._profile_entries: list[dict[str, object]] = []
        self._profile_buttons: list[tuple[str, QPushButton]] = []
        self._active_profile = ""
        self._is_switching_display = False
        self._nav_entries: list[tuple[QPushButton, Callable[[], None]]] = []

        vl = QVBoxLayout(self)
        vl.setContentsMargins(0, 2, 0, 0)
        vl.setSpacing(8)

        prof_card = QFrame(self)
        prof_card.setStyleSheet(_FLAT_SECTION_QSS)
        pl = QVBoxLayout(prof_card)
        pl.setContentsMargins(6, 6, 6, 8)
        pl.setSpacing(8)

        hdr = QHBoxLayout()
        t_lbl = QLabel("Perfiles de Pantalla y Salida de Audio", prof_card)
        t_lbl.setStyleSheet("font-size: 13px; font-weight: 600; color: #F5F5F7; background: transparent;")
        self.display_status_lbl = QLabel("Listo", prof_card)
        self.display_status_lbl.setStyleSheet("color: rgba(255,255,255,118); font-size: 11px; background: transparent;")
        self.btn_disp_manage = QPushButton("Gestionar", prof_card)
        self.btn_disp_manage.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.btn_disp_manage.setFixedHeight(24)
        self.btn_disp_manage.setStyleSheet(
            "QPushButton { background: rgba(255,255,255,18); color: #F5F5F7; border: none; "
            "border-radius: 12px; padding: 2px 11px; font-size: 11px; font-weight: 600; }"
            "QPushButton:hover { background: rgba(255,255,255,32); }"
        )
        self.btn_disp_manage.clicked.connect(
            lambda: self._on_open_display_settings() if self._on_open_display_settings else None
        )
        hdr.addWidget(t_lbl)
        hdr.addStretch()
        hdr.addWidget(self.display_status_lbl)
        hdr.addWidget(self.btn_disp_manage)
        pl.addLayout(hdr)

        self._prof_card = prof_card
        self._pgrid = QGridLayout()
        self._pgrid.setContentsMargins(0, 0, 0, 0)
        self._pgrid.setSpacing(8)
        pl.addLayout(self._pgrid)

        self._empty_prof_box = QFrame(prof_card)
        self._empty_prof_box.setStyleSheet("background: transparent; border: none;")
        el = QVBoxLayout(self._empty_prof_box)
        el.setContentsMargins(0, 6, 0, 4)
        el.setSpacing(8)
        self.empty_prof_lbl = QLabel(
            "No hay perfiles guardados. Ajusta tus monitores y audio en Windows y guarda tu primera disposición.",
            self._empty_prof_box,
        )
        self.empty_prof_lbl.setObjectName("Muted")
        self.empty_prof_lbl.setWordWrap(True)
        el.addWidget(self.empty_prof_lbl)
        ebtns = QHBoxLayout()
        self.btn_quick_capture_prof = QPushButton("Guardar disposición actual", self._empty_prof_box)
        self.btn_quick_capture_prof.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.btn_quick_capture_prof.setFixedHeight(30)
        self.btn_quick_capture_prof.clicked.connect(
            lambda: self._on_quick_capture_profile() if self._on_quick_capture_profile else None
        )
        ebtns.addWidget(self.btn_quick_capture_prof, 1)
        el.addLayout(ebtns)
        pl.addWidget(self._empty_prof_box)
        vl.addWidget(prof_card, 1)
        vl.addWidget(make_h_divider(self, margin_x=2))

        hdr_card = QFrame(self)
        hdr_card.setStyleSheet(_FLAT_SECTION_QSS)
        hl = QHBoxLayout(hdr_card)
        hl.setContentsMargins(6, 6, 6, 6)
        hl.setSpacing(10)
        h_lbl = QLabel("HDR", hdr_card)
        h_lbl.setStyleSheet("color: rgba(255,255,255,180); font-size: 12px; font-weight: 500; background: transparent;")
        hl.addWidget(h_lbl)
        self._hdr_container = hdr_card
        self._hdr_btns_lay = QHBoxLayout()
        self._hdr_btns_lay.setContentsMargins(0, 0, 0, 0)
        self._hdr_btns_lay.setSpacing(6)
        hl.addLayout(self._hdr_btns_lay, 1)
        vl.addWidget(hdr_card)
        vl.addWidget(make_h_divider(self, margin_x=2))

        audio_card = QFrame(self)
        audio_card.setStyleSheet(_FLAT_SECTION_QSS)
        al = QHBoxLayout(audio_card)
        al.setContentsMargins(6, 6, 6, 6)
        al.setSpacing(8)
        a_lbl = QLabel("Audio rápido del sistema", audio_card)
        a_lbl.setStyleSheet("color: rgba(255,255,255,180); font-size: 12px; font-weight: 500; background: transparent;")
        self.btn_disp_vol_down = QPushButton("Vol -", audio_card)
        self.btn_disp_mute = QPushButton("Silenciar", audio_card)
        self.btn_disp_vol_up = QPushButton("Vol +", audio_card)
        for b in (self.btn_disp_vol_down, self.btn_disp_mute, self.btn_disp_vol_up):
            b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            b.setFixedHeight(28)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_disp_vol_down.clicked.connect(lambda: self._on_volume_action("down"))
        self.btn_disp_mute.clicked.connect(lambda: self._on_volume_action("mute"))
        self.btn_disp_vol_up.clicked.connect(lambda: self._on_volume_action("up"))
        al.addWidget(a_lbl, 1)
        al.addWidget(self.btn_disp_vol_down)
        al.addWidget(self.btn_disp_mute)
        al.addWidget(self.btn_disp_vol_up)
        vl.addWidget(audio_card)

        self.set_display_profiles([])
        self.set_hdr_monitors([])

    def nav_entries(self) -> list[tuple[QPushButton, Callable[[], None]]]:
        return self._nav_entries

    def _rebuild_display_nav_entries(self) -> None:
        entries: list[tuple[QPushButton, Callable[[], None]]] = []
        if self._profile_buttons:
            for pid, btn in self._profile_buttons:
                entries.append((btn, lambda k=pid: self._on_select_profile(k)))
        else:
            entries.append(
                (
                    self.btn_quick_capture_prof,
                    lambda: self._on_quick_capture_profile() if self._on_quick_capture_profile else None,
                )
            )
        for btn, cb, _on in self._hdr_entries:
            entries.append((btn, cb))
        entries.extend(
            [
                (self.btn_disp_vol_down, lambda: self._on_volume_action("down")),
                (self.btn_disp_mute, lambda: self._on_volume_action("mute")),
                (self.btn_disp_vol_up, lambda: self._on_volume_action("up")),
            ]
        )
        self._nav_entries = entries

    def set_display_profiles(self, profiles: list[dict[str, object]], active_id: str = "") -> None:
        self._profile_entries = [dict(p) for p in (profiles or []) if isinstance(p, dict)]
        self._active_profile = active_id or ""
        for _pid, btn in self._profile_buttons:
            self._pgrid.removeWidget(btn)
            btn.hide()
            btn.setParent(None)
            btn.deleteLater()
        self._profile_buttons.clear()

        if not self._profile_entries:
            self._empty_prof_box.show()
            self.display_status_lbl.setText("Sin perfiles")
        else:
            self._empty_prof_box.hide()
            if not self._is_switching_display and not self._active_profile:
                self.display_status_lbl.setText(f"{len(self._profile_entries)} guardado(s)")
            for idx, entry in enumerate(self._profile_entries[:6]):
                pid = str(entry.get("id") or "")
                pname = str(entry.get("name") or pid or f"Perfil {idx + 1}")
                prefix = f"[{idx + 1}] " if idx < 5 else ""
                btn = QPushButton(f"{prefix}{pname[:24]}", self._prof_card)
                btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
                btn.setFixedHeight(32)
                btn.setCursor(Qt.CursorShape.PointingHandCursor)
                btn.setEnabled(not self._is_switching_display)
                btn.clicked.connect(lambda _=False, k=pid: self._on_select_profile(k))
                self._pgrid.addWidget(btn, idx // 2, idx % 2)
                self._profile_buttons.append((pid, btn))
        self._rebuild_display_nav_entries()

    def set_hdr_monitors(self, monitors: list[dict[str, object]]) -> None:
        while self._hdr_btns_lay.count() > 0:
            it = self._hdr_btns_lay.takeAt(0)
            w = it.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()
        self._hdr_entries.clear()

        hdr_mons = [m for m in (monitors or []) if bool(m.get("hdr_supported"))]
        if not hdr_mons:
            self._hdr_container.setVisible(False)
        else:
            self._hdr_container.setVisible(True)
            for mon in hdr_mons[:3]:
                tid = int(mon.get("target_id") or 0)
                name = str(mon.get("name") or f"Mon {tid}")
                short = name.replace("ULTRAGEAR+", "LG").strip()
                if len(short) > 13:
                    short = short[:12].rstrip() + "…"
                is_on = bool(mon.get("hdr_enabled"))
                btn = QPushButton(f"{short}: {'ON' if is_on else 'OFF'}", self._hdr_container)
                btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
                btn.setFixedHeight(28)
                btn.setProperty("hdr_on", is_on)
                btn.setToolTip(f"Alternar HDR en {name}")
                cb = lambda t=tid: (self._on_toggle_hdr(t) if self._on_toggle_hdr else None)
                btn.clicked.connect(lambda _=False, f=cb: f())
                self._hdr_btns_lay.addWidget(btn, 1)
                self._hdr_entries.append((btn, cb, is_on))
        self._rebuild_display_nav_entries()

    def set_active_display_profile(self, profile_key: str) -> None:
        self._active_profile = profile_key or ""

    def set_display_switching(self, switching: bool) -> None:
        self._is_switching_display = bool(switching)
        for _pid, btn in self._profile_buttons:
            btn.setEnabled(not self._is_switching_display)
        if self._is_switching_display:
            self.display_status_lbl.setText("Aplicando EDID...")

    def set_display_feedback(self, ok: bool, info: str) -> None:
        self._is_switching_display = False
        for _pid, btn in self._profile_buttons:
            btn.setEnabled(True)
        if ok:
            self._active_profile = info
            label = next((str(e.get("name") or info) for e in self._profile_entries if str(e.get("id") or "") == info), info)
            self.display_status_lbl.setText(label[:26])
        else:
            self.display_status_lbl.setText(info[:26] if info else "Error")

    def set_status_text(self, text: str) -> None:
        self.display_status_lbl.setText(text[:28])
