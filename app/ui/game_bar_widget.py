"""Modo Gamer HUD (740x348) en 6 pestañas OLED planas (incluye Discord) sin cajas difuminadas, más Alerta de Recursos."""

from __future__ import annotations

import time
from datetime import datetime
from typing import Callable, Optional

from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPainterPath, QPixmap
from PySide6.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from app.icons import draw_battery_pixmap, get_icon
from app.services.media_service import MediaSnapshot
from app.themes import SEMANTIC_HIGH, SEMANTIC_LOW, SEMANTIC_MEDIUM, SEMANTIC_PROGRESS, ThemeSpec
from app.ui.design_widgets import (
    AuraCoverWidget,
    ElidedLabel,
    make_h_divider,
    make_hairline_sep,
    make_v_divider,
)
from app.ui.motion import SlidingNavCapsule


def _round_cover(img: QImage, size: int, radius: int = 10) -> QPixmap:
    dpr = 2
    px_s = size * dpr
    src = QPixmap.fromImage(img).scaled(
        px_s, px_s, Qt.AspectRatioMode.KeepAspectRatioByExpanding, Qt.TransformationMode.SmoothTransformation
    )
    src.setDevicePixelRatio(dpr)
    out = QPixmap(px_s, px_s)
    out.setDevicePixelRatio(dpr)
    out.fill(Qt.GlobalColor.transparent)
    p = QPainter(out)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
    clip = QPainterPath()
    clip.addRoundedRect(0, 0, size, size, radius, radius)
    p.setClipPath(clip)
    sw = src.width() / dpr
    sh = src.height() / dpr
    p.drawPixmap(int(round((size - sw) * 0.5)), int(round((size - sh) * 0.5)), src)
    p.end()
    return out


def _round_cover_rect(img: QImage, w: int, h: int, radius: int = 10) -> QPixmap:
    dpr = 2
    pw, ph = w * dpr, h * dpr
    src = QPixmap.fromImage(img).scaled(
        pw, ph, Qt.AspectRatioMode.KeepAspectRatioByExpanding, Qt.TransformationMode.SmoothTransformation
    )
    src.setDevicePixelRatio(dpr)
    out = QPixmap(pw, ph)
    out.setDevicePixelRatio(dpr)
    out.fill(Qt.GlobalColor.transparent)
    p = QPainter(out)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
    clip = QPainterPath()
    clip.addRoundedRect(0, 0, w, h, radius, radius)
    p.setClipPath(clip)
    sw = src.width() / dpr
    sh = src.height() / dpr
    p.drawPixmap(int(round((w - sw) * 0.5)), int(round((h - sh) * 0.5)), src)
    p.end()
    return out


def _fmt_opt(val: object, suffix: str = "") -> str:
    if val is None:
        return "--"
    if isinstance(val, float):
        return f"{val:.0f}{suffix}"
    return f"{val}{suffix}"


def _fmt_ms(ms: int) -> str:
    sec = max(0, int(ms) // 1000)
    m, s = divmod(sec, 60)
    h, m = divmod(m, 60)
    if h > 0:
        return f"{h}:{m:02d}:{s:02d}"
    return f"{m}:{s:02d}"


def _clear_layout_widgets(lay: QVBoxLayout, keep_trailing_stretch: bool = True) -> None:
    limit = 1 if keep_trailing_stretch else 0
    while lay.count() > limit:
        it = lay.takeAt(0)
        w = it.widget()
        if w is not None:
            w.hide()
            w.setParent(None)
            w.deleteLater()


_THERMAL_CARD_QSS = "QFrame#Card { background-color: transparent; border: none; border-radius: 0px; }"
_FLAT_SECTION_QSS = "QFrame { background-color: transparent; border: none; border-radius: 0px; }"


def _apply_cached_style(widget: QWidget, key: object, qss: str) -> None:
    if widget.property("_ailand_style_key") == key:
        return
    widget.setProperty("_ailand_style_key", key)
    widget.setStyleSheet(qss)


def _apply_cached_icon(btn: QPushButton, key: object, icon_name: str, size: int, color: str) -> None:
    if btn.property("_ailand_icon_key") == key:
        return
    btn.setProperty("_ailand_icon_key", key)
    btn.setIcon(get_icon(icon_name, size, color))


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
        self._on_select_profile = on_select_profile
        self._on_open_playnite = on_open_playnite
        self._on_close = on_close
        self._on_play_pause = on_play_pause or (lambda: None)
        self._on_prev = on_prev or (lambda: None)
        self._on_next = on_next or (lambda: None)
        self._on_volume_action = on_volume_action or (lambda _a: None)
        self._on_focus_media_app = on_focus_media_app
        self._on_open_desktop_hub = on_open_desktop_hub
        self._on_launch_game = on_launch_game
        self._on_toggle_perf_overlay = on_toggle_perf_overlay
        self._on_toggle_hdr = on_toggle_hdr
        self._on_quick_capture_profile = on_quick_capture_profile
        self._on_open_display_settings = on_open_display_settings
        self._on_discord_join = on_discord_join
        self._on_discord_mute = on_discord_mute
        self._on_discord_deafen = on_discord_deafen
        self._on_discord_leave = on_discord_leave
        self._on_discord_refresh = on_discord_refresh
        self._on_open_discord_settings = on_open_discord_settings
        self._discord_in_call = False
        self._discord_muted = False
        self._discord_deafened = False
        self._discord_enabled = False
        self._games_entries: list = []
        self._game_card_btns: set[QPushButton] = set()
        self._hdr_entries: list[tuple[QPushButton, Callable[[], None], bool]] = []
        self._profile_entries: list[dict[str, object]] = []
        self._profile_buttons: list[tuple[str, QPushButton]] = []

        self._theme: Optional[ThemeSpec] = None
        self._is_playing = False
        self._aura_primary = QColor("#E0526D")
        self._aura_secondary = QColor("#661026")
        self._current_tab = "perf"
        self._focus_idx = 0
        self._game_name = ""
        self._active_profile = ""
        self._is_switching_display = False
        self._last_art_key: Optional[int] = None
        self._current_art: Optional[QImage] = None
        self._last_wheel_mono = 0.0
        self._last_batteries: dict = {}
        self._last_thermo_col: Optional[str] = None
        self._ctrl_scroll: Optional[QScrollArea] = None
        self._bt_scroll: Optional[QScrollArea] = None

        self._tab_buttons: dict[str, QPushButton] = {}
        self._tab_indices: dict[str, int] = {}
        self._tab_nav_entries: dict[str, list[tuple[QPushButton, Callable[[], None]]]] = {}
        self._nav_entries: list[tuple[QPushButton, Callable[[], None]]] = []
        self._nav_items: list[QPushButton] = []

        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 11, 18, 11)
        root.setSpacing(8)

        # ── Cabecera superior holgada [LB]  Rendimiento ... Reproductor  [RB] ──
        hdr = QHBoxLayout()
        hdr.setSpacing(8)

        self.lb_cap = QLabel("LB", self)
        self.lb_cap.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lb_cap.setStyleSheet(
            "background-color: rgba(255, 255, 255, 20); color: rgba(255, 255, 255, 195); "
            "border: none; border-radius: 6px; padding: 2px 7px; font-size: 10px; font-weight: 700;"
        )
        self.lb_cap.setToolTip("Pestaña anterior (L1 / LB / Q)")
        hdr.addWidget(self.lb_cap)

        self.tab_capsule = SlidingNavCapsule(self)
        self.tab_capsule.set_indicator_style("dot")
        self.tab_capsule.setFixedHeight(28)
        self.tab_capsule.installEventFilter(self)
        tc_lay = QHBoxLayout(self.tab_capsule)
        tc_lay.setContentsMargins(0, 0, 0, 0)
        tc_lay.setSpacing(2)

        tabs_meta = (
            ("perf", "Rendimiento"),
            ("games", "Juegos"),
            ("display", "Pantallas"),
            ("devices", "Dispositivos"),
            ("media", "Música"),
            ("discord", "Discord"),
        )
        for tid, label in tabs_meta:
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
        self.rb_cap.setStyleSheet(
            "background-color: rgba(255, 255, 255, 20); color: rgba(255, 255, 255, 195); "
            "border: none; border-radius: 6px; padding: 2px 7px; font-size: 10px; font-weight: 700;"
        )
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
        if self._on_open_desktop_hub is not None:
            self.btn_desktop.clicked.connect(self._on_open_desktop_hub)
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

        # ── Contenido de 6 pestañas planas OLED ──────────────────────────────
        self.stack = QStackedWidget(self)
        self._build_perf_page()
        self._build_games_page()
        self._build_display_page()
        self._build_devices_page()
        self._build_media_page()
        self._build_discord_page()
        root.addWidget(self.stack, 1)

        # ── Barra inferior discreta de ayuda ─────────────────────────────────
        foot = QHBoxLayout()
        foot.setContentsMargins(2, 0, 2, 0)
        foot.setSpacing(8)
        self.hint_lbl = QLabel(
            "LB/RB Pestañas  •  D-Pad Navegar  •  RS Desplazar  •  A Confirmar  •  B Cerrar",
            self,
        )
        self.hint_lbl.setStyleSheet("color: rgba(255,255,255,96); font-size: 11px; background: transparent;")
        self.gamer_badge = QLabel("LISTO", self)
        self.gamer_badge.setStyleSheet("color: rgba(255,255,255,96); font-size: 11px; font-weight: 600; background: transparent;")
        foot.addWidget(self.hint_lbl, 1)
        foot.addWidget(self.gamer_badge)
        root.addLayout(foot)

        self.switch_tab("perf")

    def set_aura_colors(self, primary: QColor, secondary: Optional[QColor] = None) -> None:
        if primary.isValid():
            self._aura_primary = QColor(primary)
        if secondary is not None and secondary.isValid():
            self._aura_secondary = QColor(secondary)
        if hasattr(self, "m_cover") and isinstance(self.m_cover, AuraCoverWidget):
            self.m_cover.set_aura_colors(self._aura_primary, self._aura_secondary, is_dark=True)

    # ── Pestaña 1: Rendimiento ───────────────────────────────────────────────
    def _build_perf_page(self) -> None:
        page = QWidget(self.stack)
        outer = QVBoxLayout(page)
        outer.setContentsMargins(0, 2, 0, 0)
        outer.setSpacing(8)

        self.perf_scroll = QScrollArea(page)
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
        outer.addWidget(make_h_divider(page, margin_x=2))

        footer_card = QFrame(page)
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

        self._tab_indices["perf"] = self.stack.addWidget(page)
        nav_perf = []
        if self._on_toggle_perf_overlay is not None:
            nav_perf.append((self.btn_perf_overlay, self._on_toggle_perf_overlay))
        nav_perf.append((self.btn_playnite, self._on_open_playnite))
        self._tab_nav_entries["perf"] = nav_perf

    # ── Pestaña 2: Juegos ────────────────────────────────────────────────────
    def _build_games_page(self) -> None:
        page = QWidget(self.stack)
        vl = QVBoxLayout(page)
        vl.setContentsMargins(0, 2, 0, 0)
        vl.setSpacing(8)

        hdr = QHBoxLayout()
        hdr.setSpacing(8)
        t_lbl = QLabel("Tus juegos (Steam / Epic)", page)
        t_lbl.setStyleSheet("font-size: 14px; font-weight: 600; color: #F5F5F7; background: transparent;")
        self.games_sub_lbl = QLabel("Selecciona para abrir al instante", page)
        self.games_sub_lbl.setStyleSheet("color: rgba(255,255,255,118); font-size: 11px; background: transparent;")
        hdr.addWidget(t_lbl)
        hdr.addStretch()
        hdr.addWidget(self.games_sub_lbl)
        vl.addLayout(hdr)

        self.games_scroll = QScrollArea(page)
        self.games_scroll.setWidgetResizable(True)
        self.games_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.games_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.games_scroll.setStyleSheet(
            "QScrollArea { background: transparent; border: none; }"
            "QScrollBar:horizontal { height: 3px; background: transparent; margin: 4px 2px 0 2px; }"
            "QScrollBar::handle:horizontal { background: rgba(255,255,255,62); border-radius: 1px; min-width: 36px; }"
            "QScrollBar::handle:horizontal:hover { background: rgba(255,255,255,110); }"
            "QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal, "
            "QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal { width: 0px; background: transparent; }"
        )
        self._games_container = QWidget(self.games_scroll)
        self._games_container.setStyleSheet("background: transparent;")
        self._games_lay = QHBoxLayout(self._games_container)
        self._games_lay.setContentsMargins(2, 2, 2, 8)
        self._games_lay.setSpacing(10)
        self._games_lay.addStretch()
        self.games_scroll.setWidget(self._games_container)
        vl.addWidget(self.games_scroll, 1)

        self._tab_indices["games"] = self.stack.addWidget(page)
        self._tab_nav_entries["games"] = []
        self.set_games([])

    def set_games(self, games: list) -> None:
        new_entries = list(games or [])
        if self._games_lay.count() > 1 and new_entries == self._games_entries:
            return
        self._games_entries = new_entries
        self._game_card_btns.clear()
        while self._games_lay.count() > 1:
            it = self._games_lay.takeAt(0)
            w = it.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()

        nav_list: list[tuple[QPushButton, Callable[[], None]]] = []
        if not self._games_entries:
            empty_lbl = QLabel(
                "No se detectaron juegos instalados de Steam.\nPuedes abrir Playnite desde Rendimiento.",
                self._games_container,
            )
            empty_lbl.setObjectName("Muted")
            empty_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self._games_lay.insertWidget(0, empty_lbl, 1)
            self.games_sub_lbl.setText("0 juegos")
        else:
            self.games_sub_lbl.setText(f"Top {len(self._games_entries)} • [A] Jugar")
            for entry in self._games_entries:
                title = str(getattr(entry, "title", "Juego"))
                pt_lbl = str(getattr(entry, "playtime_label", ""))
                cover_path = str(getattr(entry, "cover_path", "") or "")

                btn = QPushButton(self._games_container)
                btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
                btn.setCursor(Qt.CursorShape.PointingHandCursor)
                btn.setFixedSize(128, 198)
                btn.setToolTip(f"Jugar {title} ({pt_lbl})")
                self._game_card_btns.add(btn)

                card_lay = QVBoxLayout(btn)
                card_lay.setContentsMargins(7, 7, 7, 8)
                card_lay.setSpacing(5)

                cover_lbl = QLabel(btn)
                cover_lbl.setFixedSize(114, 138)
                cover_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
                cover_lbl.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
                loaded_pm = QPixmap()
                if cover_path:
                    img = QImage(cover_path)
                    if not img.isNull():
                        loaded_pm = _round_cover_rect(img, 114, 138, 10)
                if not loaded_pm.isNull():
                    cover_lbl.setPixmap(loaded_pm)
                else:
                    cover_lbl.setStyleSheet("background: rgba(255,255,255,10); border-radius: 10px;")
                    cover_lbl.setPixmap(get_icon("gamepad", 32, "#C8CDD8").pixmap(32, 32))

                name_lbl = ElidedLabel(title, Qt.TextElideMode.ElideRight, btn)
                name_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
                name_lbl.setStyleSheet("font-size: 12px; font-weight: 600; color: #F5F5F7; background: transparent;")
                name_lbl.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

                meta_lbl = QLabel(pt_lbl, btn)
                meta_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
                meta_lbl.setStyleSheet("font-size: 11px; color: rgba(255,255,255,118); background: transparent;")
                meta_lbl.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

                card_lay.addWidget(cover_lbl)
                card_lay.addWidget(name_lbl)
                card_lay.addWidget(meta_lbl)

                cb = lambda _e=entry: (self._on_launch_game(_e) if self._on_launch_game else None)
                btn.clicked.connect(lambda _=False, f=cb: f())
                self._games_lay.insertWidget(max(0, self._games_lay.count() - 1), btn)
                nav_list.append((btn, cb))

        self._tab_nav_entries["games"] = nav_list
        if self._current_tab == "games":
            self._nav_entries = nav_list
            self._nav_items = [b for b, _ in nav_list]
            self._focus_idx = 0
            self._refresh_focus_styles()

    # ── Pestaña 3: Pantallas ─────────────────────────────────────────────────
    def _build_display_page(self) -> None:
        page = QWidget(self.stack)
        vl = QVBoxLayout(page)
        vl.setContentsMargins(0, 2, 0, 0)
        vl.setSpacing(8)

        prof_card = QFrame(page)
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
        vl.addWidget(make_h_divider(page, margin_x=2))

        hdr_card = QFrame(page)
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
        vl.addWidget(make_h_divider(page, margin_x=2))

        audio_card = QFrame(page)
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

        self._tab_indices["display"] = self.stack.addWidget(page)
        self.set_display_profiles([])
        self.set_hdr_monitors([])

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
        self._refresh_focus_styles()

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
        self._tab_nav_entries["display"] = entries
        if self._current_tab == "display":
            self._nav_entries = entries
            self._nav_items = [b for b, _ in entries]
            if self._focus_idx >= len(self._nav_entries):
                self._focus_idx = 0
            self._refresh_focus_styles()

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

    # ── Pestaña 4: Dispositivos ──────────────────────────────────────────────
    def _build_devices_page(self) -> None:
        page = QWidget(self.stack)
        vl = QVBoxLayout(page)
        vl.setContentsMargins(0, 2, 0, 0)
        vl.setSpacing(8)

        # Franja resumen superior (plana OLED)
        sum_card = QFrame(page)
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

        sl.addWidget(gp_ico)
        sl.addWidget(self.ctrl_name_lbl, 1)
        sl.addWidget(self.ctrl_pct_lbl)
        sl.addWidget(self.ctrl_bat_ico)
        sl.addWidget(sep_dot)
        sl.addWidget(bt_ico)
        sl.addWidget(self.bt_count_lbl)
        sl.addSpacing(4)
        sl.addWidget(hp_ico)
        sl.addWidget(self.audio_name_lbl, 1)
        sl.addWidget(self.audio_pct_lbl)
        sl.addWidget(self.audio_bat_ico)
        vl.addWidget(sum_card)
        vl.addWidget(make_h_divider(page, margin_x=2))

        cols = QHBoxLayout()
        cols.setSpacing(10)

        ctrl_card = QFrame(page)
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
        self._ctrl_scroll = ctrl_scroll
        self._ctrl_list_container = QWidget(ctrl_scroll)
        self._ctrl_list_container.setStyleSheet("background: transparent;")
        self._ctrl_list_lay = QVBoxLayout(self._ctrl_list_container)
        self._ctrl_list_lay.setContentsMargins(0, 0, 2, 0)
        self._ctrl_list_lay.setSpacing(0)
        self._ctrl_list_lay.addStretch()
        ctrl_scroll.setWidget(self._ctrl_list_container)
        ccl.addWidget(ctrl_scroll, 1)
        cols.addWidget(ctrl_card, 1)
        cols.addWidget(make_v_divider(page, margin_y=6))

        bt_card = QFrame(page)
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
        self._bt_scroll = bt_scroll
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
        vl.addWidget(make_h_divider(page, margin_x=2))

        act_row = QHBoxLayout()
        act_row.setSpacing(10)
        self.btn_dev_desktop = QPushButton("Pasar a Modo Escritorio", page)
        self.btn_dev_desktop.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.btn_dev_desktop.setFixedHeight(32)
        self.btn_dev_desktop.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_dev_desktop.clicked.connect(
            self._on_open_desktop_hub if self._on_open_desktop_hub is not None else self._on_close
        )
        self.btn_dev_close = QPushButton("Cerrar HUD", page)
        self.btn_dev_close.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.btn_dev_close.setFixedHeight(32)
        self.btn_dev_close.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_dev_close.clicked.connect(self._on_close)
        act_row.addWidget(self.btn_dev_desktop, 1)
        act_row.addWidget(self.btn_dev_close)
        vl.addLayout(act_row)

        self._tab_indices["devices"] = self.stack.addWidget(page)
        self._tab_nav_entries["devices"] = [
            (
                self.btn_dev_desktop,
                self._on_open_desktop_hub if self._on_open_desktop_hub is not None else self._on_close,
            ),
            (self.btn_dev_close, self._on_close),
        ]
        self._render_devices_lists({})

    # ── Pestaña 5: Reproductor (HUD) ─────────────────────────────────────────
    def _build_media_page(self) -> None:
        page = QWidget(self.stack)
        vl = QVBoxLayout(page)
        vl.setContentsMargins(0, 2, 0, 0)
        vl.setSpacing(10)

        hero = QFrame(page)
        hero.setStyleSheet(_FLAT_SECTION_QSS)
        hl = QHBoxLayout(hero)
        hl.setContentsMargins(8, 8, 8, 8)
        hl.setSpacing(14)

        self.m_cover = AuraCoverWidget(cover_size=104, glow_pad=12, radius=13, parent=hero)
        if self._on_focus_media_app is not None:
            self.m_cover.setCursor(Qt.CursorShape.PointingHandCursor)
            self.m_cover.setToolTip("Clic para abrir reproductor externo")
            self.m_cover.installEventFilter(self)
        hl.addWidget(self.m_cover, 0, Qt.AlignmentFlag.AlignVCenter)

        info = QVBoxLayout()
        info.setSpacing(4)
        self.m_title = ElidedLabel("Sin reproducción", Qt.TextElideMode.ElideRight, hero)
        self.m_title.setStyleSheet("font-size: 18px; font-weight: 700; color: #F5F5F7; background: transparent;")
        self.m_artist = ElidedLabel("Abre Spotify, YouTube o navegador", Qt.TextElideMode.ElideRight, hero)
        self.m_artist.setStyleSheet("font-size: 13px; color: rgba(255,255,255,158); background: transparent;")
        self.m_source_lbl = QLabel("Fuente: Sistema", hero)
        self.m_source_lbl.setStyleSheet("font-size: 11px; color: rgba(255,255,255,108); background: transparent;")

        prog_row = QHBoxLayout()
        prog_row.setSpacing(8)
        self.m_pos_lbl = QLabel("0:00", hero)
        self.m_pos_lbl.setStyleSheet("font-size: 11px; color: rgba(255,255,255,120); background: transparent;")
        self.m_progress = QProgressBar(hero)
        self.m_progress.setRange(0, 1000)
        self.m_progress.setValue(0)
        self.m_progress.setTextVisible(False)
        self.m_progress.setFixedHeight(3)
        self.m_progress.setStyleSheet(
            "QProgressBar { background: rgba(255,255,255,34); border: none; border-radius: 1px; }"
            "QProgressBar::chunk { background: #FFFFFF; border-radius: 1px; }"
        )
        self.m_dur_lbl = QLabel("0:00", hero)
        self.m_dur_lbl.setStyleSheet("font-size: 11px; color: rgba(255,255,255,120); background: transparent;")
        prog_row.addWidget(self.m_pos_lbl)
        prog_row.addWidget(self.m_progress, 1)
        prog_row.addWidget(self.m_dur_lbl)

        info.addStretch()
        info.addWidget(self.m_title)
        info.addWidget(self.m_artist)
        info.addWidget(self.m_source_lbl)
        info.addSpacing(6)
        info.addLayout(prog_row)
        info.addStretch()
        hl.addLayout(info, 1)
        vl.addWidget(hero, 1)
        vl.addWidget(make_h_divider(page, margin_x=2))

        ctrl_card = QFrame(page)
        ctrl_card.setStyleSheet(_FLAT_SECTION_QSS)
        cl = QHBoxLayout(ctrl_card)
        cl.setContentsMargins(8, 6, 8, 4)
        cl.setSpacing(8)

        # Controles circulares reales (iconos vectoriales, nunca emojis ni blanco sobre blanco)
        self.btn_m_prev = QPushButton(ctrl_card)
        self.btn_m_play = QPushButton(ctrl_card)
        self.btn_m_next = QPushButton(ctrl_card)
        self.btn_m_vol_down = QPushButton("Vol -", ctrl_card)
        self.btn_m_mute = QPushButton("Mute", ctrl_card)
        self.btn_m_vol_up = QPushButton("Vol +", ctrl_card)
        self.btn_m_open_app = QPushButton("Abrir App", ctrl_card)

        self.btn_m_prev.setFixedSize(36, 36)
        self.btn_m_play.setFixedSize(42, 42)
        self.btn_m_next.setFixedSize(36, 36)
        for b in (self.btn_m_prev, self.btn_m_play, self.btn_m_next):
            b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            b.setCursor(Qt.CursorShape.PointingHandCursor)

        for b in (self.btn_m_vol_down, self.btn_m_mute, self.btn_m_vol_up, self.btn_m_open_app):
            b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            b.setFixedHeight(30)
            b.setCursor(Qt.CursorShape.PointingHandCursor)

        self.btn_m_prev.clicked.connect(self._on_prev)
        self.btn_m_play.clicked.connect(self._on_play_pause)
        self.btn_m_next.clicked.connect(self._on_next)
        self.btn_m_vol_down.clicked.connect(lambda: self._on_volume_action("down"))
        self.btn_m_mute.clicked.connect(lambda: self._on_volume_action("mute"))
        self.btn_m_vol_up.clicked.connect(lambda: self._on_volume_action("up"))
        self.btn_m_open_app.clicked.connect(self._focus_media_target)

        cl.addWidget(self.btn_m_prev)
        cl.addWidget(self.btn_m_play)
        cl.addWidget(self.btn_m_next)
        cl.addStretch()
        cl.addWidget(self.btn_m_vol_down)
        cl.addWidget(self.btn_m_mute)
        cl.addWidget(self.btn_m_vol_up)
        cl.addWidget(self.btn_m_open_app)
        vl.addWidget(ctrl_card)

        self._tab_indices["media"] = self.stack.addWidget(page)
        self._tab_nav_entries["media"] = [
            (self.btn_m_prev, self._on_prev),
            (self.btn_m_play, self._on_play_pause),
            (self.btn_m_next, self._on_next),
            (self.btn_m_vol_down, lambda: self._on_volume_action("down")),
            (self.btn_m_mute, lambda: self._on_volume_action("mute")),
            (self.btn_m_vol_up, lambda: self._on_volume_action("up")),
            (self.btn_m_open_app, self._focus_media_target),
        ]

    # ── Pestaña 6: Discord (plana OLED con divisores finos) ──────────────────
    def _build_discord_page(self) -> None:
        page = QWidget(self.stack)
        vl = QVBoxLayout(page)
        vl.setContentsMargins(4, 4, 4, 2)
        vl.setSpacing(8)

        status_row = QHBoxLayout()
        status_row.setSpacing(10)
        self.disc_dot = QLabel(page)
        self.disc_dot.setFixedSize(10, 10)
        self.disc_dot.setStyleSheet("background-color: rgba(255,255,255,70); border-radius: 5px;")
        status_row.addWidget(self.disc_dot, 0, Qt.AlignmentFlag.AlignVCenter)

        info_col = QVBoxLayout()
        info_col.setSpacing(2)
        self.disc_title_lbl = ElidedLabel("Discord Voz", Qt.TextElideMode.ElideRight, page)
        self.disc_title_lbl.setStyleSheet("font-size: 16px; font-weight: 700; color: #F5F5F7; background: transparent;")
        self.disc_sub_lbl = ElidedLabel("Desconectado • Local RPC bajo demanda", Qt.TextElideMode.ElideRight, page)
        self.disc_sub_lbl.setStyleSheet("font-size: 12px; color: rgba(255,255,255,140); background: transparent;")
        info_col.addWidget(self.disc_title_lbl)
        info_col.addWidget(self.disc_sub_lbl)
        status_row.addLayout(info_col, 1)

        self.disc_mic_badge = QLabel("Mic activo", page)
        self.disc_mic_badge.setStyleSheet(
            "background: rgba(255,255,255,14); color: rgba(255,255,255,190); "
            "border-radius: 9px; padding: 3px 9px; font-size: 11px; font-weight: 600;"
        )
        self.disc_audio_badge = QLabel("Audio OK", page)
        self.disc_audio_badge.setStyleSheet(
            "background: rgba(255,255,255,14); color: rgba(255,255,255,190); "
            "border-radius: 9px; padding: 3px 9px; font-size: 11px; font-weight: 600;"
        )
        status_row.addWidget(self.disc_mic_badge)
        status_row.addWidget(self.disc_audio_badge)
        vl.addLayout(status_row)
        vl.addWidget(make_h_divider(page, margin_x=2))

        self.disc_hint_lbl = QLabel(
            "Usa Ctrl+Alt+D en cualquier momento para controlar tu llamada sobre el juego.",
            page,
        )
        self.disc_hint_lbl.setObjectName("Muted")
        self.disc_hint_lbl.setWordWrap(True)
        vl.addWidget(self.disc_hint_lbl)
        vl.addStretch(1)
        vl.addWidget(make_h_divider(page, margin_x=2))

        btn_row = QHBoxLayout()
        btn_row.setSpacing(8)
        self.btn_disc_join = QPushButton("Unirme", page)
        self.btn_disc_mute = QPushButton("Mute", page)
        self.btn_disc_deaf = QPushButton("Sordo", page)
        self.btn_disc_leave = QPushButton("Colgar", page)
        self.btn_disc_refresh = QPushButton("Actualizar", page)
        self.btn_disc_settings = QPushButton("Ajustes", page)

        for b in (
            self.btn_disc_join,
            self.btn_disc_mute,
            self.btn_disc_deaf,
            self.btn_disc_leave,
            self.btn_disc_refresh,
            self.btn_disc_settings,
        ):
            b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            b.setFixedHeight(32)
            b.setCursor(Qt.CursorShape.PointingHandCursor)

        def _act_join() -> None:
            self.disc_sub_lbl.setText("Conectando a voz...")
            if self._on_discord_join:
                self._on_discord_join()

        def _act_mute() -> None:
            self.disc_sub_lbl.setText("Cambiando micrófono...")
            if self._on_discord_mute:
                self._on_discord_mute()

        def _act_deafen() -> None:
            self.disc_sub_lbl.setText("Cambiando audio...")
            if self._on_discord_deafen:
                self._on_discord_deafen()

        def _act_leave() -> None:
            self.disc_sub_lbl.setText("Desconectando...")
            if self._on_discord_leave:
                self._on_discord_leave()

        def _act_refresh() -> None:
            self.disc_sub_lbl.setText("Actualizando estado...")
            if self._on_discord_refresh:
                self._on_discord_refresh()

        self.btn_disc_join.clicked.connect(_act_join)
        self.btn_disc_mute.clicked.connect(_act_mute)
        self.btn_disc_deafen = self.btn_disc_deaf
        self.btn_disc_deaf.clicked.connect(_act_deafen)
        self.btn_disc_leave.clicked.connect(_act_leave)
        self.btn_disc_refresh.clicked.connect(_act_refresh)
        self.btn_disc_settings.clicked.connect(
            lambda: self._on_open_discord_settings() if self._on_open_discord_settings else None
        )

        btn_row.addWidget(self.btn_disc_join, 1)
        btn_row.addWidget(self.btn_disc_mute)
        btn_row.addWidget(self.btn_disc_deaf)
        btn_row.addWidget(self.btn_disc_leave)
        btn_row.addWidget(self.btn_disc_refresh)
        btn_row.addWidget(self.btn_disc_settings)
        vl.addLayout(btn_row)

        self._tab_indices["discord"] = self.stack.addWidget(page)
        self._tab_nav_entries["discord"] = [
            (self.btn_disc_join, _act_join),
            (self.btn_disc_mute, _act_mute),
            (self.btn_disc_deaf, _act_deafen),
            (self.btn_disc_leave, _act_leave),
            (self.btn_disc_refresh, _act_refresh),
            (self.btn_disc_settings, lambda: self._on_open_discord_settings() if self._on_open_discord_settings else None),
        ]

    def update_discord_state(
        self,
        state: object,
        target_name: str = "",
        enabled: bool = False,
        message: str = "",
    ) -> None:
        self._discord_enabled = bool(enabled)
        connected = bool(getattr(state, "connected", False))
        in_call = bool(getattr(state, "in_call", False))
        muted = bool(getattr(state, "muted", False))
        deafened = bool(getattr(state, "deafened", False))
        ch_name = str(getattr(state, "channel_name", "") or "")
        g_name = str(getattr(state, "guild_name", "") or "")
        self._discord_in_call = in_call
        self._discord_muted = muted
        self._discord_deafened = deafened

        target = target_name or "Discord"
        if in_call:
            display_ch = f"{g_name} · {ch_name}" if (g_name and ch_name) else (ch_name or target)
            self.disc_title_lbl.setText(f"En llamada · {display_ch}")
            self.disc_sub_lbl.setText(message or "Conectado por Discord Local RPC")
            self.disc_dot.setStyleSheet(f"background-color: {SEMANTIC_LOW}; border-radius: 5px;")
        elif connected:
            self.disc_title_lbl.setText(f"Discord listo · {target}")
            self.disc_sub_lbl.setText(message or "Canal objetivo preparado • Pulsa [Unirme]")
            self.disc_dot.setStyleSheet("background-color: #6BA4C8; border-radius: 5px;")
        elif enabled:
            self.disc_title_lbl.setText(f"Discord · {target}")
            self.disc_sub_lbl.setText(message or "Sin conexión RPC activa • Pulsa Actualizar o Unirme")
            self.disc_dot.setStyleSheet(f"background-color: {SEMANTIC_MEDIUM}; border-radius: 5px;")
        else:
            self.disc_title_lbl.setText("Discord desactivado")
            self.disc_sub_lbl.setText(message or "Configúralo en Ajustes → Integraciones → Discord")
            self.disc_dot.setStyleSheet("background-color: rgba(255,255,255,70); border-radius: 5px;")

        self.btn_disc_join.setText("Unirme" if (connected or in_call) else "Abrir y unir")
        self.btn_disc_mute.setText("Desmutear" if muted else "Mute")
        self.btn_disc_deaf.setText("Activar" if deafened else "Sordo")
        self.disc_mic_badge.setText("Mic mutado" if muted else "Mic activo")
        self.disc_audio_badge.setText("Ensordecido" if deafened else "Audio OK")
        self.disc_mic_badge.setStyleSheet(
            f"background: {'rgba(229,115,115,32)' if muted else 'rgba(255,255,255,14)'}; "
            f"color: {SEMANTIC_HIGH if muted else 'rgba(255,255,255,190)'}; "
            "border-radius: 9px; padding: 3px 9px; font-size: 11px; font-weight: 600;"
        )
        self.disc_audio_badge.setStyleSheet(
            f"background: {'rgba(229,115,115,32)' if deafened else 'rgba(255,255,255,14)'}; "
            f"color: {SEMANTIC_HIGH if deafened else 'rgba(255,255,255,190)'}; "
            "border-radius: 9px; padding: 3px 9px; font-size: 11px; font-weight: 600;"
        )
        self.btn_disc_join.setEnabled(bool(enabled))
        self.btn_disc_mute.setEnabled(bool(enabled))
        self.btn_disc_deaf.setEnabled(bool(enabled))
        self.btn_disc_leave.setEnabled(bool(enabled))
        self._refresh_focus_styles()

    # ── Gestión de pestañas y eventos ────────────────────────────────────────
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
        self._nav_entries = self._tab_nav_entries.get(tab_id, [])
        self._nav_items = [b for b, _ in self._nav_entries]
        self._focus_idx = 0
        self._refresh_focus_styles()
        if tab_id == "discord" and self._on_discord_refresh is not None and self._discord_enabled:
            self._on_discord_refresh()

    def step_tab(self, delta: int) -> None:
        idx = self.TABS_ORDER.index(self._current_tab) if self._current_tab in self.TABS_ORDER else 0
        nxt = self.TABS_ORDER[(idx + delta) % len(self.TABS_ORDER)]
        self.switch_tab(nxt)

    def set_perf_overlay_active(self, active: bool) -> None:
        is_on = bool(active)
        if hasattr(self, "btn_perf_overlay") and self.btn_perf_overlay is not None:
            self.btn_perf_overlay.setChecked(is_on)
            self.btn_perf_overlay.setText("Overlay ON (Ctrl+Alt+O)" if is_on else "Overlay (Ctrl+Alt+O)")
            self._refresh_focus_styles()

    def _focus_media_target(self) -> None:
        if self._on_focus_media_app is not None:
            self._on_focus_media_app()

    def eventFilter(self, obj, event) -> bool:
        if (
            self._on_focus_media_app is not None
            and event.type() == QEvent.Type.MouseButtonPress
            and event.button() == Qt.MouseButton.LeftButton
            and obj is getattr(self, "m_cover", None)
        ):
            self._on_focus_media_app()
            return True
        if obj is getattr(self, "tab_capsule", None) and event.type() == QEvent.Type.Wheel:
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
            key = ev.key()
            if key == Qt.Key.Key_Tab:
                self.step_tab(1)
                ev.accept()
                return True
            if key == Qt.Key.Key_Backtab:
                self.step_tab(-1)
                ev.accept()
                return True
        return super().event(ev)

    def keyPressEvent(self, event) -> None:
        k = event.key()
        if k in (Qt.Key.Key_Q, Qt.Key.Key_BracketLeft, Qt.Key.Key_PageUp):
            self.step_tab(-1)
            event.accept()
            return
        if k in (Qt.Key.Key_E, Qt.Key.Key_BracketRight, Qt.Key.Key_PageDown):
            self.step_tab(1)
            event.accept()
            return
        if k in (Qt.Key.Key_Up, Qt.Key.Key_Left):
            self.navigate("left")
            event.accept()
            return
        if k in (Qt.Key.Key_Down, Qt.Key.Key_Right):
            self.navigate("right")
            event.accept()
            return
        if k in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            self.navigate("confirm")
            event.accept()
            return
        if k in (Qt.Key.Key_Escape, Qt.Key.Key_Backspace):
            self.navigate("back")
            event.accept()
            return
        super().keyPressEvent(event)

    # ── Actualización de datos y tema ────────────────────────────────────────
    def set_game_context(self, active: bool, game_name: str = "") -> None:
        self._game_name = (game_name or "").strip() if active else ""
        self.clock_lbl.setText(datetime.now().strftime("%H:%M"))
        if self._game_name:
            self.game_badge.setText(self._game_name[:18])
        else:
            self.game_badge.setText("Modo Gamer")

    def set_active_display_profile(self, profile_key: str) -> None:
        self._active_profile = profile_key or ""
        self._refresh_focus_styles()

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
            label = info
            for entry in self._profile_entries:
                if str(entry.get("id") or "") == info:
                    label = str(entry.get("name") or info)
                    break
            self.display_status_lbl.setText(label[:26])
            self._refresh_focus_styles()
        else:
            self.display_status_lbl.setText(info[:26] if info else "Error")

    def set_status_text(self, text: str) -> None:
        self.display_status_lbl.setText(text[:28])

    def update_metrics(self, m: dict) -> None:
        if not isinstance(m, dict):
            return
        self.clock_lbl.setText(datetime.now().strftime("%H:%M"))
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
        rows_data = {
            "cpu": (cpu_p, f"{cpu_p:.0f}%"),
            "gpu": (gpu_p, f"{gpu_p:.0f}%"),
            "vram": (vram_p, vram_txt),
            "ram": (ram_p, ram_txt),
        }
        for key, (pct, txt) in rows_data.items():
            _lbl, bar, val = self._metric_rows[key]
            clamped = max(0, min(100, int(round(pct))))
            if bar.value() != clamped:
                bar.setValue(clamped)
            if val.text() != txt:
                val.setText(txt)
            if pct >= 95:
                bar_col = SEMANTIC_HIGH
            elif pct >= 78:
                bar_col = SEMANTIC_MEDIUM
            else:
                bar_col = "#E5E7EE" if key in ("gpu", "cpu") else SEMANTIC_PROGRESS
            _apply_cached_style(
                bar,
                bar_col,
                "QProgressBar { background: rgba(255,255,255,22); border: none; border-radius: 2px; }"
                f"QProgressBar::chunk {{ background: {bar_col}; border-radius: 2px; }}",
            )

        def _update_thermal_card(
            key: str,
            temp_val: object,
            warn_t: float,
            crit_t: float,
            detail_txt: str,
        ) -> None:
            big = self._temp_badges.get(key)
            st = self._temp_status_lbls.get(key)
            det = self._temp_detail_lbls.get(key)
            card = self._temp_cards.get(key)
            if det is not None and det.text() != detail_txt:
                det.setText(detail_txt)
            if card is not None:
                # Tarjeta tonal neutra sin borde de neón
                _apply_cached_style(card, "thermal_card_neutral", _THERMAL_CARD_QSS)
            if temp_val is None:
                if big is not None:
                    if big.text() != "N/D °C":
                        big.setText("N/D °C")
                    _apply_cached_style(
                        big,
                        "temp_none",
                        "font-size: 24px; font-weight: 600; color: rgba(255,255,255,148); background: transparent;",
                    )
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
                tier_key = "crit"
                dot_fg, num_fg, st_txt, bg_badge = SEMANTIC_HIGH, "#FDE8E8", "● ALTA", "rgba(229,115,115,32)"
            elif tf >= warn_t:
                tier_key = "warn"
                dot_fg, num_fg, st_txt, bg_badge = SEMANTIC_MEDIUM, "#FBF0DC", "● Cálida", "rgba(234,179,101,32)"
            else:
                tier_key = "ok"
                dot_fg, num_fg, st_txt, bg_badge = SEMANTIC_LOW, "#DCEFE3", "● Óptima", "rgba(111,207,151,26)"
            if big is not None:
                big_txt = f"{tf:.0f}°C"
                if big.text() != big_txt:
                    big.setText(big_txt)
                _apply_cached_style(
                    big,
                    f"temp_{tier_key}",
                    f"font-size: 26px; font-weight: 600; color: {num_fg}; background: transparent;",
                )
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
            if gpu_t is None:
                th_col = "#9E9EA8"
            elif float(gpu_t) >= 85.0:
                th_col = SEMANTIC_HIGH
            elif float(gpu_t) >= 72.0:
                th_col = SEMANTIC_MEDIUM
            else:
                th_col = SEMANTIC_LOW
            if th_col != self._last_thermo_col:
                self._last_thermo_col = th_col
                self.gpu_thermo_icon.setPixmap(get_icon("thermometer", 15, th_col).pixmap(15, 15))

        if cpu_t is None:
            cpu_big = self._temp_badges.get("cpu")
            cpu_st = self._temp_status_lbls.get("cpu")
            cpu_det = self._temp_detail_lbls.get("cpu")
            cpu_card = self._temp_cards.get("cpu")
            if cpu_card is not None:
                _apply_cached_style(cpu_card, "thermal_card_neutral", _THERMAL_CARD_QSS)
            if cpu_big is not None:
                cpu_big_txt = f"Carga {cpu_p:.0f}%"
                if cpu_big.text() != cpu_big_txt:
                    cpu_big.setText(cpu_big_txt)
                _apply_cached_style(
                    cpu_big,
                    "cpu_load",
                    "font-size: 26px; font-weight: 600; color: #F5F5F7; background: transparent;",
                )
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
        fps_str = f"{float(fps):.0f} FPS" if fps is not None else "-- FPS"
        hz_str = f"{float(hz):.0f} Hz" if hz is not None else "-- Hz"
        self.perf_fps_lbl.setText(f"{fps_str} • {hz_str}")

        gname = str(m.get("gpu_name") or "GPU")
        clk_s = f" • {int(gpu_clk)} MHz" if gpu_clk is not None else ""
        pwr_s = f" • {float(pwr):.0f}W" if pwr is not None else ""
        self.perf_footer_lbl.setText(f"{gname[:26]}{clk_s}{pwr_s}")

    def update_media(self, snap: MediaSnapshot, artwork: Optional[QImage], theme: ThemeSpec) -> None:
        self._theme = theme
        self._is_playing = bool(snap.is_playing)
        if snap.source == "none":
            self.m_title.setText("Sin reproducción")
            self.m_artist.setText("Abre Spotify, YouTube o navegador")
            self.m_source_lbl.setText("Fuente: Sin señal activa")
            self.update_position(0, 0)
        else:
            self.m_title.setText(snap.title)
            self.m_artist.setText(snap.artist or snap.app_name or "Sistema")
            self.m_source_lbl.setText(f"Fuente: {snap.app_name or snap.source}")

        if theme.id.endswith("_oled_gaming"):
            # Modo OLED gaming: sin halo radial detrás de la carátula para mínimo consumo y negro puro
            self.m_cover.set_aura_colors(QColor("#C8CDD8"), QColor("#6B7280"), is_dark=True, glow_strength=0.0)
        elif theme.is_album_aura:
            self.m_cover.set_aura_colors(self._aura_primary, self._aura_secondary, is_dark=True)
        else:
            acc = QColor(theme.accent) if theme.accent != "#FFFFFF" else QColor("#6BA4C8")
            self.m_cover.set_aura_colors(acc, acc.darker(135), is_dark=True, glow_strength=0.45)

        art_key = artwork.cacheKey() if (artwork is not None and not artwork.isNull()) else None
        if art_key != self._last_art_key or (art_key is None and self._current_art is not None):
            self._last_art_key = art_key
            self._current_art = artwork
            if artwork is not None and not artwork.isNull():
                self.m_cover.setPixmap(_round_cover(artwork, 104, 13))
            else:
                self.m_cover.setPixmap(None)
        self._refresh_focus_styles()

    def update_position(self, pos_ms: int, dur_ms: int) -> None:
        pos = max(0, int(pos_ms))
        dur = max(0, int(dur_ms))
        self.m_pos_lbl.setText(_fmt_ms(pos))
        self.m_dur_lbl.setText(_fmt_ms(dur))
        if dur > 0:
            val = max(0, min(1000, int(round((pos / dur) * 1000))))
            self.m_progress.setValue(val)
        else:
            self.m_progress.setValue(0)

    def _make_device_row(
        self,
        parent: QWidget,
        icon_name: str,
        title: str,
        subtitle: str,
        badge_text: str,
        percent: Optional[int],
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
                if pct is not None:
                    badge = f"{int(pct)}%{' ⚡' if chg else ''}"
                elif transport == "USB":
                    badge = "USB ⚡"
                elif transport == "XINPUT":
                    badge = "XInput"
                else:
                    badge = "OK"
                sub = transport or "Activo"
                row = self._make_device_row(
                    self._ctrl_list_container,
                    "gamepad",
                    name,
                    sub,
                    badge,
                    int(pct) if pct is not None else None,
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
                ico_name = "headphones" if "audio" in kind.lower() else "bluetooth"
                row = self._make_device_row(
                    self._bt_list_container,
                    ico_name,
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
            prefix = f"({count}) " if count > 1 else ""
            self.ctrl_name_lbl.setText(f"{prefix}{name[:22]}")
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
            aname = str(audio.get("name") or "Audífonos BT")
            apct = audio.get("percent")
            self.audio_name_lbl.setText(aname[:20])
            self.audio_pct_lbl.setText(f"{int(apct)}%" if apct is not None else "OK")
            self.audio_bat_ico.setPixmap(draw_battery_pixmap(int(apct) if apct is not None else None, "#F5F5F7"))
        elif isinstance(bt_list, list) and bt_list:
            first = bt_list[0]
            aname = str(first.get("name") or "Bluetooth")
            apct = first.get("percent")
            self.audio_name_lbl.setText(aname[:20])
            self.audio_pct_lbl.setText(f"{int(apct)}%" if apct is not None else "BT")
            self.audio_bat_ico.setPixmap(draw_battery_pixmap(int(apct) if apct is not None else None, "#F5F5F7"))
        else:
            self.audio_name_lbl.setText("Bluetooth: Ninguno")
            self.audio_pct_lbl.setText("--%")
            self.audio_bat_ico.setPixmap(draw_battery_pixmap(None, "#9BA2B2"))

        self._render_devices_lists(self._last_batteries)

    def navigate(self, action: str) -> None:
        act = (action or "").strip().lower()
        if act == "tab_prev":
            self.step_tab(-1)
            return
        if act == "tab_next":
            self.step_tab(1)
            return
        if not self._nav_entries:
            if act == "back":
                self._on_close()
            return
        if act in ("up", "left"):
            self._focus_idx = (self._focus_idx - 1) % len(self._nav_entries)
            self._refresh_focus_styles()
            if self._current_tab == "games":
                btn, _ = self._nav_entries[self._focus_idx]
                self.games_scroll.ensureWidgetVisible(btn, 24, 0)
        elif act in ("down", "right"):
            self._focus_idx = (self._focus_idx + 1) % len(self._nav_entries)
            self._refresh_focus_styles()
            if self._current_tab == "games":
                btn, _ = self._nav_entries[self._focus_idx]
                self.games_scroll.ensureWidgetVisible(btn, 24, 0)
        elif act == "confirm":
            _btn, cb = self._nav_entries[self._focus_idx]
            cb()
        elif act == "back":
            self._on_close()

    def scroll_by_right_stick(self, dx: float, dy: float) -> None:
        """Desplaza listas u horizontalmente según la pestaña activa con el stick derecho."""
        if self._current_tab == "games":
            axis = dx if abs(dx) >= 0.25 else dy
            if abs(axis) >= 0.25:
                bar = self.games_scroll.horizontalScrollBar()
                bar.setValue(bar.value() + int(round(axis * 36)))
        elif self._current_tab == "perf":
            if abs(dy) >= 0.25:
                bar = self.perf_scroll.verticalScrollBar()
                bar.setValue(bar.value() + int(round(dy * 32)))
        elif self._current_tab == "devices":
            if abs(dy) >= 0.25:
                step = int(round(dy * 28))
                for sc in (self._ctrl_scroll, self._bt_scroll):
                    if sc is not None:
                        vbar = sc.verticalScrollBar()
                        vbar.setValue(vbar.value() + step)

    def apply_theme(self, theme: ThemeSpec) -> None:
        self._theme = theme
        self.tab_capsule.set_indicator_style("dot")
        self.tab_capsule.set_colors("#FFFFFF", is_dark=True, radius=10.0, dot_color="#FFFFFF")
        self.btn_close.setIcon(get_icon("close", 13, "#C8CDD8"))
        if hasattr(self, "m_cover") and isinstance(self.m_cover, AuraCoverWidget) and theme.id.endswith("_oled_gaming"):
            self.m_cover.set_aura_colors(QColor("#C8CDD8"), QColor("#6B7280"), is_dark=True, glow_strength=0.0)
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

        prof_map = {btn: pid for pid, btn in self._profile_buttons}
        play_ico_name = "pause" if self._is_playing else "play"

        for idx, (btn, _) in enumerate(self._nav_entries):
            focused = idx == self._focus_idx
            is_active_prof = bool(self._active_profile and prof_map.get(btn) == self._active_profile)
            is_hdr_on = bool(btn.property("hdr_on"))

            # Tarjetas de juegos: anillo fino blanco 1.5px al enfocar
            if btn in self._game_card_btns:
                if focused:
                    _apply_cached_style(
                        btn,
                        ("game_card", True),
                        "QPushButton { background-color: #111116; border: 1.5px solid #FFFFFF; border-radius: 13px; padding: 0px; }",
                    )
                else:
                    _apply_cached_style(
                        btn,
                        ("game_card", False),
                        "QPushButton { background-color: #0A0A0D; border: 1.5px solid transparent; border-radius: 13px; padding: 0px; }"
                        "QPushButton:hover { background-color: #141418; }",
                    )
                continue

            # Controles circulares del Reproductor HUD (iconos contrastados SIEMPRE!)
            if btn is self.btn_m_play:
                bdr = "2px solid #FFFFFF" if focused else "none"
                _apply_cached_style(
                    btn,
                    ("m_play", focused),
                    f"QPushButton {{ background-color: #FFFFFF; color: #0A0A0D; border: {bdr}; border-radius: 21px; padding: 0px; }}"
                    "QPushButton:hover { background-color: #E5E7EE; }",
                )
                _apply_cached_icon(btn, (play_ico_name, 18, "#0A0A0D"), play_ico_name, 18, "#0A0A0D")
                continue

            if btn in (self.btn_m_prev, self.btn_m_next):
                ico_key = "prev" if btn is self.btn_m_prev else "next"
                if focused:
                    _apply_cached_style(
                        btn,
                        ("m_nav", True),
                        "QPushButton { background-color: #FFFFFF; border: none; border-radius: 18px; padding: 0px; }",
                    )
                    _apply_cached_icon(btn, (ico_key, 15, "#0A0A0D"), ico_key, 15, "#0A0A0D")
                else:
                    _apply_cached_style(
                        btn,
                        ("m_nav", False),
                        "QPushButton { background-color: #141418; border: none; border-radius: 18px; padding: 0px; }"
                        "QPushButton:hover { background-color: #222228; }",
                    )
                    _apply_cached_icon(btn, (ico_key, 15, "#F5F5F7"), ico_key, 15, "#F5F5F7")
                continue

            # Botón primario Pasar a Modo Escritorio / Overlay / Perfil Activo
            is_overlay_on = btn is self.btn_perf_overlay and btn.isChecked()
            rad = 14 if btn in (self.btn_dev_desktop, self.btn_dev_close, self.btn_perf_overlay, self.btn_playnite, self.btn_m_vol_down, self.btn_m_mute, self.btn_m_vol_up, self.btn_m_open_app) else 10
            pad = "0px 14px" if btn in (self.btn_perf_overlay, self.btn_playnite, self.btn_dev_close) else "0px 10px"
            highlighted = bool(focused or is_active_prof or is_hdr_on or is_overlay_on)
            if highlighted:
                _apply_cached_style(
                    btn,
                    ("action", True, rad, pad),
                    f"QPushButton {{ background-color: #FFFFFF; color: #0A0A0D; "
                    f"border: none; border-radius: {rad}px; font-weight: 700; padding: {pad}; }}"
                    f"QPushButton:hover {{ background-color: #E5E7EE; }}",
                )
            else:
                _apply_cached_style(
                    btn,
                    ("action", False, rad, pad),
                    f"QPushButton {{ background-color: #141418; color: #F5F5F7; "
                    f"border: none; border-radius: {rad}px; font-weight: 600; padding: {pad}; }}"
                    f"QPushButton:hover {{ background-color: #222228; }}",
                )


MiniGameBarWidget = GamerHubWidget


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
                if c_t is not None:
                    badge_txt = f"Temp GPU {_fmt_opt(g_t, '°C')} · CPU {_fmt_opt(c_t, '°C')}"
                else:
                    badge_txt = f"Temp GPU {_fmt_opt(g_t, '°C')}"
            else:
                v_pct = float(payload.get("vram_percent") or 0.0)
                r_pct = float(payload.get("ram_percent") or 0.0)
                badge_txt = f"VRAM {v_pct:.0f}% · RAM {r_pct:.0f}%"
        self.metric_badge.setText(badge_txt)

        cpu_p = payload.get("cpu_usage_percent")
        cpu_t = payload.get("cpu_temp_c")
        gpu_p = payload.get("gpu_usage_percent")
        gpu_t = payload.get("gpu_temp_c")
        vram_p = float(payload.get("vram_percent") or 0.0)
        ram_p = float(payload.get("ram_percent") or 0.0)
        fps = payload.get("fps")
        hz = payload.get("refresh_rate_hz")

        if cpu_t is not None:
            self.chip_cpu.setText(f"CPU {_fmt_opt(cpu_p, '%')} · {_fmt_opt(cpu_t, '°')}")
        else:
            self.chip_cpu.setText(f"CPU {_fmt_opt(cpu_p, '%')}")
        self.chip_gpu.setText(f"GPU {_fmt_opt(gpu_p, '%')} · {_fmt_opt(gpu_t, '°')}")
        self.chip_vram.setText(f"VRAM {vram_p:.0f}%")
        self.chip_ram.setText(f"RAM {ram_p:.0f}%")
        self.chip_fps.setText(
            f"{float(fps):.0f} FPS" if fps is not None else (f"{float(hz):.0f} Hz" if hz is not None else "-- FPS")
        )

        top = payload.get("top_process")
        if isinstance(top, dict) and top.get("name"):
            name = str(top.get("name"))
            ram_mb = float(top.get("ram_mb") or 0.0)
            self.proc_lbl.setText(f"{name} ({ram_mb:,.0f} MB)")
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
