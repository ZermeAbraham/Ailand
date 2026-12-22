"""Pestaña Inicio (Bento Dashboard expandido) sin bordes anidados, con aura difusa del álbum y cromo neutro."""

from __future__ import annotations

from datetime import datetime
from typing import Callable, Optional

from PySide6.QtCore import QEasingCurve, QEvent, QRectF, Qt, QTimer, QVariantAnimation
from PySide6.QtGui import QColor, QFont, QGuiApplication, QImage, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from app.icons import get_icon, wmo_to_icon_name
from app.services.converter_service import ConversionResult, SmartConverterService
from app.services.media_service import MediaSnapshot
from app.themes import THEMES, ThemeSpec, accent_foreground_color
from app.ui.design_widgets import AuraCoverWidget, ElidedLabel
from app.ui.mascot import MascotWidget
from app.ui.motion import fade_widget
from app.ui.thumbs import load_thumb

_DAYS_ES = ["Lunes", "Martes", "Miércoles", "Jueves", "Viernes", "Sábado", "Domingo"]
_MONTHS_ES = [
    "",
    "Enero",
    "Febrero",
    "Marzo",
    "Abril",
    "Mayo",
    "Junio",
    "Julio",
    "Agosto",
    "Septiembre",
    "Octubre",
    "Noviembre",
    "Diciembre",
]


def _round_pixmap(img: QImage, size: int, radius: int = 12) -> QPixmap:
    src = QPixmap.fromImage(img).scaled(
        size, size, Qt.AspectRatioMode.KeepAspectRatioByExpanding, Qt.TransformationMode.SmoothTransformation
    )
    out = QPixmap(size, size)
    out.fill(Qt.GlobalColor.transparent)
    p = QPainter(out)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    path = QPainterPath()
    path.addRoundedRect(0, 0, size, size, radius, radius)
    p.setClipPath(path)
    p.drawPixmap((size - src.width()) // 2, (size - src.height()) // 2, src)
    p.end()
    return out


class _MiniPomoArc(QWidget):
    """Anillo fino de Pomodoro con el tiempo centrado en su interior."""

    @staticmethod
    def _make_v_divider(parent: QWidget) -> QWidget:
        wrap = QWidget(parent)
        wrap.setFixedWidth(1)
        vl = QVBoxLayout(wrap)
        vl.setContentsMargins(0, 12, 0, 12)
        vl.setSpacing(0)
        line = QFrame(wrap)
        line.setObjectName("HomeDivider")
        line.setFixedWidth(1)
        vl.addWidget(line, 1)
        return wrap

    @staticmethod
    def _make_h_divider(parent: QWidget) -> QWidget:
        wrap = QWidget(parent)
        wrap.setFixedHeight(1)
        hl = QHBoxLayout(wrap)
        hl.setContentsMargins(8, 0, 8, 0)
        hl.setSpacing(0)
        line = QFrame(wrap)
        line.setObjectName("HomeDivider")
        line.setFixedHeight(1)
        hl.addWidget(line, 1)
        return wrap

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setFixedSize(88, 88)
        self._prog = 1.0
        self._time_text = "25:00"
        self._accent = QColor("#E57373")
        self._track = QColor(255, 255, 255, 26)
        self._text_col = QColor("#F5F5F7")

    def set_data(
        self,
        progress: float,
        accent: str,
        track: str,
        time_text: Optional[str] = None,
        text_color: Optional[str] = None,
    ) -> None:
        self._prog = max(0.0, min(1.0, progress))
        c = QColor(accent)
        if c.isValid():
            self._accent = c
        tc = QColor(track)
        if tc.isValid():
            self._track = tc
        if time_text is not None:
            self._time_text = time_text
        if text_color:
            txc = QColor(text_color)
            if txc.isValid():
                self._text_col = txc
        self.update()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        r = QRectF(7.0, 7.0, self.width() - 14.0, self.height() - 14.0)
        p.setPen(QPen(self._track, 3.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawEllipse(r)
        p.setPen(QPen(self._accent, 3.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawArc(r, 90 * 16, int(-360 * 16 * self._prog))

        f = QFont("Segoe UI Variable", 17)
        f.setPixelSize(17)
        f.setWeight(QFont.Weight.DemiBold)
        p.setFont(f)
        p.setPen(self._text_col)
        p.drawText(r, Qt.AlignmentFlag.AlignCenter, self._time_text)
        p.end()


class HomeTab(QWidget):
    """Vista resumen Bento limpia sin bordes duros, adaptativa según si hay música activa."""

    @staticmethod
    def _make_v_divider(parent: QWidget) -> QWidget:
        wrap = QWidget(parent)
        wrap.setFixedWidth(1)
        vl = QVBoxLayout(wrap)
        vl.setContentsMargins(0, 12, 0, 12)
        vl.setSpacing(0)
        line = QFrame(wrap)
        line.setObjectName("HomeDivider")
        line.setFixedWidth(1)
        vl.addWidget(line, 1)
        return wrap

    @staticmethod
    def _make_h_divider(parent: QWidget) -> QWidget:
        wrap = QWidget(parent)
        wrap.setFixedHeight(1)
        hl = QHBoxLayout(wrap)
        hl.setContentsMargins(8, 0, 8, 0)
        hl.setSpacing(0)
        line = QFrame(wrap)
        line.setObjectName("HomeDivider")
        line.setFixedHeight(1)
        hl.addWidget(line, 1)
        return wrap

    def __init__(
        self,
        converter: SmartConverterService,
        on_switch_tab: Callable[[str], None],
        on_play_pause: Callable[[], None],
        on_prev: Callable[[], None],
        on_next: Callable[[], None],
        on_toggle_pomo: Callable[[], None],
        on_snip_region: Callable[[], None],
        on_quick_ask_submit: Callable[[str], None],
        on_toast: Callable[[str, str], None],
        on_copy_recent_clip: Optional[Callable[[], None]] = None,
        on_dismiss_recent_clip: Optional[Callable[[], None]] = None,
        on_clip_to_shelf: Optional[Callable[[], None]] = None,
        on_focus_media_app: Optional[Callable[[], None]] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.converter = converter
        self._on_quick_ask_submit = on_quick_ask_submit
        self._on_switch_tab = on_switch_tab
        self._on_toast = on_toast
        self._on_copy_recent_clip = on_copy_recent_clip
        self._on_dismiss_recent_clip = on_dismiss_recent_clip
        self._on_clip_to_shelf = on_clip_to_shelf
        self._on_focus_media_app = on_focus_media_app
        self._theme: Optional[ThemeSpec] = None
        self._aura_primary = QColor("#C084FC")
        self._aura_secondary = QColor("#38BDF8")
        self._last_conv: Optional[ConversionResult] = None
        self._recent_clip: Optional[dict] = None
        self._clip_anim: Optional[QVariantAnimation] = None
        self._hero_fade_anim: Optional[QVariantAnimation] = None
        self._robot_name = "Ailo"
        self._greet_idx = 0
        self._gemini_enabled = True
        self._pomodoro_enabled = True
        self._shelf_enabled = True
        self._weather_enabled = True

        self.setObjectName("HomeTabRoot")
        root_lay = QVBoxLayout(self)
        root_lay.setContentsMargins(2, 2, 2, 0)
        root_lay.setSpacing(6)

        top_row = QHBoxLayout()
        top_row.setContentsMargins(0, 0, 0, 0)
        top_row.setSpacing(8)
        bot_row = QHBoxLayout()
        bot_row.setContentsMargins(0, 0, 0, 0)
        bot_row.setSpacing(8)
        self._home_h_divider = self._make_h_divider(self)
        root_lay.addLayout(top_row, 10)
        root_lay.addWidget(self._home_h_divider)
        root_lay.addLayout(bot_row, 11)

        # ── 1) Stack adaptativo (Row 0, Col 0..1): Música activa vs Reposo ──
        self.hero_stack = QStackedWidget()

        # Index 0: Tarjeta Música + Letra + Progreso
        self.music_card = QFrame()
        self.music_card.setObjectName("HomeSection")
        ml = QHBoxLayout(self.music_card)
        ml.setContentsMargins(10, 8, 12, 8)
        ml.setSpacing(12)

        self.art_label = AuraCoverWidget(cover_size=102, glow_pad=12, radius=13)
        if self._on_focus_media_app is not None:
            self.art_label.setCursor(Qt.CursorShape.PointingHandCursor)
            self.art_label.setToolTip("Clic para enfocar app de música")
            self.art_label.installEventFilter(self)
        ml.addWidget(self.art_label, 0, Qt.AlignmentFlag.AlignVCenter)

        info_col = QVBoxLayout()
        info_col.setContentsMargins(0, 4, 0, 4)
        info_col.setSpacing(4)
        info_col.addStretch()

        title_top = QHBoxLayout()
        title_top.setSpacing(8)
        self.song_title = ElidedLabel("Sin reproducción")
        self.song_title.setStyleSheet("font-size: 18px; font-weight: 700; background: transparent;")
        self.song_title.setCursor(Qt.CursorShape.PointingHandCursor)
        self.song_title.setToolTip("Abrir reproductor completo")
        self.song_title.installEventFilter(self)
        self.btn_player = QPushButton("Reproductor")
        self.btn_player.setObjectName("ChipBtn")
        self.btn_player.setFixedHeight(24)
        self.btn_player.setStyleSheet("padding: 2px 10px; border-radius: 12px;")
        self.btn_player.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_player.clicked.connect(lambda: on_switch_tab("music"))
        title_top.addWidget(self.song_title, 1)
        title_top.addWidget(self.btn_player)
        info_col.addLayout(title_top)

        self.song_artist = ElidedLabel("Abre Spotify, YouTube o tu navegador")
        self.song_artist.setObjectName("Subtitle")
        self.song_artist.setStyleSheet("background: transparent;")
        self.song_artist.setCursor(Qt.CursorShape.PointingHandCursor)
        self.song_artist.installEventFilter(self)
        info_col.addWidget(self.song_artist)

        info_col.addSpacing(2)
        self.lyric_preview = ElidedLabel("♪ Letras sincronizadas listas")
        self.lyric_preview.setObjectName("HomeLyricLine")
        self.lyric_preview.setStyleSheet("padding: 2px 0px; font-size: 12px; font-weight: 500; background: transparent; border: none;")
        self.lyric_preview.setCursor(Qt.CursorShape.PointingHandCursor)
        self.lyric_preview.installEventFilter(self)
        info_col.addWidget(self.lyric_preview)

        info_col.addSpacing(6)
        self.home_progress = QProgressBar()
        self.home_progress.setRange(0, 1000)
        self.home_progress.setValue(0)
        self.home_progress.setTextVisible(False)
        self.home_progress.setFixedHeight(3)
        self.home_progress.setStyleSheet(
            "QProgressBar { background: rgba(255,255,255,34); border: none; border-radius: 1px; }"
            "QProgressBar::chunk { background: #FFFFFF; border-radius: 1px; }"
        )
        info_col.addWidget(self.home_progress)

        info_col.addSpacing(6)
        btns_row = QHBoxLayout()
        btns_row.setContentsMargins(0, 0, 0, 0)
        btns_row.setSpacing(10)
        self.btn_prev = QPushButton()
        self.btn_prev.setObjectName("GhostBtn")
        self.btn_prev.setFixedSize(28, 28)
        self.btn_prev.setStyleSheet("border-radius: 14px; padding: 0px;")
        self.btn_prev.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_prev.clicked.connect(on_prev)

        self.btn_play = QPushButton()
        self.btn_play.setObjectName("AccentBtn")
        self.btn_play.setFixedSize(36, 36)
        self.btn_play.setStyleSheet("border-radius: 18px; padding: 0px;")
        self.btn_play.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_play.clicked.connect(on_play_pause)

        self.btn_next = QPushButton()
        self.btn_next.setObjectName("GhostBtn")
        self.btn_next.setFixedSize(28, 28)
        self.btn_next.setStyleSheet("border-radius: 14px; padding: 0px;")
        self.btn_next.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_next.clicked.connect(on_next)

        btns_row.addWidget(self.btn_prev)
        btns_row.addWidget(self.btn_play)
        btns_row.addWidget(self.btn_next)
        btns_row.addStretch()
        info_col.addLayout(btns_row)
        info_col.addStretch()

        ml.addLayout(info_col, 1)
        self.hero_stack.addWidget(self.music_card)

        # Index 1: Tarjeta útil en reposo (sin música)
        self.idle_hero_card = QFrame()
        self.idle_hero_card.setObjectName("HomeSection")
        il = QVBoxLayout(self.idle_hero_card)
        il.setContentsMargins(10, 8, 12, 8)
        il.setSpacing(10)

        top_idle = QHBoxLayout()
        top_idle.setSpacing(12)
        self.idle_clock_lbl = QLabel("12:00")
        self.idle_clock_lbl.setStyleSheet("font-size: 32px; font-weight: 700; background: transparent;")
        date_col = QVBoxLayout()
        date_col.setSpacing(1)
        self.idle_greet_lbl = QLabel("Buenas tardes")
        self.idle_greet_lbl.setObjectName("TitleMd")
        self.idle_date_lbl = QLabel("Hoy")
        self.idle_date_lbl.setObjectName("Muted")
        date_col.addWidget(self.idle_greet_lbl)
        date_col.addWidget(self.idle_date_lbl)

        self.btn_idle_music = QPushButton("Música")
        self.btn_idle_music.setObjectName("ChipBtn")
        self.btn_idle_music.setFixedHeight(26)
        self.btn_idle_music.setStyleSheet("padding: 2px 12px; border-radius: 13px;")
        self.btn_idle_music.clicked.connect(lambda: on_switch_tab("music"))

        self.mascot = MascotWidget(next(iter(THEMES.values())), size=70, robot_name=self._robot_name, parent=self.idle_hero_card)
        self.mascot.clicked.connect(self._on_mascot_clicked)

        top_idle.addWidget(self.idle_clock_lbl)
        top_idle.addLayout(date_col, 1)
        top_idle.addWidget(self.mascot)
        top_idle.addWidget(self.btn_idle_music)
        il.addLayout(top_idle)

        cmd_wrap = QFrame()
        cmd_wrap.setObjectName("UnifiedInput")
        cmd_wrap.setFixedHeight(38)
        cmd_row = QHBoxLayout(cmd_wrap)
        cmd_row.setContentsMargins(12, 3, 5, 3)
        cmd_row.setSpacing(6)
        self.idle_cmd_in = QLineEdit()
        self.idle_cmd_in.setObjectName("InlineField")
        self.idle_cmd_in.setPlaceholderText("Conversor rápido (1usd to mxn=, 15% of 840=) o pregunta a Gemini...")
        self.idle_cmd_in.textChanged.connect(self._on_idle_cmd_changed)
        self.idle_cmd_in.returnPressed.connect(self._on_idle_cmd_submit)

        self.btn_idle_res = QPushButton("")
        self.btn_idle_res.setObjectName("Badge")
        self.btn_idle_res.setVisible(False)
        self.btn_idle_res.setFixedHeight(26)
        self.btn_idle_res.setStyleSheet("border-radius: 13px; padding: 0px 10px;")
        self.btn_idle_res.setToolTip("Clic para copiar resultado")
        self.btn_idle_res.clicked.connect(self._copy_idle_conv)

        self.btn_idle_go = QPushButton("Ir")
        self.btn_idle_go.setObjectName("AccentBtn")
        self.btn_idle_go.setFixedHeight(28)
        self.btn_idle_go.setStyleSheet("border-radius: 14px; padding: 0px 14px;")
        self.btn_idle_go.clicked.connect(self._on_idle_cmd_submit)

        cmd_row.addWidget(self.idle_cmd_in, 1)
        cmd_row.addWidget(self.btn_idle_res)
        cmd_row.addWidget(self.btn_idle_go)
        il.addWidget(cmd_wrap)

        self.hero_stack.addWidget(self.idle_hero_card)
        self.hero_stack.setCurrentIndex(1)
        top_row.addWidget(self.hero_stack, 17)
        self._top_v_divider = self._make_v_divider(self)
        top_row.addWidget(self._top_v_divider)

        # ── 2) Tarjeta Clima (Row 0, Col 2) ──────────────────────────────────
        self.weather_card = QFrame()
        self.weather_card.setObjectName("HomeSection")
        wl = QVBoxLayout(self.weather_card)
        wl.setContentsMargins(10, 8, 10, 8)
        wl.setSpacing(5)

        w_top = QHBoxLayout()
        w_top.setSpacing(8)
        self.weather_icon_lbl = QLabel()
        self.weather_icon_lbl.setFixedSize(26, 26)
        self.weather_temp_lbl = QLabel("--°C")
        self.weather_temp_lbl.setStyleSheet("font-size: 28px; font-weight: 400; background: transparent;")
        w_top.addWidget(self.weather_icon_lbl)
        w_top.addWidget(self.weather_temp_lbl)
        w_top.addStretch()
        btn_w_more = QPushButton("Ver")
        btn_w_more.setObjectName("ChipBtn")
        btn_w_more.setFixedHeight(24)
        btn_w_more.setStyleSheet("padding: 2px 10px; border-radius: 12px;")
        btn_w_more.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_w_more.clicked.connect(lambda: on_switch_tab("weather"))
        w_top.addWidget(btn_w_more)
        wl.addLayout(w_top)

        self.weather_city_lbl = ElidedLabel("Detectando ciudad...")
        self.weather_city_lbl.setObjectName("TitleMd")
        self.weather_desc_lbl = ElidedLabel("Cargando clima local")
        self.weather_desc_lbl.setObjectName("Subtitle")
        self.weather_extra_lbl = ElidedLabel("")
        self.weather_extra_lbl.setObjectName("Muted")
        wl.addSpacing(2)
        wl.addWidget(self.weather_city_lbl)
        wl.addWidget(self.weather_desc_lbl)
        wl.addStretch()
        wl.addWidget(self.weather_extra_lbl)
        top_row.addWidget(self.weather_card, 10)

        # ── 3) Tarjeta Pomodoro Express (Row 1, Col 0) ───────────────────────
        self.pomo_card = QFrame()
        self.pomo_card.setObjectName("HomeSection")
        pl = QVBoxLayout(self.pomo_card)
        pl.setContentsMargins(10, 8, 10, 8)
        pl.setSpacing(6)

        p_hdr = QHBoxLayout()
        p_t = QLabel("Pomodoro")
        p_t.setObjectName("TitleMd")
        self.pomo_mode_badge = QLabel("Enfoque")
        self.pomo_mode_badge.setObjectName("Badge")
        self.pomo_mode_badge.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        p_hdr.addWidget(p_t)
        p_hdr.addStretch()
        p_hdr.addWidget(self.pomo_mode_badge)
        pl.addLayout(p_hdr)

        p_mid = QHBoxLayout()
        p_mid.addStretch()
        self.mini_arc = _MiniPomoArc()
        p_mid.addWidget(self.mini_arc)
        p_mid.addStretch()
        pl.addLayout(p_mid)

        self.pomo_time_lbl = QLabel("25:00")
        self.pomo_time_lbl.setVisible(False)  # El tiempo se dibuja dentro del anillo
        self.pomo_streak_lbl = QLabel("Ciclos: ○ ○ ○ ○ (0)")
        self.pomo_streak_lbl.setObjectName("Muted")
        self.pomo_streak_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        pl.addWidget(self.pomo_streak_lbl)
        pl.addStretch()

        p_btns = QHBoxLayout()
        p_btns.setSpacing(8)
        self.btn_pomo_toggle = QPushButton("Iniciar")
        self.btn_pomo_toggle.setObjectName("AccentBtn")
        self.btn_pomo_toggle.setFixedHeight(32)
        self.btn_pomo_toggle.setStyleSheet("border-radius: 12px;")
        self.btn_pomo_toggle.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_pomo_toggle.clicked.connect(on_toggle_pomo)
        btn_pomo_open = QPushButton("Abrir")
        btn_pomo_open.setObjectName("ChipBtn")
        btn_pomo_open.setFixedHeight(32)
        btn_pomo_open.setStyleSheet("border-radius: 12px; padding: 0px 14px;")
        btn_pomo_open.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_pomo_open.clicked.connect(lambda: on_switch_tab("pomodoro"))
        p_btns.addWidget(self.btn_pomo_toggle, 1)
        p_btns.addWidget(btn_pomo_open)
        pl.addLayout(p_btns)
        bot_row.addWidget(self.pomo_card, 1)
        self._bot_v_divider_1 = self._make_v_divider(self)
        bot_row.addWidget(self._bot_v_divider_1)

        # ── 4) Tarjeta Tareas de Hoy (Row 1, Col 1) ──────────────────────────
        self.agenda_card = QFrame()
        self.agenda_card.setObjectName("HomeSection")
        al = QVBoxLayout(self.agenda_card)
        al.setContentsMargins(10, 8, 10, 8)
        al.setSpacing(7)

        a_hdr = QHBoxLayout()
        a_t = QLabel("Tareas de Hoy")
        a_t.setObjectName("TitleMd")
        a_hdr.addWidget(a_t)
        a_hdr.addStretch()
        btn_todos_hdr = QPushButton("Abrir")
        btn_todos_hdr.setObjectName("ChipBtn")
        btn_todos_hdr.setFixedHeight(22)
        btn_todos_hdr.setStyleSheet("padding: 1px 10px; border-radius: 11px;")
        btn_todos_hdr.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_todos_hdr.clicked.connect(lambda: on_switch_tab("todos"))
        a_hdr.addWidget(btn_todos_hdr)
        al.addLayout(a_hdr)

        self.top_task_highlight = QFrame()
        self.top_task_highlight.setObjectName("HomeInsetRow")
        thl = QHBoxLayout(self.top_task_highlight)
        thl.setContentsMargins(0, 2, 0, 2)
        self.top_task_hl_lbl = ElidedLabel("Todas tus actividades completadas")
        self.top_task_hl_lbl.setObjectName("Subtitle")
        thl.addWidget(self.top_task_hl_lbl, 1)
        al.addWidget(self.top_task_highlight)

        self.top_tasks_lbl = QLabel("")
        self.top_tasks_lbl.setObjectName("Subtitle")
        self.top_tasks_lbl.setWordWrap(True)
        al.addWidget(self.top_tasks_lbl)

        self.todos_summary_lbl = QLabel("0 pendientes")
        self.todos_summary_lbl.setObjectName("Muted")
        al.addWidget(self.todos_summary_lbl)
        al.addStretch()

        btn_todos = QPushButton("Ver lista de actividades")
        btn_todos.setObjectName("ChipBtn")
        btn_todos.setFixedHeight(30)
        btn_todos.setStyleSheet("border-radius: 12px;")
        btn_todos.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_todos.clicked.connect(lambda: on_switch_tab("todos"))
        al.addWidget(btn_todos)
        bot_row.addWidget(self.agenda_card, 1)
        self._bot_v_divider_2 = self._make_v_divider(self)
        bot_row.addWidget(self._bot_v_divider_2)

        # ── 5) Tarjeta Centro Rápido: IA, Captura y Clip (Row 1, Col 2) ──────
        self.tools_card = QFrame()
        self.tools_card.setObjectName("HomeSection")
        tl = QVBoxLayout(self.tools_card)
        tl.setContentsMargins(10, 8, 10, 8)
        tl.setSpacing(7)

        t_hdr = QHBoxLayout()
        self.tools_title_lbl = QLabel("IA, Captura y Clip")
        self.tools_title_lbl.setObjectName("TitleMd")
        t_hdr.addWidget(self.tools_title_lbl)
        t_hdr.addStretch()
        btn_clip_open = QPushButton("Clip")
        btn_clip_open.setObjectName("ChipBtn")
        btn_clip_open.setFixedHeight(22)
        btn_clip_open.setStyleSheet("padding: 1px 10px; border-radius: 11px;")
        btn_clip_open.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_clip_open.clicked.connect(lambda: on_switch_tab("clipboard"))
        t_hdr.addWidget(btn_clip_open)
        tl.addLayout(t_hdr)

        # Botón Gemini sobrio (no bloque rojo llamativo!)
        self.btn_gemini_quick = QPushButton("  Preguntar a Gemini")
        self.btn_gemini_quick.setFixedHeight(32)
        self.btn_gemini_quick.setStyleSheet("border-radius: 12px; font-weight: 600;")
        self.btn_gemini_quick.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_gemini_quick.clicked.connect(lambda: on_switch_tab("gemini"))

        cap_row = QHBoxLayout()
        cap_row.setSpacing(6)
        self.btn_snip_region = QPushButton("  Capturar Región")
        self.btn_snip_region.setFixedHeight(30)
        self.btn_snip_region.setStyleSheet("border-radius: 12px;")
        self.btn_snip_region.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_snip_region.clicked.connect(on_snip_region)
        cap_row.addWidget(self.btn_snip_region, 1)

        self.clip_count_lbl = QLabel("0 en clip • Alt+Shift+S")
        self.clip_count_lbl.setObjectName("Muted")
        self.clip_count_lbl.setStyleSheet("font-size: 10px;")
        self.proc_metrics_lbl = QLabel("Proceso: calculando...")
        self.proc_metrics_lbl.setObjectName("Muted")
        self.proc_metrics_lbl.setStyleSheet("font-size: 10px;")

        # Tarjeta efímera de Portapapeles Reciente (visible 5 min tras copiar)
        self.recent_clip_card = QFrame()
        self.recent_clip_card.setObjectName("HomeRecentClip")
        self.recent_clip_card.setMaximumHeight(0)
        self.recent_clip_card.setVisible(False)
        rcl = QHBoxLayout(self.recent_clip_card)
        rcl.setContentsMargins(9, 6, 7, 6)
        rcl.setSpacing(6)
        self.rc_thumb = QLabel()
        self.rc_thumb.setFixedSize(26, 26)
        self.rc_thumb.setAlignment(Qt.AlignmentFlag.AlignCenter)
        rcl.addWidget(self.rc_thumb)

        rc_txt = QVBoxLayout()
        rc_txt.setSpacing(0)
        self.rc_title = ElidedLabel("Recién copiado")
        self.rc_title.setObjectName("Subtitle")
        self.rc_meta = QLabel("Recién copiado • visible 5 min")
        self.rc_meta.setObjectName("Muted")
        self.rc_meta.setStyleSheet("font-size: 10px;")
        rc_txt.addWidget(self.rc_title)
        rc_txt.addWidget(self.rc_meta)
        rcl.addLayout(rc_txt, 1)

        self.btn_rc_copy = QPushButton("Copiar")
        self.btn_rc_copy.setObjectName("ChipBtn")
        self.btn_rc_copy.setFixedHeight(22)
        self.btn_rc_copy.setStyleSheet("padding: 1px 8px; font-size: 11px; border-radius: 11px;")
        self.btn_rc_copy.clicked.connect(self._handle_copy_recent_clip)
        self.btn_rc_shelf = QPushButton("+Est")
        self.btn_rc_shelf.setObjectName("ChipBtn")
        self.btn_rc_shelf.setFixedHeight(22)
        self.btn_rc_shelf.setStyleSheet("padding: 1px 7px; font-size: 11px; border-radius: 11px;")
        self.btn_rc_shelf.setToolTip("Guardar en Estante")
        self.btn_rc_shelf.clicked.connect(self._handle_clip_to_shelf)
        self.btn_rc_close = QPushButton("×")
        self.btn_rc_close.setObjectName("GhostBtn")
        self.btn_rc_close.setFixedSize(20, 20)
        self.btn_rc_close.setStyleSheet("padding: 0px; font-size: 13px; font-weight: 700; border-radius: 10px;")
        self.btn_rc_close.setToolTip("Quitar de Inicio (permanece en Portapapeles)")
        self.btn_rc_close.clicked.connect(self._handle_dismiss_recent_clip)
        rcl.addWidget(self.btn_rc_copy)
        rcl.addWidget(self.btn_rc_shelf)
        rcl.addWidget(self.btn_rc_close)

        tl.addWidget(self.btn_gemini_quick)
        tl.addLayout(cap_row)
        tl.addWidget(self.recent_clip_card)
        tl.addStretch()
        tl.addWidget(self.clip_count_lbl)
        tl.addWidget(self.proc_metrics_lbl)
        bot_row.addWidget(self.tools_card, 1)

        self._clock_timer = QTimer(self)
        self._clock_timer.setInterval(20000)
        self._clock_timer.timeout.connect(self.update_clock)
        self.update_clock()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self.update_clock()
        if not self._clock_timer.isActive():
            self._clock_timer.start()

    def hideEvent(self, event) -> None:
        self._clock_timer.stop()
        super().hideEvent(event)

    def eventFilter(self, obj, event) -> bool:
        if (
            self._on_focus_media_app is not None
            and event.type() == QEvent.Type.MouseButtonPress
            and event.button() == Qt.MouseButton.LeftButton
            and obj is getattr(self, "art_label", None)
        ):
            self._on_focus_media_app()
            return True
        if (
            event.type() == QEvent.Type.MouseButtonPress
            and event.button() == Qt.MouseButton.LeftButton
            and obj in (getattr(self, "song_title", None), getattr(self, "song_artist", None), getattr(self, "lyric_preview", None))
        ):
            self._on_switch_tab("music")
            return True
        return super().eventFilter(obj, event)

    def set_aura_colors(self, primary: QColor, secondary: Optional[QColor] = None) -> None:
        if primary.isValid():
            self._aura_primary = QColor(primary)
        if secondary is not None and secondary.isValid():
            self._aura_secondary = QColor(secondary)
        is_dark = self._theme.is_dark if self._theme is not None else True
        self.art_label.set_aura_colors(self._aura_primary, self._aura_secondary, is_dark=is_dark)

    def set_modules_state(self, gemini: bool, pomodoro: bool, shelf: bool, weather: bool) -> None:
        self._gemini_enabled = bool(gemini)
        self._pomodoro_enabled = bool(pomodoro)
        self._shelf_enabled = bool(shelf)
        self._weather_enabled = bool(weather)

        self.weather_card.setVisible(self._weather_enabled)
        self._top_v_divider.setVisible(self._weather_enabled)
        self.pomo_card.setVisible(self._pomodoro_enabled)
        self._bot_v_divider_1.setVisible(self._pomodoro_enabled)
        self.btn_gemini_quick.setVisible(self._gemini_enabled)
        self.btn_rc_shelf.setVisible(self._shelf_enabled)
        self.tools_title_lbl.setText(
            "IA, Captura y Clip" if self._gemini_enabled else "Captura y Portapapeles"
        )
        self.idle_cmd_in.setPlaceholderText(
            "Conversor rápido (1usd to mxn=, 15% of 840=) o pregunta a Gemini..."
            if self._gemini_enabled
            else "Conversor y calculadora rápida (1usd to mxn=, 15% of 840=)..."
        )
        self.btn_idle_go.setVisible(self._gemini_enabled)

    def set_diagnostics_visible(self, visible: bool) -> None:
        self.proc_metrics_lbl.setVisible(bool(visible))

    def update_clock(self) -> None:
        now = datetime.now()
        self.idle_clock_lbl.setText(now.strftime("%H:%M"))
        hr = now.hour
        greet = "Buenos días" if hr < 12 else ("Buenas tardes" if hr < 19 else "Buenas noches")
        self.idle_greet_lbl.setText(greet)
        self.idle_date_lbl.setText(f"{_DAYS_ES[now.weekday()]} {now.day} de {_MONTHS_ES[now.month]}")

    def _on_idle_cmd_changed(self, text: str) -> None:
        res = self.converter.evaluate(text, require_equals=False)
        if res is not None:
            self._last_conv = res
            self.btn_idle_res.setText(f"{res.result_text} (Copiar)")
            self.btn_idle_res.setVisible(True)
        else:
            self._last_conv = None
            self.btn_idle_res.setVisible(False)

    def _copy_idle_conv(self) -> None:
        if self._last_conv is None:
            return
        cb = QGuiApplication.clipboard()
        if cb is not None:
            clean = self._last_conv.result_text.lstrip("= ").strip()
            cb.setText(clean)
            self._on_toast("Resultado copiado", clean)

    def _on_idle_cmd_submit(self) -> None:
        txt = self.idle_cmd_in.text().strip()
        if not txt:
            return
        if self._last_conv is not None and (txt.endswith("=") or self._last_conv.kind in ("currency", "unit", "percent", "timezone")):
            self._copy_idle_conv()
            return
        if not self._gemini_enabled:
            self._on_toast("Gemini desactivado", "Actívalo en Configuración → Módulos")
            return
        self.idle_cmd_in.clear()
        self._on_quick_ask_submit(txt)

    def apply_theme(self, theme: ThemeSpec) -> None:
        self._theme = theme
        is_dark = theme.is_dark
        div_col = "rgba(255, 255, 255, 20)" if is_dark else "rgba(20, 24, 33, 20)"
        rc_bar = "rgba(255, 255, 255, 42)" if is_dark else "rgba(20, 24, 33, 42)"
        btn_bg = "rgba(255, 255, 255, 8)" if is_dark else "rgba(20, 24, 33, 6)"
        btn_bdr = "rgba(255, 255, 255, 18)" if is_dark else "rgba(20, 24, 33, 18)"
        btn_hv_bg = "rgba(255, 255, 255, 18)" if is_dark else "rgba(20, 24, 33, 14)"
        btn_hv_bdr = "rgba(255, 255, 255, 34)" if is_dark else "rgba(20, 24, 33, 32)"
        ghost_hv = "rgba(255, 255, 255, 16)" if is_dark else "rgba(20, 24, 33, 12)"
        acc_bg = "#FFFFFF" if is_dark else "#141821"
        acc_fg = "#0A0A0D" if is_dark else "#FFFFFF"
        acc_hv = "#E5E7EE" if is_dark else "#262C3A"
        self.setStyleSheet(
            f"""
            QWidget#HomeTabRoot QFrame#HomeSection,
            QWidget#HomeTabRoot QFrame#HomeInsetRow {{
                background-color: transparent;
                border: none;
                border-radius: 0px;
            }}
            QWidget#HomeTabRoot QFrame#HomeDivider {{
                background-color: {div_col};
                border: none;
            }}
            QWidget#HomeTabRoot QLabel#HomeLyricLine {{
                background-color: transparent;
                border: none;
                color: {theme.text_secondary};
            }}
            QWidget#HomeTabRoot QFrame#HomeRecentClip {{
                background-color: transparent;
                border: none;
                border-left: 2px solid {rc_bar};
                border-radius: 0px;
            }}
            QWidget#HomeTabRoot QFrame#UnifiedInput {{
                background-color: {btn_bg};
                border: 1px solid {btn_bdr};
                border-radius: 12px;
            }}
            QWidget#HomeTabRoot QPushButton,
            QWidget#HomeTabRoot QPushButton#ChipBtn {{
                background-color: {btn_bg};
                border: 1px solid {btn_bdr};
                color: {theme.text_primary};
            }}
            QWidget#HomeTabRoot QPushButton:hover,
            QWidget#HomeTabRoot QPushButton#ChipBtn:hover {{
                background-color: {btn_hv_bg};
                border-color: {btn_hv_bdr};
                color: {theme.text_primary};
            }}
            QWidget#HomeTabRoot QPushButton#AccentBtn {{
                background-color: {acc_bg};
                border: none;
                color: {acc_fg};
            }}
            QWidget#HomeTabRoot QPushButton#AccentBtn:hover {{
                background-color: {acc_hv};
                border: none;
                color: {acc_fg};
            }}
            QWidget#HomeTabRoot QPushButton#GhostBtn {{
                background-color: transparent;
                border: none;
                color: {theme.text_primary};
            }}
            QWidget#HomeTabRoot QPushButton#GhostBtn:hover {{
                background-color: {ghost_hv};
                border: none;
            }}
            """
        )
        btn_on_accent = accent_foreground_color(theme)
        fg_main = "#F5F5F7" if is_dark else "#141821"
        self.btn_prev.setIcon(get_icon("prev", 15, fg_main))
        self.btn_next.setIcon(get_icon("next", 15, fg_main))
        self.btn_play.setIcon(get_icon("play", 16, btn_on_accent))
        self.btn_gemini_quick.setIcon(get_icon("gemini", 14, fg_main))
        self.btn_snip_region.setIcon(get_icon("screenshot", 14, fg_main))
        prog_fill = "#FFFFFF" if is_dark else "#141821"
        prog_bg = "rgba(255,255,255,34)" if is_dark else "rgba(20,24,33,30)"
        self.home_progress.setStyleSheet(
            f"QProgressBar {{ background: {prog_bg}; border: none; border-radius: 1px; }}"
            f"QProgressBar::chunk {{ background: {prog_fill}; border-radius: 1px; }}"
        )
        if theme.is_album_aura:
            self.art_label.set_aura_colors(self._aura_primary, self._aura_secondary, is_dark=is_dark)
        else:
            acc = QColor(theme.accent)
            self.art_label.set_aura_colors(acc, acc.darker(135), is_dark=is_dark)
        arc_col = self._aura_primary.name() if theme.is_album_aura else ("#E57373" if is_dark else theme.accent)
        track = "rgba(255,255,255,26)" if is_dark else "rgba(20,24,33,26)"
        self.mini_arc.set_data(self.mini_arc._prog, arc_col, track, text_color=fg_main)
        self.mascot.set_theme(theme)

    def set_robot_name(self, name: str) -> None:
        clean = (name or "").strip()[:24] or "Ailo"
        self._robot_name = clean
        self.mascot.set_name(clean)

    def _on_mascot_clicked(self) -> None:
        phrases = (
            "¡Listo para ayudarte!",
            "Todo en orden por aquí.",
            "¿Abrimos música o revisamos pendientes?",
        )
        msg = phrases[self._greet_idx % len(phrases)]
        self._greet_idx += 1
        self._on_toast(self._robot_name, msg)

    def set_mascot_paused(self, paused: bool) -> None:
        self.mascot.set_paused(paused)

    def update_position(self, pos_ms: int, dur_ms: int) -> None:
        if dur_ms > 0:
            val = max(0, min(1000, int((pos_ms / dur_ms) * 1000)))
            self.home_progress.setValue(val)
        else:
            self.home_progress.setValue(0)

    def update_media(
        self, snap: MediaSnapshot, artwork: Optional[QImage], active_lyric: str, theme: ThemeSpec
    ) -> None:
        has_media = snap.source != "none"
        self.mascot.set_playing(bool(has_media and snap.is_playing), theme.accent)
        target_idx = 0 if has_media else 1
        changed = self.hero_stack.currentIndex() != target_idx
        self.hero_stack.setCurrentIndex(target_idx)
        if changed and self.isVisible():
            if self._hero_fade_anim is not None:
                try:
                    self._hero_fade_anim.stop()
                except RuntimeError:
                    pass
            w = self.hero_stack.currentWidget()
            if w is not None:
                self._hero_fade_anim = fade_widget(self, w, 0.2, 1.0, 140)
        if not has_media:
            self.update_clock()
            return

        self.song_title.setText(snap.title)
        self.song_artist.setText(snap.artist or snap.app_name or "Reproductor")
        if active_lyric:
            self.lyric_preview.setText(f"♪ {active_lyric}")
        else:
            self.lyric_preview.setText(f"Fuente: {snap.app_name or snap.source}")

        btn_on_accent = accent_foreground_color(theme)
        self.btn_play.setIcon(get_icon("pause" if snap.is_playing else "play", 16, btn_on_accent))
        if theme.is_album_aura:
            self.art_label.set_aura_colors(self._aura_primary, self._aura_secondary, is_dark=theme.is_dark)
        else:
            acc = QColor(theme.accent)
            self.art_label.set_aura_colors(acc, acc.darker(135), is_dark=theme.is_dark)
        if artwork is not None and not artwork.isNull():
            self.art_label.setPixmap(_round_pixmap(artwork, 102, 13))
        else:
            self.art_label.setPixmap(None)

    def update_weather(self, weather: dict, theme: ThemeSpec) -> None:
        if not weather:
            return
        if weather.get("error"):
            self.weather_temp_lbl.setText("--°C")
            self.weather_city_lbl.setText("Sin conexión")
            self.weather_desc_lbl.setText(str(weather["error"]))
            self.weather_extra_lbl.setText("")
            self.weather_icon_lbl.setPixmap(get_icon("weather_cloud", 24, theme.text_muted).pixmap(24, 24))
            return
        self.weather_temp_lbl.setText(f"{weather.get('temp', '--')}°C")
        self.weather_city_lbl.setText(str(weather.get("city", "Mi Ciudad")))
        self.weather_desc_lbl.setText(str(weather.get("condition", "")))
        feels = weather.get("feels_like")
        hum = weather.get("humidity")
        wind = weather.get("wind_kmh")
        parts = []
        if feels is not None:
            parts.append(f"Sensación {feels}°")
        if hum is not None:
            parts.append(f"Humedad {hum}%")
        if wind is not None:
            parts.append(f"{wind} km/h")
        self.weather_extra_lbl.setText(" • ".join(parts))
        icon_name = wmo_to_icon_name(int(weather.get("code", 0)), bool(weather.get("is_day", True)))
        ico_col = "#FFFFFF" if theme.is_dark else theme.text_primary
        self.weather_icon_lbl.setPixmap(get_icon(icon_name, 24, ico_col).pixmap(24, 24))

    def update_pomodoro(
        self,
        rem_sec: int,
        total_sec: int,
        mode_label: str,
        is_running: bool,
        sessions_today: int = 0,
    ) -> None:
        m, s = divmod(max(0, rem_sec), 60)
        t_str = f"{m:02d}:{s:02d}"
        self.pomo_time_lbl.setText(t_str)
        self.pomo_mode_badge.setText(mode_label)
        self.btn_pomo_toggle.setText("Pausar" if is_running else "Iniciar")
        dots = " ".join("●" if i < min(4, sessions_today % 5) else "○" for i in range(4))
        self.pomo_streak_lbl.setText(f"Ciclos: {dots} ({sessions_today})")
        prog = (rem_sec / total_sec) if total_sec > 0 else 1.0
        is_dark = self._theme.is_dark if self._theme else True
        accent = (
            self._aura_primary.name()
            if (self._theme and self._theme.is_album_aura)
            else ("#E57373" if is_dark else (self._theme.accent if self._theme else "#2563EB"))
        )
        track = "rgba(255,255,255,26)" if is_dark else "rgba(20,24,33,26)"
        fg = "#F5F5F7" if is_dark else "#141821"
        self.mini_arc.set_data(prog, accent, track, time_text=t_str, text_color=fg)

    def update_todos_summary(
        self, pending_todos: int, done_todos: int, top_titles: list[str]
    ) -> None:
        if top_titles:
            self.top_task_hl_lbl.setText(top_titles[0])
            self.top_task_highlight.setVisible(True)
            rest = top_titles[1:3]
            if rest:
                self.top_tasks_lbl.setText("\n".join(f"• {t[:34]}{'…' if len(t) > 34 else ''}" for t in rest))
                self.top_tasks_lbl.setVisible(True)
            else:
                self.top_tasks_lbl.setText("")
                self.top_tasks_lbl.setVisible(False)
        else:
            self.top_task_hl_lbl.setText("Todas tus actividades completadas")
            self.top_task_highlight.setVisible(True)
            self.top_tasks_lbl.setVisible(False)
        self.todos_summary_lbl.setText(f"{pending_todos} pendientes • {done_todos} completadas")

    def update_clipboard_count(self, total_items: int) -> None:
        self.clip_count_lbl.setText(f"{total_items} en clip • Alt+Shift+S")

    def _handle_copy_recent_clip(self) -> None:
        if self._on_copy_recent_clip is not None:
            self._on_copy_recent_clip()

    def _handle_dismiss_recent_clip(self) -> None:
        if self._on_dismiss_recent_clip is not None:
            self._on_dismiss_recent_clip()

    def _handle_clip_to_shelf(self) -> None:
        if self._on_clip_to_shelf is not None:
            self._on_clip_to_shelf()

    def set_recent_clip(self, clip: Optional[dict], animate: bool = True) -> None:
        self._recent_clip = dict(clip) if clip else None
        if self._clip_anim is not None:
            try:
                self._clip_anim.stop()
            except RuntimeError:
                pass
            self._clip_anim = None

        if not clip:
            if not animate or not self.isVisible():
                self.recent_clip_card.setMaximumHeight(0)
                self.recent_clip_card.setVisible(False)
                return
            anim = QVariantAnimation(self)
            anim.setDuration(190)
            anim.setStartValue(self.recent_clip_card.height() or 54)
            anim.setEndValue(0)
            anim.setEasingCurve(QEasingCurve.Type.OutCubic)
            anim.valueChanged.connect(lambda v: self.recent_clip_card.setMaximumHeight(max(0, int(v))))
            anim.finished.connect(lambda: self.recent_clip_card.setVisible(False))
            self._clip_anim = anim
            anim.start()
            return

        kind = clip.get("item_type", "text")
        ico_col = "#E2E8F0" if (not self._theme or self._theme.is_dark) else "#141821"
        if kind == "image" and clip.get("image_path"):
            px = load_thumb(str(clip["image_path"]), 26, 26, expand=True)
            if not px.isNull():
                self.rc_thumb.setPixmap(px)
            else:
                self.rc_thumb.setPixmap(get_icon("screenshot", 15, ico_col).pixmap(15, 15))
            self.rc_title.setText(str(clip.get("content_text") or "Imagen copiada"))
        else:
            self.rc_thumb.setPixmap(get_icon("clipboard", 15, ico_col).pixmap(15, 15))
            one_line = " ".join(str(clip.get("content_text") or "").split())
            self.rc_title.setText(one_line or "Texto copiado")
        self.rc_meta.setText("Recién copiado • visible 5 min")

        self.recent_clip_card.setVisible(True)
        if not animate or not self.isVisible():
            self.recent_clip_card.setMaximumHeight(58)
            return
        anim = QVariantAnimation(self)
        anim.setDuration(220)
        anim.setStartValue(max(0, self.recent_clip_card.maximumHeight()))
        anim.setEndValue(58)
        anim.setEasingCurve(QEasingCurve.Type.OutBack)
        anim.valueChanged.connect(lambda v: self.recent_clip_card.setMaximumHeight(max(0, int(v))))
        self._clip_anim = anim
        anim.start()

    def update_process_metrics(
        self, pid: int, name: str, ram_mb: float, cpu_pct: float, private_mb: float = 0.0
    ) -> None:
        shown_mb = private_mb if private_mb > 0 else ram_mb
        self.proc_metrics_lbl.setText(f"{name} (PID {pid}) • {shown_mb:.1f} MB • {cpu_pct:.1f}% CPU")
