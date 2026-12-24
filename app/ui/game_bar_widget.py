"""Orquestador ligero del Modo Gamer HUD (740x348) respaldado por app/ui/gamer_hub/."""

from __future__ import annotations

import time
from datetime import datetime
from typing import Callable, Optional

from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QSizePolicy, QStackedWidget, QVBoxLayout, QWidget

from app.icons import get_icon
from app.services.media_service import MediaSnapshot
from app.themes import ThemeSpec
from app.ui.design_widgets import make_hairline_sep
from app.ui.gamer_hub import (
    DevicesPage,
    DiscordPage,
    DisplayPage,
    GamesPage,
    MediaPage,
    PerfPage,
    ResourceAlertWidget as ResourceAlertWidget,
    _apply_cached_icon,
    _apply_cached_style,
    _round_cover as _round_cover,
    _round_cover_rect as _round_cover_rect,
)
from app.ui.motion import SlidingNavCapsule


class GamerHubWidget(QWidget):
    """Dashboard Modo Gamer (740x348) OLED Obsidian Minimal con navegación L1/R1 (LB/RB) y D-Pad."""

    TABS_ORDER: tuple[str, ...] = ("perf", "games", "display", "devices", "media", "discord")

    def __init__(
        self,
        on_select_profile: Callable[[str], None],
        on_open_playnite: Callable[[], None],
        on_close: Callable[[], None],
        on_play_pause: Optional[Callable[[], None]] = None,
        on_prev: Optional[Callable[[], None]] = None,
        on_next: Optional[Callable[[], None]] = None,
        on_volume_action: Optional[Callable[[str], None]] = None,
        on_focus_media_app: Optional[Callable[[], None]] = None,
        on_open_desktop_hub: Optional[Callable[[], None]] = None,
        on_launch_game: Optional[Callable[[object], None]] = None,
        on_toggle_perf_overlay: Optional[Callable[[], None]] = None,
        on_toggle_hdr: Optional[Callable[[Optional[int]], None]] = None,
        on_quick_capture_profile: Optional[Callable[[], None]] = None,
        on_open_display_settings: Optional[Callable[[], None]] = None,
        on_discord_join: Optional[Callable[[], None]] = None,
        on_discord_mute: Optional[Callable[[], None]] = None,
        on_discord_deafen: Optional[Callable[[], None]] = None,
        on_discord_leave: Optional[Callable[[], None]] = None,
        on_discord_refresh: Optional[Callable[[], None]] = None,
        on_open_discord_settings: Optional[Callable[[], None]] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._on_close = on_close
        self._on_focus_media_app = on_focus_media_app
        self._on_discord_refresh = on_discord_refresh
        self._theme: Optional[ThemeSpec] = None
        self._current_tab = "perf"
        self._focus_idx = 0
        self._game_name = ""
        self._last_wheel_mono = 0.0
        self._tab_buttons: dict[str, QPushButton] = {}
        self._nav_entries: list[tuple[QPushButton, Callable[[], None]]] = []
        self._nav_items: list[QPushButton] = []

        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        root = QVBoxLayout(self)
        root.setContentsMargins(18, 11, 18, 11)
        root.setSpacing(8)

        hdr = QHBoxLayout()
        hdr.setSpacing(8)
        cap_qss = (
            "background-color: rgba(255, 255, 255, 20); color: rgba(255, 255, 255, 195); "
            "border: none; border-radius: 6px; padding: 2px 7px; font-size: 10px; font-weight: 700;"
        )
        self.lb_cap = QLabel("LB", self)
        self.lb_cap.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lb_cap.setStyleSheet(cap_qss)
        self.lb_cap.setToolTip("Pestaña anterior (L1 / LB / Q)")
        hdr.addWidget(self.lb_cap)

        self.tab_capsule = SlidingNavCapsule(self)
        self.tab_capsule.set_indicator_style("dot")
        self.tab_capsule.setFixedHeight(28)
        self.tab_capsule.installEventFilter(self)
        tc_lay = QHBoxLayout(self.tab_capsule)
        tc_lay.setContentsMargins(0, 0, 0, 0)
        tc_lay.setSpacing(2)
        for tid, label in (
            ("perf", "Rendimiento"),
            ("games", "Juegos"),
            ("display", "Pantallas"),
            ("devices", "Dispositivos"),
            ("media", "Música"),
            ("discord", "Discord"),
        ):
            btn = QPushButton(label, self.tab_capsule)
            btn.setObjectName("NavBtn")
            btn.setSizePolicy(QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Fixed)
            btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setProperty("active", tid == self._current_tab)
            btn.clicked.connect(lambda _=False, t=tid: self.switch_tab(t))
            self._tab_buttons[tid] = btn
            tc_lay.addWidget(btn)
        self.tab_capsule.set_active_button(self._tab_buttons["perf"], animate=False)
        hdr.addWidget(self.tab_capsule)

        self.rb_cap = QLabel("RB", self)
        self.rb_cap.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.rb_cap.setStyleSheet(cap_qss)
        self.rb_cap.setToolTip("Siguiente pestaña (R1 / RB / E)")
        hdr.addWidget(self.rb_cap)
        hdr.addStretch(1)

        self.game_badge = QLabel("Modo Gamer", self)
        self.game_badge.setStyleSheet("color: rgba(255,255,255,120); font-size: 11px; font-weight: 500; background: transparent;")
        hdr.addWidget(self.game_badge)
        self.clock_lbl = QLabel(datetime.now().strftime("%H:%M"), self)
        self.clock_lbl.setStyleSheet("color: #F5F5F7; font-size: 13px; font-weight: 600; background: transparent;")
        hdr.addWidget(self.clock_lbl)

        self.btn_desktop = QPushButton("Escritorio", self)
        self.btn_desktop.setFixedHeight(24)
        self.btn_desktop.setStyleSheet(
            "QPushButton { background: rgba(255,255,255,18); color: #F5F5F7; border: none; "
            "border-radius: 12px; padding: 2px 11px; font-size: 11px; font-weight: 600; }"
            "QPushButton:hover { background: rgba(255,255,255,32); }"
        )
        self.btn_desktop.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.btn_desktop.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_desktop.setToolTip("Salir a Modo Escritorio")
        if on_open_desktop_hub is not None:
            self.btn_desktop.clicked.connect(on_open_desktop_hub)
        else:
            self.btn_desktop.setVisible(False)
        hdr.addWidget(self.btn_desktop)

        self.btn_close = QPushButton(self)
        self.btn_close.setObjectName("GhostBtn")
        self.btn_close.setFixedSize(24, 24)
        self.btn_close.setStyleSheet("border-radius: 12px; padding: 0px;")
        self.btn_close.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.btn_close.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_close.setToolTip("Cerrar Game Bar (B / Esc)")
        self.btn_close.setIcon(get_icon("close", 13, "#C8CDD8"))
        self.btn_close.clicked.connect(self._on_close)
        hdr.addWidget(self.btn_close)

        root.addLayout(hdr)
        root.addWidget(make_hairline_sep(self))

        vol_cb = on_volume_action or (lambda _a: None)
        self.stack = QStackedWidget(self)
        self.perf_page = PerfPage(on_open_playnite=on_open_playnite, on_toggle_perf_overlay=on_toggle_perf_overlay, parent=self.stack)
        self.games_page = GamesPage(on_launch_game=on_launch_game, parent=self.stack)
        self.display_page = DisplayPage(
            on_select_profile=on_select_profile, on_volume_action=vol_cb, on_toggle_hdr=on_toggle_hdr,
            on_quick_capture_profile=on_quick_capture_profile, on_open_display_settings=on_open_display_settings,
            parent=self.stack,
        )
        self.devices_page = DevicesPage(on_close=on_close, on_open_desktop_hub=on_open_desktop_hub, parent=self.stack)
        self.media_page = MediaPage(
            on_play_pause=on_play_pause or (lambda: None), on_prev=on_prev or (lambda: None),
            on_next=on_next or (lambda: None), on_volume_action=vol_cb,
            on_focus_media_app=on_focus_media_app, parent=self.stack,
        )
        if on_focus_media_app is not None:
            self.media_page.m_cover.installEventFilter(self)
        self.discord_page = DiscordPage(
            on_discord_join=on_discord_join, on_discord_mute=on_discord_mute, on_discord_deafen=on_discord_deafen,
            on_discord_leave=on_discord_leave, on_discord_refresh=on_discord_refresh,
            on_open_discord_settings=on_open_discord_settings, parent=self.stack,
        )
        self._pages = {
            "perf": self.perf_page, "games": self.games_page, "display": self.display_page,
            "devices": self.devices_page, "media": self.media_page, "discord": self.discord_page,
        }
        self._tab_indices = {tid: self.stack.addWidget(page) for tid, page in self._pages.items()}
        root.addWidget(self.stack, 1)

        foot = QHBoxLayout()
        foot.setContentsMargins(2, 0, 2, 0)
        foot.setSpacing(8)
        self.hint_lbl = QLabel("LB/RB Pestañas  •  D-Pad Navegar  •  RS Desplazar  •  A Confirmar  •  B Cerrar", self)
        self.hint_lbl.setStyleSheet("color: rgba(255,255,255,96); font-size: 11px; background: transparent;")
        self.gamer_badge = QLabel("LISTO", self)
        self.gamer_badge.setStyleSheet("color: rgba(255,255,255,96); font-size: 11px; font-weight: 600; background: transparent;")
        foot.addWidget(self.hint_lbl, 1)
        foot.addWidget(self.gamer_badge)
        root.addLayout(foot)

        self.switch_tab("perf")

    def __getattr__(self, name: str):
        if name.startswith("__") and name.endswith("__"):
            raise AttributeError(name)
        for page in (self.__dict__.get("_pages") or {}).values():
            if hasattr(page, name):
                return getattr(page, name)
        raise AttributeError(f"{type(self).__name__!r} object has no attribute {name!r}")

    def _sync_nav_for_tab(self, tab_id: str, reset_focus: bool = False) -> None:
        if self._current_tab != tab_id:
            return
        self._nav_entries = self._pages[tab_id].nav_entries()
        self._nav_items = [b for b, _ in self._nav_entries]
        if reset_focus or self._focus_idx >= len(self._nav_entries):
            self._focus_idx = 0
        self._refresh_focus_styles()

    def set_aura_colors(self, primary: QColor, secondary: Optional[QColor] = None) -> None:
        self.media_page.set_aura_colors(primary, secondary)

    def set_games(self, games: list) -> None:
        if self.games_page.set_games(games):
            self._sync_nav_for_tab("games", reset_focus=True)

    def set_display_profiles(self, profiles: list[dict[str, object]], active_id: str = "") -> None:
        self.display_page.set_display_profiles(profiles, active_id=active_id)
        self._sync_nav_for_tab("display")
        self._refresh_focus_styles()

    def set_hdr_monitors(self, monitors: list[dict[str, object]]) -> None:
        self.display_page.set_hdr_monitors(monitors)
        self._sync_nav_for_tab("display")

    def update_discord_state(self, state: object, target_name: str = "", enabled: bool = False, message: str = "") -> None:
        self.discord_page.update_discord_state(state, target_name=target_name, enabled=enabled, message=message)
        self._refresh_focus_styles()

    def current_tab(self) -> str:
        return self._current_tab

    def switch_tab(self, tab_id: str) -> None:
        if tab_id not in self._tab_indices:
            return
        self._current_tab = tab_id
        self.stack.setCurrentIndex(self._tab_indices[tab_id])
        for tid, btn in self._tab_buttons.items():
            btn.setProperty("active", tid == tab_id)
            btn.style().unpolish(btn)
            btn.style().polish(btn)
        self.tab_capsule.set_active_button(self._tab_buttons.get(tab_id), animate=True)
        self._sync_nav_for_tab(tab_id, reset_focus=True)
        if tab_id == "discord" and self._on_discord_refresh is not None and self.discord_page._discord_enabled:
            self._on_discord_refresh()

    def step_tab(self, delta: int) -> None:
        idx = self.TABS_ORDER.index(self._current_tab) if self._current_tab in self.TABS_ORDER else 0
        self.switch_tab(self.TABS_ORDER[(idx + delta) % len(self.TABS_ORDER)])

    def set_perf_overlay_active(self, active: bool) -> None:
        self.perf_page.set_perf_overlay_active(active)
        self._refresh_focus_styles()

    def set_game_context(self, active: bool, game_name: str = "") -> None:
        self._game_name = (game_name or "").strip() if active else ""
        self.clock_lbl.setText(datetime.now().strftime("%H:%M"))
        self.game_badge.setText(self._game_name[:18] if self._game_name else "Modo Gamer")

    def set_active_display_profile(self, profile_key: str) -> None:
        self.display_page.set_active_display_profile(profile_key)
        self._refresh_focus_styles()

    def set_display_switching(self, switching: bool) -> None:
        self.display_page.set_display_switching(switching)

    def set_display_feedback(self, ok: bool, info: str) -> None:
        self.display_page.set_display_feedback(ok, info)
        if ok:
            self._refresh_focus_styles()

    def set_status_text(self, text: str) -> None:
        self.display_page.set_status_text(text)

    def update_metrics(self, m: dict) -> None:
        if not isinstance(m, dict):
            return
        self.clock_lbl.setText(datetime.now().strftime("%H:%M"))
        self.perf_page.update_metrics(m)

    def update_media(self, snap: MediaSnapshot, artwork: Optional[QImage], theme: ThemeSpec) -> None:
        self._theme = theme
        self.media_page.update_media(snap, artwork, theme)
        self._refresh_focus_styles()

    def update_position(self, pos_ms: int, dur_ms: int) -> None:
        self.media_page.update_position(pos_ms, dur_ms)

    def update_batteries(self, payload: dict) -> None:
        self.devices_page.update_batteries(payload)

    def eventFilter(self, obj, event) -> bool:
        if (
            self._on_focus_media_app is not None
            and event.type() == QEvent.Type.MouseButtonPress
            and event.button() == Qt.MouseButton.LeftButton
            and obj is self.media_page.m_cover
        ):
            self._on_focus_media_app()
            return True
        if obj is self.tab_capsule and event.type() == QEvent.Type.Wheel:
            dy = event.angleDelta().y() or event.angleDelta().x()
            if dy != 0:
                now = time.monotonic()
                if (now - self._last_wheel_mono) >= 0.10:
                    self._last_wheel_mono = now
                    self.step_tab(-1 if dy > 0 else 1)
                return True
        return super().eventFilter(obj, event)

    def event(self, ev) -> bool:
        if ev.type() == QEvent.Type.KeyPress:
            if ev.key() == Qt.Key.Key_Tab:
                self.step_tab(1)
                ev.accept()
                return True
            if ev.key() == Qt.Key.Key_Backtab:
                self.step_tab(-1)
                ev.accept()
                return True
        return super().event(ev)

    def keyPressEvent(self, event) -> None:
        k = event.key()
        if k in (Qt.Key.Key_Q, Qt.Key.Key_BracketLeft, Qt.Key.Key_PageUp):
            self.step_tab(-1)
        elif k in (Qt.Key.Key_E, Qt.Key.Key_BracketRight, Qt.Key.Key_PageDown):
            self.step_tab(1)
        elif k in (Qt.Key.Key_Up, Qt.Key.Key_Left):
            self.navigate("left")
        elif k in (Qt.Key.Key_Down, Qt.Key.Key_Right):
            self.navigate("right")
        elif k in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            self.navigate("confirm")
        elif k in (Qt.Key.Key_Escape, Qt.Key.Key_Backspace):
            self.navigate("back")
        else:
            super().keyPressEvent(event)
            return
        event.accept()

    def navigate(self, action: str) -> None:
        act = (action or "").strip().lower()
        if act == "tab_prev":
            self.step_tab(-1)
        elif act == "tab_next":
            self.step_tab(1)
        elif not self._nav_entries:
            if act == "back":
                self._on_close()
        elif act in ("up", "left"):
            self._focus_idx = (self._focus_idx - 1) % len(self._nav_entries)
            self._refresh_focus_styles()
            if self._current_tab == "games":
                self.games_page.games_scroll.ensureWidgetVisible(self._nav_entries[self._focus_idx][0], 24, 0)
        elif act in ("down", "right"):
            self._focus_idx = (self._focus_idx + 1) % len(self._nav_entries)
            self._refresh_focus_styles()
            if self._current_tab == "games":
                self.games_page.games_scroll.ensureWidgetVisible(self._nav_entries[self._focus_idx][0], 24, 0)
        elif act == "confirm":
            self._nav_entries[self._focus_idx][1]()
        elif act == "back":
            self._on_close()

    def scroll_by_right_stick(self, dx: float, dy: float) -> None:
        if self._current_tab == "games":
            axis = dx if abs(dx) >= 0.25 else dy
            if abs(axis) >= 0.25:
                bar = self.games_page.games_scroll.horizontalScrollBar()
                bar.setValue(bar.value() + int(round(axis * 36)))
        elif self._current_tab == "perf" and abs(dy) >= 0.25:
            bar = self.perf_page.perf_scroll.verticalScrollBar()
            bar.setValue(bar.value() + int(round(dy * 32)))
        elif self._current_tab == "devices" and abs(dy) >= 0.25:
            step = int(round(dy * 28))
            for sc in (self.devices_page._ctrl_scroll, self.devices_page._bt_scroll):
                if sc is not None:
                    vbar = sc.verticalScrollBar()
                    vbar.setValue(vbar.value() + step)

    def apply_theme(self, theme: ThemeSpec) -> None:
        self._theme = theme
        self.tab_capsule.set_indicator_style("dot")
        self.tab_capsule.set_colors("#FFFFFF", is_dark=True, radius=10.0, dot_color="#FFFFFF")
        self.btn_close.setIcon(get_icon("close", 13, "#C8CDD8"))
        if theme.id.endswith("_oled_gaming"):
            self.media_page.m_cover.set_aura_colors(QColor("#C8CDD8"), QColor("#6B7280"), is_dark=True, glow_strength=0.0)
        self._refresh_focus_styles()

    def _refresh_focus_styles(self) -> None:
        for tid, tbtn in self._tab_buttons.items():
            is_act = tid == self._current_tab
            col = "#FFFFFF" if is_act else "rgba(255,255,255,140)"
            weight = "600" if is_act else "500"
            _apply_cached_style(
                tbtn,
                ("tab", is_act),
                f"QPushButton {{ background-color: transparent; color: {col}; "
                f"border: none; padding: 2px 4px 7px 4px; font-weight: {weight}; font-size: 11px; }}"
                "QPushButton:hover { color: #FFFFFF; }",
            )
        self.tab_capsule.sync_to_active()

        prof_map = {btn: pid for pid, btn in self.display_page._profile_buttons}
        active_prof = self.display_page._active_profile
        play_ico_name = "pause" if self.media_page._is_playing else "play"
        pill_btns = (
            self.devices_page.btn_dev_desktop, self.devices_page.btn_dev_close,
            self.perf_page.btn_perf_overlay, self.perf_page.btn_playnite,
            self.media_page.btn_m_vol_down, self.media_page.btn_m_mute,
            self.media_page.btn_m_vol_up, self.media_page.btn_m_open_app,
        )
        pad_btns = (self.perf_page.btn_perf_overlay, self.perf_page.btn_playnite, self.devices_page.btn_dev_close)

        for idx, (btn, _) in enumerate(self._nav_entries):
            focused = idx == self._focus_idx
            is_active_prof = bool(active_prof and prof_map.get(btn) == active_prof)
            is_hdr_on = bool(btn.property("hdr_on"))

            if btn in self.games_page._game_card_btns:
                _apply_cached_style(
                    btn,
                    ("game_card", focused),
                    "QPushButton { background-color: #111116; border: 1.5px solid #FFFFFF; border-radius: 13px; padding: 0px; }"
                    if focused
                    else "QPushButton { background-color: #0A0A0D; border: 1.5px solid transparent; border-radius: 13px; padding: 0px; }"
                    "QPushButton:hover { background-color: #141418; }",
                )
                continue

            if btn is self.media_page.btn_m_play:
                bdr = "2px solid #FFFFFF" if focused else "none"
                _apply_cached_style(
                    btn,
                    ("m_play", focused),
                    f"QPushButton {{ background-color: #FFFFFF; color: #0A0A0D; border: {bdr}; border-radius: 21px; padding: 0px; }}"
                    "QPushButton:hover { background-color: #E5E7EE; }",
                )
                _apply_cached_icon(btn, (play_ico_name, 18, "#0A0A0D"), play_ico_name, 18, "#0A0A0D")
                continue

            if btn in (self.media_page.btn_m_prev, self.media_page.btn_m_next):
                ico_key = "prev" if btn is self.media_page.btn_m_prev else "next"
                _apply_cached_style(
                    btn,
                    ("m_nav", focused),
                    "QPushButton { background-color: #FFFFFF; border: none; border-radius: 18px; padding: 0px; }"
                    if focused
                    else "QPushButton { background-color: #141418; border: none; border-radius: 18px; padding: 0px; }"
                    "QPushButton:hover { background-color: #222228; }",
                )
                fg = "#0A0A0D" if focused else "#F5F5F7"
                _apply_cached_icon(btn, (ico_key, 15, fg), ico_key, 15, fg)
                continue

            is_overlay_on = btn is self.perf_page.btn_perf_overlay and btn.isChecked()
            rad = 14 if btn in pill_btns else 10
            pad = "0px 14px" if btn in pad_btns else "0px 10px"
            highlighted = bool(focused or is_active_prof or is_hdr_on or is_overlay_on)
            _apply_cached_style(
                btn,
                ("action", highlighted, rad, pad),
                f"QPushButton {{ background-color: #FFFFFF; color: #0A0A0D; border: none; border-radius: {rad}px; font-weight: 700; padding: {pad}; }}"
                "QPushButton:hover { background-color: #E5E7EE; }"
                if highlighted
                else f"QPushButton {{ background-color: #141418; color: #F5F5F7; border: none; border-radius: {rad}px; font-weight: 600; padding: {pad}; }}"
                "QPushButton:hover { background-color: #222228; }",
            )


MiniGameBarWidget = GamerHubWidget
