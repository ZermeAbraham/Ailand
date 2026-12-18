"""HUD de Modo Gamer en estética OLED Obsidian Minimal (5 pestañas) y Alerta de Recursos."""

from __future__ import annotations

import time
from datetime import datetime
from typing import Callable, Optional

from PySide6.QtCore import QEvent, QRectF, Qt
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

from app.glass import _extract_dominant_rgb, make_radial_glow_pixmap
from app.icons import get_icon
from app.services.media_service import MediaSnapshot
from app.themes import ThemeSpec
from app.ui.motion import SlidingNavCapsule


def _round_cover(img: QImage, size: int, radius: int = 10) -> QPixmap:
    src = QPixmap.fromImage(img).scaled(
        size, size, Qt.AspectRatioMode.KeepAspectRatioByExpanding, Qt.TransformationMode.SmoothTransformation
    )
    out = QPixmap(size, size)
    out.fill(Qt.GlobalColor.transparent)
    p = QPainter(out)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    clip = QPainterPath()
    clip.addRoundedRect(0, 0, size, size, radius, radius)
    p.setClipPath(clip)
    p.drawPixmap((size - src.width()) // 2, (size - src.height()) // 2, src)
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


class _HudMediaHeroFrame(QFrame):
    """Contenedor del reproductor HUD con resplandor radial difuso (64x64) detrás de la portada."""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setObjectName("Card")
        self._glow_pixmap: Optional[QPixmap] = None
        self._glow_color = QColor("#8E9AAF")

    def set_glow_color(self, color: QColor) -> None:
        if color == self._glow_color and self._glow_pixmap is not None:
            return
        self._glow_color = QColor(color)
        self._glow_pixmap = make_radial_glow_pixmap(self._glow_color, size=64, peak_alpha=0.22)
        self.update()

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        r = QRectF(0.0, 0.0, float(self.width()), float(self.height()))
        clip = QPainterPath()
        clip.addRoundedRect(r, 12.0, 12.0)
        p.fillPath(clip, QColor(10, 10, 13, 255))
        if self._glow_pixmap is not None and not self._glow_pixmap.isNull():
            p.setClipPath(clip)
            p.drawPixmap(QRectF(-20.0, -24.0, 210.0, 210.0), self._glow_pixmap, QRectF(0, 0, 64, 64))
        p.end()
        super().paintEvent(event)


class GamerHubWidget(QWidget):
    """Dashboard Modo Gamer (700x330) OLED Obsidian Minimal en 5 pestañas con LB/RB, D-Pad y Stick Derecho."""

    TABS_ORDER: tuple[str, ...] = ("perf", "games", "display", "devices", "media")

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
        self._games_entries: list = []
        self._hdr_entries: list[tuple[QPushButton, Callable[[], None], bool]] = []
        self._profile_entries: list[dict[str, object]] = []
        self._profile_buttons: list[tuple[str, QPushButton]] = []

        self._theme: Optional[ThemeSpec] = None
        self._current_tab = "perf"
        self._focus_idx = 0
        self._game_name = ""
        self._active_profile = ""
        self._is_switching_display = False
        self._last_art_key: Optional[int] = None
        self._current_art: Optional[QImage] = None
        self._last_wheel_mono = 0.0
        self._last_batteries: dict = {}
        self._ctrl_scroll: Optional[QScrollArea] = None
        self._bt_scroll: Optional[QScrollArea] = None

        self._tab_buttons: dict[str, QPushButton] = {}
        self._tab_indices: dict[str, int] = {}
        self._tab_nav_entries: dict[str, list[tuple[QPushButton, Callable[[], None]]]] = {}
        self._nav_entries: list[tuple[QPushButton, Callable[[], None]]] = []
        self._nav_items: list[QPushButton] = []

        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 10, 16, 10)
        root.setSpacing(6)

        # ── Cabecera superior con pestañas [LB] ... [RB] (OLED punto blanco, sin cápsula ni recorte) ──
        hdr = QHBoxLayout()
        hdr.setSpacing(6)

        self.lb_cap = QLabel("LB", self)
        self.lb_cap.setObjectName("MacKeycap")
        self.lb_cap.setToolTip("Pestaña anterior (L1 / LB / Q)")
        hdr.addWidget(self.lb_cap)

        self.tab_capsule = SlidingNavCapsule(self)
        self.tab_capsule.set_colors("#FFFFFF", True, indicator_mode="dot")
        self.tab_capsule.installEventFilter(self)
        tc_lay = QHBoxLayout(self.tab_capsule)
        tc_lay.setContentsMargins(2, 0, 2, 5)
        tc_lay.setSpacing(2)

        tabs_meta = (
            ("perf", "Rendimiento"),
            ("games", "Juegos"),
            ("display", "Pantallas"),
            ("devices", "Dispositivos"),
            ("media", "Reproductor"),
        )
        for tid, label in tabs_meta:
            btn = QPushButton(label, self.tab_capsule)
            btn.setObjectName("NavBtn")
            btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setProperty("active", tid == self._current_tab)
            btn.setSizePolicy(QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Fixed)
            btn.setMinimumHeight(24)
            btn.setStyleSheet(
                "QPushButton { background: transparent; border: none; padding: 3px 8px; "
                "font-size: 12px; font-weight: 500; color: rgba(255,255,255,148); }"
                "QPushButton[active='true'] { color: #FFFFFF; font-weight: 700; }"
                "QPushButton:hover { color: #FFFFFF; }"
            )
            btn.clicked.connect(lambda _=False, t=tid: self.switch_tab(t))
            self._tab_buttons[tid] = btn
            tc_lay.addWidget(btn)
        hdr.addWidget(self.tab_capsule)

        self.rb_cap = QLabel("RB", self)
        self.rb_cap.setObjectName("MacKeycap")
        self.rb_cap.setToolTip("Siguiente pestaña (R1 / RB / E)")
        hdr.addWidget(self.rb_cap)

        hdr.addStretch(1)

        self.game_badge = QLabel("Modo Gamer", self)
        self.game_badge.setObjectName("Muted")
        hdr.addWidget(self.game_badge)

        self.clock_lbl = QLabel(datetime.now().strftime("%H:%M"), self)
        self.clock_lbl.setObjectName("TitleMd")
        hdr.addWidget(self.clock_lbl)

        self.btn_desktop = QPushButton("Escritorio", self)
        self.btn_desktop.setObjectName("ChipBtn")
        self.btn_desktop.setFixedHeight(24)
        self.btn_desktop.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.btn_desktop.setToolTip("Salir a Modo Escritorio")
        if self._on_open_desktop_hub is not None:
            self.btn_desktop.clicked.connect(self._on_open_desktop_hub)
        else:
            self.btn_desktop.setVisible(False)
        hdr.addWidget(self.btn_desktop)

        self.btn_close = QPushButton(self)
        self.btn_close.setObjectName("GhostBtn")
        self.btn_close.setFixedSize(24, 24)
        self.btn_close.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.btn_close.setIcon(get_icon("close", 12, "#F5F5F7"))
        self.btn_close.setToolTip("Cerrar HUD (B / Esc)")
        self.btn_close.clicked.connect(self._on_close)
        hdr.addWidget(self.btn_close)

        root.addLayout(hdr)

        top_div = QFrame(self)
        top_div.setObjectName("Divider")
        top_div.setFixedHeight(1)
        root.addWidget(top_div)

        # ── Contenido de 5 pestañas ──────────────────────────────────────────
        self.stack = QStackedWidget(self)
        self._build_perf_page()
        self._build_games_page()
        self._build_display_page()
        self._build_devices_page()
        self._build_media_page()
        root.addWidget(self.stack, 1)

        # ── Barra inferior discreta de ayuda ─────────────────────────────────
        foot = QHBoxLayout()
        foot.setContentsMargins(2, 0, 2, 0)
        foot.setSpacing(8)
        self.hint_lbl = QLabel(
            "LB/RB Pestañas  •  D-Pad Navegar  •  RS Desplazar  •  A Confirmar  •  B Cerrar", self
        )
        self.hint_lbl.setObjectName("Muted")
        self.gamer_badge = QLabel("LISTO", self)
        self.gamer_badge.setObjectName("Muted")
        foot.addWidget(self.hint_lbl, 1)
        foot.addWidget(self.gamer_badge)
        root.addLayout(foot)

        self.switch_tab("perf")

    # ── Construcción de pestañas ─────────────────────────────────────────────
    def _build_perf_page(self) -> None:
        page = QWidget(self.stack)
        outer = QVBoxLayout(page)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(6)

        self.perf_scroll = QScrollArea(page)
        self.perf_scroll.setWidgetResizable(True)
        self.perf_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        sc_body = QWidget(self.perf_scroll)
        vl = QVBoxLayout(sc_body)
        vl.setContentsMargins(0, 0, 4, 4)
        vl.setSpacing(8)

        # ── 1) Tarjetas superiores: Térmica GPU (con termómetro discreto) + CPU y Memoria ──
        thermals_row = QHBoxLayout()
        thermals_row.setSpacing(8)
        self._temp_badges: dict[str, QLabel] = {}
        self._temp_status_lbls: dict[str, QLabel] = {}
        self._temp_detail_lbls: dict[str, QLabel] = {}
        self._temp_cards: dict[str, QFrame] = {}

        # Tarjeta GPU
        gpu_card = QFrame(sc_body)
        gpu_card.setObjectName("Card")
        gcl = QVBoxLayout(gpu_card)
        gcl.setContentsMargins(12, 10, 12, 10)
        gcl.setSpacing(5)

        top_g = QHBoxLayout()
        hlbl_g = QLabel("TÉRMICA GPU", gpu_card)
        hlbl_g.setObjectName("Muted")
        st_lbl_g = QLabel("• Óptima", gpu_card)
        st_lbl_g.setStyleSheet("color: #6FCF97; font-size: 11px; font-weight: 600; background: transparent;")
        top_g.addWidget(hlbl_g)
        top_g.addStretch()
        top_g.addWidget(st_lbl_g)
        gcl.addLayout(top_g)

        val_row_g = QHBoxLayout()
        val_row_g.setSpacing(6)
        self.gpu_thermo_icon = QLabel(gpu_card)
        self.gpu_thermo_icon.setFixedSize(16, 16)
        self.gpu_thermo_icon.setPixmap(get_icon("thermometer", 15, "#6FCF97").pixmap(15, 15))
        big_lbl_g = QLabel("--°C", gpu_card)
        big_lbl_g.setStyleSheet("font-size: 19px; font-weight: 700; color: #F5F5F7; background: transparent;")
        val_row_g.addWidget(self.gpu_thermo_icon)
        val_row_g.addWidget(big_lbl_g)
        val_row_g.addStretch()
        gcl.addLayout(val_row_g)

        det_lbl_g = QLabel("Hotspot --°C • --W", gpu_card)
        det_lbl_g.setObjectName("Muted")
        gcl.addWidget(det_lbl_g)

        self._temp_cards["gpu"] = gpu_card
        self._temp_badges["gpu"] = big_lbl_g
        self._temp_status_lbls["gpu"] = st_lbl_g
        self._temp_detail_lbls["gpu"] = det_lbl_g
        thermals_row.addWidget(gpu_card, 1)

        # Tarjeta CPU y Memoria (sin temperatura de CPU inexistente)
        cpu_card = QFrame(sc_body)
        cpu_card.setObjectName("Card")
        ccl = QVBoxLayout(cpu_card)
        ccl.setContentsMargins(12, 10, 12, 10)
        ccl.setSpacing(5)

        top_c = QHBoxLayout()
        hlbl_c = QLabel("CPU Y MEMORIA", cpu_card)
        hlbl_c.setObjectName("Muted")
        st_lbl_c = QLabel("Activo", cpu_card)
        st_lbl_c.setObjectName("Badge")
        top_c.addWidget(hlbl_c)
        top_c.addStretch()
        top_c.addWidget(st_lbl_c)
        ccl.addLayout(top_c)

        big_lbl_c = QLabel("Carga --%", cpu_card)
        big_lbl_c.setStyleSheet("font-size: 19px; font-weight: 700; color: #F5F5F7; background: transparent;")
        det_lbl_c = QLabel("RAM --%", cpu_card)
        det_lbl_c.setObjectName("Muted")
        ccl.addWidget(big_lbl_c)
        ccl.addWidget(det_lbl_c)

        self._temp_cards["cpu"] = cpu_card
        self._temp_badges["cpu"] = big_lbl_c
        self._temp_status_lbls["cpu"] = st_lbl_c
        self._temp_detail_lbls["cpu"] = det_lbl_c
        thermals_row.addWidget(cpu_card, 1)

        vl.addLayout(thermals_row)

        # ── 2) Barras detalladas de uso y memoria (4px sobrio #6BA4C8) ──────
        mem_card = QFrame(sc_body)
        mem_card.setObjectName("Card")
        ml = QVBoxLayout(mem_card)
        ml.setContentsMargins(12, 10, 12, 10)
        ml.setSpacing(7)

        self._metric_rows: dict[str, tuple[QLabel, QProgressBar, QLabel]] = {}
        for key, title in (("gpu", "Uso GPU"), ("cpu", "Uso CPU"), ("vram", "VRAM"), ("ram", "RAM")):
            row_l = QVBoxLayout()
            row_l.setSpacing(3)
            hdr_r = QHBoxLayout()
            lbl = QLabel(title, mem_card)
            lbl.setObjectName("Subtitle")
            val = QLabel("0%", mem_card)
            val.setObjectName("TitleMd")
            hdr_r.addWidget(lbl)
            hdr_r.addStretch()
            hdr_r.addWidget(val)
            bar = QProgressBar(mem_card)
            bar.setRange(0, 100)
            bar.setValue(0)
            bar.setTextVisible(False)
            bar.setFixedHeight(4)
            row_l.addLayout(hdr_r)
            row_l.addWidget(bar)
            ml.addLayout(row_l)
            self._metric_rows[key] = (lbl, bar, val)

        vl.addWidget(mem_card)
        vl.addStretch()
        self.perf_scroll.setWidget(sc_body)
        outer.addWidget(self.perf_scroll, 1)

        # ── 3) Pie con FPS, Overlay (Ctrl+Alt+O) y Playnite ─────────────────
        footer_card = QFrame(page)
        footer_card.setObjectName("Card")
        fl = QHBoxLayout(footer_card)
        fl.setContentsMargins(12, 7, 12, 7)
        fl.setSpacing(8)

        stat_col = QVBoxLayout()
        stat_col.setSpacing(1)
        self.perf_fps_lbl = QLabel("-- FPS • -- Hz", footer_card)
        self.perf_fps_lbl.setObjectName("TitleMd")
        self.perf_footer_lbl = QLabel("GPU • Clocks & Energía", footer_card)
        self.perf_footer_lbl.setObjectName("Muted")
        stat_col.addWidget(self.perf_fps_lbl)
        stat_col.addWidget(self.perf_footer_lbl)

        self.btn_perf_overlay = QPushButton("Overlay (Ctrl+Alt+O)", footer_card)
        self.btn_perf_overlay.setObjectName("ChipBtn")
        self.btn_perf_overlay.setCheckable(True)
        self.btn_perf_overlay.setFixedHeight(28)
        self.btn_perf_overlay.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        if self._on_toggle_perf_overlay is not None:
            self.btn_perf_overlay.clicked.connect(self._on_toggle_perf_overlay)
        else:
            self.btn_perf_overlay.setVisible(False)

        self.btn_playnite = QPushButton("Playnite", footer_card)
        self.btn_playnite.setObjectName("ChipBtn")
        self.btn_playnite.setFixedHeight(28)
        self.btn_playnite.setFocusPolicy(Qt.FocusPolicy.NoFocus)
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

    def _build_games_page(self) -> None:
        page = QWidget(self.stack)
        vl = QVBoxLayout(page)
        vl.setContentsMargins(0, 0, 0, 0)
        vl.setSpacing(6)

        hdr = QHBoxLayout()
        hdr.setSpacing(8)
        t_lbl = QLabel("Tus juegos (Steam / Epic)", page)
        t_lbl.setObjectName("TitleMd")
        self.games_sub_lbl = QLabel("Selecciona para abrir al instante", page)
        self.games_sub_lbl.setObjectName("Muted")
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
            "QScrollBar:horizontal { height: 3px; background: transparent; margin: 0 4px; }"
            "QScrollBar::handle:horizontal { background: rgba(255, 255, 255, 56); border-radius: 1.5px; min-width: 28px; }"
            "QScrollBar::handle:horizontal:hover { background: rgba(255, 255, 255, 110); }"
            "QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal, "
            "QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal "
            "{ width: 0px; height: 0px; background: transparent; border: none; }"
        )
        self._games_container = QWidget(self.games_scroll)
        self._games_lay = QHBoxLayout(self._games_container)
        self._games_lay.setContentsMargins(4, 2, 4, 8)
        self._games_lay.setSpacing(10)
        self._games_lay.addStretch()
        self.games_scroll.setWidget(self._games_container)
        vl.addWidget(self.games_scroll, 1)

        self._tab_indices["games"] = self.stack.addWidget(page)
        self._tab_nav_entries["games"] = []
        self.set_games([])

    def set_games(self, games: list) -> None:
        self._games_entries = list(games or [])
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
                btn.setFixedSize(124, 184)
                btn.setToolTip(f"Jugar {title} ({pt_lbl})")

                card_lay = QVBoxLayout(btn)
                card_lay.setContentsMargins(8, 7, 8, 8)
                card_lay.setSpacing(5)

                cover_lbl = QLabel(btn)
                cover_lbl.setFixedSize(108, 124)
                cover_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
                cover_lbl.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
                loaded_pm = QPixmap()
                if cover_path:
                    img = QImage(cover_path)
                    if not img.isNull():
                        loaded_pm = _round_cover(img, 108, 8)
                if not loaded_pm.isNull():
                    cover_lbl.setPixmap(loaded_pm)
                else:
                    cover_lbl.setPixmap(get_icon("gamepad", 32, "#F5F5F7").pixmap(32, 32))

                name_lbl = QLabel(btn)
                name_lbl.setObjectName("TitleMd")
                name_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
                name_lbl.setContentsMargins(2, 0, 2, 0)
                name_lbl.setText(name_lbl.fontMetrics().elidedText(title, Qt.TextElideMode.ElideRight, 102))
                name_lbl.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

                meta_lbl = QLabel(pt_lbl, btn)
                meta_lbl.setObjectName("Muted")
                meta_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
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

    def _build_display_page(self) -> None:
        page = QWidget(self.stack)
        vl = QVBoxLayout(page)
        vl.setContentsMargins(0, 0, 0, 0)
        vl.setSpacing(8)

        prof_card = QFrame(page)
        prof_card.setObjectName("Card")
        pl = QVBoxLayout(prof_card)
        pl.setContentsMargins(12, 8, 12, 8)
        pl.setSpacing(6)

        hdr = QHBoxLayout()
        t_lbl = QLabel("Perfiles de Pantalla y Salida de Audio", prof_card)
        t_lbl.setObjectName("TitleMd")
        self.display_status_lbl = QLabel("Listo", prof_card)
        self.display_status_lbl.setObjectName("Badge")
        self.btn_disp_manage = QPushButton("Gestionar", prof_card)
        self.btn_disp_manage.setObjectName("ChipBtn")
        self.btn_disp_manage.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.btn_disp_manage.setFixedHeight(22)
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
        self._pgrid.setSpacing(6)
        pl.addLayout(self._pgrid)

        self._empty_prof_box = QFrame(prof_card)
        self._empty_prof_box.setObjectName("CardAlt")
        el = QVBoxLayout(self._empty_prof_box)
        el.setContentsMargins(10, 8, 10, 8)
        el.setSpacing(6)
        self.empty_prof_lbl = QLabel(
            "No hay perfiles guardados. Ajusta tus monitores y audio en Windows y guarda tu primera disposición.",
            self._empty_prof_box,
        )
        self.empty_prof_lbl.setObjectName("Muted")
        self.empty_prof_lbl.setWordWrap(True)
        el.addWidget(self.empty_prof_lbl)
        ebtns = QHBoxLayout()
        ebtns.setSpacing(6)
        self.btn_quick_capture_prof = QPushButton("Guardar disposición actual", self._empty_prof_box)
        self.btn_quick_capture_prof.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.btn_quick_capture_prof.setMinimumHeight(26)
        self.btn_quick_capture_prof.clicked.connect(
            lambda: self._on_quick_capture_profile() if self._on_quick_capture_profile else None
        )
        ebtns.addWidget(self.btn_quick_capture_prof, 1)
        el.addLayout(ebtns)
        pl.addWidget(self._empty_prof_box)
        vl.addWidget(prof_card, 1)

        hdr_card = QFrame(page)
        hdr_card.setObjectName("CardAlt")
        hl = QHBoxLayout(hdr_card)
        hl.setContentsMargins(12, 6, 12, 6)
        hl.setSpacing(8)
        h_lbl = QLabel("HDR", hdr_card)
        h_lbl.setObjectName("Subtitle")
        hl.addWidget(h_lbl)
        self._hdr_container = hdr_card
        self._hdr_btns_lay = QHBoxLayout()
        self._hdr_btns_lay.setContentsMargins(0, 0, 0, 0)
        self._hdr_btns_lay.setSpacing(6)
        hl.addLayout(self._hdr_btns_lay, 1)
        vl.addWidget(hdr_card)

        audio_card = QFrame(page)
        audio_card.setObjectName("CardAlt")
        al = QHBoxLayout(audio_card)
        al.setContentsMargins(12, 6, 12, 6)
        al.setSpacing(8)

        a_lbl = QLabel("Audio rápido del sistema", audio_card)
        a_lbl.setObjectName("Subtitle")
        self.btn_disp_vol_down = QPushButton("Vol -", audio_card)
        self.btn_disp_mute = QPushButton("Silenciar", audio_card)
        self.btn_disp_vol_up = QPushButton("Vol +", audio_card)
        for b in (self.btn_disp_vol_down, self.btn_disp_mute, self.btn_disp_vol_up):
            b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            b.setFixedHeight(26)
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
                btn.setMinimumHeight(28)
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
            if self._focus_idx >= len(entries):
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
                btn.setFixedHeight(26)
                btn.setProperty("hdr_on", is_on)
                btn.setToolTip(f"Alternar HDR en {name}")
                cb = lambda t=tid: (self._on_toggle_hdr(t) if self._on_toggle_hdr else None)
                btn.clicked.connect(lambda _=False, f=cb: f())
                self._hdr_btns_lay.addWidget(btn, 1)
                self._hdr_entries.append((btn, cb, is_on))

        self._rebuild_display_nav_entries()

    def _build_devices_page(self) -> None:
        page = QWidget(self.stack)
        vl = QVBoxLayout(page)
        vl.setContentsMargins(0, 0, 0, 0)
        vl.setSpacing(8)

        # Resumen superior (mantiene compatibilidad de labels + vista rápida)
        sum_card = QFrame(page)
        sum_card.setObjectName("CardAlt")
        sl = QHBoxLayout(sum_card)
        sl.setContentsMargins(12, 6, 12, 6)
        sl.setSpacing(10)
        self.ctrl_name_lbl = QLabel("Control: Sin detectar", sum_card)
        self.ctrl_name_lbl.setObjectName("Subtitle")
        self.ctrl_pct_lbl = QLabel("--%", sum_card)
        self.ctrl_pct_lbl.setObjectName("Badge")
        self.bt_count_lbl = QLabel("0 BT", sum_card)
        self.bt_count_lbl.setObjectName("Badge")
        self.audio_name_lbl = QLabel("Bluetooth: Ninguno", sum_card)
        self.audio_name_lbl.setObjectName("Muted")
        self.audio_pct_lbl = QLabel("--%", sum_card)
        self.audio_pct_lbl.setObjectName("Muted")
        sl.addWidget(self.ctrl_name_lbl, 1)
        sl.addWidget(self.ctrl_pct_lbl)
        sl.addWidget(self.bt_count_lbl)
        sl.addWidget(self.audio_name_lbl, 1)
        sl.addWidget(self.audio_pct_lbl)
        vl.addWidget(sum_card)

        cols = QHBoxLayout()
        cols.setSpacing(8)

        # Columna izquierda: todos los controles detectados simultáneamente
        ctrl_card = QFrame(page)
        ctrl_card.setObjectName("Card")
        ccl = QVBoxLayout(ctrl_card)
        ccl.setContentsMargins(10, 8, 10, 8)
        ccl.setSpacing(6)
        c_hdr = QLabel("Controles conectados", ctrl_card)
        c_hdr.setObjectName("TitleMd")
        ccl.addWidget(c_hdr)

        ctrl_scroll = QScrollArea(ctrl_card)
        ctrl_scroll.setWidgetResizable(True)
        ctrl_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._ctrl_scroll = ctrl_scroll
        self._ctrl_list_container = QWidget(ctrl_scroll)
        self._ctrl_list_lay = QVBoxLayout(self._ctrl_list_container)
        self._ctrl_list_lay.setContentsMargins(0, 0, 2, 0)
        self._ctrl_list_lay.setSpacing(4)
        self._ctrl_list_lay.addStretch()
        ctrl_scroll.setWidget(self._ctrl_list_container)
        ccl.addWidget(ctrl_scroll, 1)
        cols.addWidget(ctrl_card, 1)

        # Columna derecha: dispositivos Bluetooth activos
        bt_card = QFrame(page)
        bt_card.setObjectName("Card")
        bcl = QVBoxLayout(bt_card)
        bcl.setContentsMargins(10, 8, 10, 8)
        bcl.setSpacing(6)
        b_hdr = QLabel("Dispositivos Bluetooth", bt_card)
        b_hdr.setObjectName("TitleMd")
        bcl.addWidget(b_hdr)

        bt_scroll = QScrollArea(bt_card)
        bt_scroll.setWidgetResizable(True)
        bt_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._bt_scroll = bt_scroll
        self._bt_list_container = QWidget(bt_scroll)
        self._bt_list_lay = QVBoxLayout(self._bt_list_container)
        self._bt_list_lay.setContentsMargins(0, 0, 2, 0)
        self._bt_list_lay.setSpacing(5)
        self._bt_list_lay.addStretch()
        bt_scroll.setWidget(self._bt_list_container)
        bcl.addWidget(bt_scroll, 1)
        cols.addWidget(bt_card, 1)

        vl.addLayout(cols, 1)

        act_row = QHBoxLayout()
        act_row.setSpacing(8)
        self.btn_dev_desktop = QPushButton("Pasar a Modo Escritorio", page)
        self.btn_dev_desktop.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.btn_dev_desktop.setFixedHeight(28)
        self.btn_dev_desktop.clicked.connect(
            self._on_open_desktop_hub if self._on_open_desktop_hub is not None else self._on_close
        )
        self.btn_dev_close = QPushButton("Cerrar HUD", page)
        self.btn_dev_close.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.btn_dev_close.setFixedHeight(28)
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

    def _build_media_page(self) -> None:
        page = QWidget(self.stack)
        vl = QVBoxLayout(page)
        vl.setContentsMargins(0, 0, 0, 0)
        vl.setSpacing(8)

        hero = _HudMediaHeroFrame(page)
        self._media_hero = hero
        hl = QHBoxLayout(hero)
        hl.setContentsMargins(14, 12, 14, 12)
        hl.setSpacing(14)

        self.m_cover = QLabel(hero)
        self.m_cover.setFixedSize(92, 92)
        self.m_cover.setAlignment(Qt.AlignmentFlag.AlignCenter)
        if self._on_focus_media_app is not None:
            self.m_cover.setCursor(Qt.CursorShape.PointingHandCursor)
            self.m_cover.setToolTip("Clic para abrir reproductor externo")
            self.m_cover.installEventFilter(self)
        hl.addWidget(self.m_cover)

        info = QVBoxLayout()
        info.setSpacing(4)
        self.m_title = QLabel("Sin reproducción", hero)
        self.m_title.setStyleSheet("font-size: 15px; font-weight: 700; color: #F5F5F7; background: transparent;")
        self.m_title.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.m_artist = QLabel("Abre Spotify, YouTube o navegador", hero)
        self.m_artist.setObjectName("Subtitle")
        self.m_artist.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.m_source_lbl = QLabel("Fuente: Sistema", hero)
        self.m_source_lbl.setObjectName("Muted")

        prog_row = QHBoxLayout()
        prog_row.setSpacing(6)
        self.m_pos_lbl = QLabel("0:00", hero)
        self.m_pos_lbl.setObjectName("Muted")
        self.m_progress = QProgressBar(hero)
        self.m_progress.setRange(0, 1000)
        self.m_progress.setValue(0)
        self.m_progress.setTextVisible(False)
        self.m_progress.setFixedHeight(3)
        self.m_dur_lbl = QLabel("0:00", hero)
        self.m_dur_lbl.setObjectName("Muted")
        prog_row.addWidget(self.m_pos_lbl)
        prog_row.addWidget(self.m_progress, 1)
        prog_row.addWidget(self.m_dur_lbl)

        info.addStretch()
        info.addWidget(self.m_title)
        info.addWidget(self.m_artist)
        info.addWidget(self.m_source_lbl)
        info.addLayout(prog_row)
        info.addStretch()
        hl.addLayout(info, 1)
        vl.addWidget(hero, 1)

        ctrl_card = QFrame(page)
        ctrl_card.setObjectName("Card")
        cl = QHBoxLayout(ctrl_card)
        cl.setContentsMargins(12, 8, 12, 8)
        cl.setSpacing(6)

        self.btn_m_prev = QPushButton(ctrl_card)
        self.btn_m_play = QPushButton(ctrl_card)
        self.btn_m_next = QPushButton(ctrl_card)
        self.btn_m_prev.setIcon(get_icon("prev", 14, "#F5F5F7"))
        self.btn_m_next.setIcon(get_icon("next", 14, "#F5F5F7"))
        self.btn_m_vol_down = QPushButton("Vol -", ctrl_card)
        self.btn_m_mute = QPushButton("Mute", ctrl_card)
        self.btn_m_vol_up = QPushButton("Vol +", ctrl_card)
        self.btn_m_open_app = QPushButton("Abrir App", ctrl_card)

        for b in (
            self.btn_m_prev,
            self.btn_m_play,
            self.btn_m_next,
            self.btn_m_vol_down,
            self.btn_m_mute,
            self.btn_m_vol_up,
            self.btn_m_open_app,
        ):
            b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            b.setFixedHeight(34)

        self.btn_m_prev.setFixedWidth(44)
        self.btn_m_play.setFixedWidth(54)
        self.btn_m_next.setFixedWidth(44)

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

    # ── Gestión de pestañas y eventos ────────────────────────────────────────
    def current_tab(self) -> str:
        return self._current_tab

    def switch_tab(self, tab_id: str) -> None:
        if tab_id not in self._tab_indices:
            return
        self._current_tab = tab_id
        self.stack.setCurrentIndex(self._tab_indices[tab_id])
        self.tab_capsule.set_active_button(self._tab_buttons.get(tab_id))
        for tid, btn in self._tab_buttons.items():
            btn.setProperty("active", tid == tab_id)
            btn.style().unpolish(btn)
            btn.style().polish(btn)
        self._nav_entries = self._tab_nav_entries.get(tab_id, [])
        self._nav_items = [b for b, _ in self._nav_entries]
        self._focus_idx = 0
        self._refresh_focus_styles()

    def step_tab(self, delta: int) -> None:
        idx = self.TABS_ORDER.index(self._current_tab) if self._current_tab in self.TABS_ORDER else 0
        nxt = self.TABS_ORDER[(idx + delta) % len(self.TABS_ORDER)]
        self.switch_tab(nxt)

    def set_perf_overlay_active(self, active: bool) -> None:
        is_on = bool(active)
        if hasattr(self, "btn_perf_overlay") and self.btn_perf_overlay is not None:
            self.btn_perf_overlay.setChecked(is_on)
            self.btn_perf_overlay.setText("Overlay ON (Ctrl+Alt+O)" if is_on else "Overlay (Ctrl+Alt+O)")
            self.btn_perf_overlay.setProperty("active", is_on)
            self.btn_perf_overlay.style().unpolish(self.btn_perf_overlay)
            self.btn_perf_overlay.style().polish(self.btn_perf_overlay)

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
            self.game_badge.setText(f"Juego: {self._game_name[:18]}")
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
            bar.setValue(clamped)
            val.setText(txt)
            if pct >= 95:
                bar_col = "#E57373"
            elif pct >= 80:
                bar_col = "#EAB365"
            else:
                bar_col = "#6BA4C8"
            bar.setStyleSheet(
                f"QProgressBar {{ background: rgba(255,255,255,22); border: none; border-radius: 2px; }}"
                f"QProgressBar::chunk {{ background: {bar_col}; border-radius: 2px; }}"
            )

        # Actualizar tarjeta GPU con termómetro discreto y estado sin bordes verdes brillantes
        gpu_parts = [f"Hotspot {_fmt_opt(gpu_hot, '°C')}"]
        if pwr is not None:
            gpu_parts.append(f"{float(pwr):.0f}W")
        if fan_rpm is not None:
            gpu_parts.append(f"{int(fan_rpm)} RPM")
        self._temp_detail_lbls["gpu"].setText(" • ".join(gpu_parts))

        if gpu_t is None:
            self._temp_badges["gpu"].setText("--°C")
            self._temp_status_lbls["gpu"].setText("• Sin sensor")
            self._temp_status_lbls["gpu"].setStyleSheet(
                "color: rgba(255,255,255,102); font-size: 11px; font-weight: 600; background: transparent;"
            )
            self.gpu_thermo_icon.setPixmap(get_icon("thermometer", 15, "#9E9EA8").pixmap(15, 15))
        else:
            tf = float(gpu_t)
            if tf >= 85.0:
                dot_col, st_txt = "#E57373", "• Alta"
            elif tf >= 72.0:
                dot_col, st_txt = "#EAB365", "• Cálida"
            else:
                dot_col, st_txt = "#6FCF97", "• Óptima"
            self._temp_badges["gpu"].setText(f"{tf:.0f}°C")
            self._temp_status_lbls["gpu"].setText(st_txt)
            self._temp_status_lbls["gpu"].setStyleSheet(
                f"color: {dot_col}; font-size: 11px; font-weight: 600; background: transparent;"
            )
            self.gpu_thermo_icon.setPixmap(get_icon("thermometer", 15, dot_col).pixmap(15, 15))

        # Actualizar tarjeta CPU y Memoria (sin sensor de temperatura)
        self._temp_badges["cpu"].setText(f"Carga {cpu_p:.0f}%")
        self._temp_detail_lbls["cpu"].setText(f"RAM {ram_txt}")
        cpu_st = "Alta" if cpu_p >= 85.0 else "Normal"
        self._temp_status_lbls["cpu"].setText(cpu_st)

        fps = m.get("fps")
        hz = m.get("refresh_rate_hz")
        fps_str = f"{float(fps):.0f} FPS" if fps is not None else "-- FPS"
        hz_str = f"{float(hz):.0f} Hz" if hz is not None else "-- Hz"
        self.perf_fps_lbl.setText(f"{fps_str} • {hz_str}")

        gname = str(m.get("gpu_name") or "GPU")
        clk_s = f" • {int(gpu_clk)} MHz" if gpu_clk is not None else ""
        pwr_s = f" • {float(pwr):.0f}W" if pwr is not None else ""
        self.perf_footer_lbl.setText(f"{gname[:24]}{clk_s}{pwr_s}")

    def update_media(self, snap: MediaSnapshot, artwork: Optional[QImage], theme: ThemeSpec) -> None:
        self._theme = theme
        fm_t = self.m_title.fontMetrics()
        fm_a = self.m_artist.fontMetrics()
        if snap.source == "none":
            self.m_title.setText("Sin reproducción")
            self.m_artist.setText("Abre Spotify, YouTube o navegador")
            self.m_source_lbl.setText("Fuente: Sin señal activa")
            self.update_position(0, 0)
        else:
            self.m_title.setText(fm_t.elidedText(snap.title, Qt.TextElideMode.ElideRight, 340))
            self.m_artist.setText(fm_a.elidedText(snap.artist or snap.app_name or "Sistema", Qt.TextElideMode.ElideRight, 340))
            self.m_source_lbl.setText(f"Fuente: {snap.app_name or snap.source}")

        self.btn_m_play.setIcon(get_icon("pause" if snap.is_playing else "play", 15, "#000000"))
        art_key = artwork.cacheKey() if (artwork is not None and not artwork.isNull()) else None
        if art_key != self._last_art_key or (art_key is None and self._current_art is not None):
            self._last_art_key = art_key
            self._current_art = artwork
            if artwork is not None and not artwork.isNull():
                self.m_cover.setPixmap(_round_cover(artwork, 90, 10))
                cols = _extract_dominant_rgb(artwork)
                self._media_hero.set_glow_color(QColor(*cols[0]) if cols else QColor("#8E9AAF"))
            else:
                self.m_cover.setPixmap(get_icon("music", 34, "#F5F5F7").pixmap(34, 34))
                self._media_hero.set_glow_color(QColor("#8E9AAF"))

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
        title: str,
        subtitle: str,
        badge_text: str,
        pct: Optional[int] = None,
    ) -> QFrame:
        row = QFrame(parent)
        row.setObjectName("FlatRow")
        outer_v = QVBoxLayout(row)
        outer_v.setContentsMargins(8, 6, 8, 6)
        outer_v.setSpacing(4)

        rl = QHBoxLayout()
        rl.setSpacing(8)
        txt_col = QVBoxLayout()
        txt_col.setSpacing(1)
        t_lbl = QLabel(row)
        t_lbl.setObjectName("TitleMd")
        t_lbl.setText(t_lbl.fontMetrics().elidedText(title, Qt.TextElideMode.ElideRight, 190))
        s_lbl = QLabel(subtitle, row)
        s_lbl.setObjectName("Muted")
        txt_col.addWidget(t_lbl)
        txt_col.addWidget(s_lbl)

        b_lbl = QLabel(badge_text, row)
        b_lbl.setObjectName("Badge")

        rl.addLayout(txt_col, 1)
        rl.addWidget(b_lbl)
        outer_v.addLayout(rl)

        if pct is not None:
            bat_bar = QProgressBar(row)
            bat_bar.setRange(0, 100)
            bat_bar.setValue(max(0, min(100, int(pct))))
            bat_bar.setTextVisible(False)
            bat_bar.setFixedHeight(3)
            bar_col = "#E57373" if int(pct) <= 20 else "#F5F5F7"
            bat_bar.setStyleSheet(
                f"QProgressBar {{ background: rgba(255,255,255,22); border: none; border-radius: 1.5px; }}"
                f"QProgressBar::chunk {{ background: {bar_col}; border-radius: 1.5px; }}"
            )
            outer_v.addWidget(bat_bar)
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
            for c in ctrls:
                if not isinstance(c, dict):
                    continue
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
                    badge = "Conectado"
                sub = transport or "Activo"
                row = self._make_device_row(
                    self._ctrl_list_container,
                    name,
                    sub,
                    badge,
                    pct=int(pct) if pct is not None else None,
                )
                self._ctrl_list_lay.insertWidget(max(0, self._ctrl_list_lay.count() - 1), row)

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
            for b in bt_list:
                if not isinstance(b, dict):
                    continue
                name = str(b.get("name") or "Dispositivo BT")
                kind = str(b.get("kind") or b.get("category") or "Bluetooth")
                pct = b.get("percent")
                badge = f"{int(pct)}%" if pct is not None else "BT"
                row = self._make_device_row(
                    self._bt_list_container,
                    name,
                    kind,
                    badge,
                    pct=int(pct) if pct is not None else None,
                )
                self._bt_list_lay.insertWidget(max(0, self._bt_list_lay.count() - 1), row)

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
            self.ctrl_name_lbl.setText(f"{prefix}{name[:20]}")
            if pct is not None:
                self.ctrl_pct_lbl.setText(f"{int(pct)}%{' ⚡' if chg else ''}")
            else:
                self.ctrl_pct_lbl.setText("USB" if chg else "OK")
        else:
            self.ctrl_name_lbl.setText("Control: Sin detectar")
            self.ctrl_pct_lbl.setText("--%")

        audio = self._last_batteries.get("audio")
        bt_list = self._last_batteries.get("bluetooth_devices")
        bt_count = len(bt_list) if isinstance(bt_list, list) else (1 if isinstance(audio, dict) else 0)
        self.bt_count_lbl.setText(f"{bt_count} BT")

        if isinstance(audio, dict):
            aname = str(audio.get("name") or "Audífonos BT")
            apct = audio.get("percent")
            self.audio_name_lbl.setText(aname[:18])
            self.audio_pct_lbl.setText(f"{int(apct)}%" if apct is not None else "OK")
        elif isinstance(bt_list, list) and bt_list:
            first = bt_list[0]
            aname = str(first.get("name") or "Bluetooth")
            apct = first.get("percent")
            self.audio_name_lbl.setText(aname[:18])
            self.audio_pct_lbl.setText(f"{int(apct)}%" if apct is not None else "BT")
        else:
            self.audio_name_lbl.setText("Bluetooth: Ninguno")
            self.audio_pct_lbl.setText("--%")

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
        """Desplaza elementos ocultos usando el stick derecho según la pestaña activa."""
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
        self.btn_close.setIcon(get_icon("close", 12, "#F5F5F7"))
        self.btn_m_prev.setIcon(get_icon("prev", 14, "#F5F5F7"))
        self.btn_m_next.setIcon(get_icon("next", 14, "#F5F5F7"))
        self.btn_m_play.setIcon(get_icon("play", 15, "#000000"))
        self.m_cover.setStyleSheet(
            "background-color: #0A0A0D; border-radius: 10px; border: none;"
        )
        self.m_progress.setStyleSheet(
            "QProgressBar { background-color: rgba(255, 255, 255, 32); border: none; border-radius: 1.5px; }"
            "QProgressBar::chunk { background-color: #FFFFFF; border-radius: 1.5px; }"
        )
        self.tab_capsule.set_colors("#FFFFFF", True, indicator_mode="dot")
        self.tab_capsule.set_active_button(self._tab_buttons.get(self._current_tab), animate=False)
        self._refresh_focus_styles()

    def _refresh_focus_styles(self) -> None:
        surf_ctrl = "rgba(255, 255, 255, 16)"
        surf_hover = "rgba(255, 255, 255, 28)"
        text_p = "#F5F5F7"
        text_s = "rgba(255, 255, 255, 156)"

        for tid, tbtn in self._tab_buttons.items():
            is_act = tid == self._current_tab
            tbtn.setProperty("active", is_act)
            tbtn.setStyleSheet(
                "QPushButton { background: transparent; border: none; padding: 3px 8px; font-size: 12px; "
                f"font-weight: {'700' if is_act else '500'}; "
                f"color: {text_p if is_act else text_s}; }}"
                "QPushButton:hover { color: #FFFFFF; }"
            )

        prof_map = {btn: pid for pid, btn in self._profile_buttons}
        game_btns = {b for b, _ in self._tab_nav_entries.get("games", [])}

        for idx, (btn, _) in enumerate(self._nav_entries):
            focused = idx == self._focus_idx
            is_active_prof = bool(self._active_profile and prof_map.get(btn) == self._active_profile)
            is_hdr_on = bool(btn.property("hdr_on"))

            if btn in game_btns:
                ring = "1.5px solid #FFFFFF" if focused else "none"
                bg = "#141418" if focused else "#0A0A0D"
                btn.setStyleSheet(
                    f"QPushButton {{ background-color: {bg}; border: {ring}; border-radius: 12px; padding: 0px; }}"
                    f"QPushButton:hover {{ background-color: #16161B; }}"
                )
                continue

            if btn is self.btn_m_play:
                ring = "2px solid #FFFFFF" if focused else "none"
                btn.setStyleSheet(
                    f"QPushButton {{ background-color: #FFFFFF; color: #000000; "
                    f"border: {ring}; border-radius: 17px; font-weight: 700; }}"
                    f"QPushButton:hover {{ background-color: #E8E8ED; }}"
                )
                continue

            if btn is self.btn_perf_overlay:
                ring = "2px solid rgba(255,255,255,140)" if focused else "none"
                btn.setStyleSheet(
                    f"QPushButton {{ background-color: #FFFFFF; color: #000000; border: {ring}; "
                    f"border-radius: 999px; font-weight: 700; padding: 4px 12px; font-size: 11px; }}"
                    f"QPushButton:hover {{ background-color: #E8E8ED; }}"
                )
                continue

            if btn is self.btn_dev_desktop:
                ring = "2px solid rgba(255,255,255,140)" if focused else "none"
                btn.setStyleSheet(
                    f"QPushButton {{ background-color: #FFFFFF; color: #000000; border: {ring}; "
                    f"border-radius: 999px; font-weight: 700; padding: 4px 12px; font-size: 12px; }}"
                    f"QPushButton:hover {{ background-color: #E8E8ED; }}"
                )
                continue

            pad = "5px 12px" if btn is self.btn_playnite else "4px 10px"
            if focused or is_active_prof or is_hdr_on:
                btn.setStyleSheet(
                    f"QPushButton {{ background-color: #FFFFFF; color: #000000; "
                    f"border: none; border-radius: 999px; font-weight: 700; padding: {pad}; font-size: 11px; }}"
                    f"QPushButton:hover {{ background-color: #E8E8ED; }}"
                )
            else:
                btn.setStyleSheet(
                    f"QPushButton {{ background-color: {surf_ctrl}; color: {text_s}; "
                    f"border: none; border-radius: 999px; font-weight: 600; padding: {pad}; font-size: 11px; }}"
                    f"QPushButton:hover {{ background-color: {surf_hover}; color: {text_p}; }}"
                )


MiniGameBarWidget = GamerHubWidget


class ResourceAlertWidget(QWidget):
    """Píldora discreta (504x110) para avisos de cuello de botella con layout completo de recursos."""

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
        root.setContentsMargins(12, 8, 12, 8)
        root.setSpacing(6)

        # Fila superior: motivo + proceso más pesado + acciones
        top_row = QHBoxLayout()
        top_row.setSpacing(8)

        self.metric_badge = QLabel("ALERTA", self)
        self.metric_badge.setObjectName("Badge")

        text_col = QVBoxLayout()
        text_col.setSpacing(1)
        self.proc_lbl = QLabel("Proceso en segundo plano", self)
        self.proc_lbl.setObjectName("TitleMd")
        self.detail_lbl = QLabel("Toca Cerrar o [A] para liberar memoria", self)
        self.detail_lbl.setObjectName("Muted")
        text_col.addWidget(self.proc_lbl)
        text_col.addWidget(self.detail_lbl)

        self.btn_close_proc = QPushButton("Cerrar [A]", self)
        self.btn_close_proc.setFixedHeight(26)
        self.btn_close_proc.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_close_proc.clicked.connect(self._on_kill_process)

        self.btn_dismiss = QPushButton("×", self)
        self.btn_dismiss.setObjectName("GhostBtn")
        self.btn_dismiss.setFixedSize(24, 24)
        self.btn_dismiss.setToolTip("Descartar alerta [B]")
        self.btn_dismiss.clicked.connect(self._on_dismiss)

        top_row.addWidget(self.metric_badge)
        top_row.addLayout(text_col, 1)
        top_row.addWidget(self.btn_close_proc)
        top_row.addWidget(self.btn_dismiss)
        root.addLayout(top_row)

        # Fila inferior: Layout completo de recursos usados en ese momento
        chips_row = QHBoxLayout()
        chips_row.setSpacing(6)
        self.chip_cpu = QLabel("CPU --%", self)
        self.chip_gpu = QLabel("GPU --%", self)
        self.chip_vram = QLabel("VRAM --%", self)
        self.chip_ram = QLabel("RAM --%", self)
        self.chip_fps = QLabel("-- FPS", self)
        for ch in (self.chip_cpu, self.chip_gpu, self.chip_vram, self.chip_ram, self.chip_fps):
            ch.setObjectName("Badge")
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
                badge_txt = f"Temp GPU {_fmt_opt(g_t, '°C')}"
            else:
                v_pct = float(payload.get("vram_percent") or 0.0)
                r_pct = float(payload.get("ram_percent") or 0.0)
                badge_txt = f"VRAM {v_pct:.0f}% · RAM {r_pct:.0f}%"
        self.metric_badge.setText(badge_txt)

        cpu_p = payload.get("cpu_usage_percent")
        gpu_p = payload.get("gpu_usage_percent")
        gpu_t = payload.get("gpu_temp_c")
        vram_p = float(payload.get("vram_percent") or 0.0)
        ram_p = float(payload.get("ram_percent") or 0.0)
        fps = payload.get("fps")
        hz = payload.get("refresh_rate_hz")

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
            "background-color: rgba(229, 115, 115, 36); color: #E57373; "
            "border: none; border-radius: 999px; padding: 3px 9px; font-weight: 700; font-size: 11px;"
        )
        self.btn_close_proc.setStyleSheet(
            "QPushButton { background-color: #FFFFFF; color: #000000; "
            "border: none; border-radius: 999px; padding: 3px 11px; font-weight: 700; }"
            "QPushButton:hover { background-color: #E8E8ED; }"
        )
        chip_css = (
            "background-color: #0A0A0D; color: rgba(255, 255, 255, 173); "
            "border: none; border-radius: 8px; padding: 3px 4px; font-size: 11px; font-weight: 600;"
        )
        for ch in (self.chip_cpu, self.chip_gpu, self.chip_vram, self.chip_ram, self.chip_fps):
            ch.setStyleSheet(chip_css)
