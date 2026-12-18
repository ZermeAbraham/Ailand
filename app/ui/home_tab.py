"""Pestaña Inicio (Bento Hub) adaptativa: oculta el reproductor sin música y muestra reloj + conversor/acción rápida."""

from __future__ import annotations

from datetime import datetime
from typing import Callable, Optional

from PySide6.QtCore import QEasingCurve, QEvent, QPointF, QRectF, Qt, QTimer, QVariantAnimation
from PySide6.QtGui import QColor, QGuiApplication, QImage, QPainter, QPainterPath, QPen, QPixmap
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

from app.glass import make_radial_glow_pixmap
from app.icons import get_icon, wmo_to_icon_name
from app.services.converter_service import ConversionResult, SmartConverterService
from app.services.media_service import MediaSnapshot
from app.theme_tokens import resolve_tokens
from app.themes import THEMES, ThemeSpec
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


def _round_pixmap(img: QImage, size: int, radius: int = 10) -> QPixmap:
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
    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setFixedSize(48, 48)
        self._prog = 1.0
        self._accent = QColor("#6BA4C8")
        self._track = QColor(255, 255, 255, 28)

    def set_data(self, progress: float, accent: str, track: str) -> None:
        self._prog = max(0.0, min(1.0, progress))
        self._accent = QColor(accent)
        self._track = QColor(track)
        self.update()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        r = QRectF(5, 5, 38, 38)
        p.setPen(QPen(self._track, 3.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawEllipse(r)
        p.setPen(QPen(self._accent, 3.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawArc(r, 90 * 16, int(-360 * 16 * self._prog))
        p.end()


class _MusicHeroCard(QFrame):
    """Tarjeta de música en Inicio con resplandor radial difuso ligero detrás de la portada."""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setObjectName("Card")
        self._glow_px: Optional[QPixmap] = None
        self._glow_alpha: float = 0.20
        self.art_ref: Optional[QLabel] = None

    def set_glow(self, color: Optional[QColor], alpha: float) -> None:
        self._glow_alpha = max(0.0, min(0.45, float(alpha)))
        if color is not None and color.isValid():
            self._glow_px = make_radial_glow_pixmap(color, size=64, peak_alpha=0.92)
        else:
            self._glow_px = None
        self.update()

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        if self._glow_px is None or self._glow_px.isNull() or self.art_ref is None:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        clip = QPainterPath()
        clip.addRoundedRect(QRectF(self.rect()), 12.0, 12.0)
        p.setClipPath(clip)
        p.setOpacity(self._glow_alpha)
        ag = self.art_ref.geometry()
        c = QPointF(ag.center())
        r = max(56.0, ag.width() * 1.15)
        p.drawPixmap(QRectF(c.x() - r, c.y() - r, r * 2.0, r * 2.0), self._glow_px, QRectF(self._glow_px.rect()))
        p.end()


class HomeTab(QWidget):
    """Vista resumen estilo Bento que adapta la tarjeta principal según si hay música activa."""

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

        root_lay = QVBoxLayout(self)
        root_lay.setContentsMargins(2, 2, 2, 2)
        root_lay.setSpacing(10)

        top_row = QHBoxLayout()
        top_row.setContentsMargins(0, 0, 0, 0)
        top_row.setSpacing(10)
        bot_row = QHBoxLayout()
        bot_row.setContentsMargins(0, 0, 0, 0)
        bot_row.setSpacing(10)
        root_lay.addLayout(top_row, 1)
        root_lay.addLayout(bot_row, 1)

        # ── 1) Stack adaptativo (Row 0, Col 0..1): Música activa vs Panel útil en reposo ──
        self.hero_stack = QStackedWidget()

        # Index 0: Tarjeta Música + Letra en vivo
        self.music_card = _MusicHeroCard()
        ml = QHBoxLayout(self.music_card)
        ml.setContentsMargins(14, 12, 14, 12)
        ml.setSpacing(12)

        self.art_label = QLabel()
        self.art_label.setFixedSize(64, 64)
        self.art_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.art_label.setStyleSheet("background: transparent; border: none; border-radius: 12px;")
        if self._on_focus_media_app is not None:
            self.art_label.setCursor(Qt.CursorShape.PointingHandCursor)
            self.art_label.setToolTip("Clic para enfocar app de música")
            self.art_label.installEventFilter(self)
        self.music_card.art_ref = self.art_label
        ml.addWidget(self.art_label, 0, Qt.AlignmentFlag.AlignVCenter)

        info_col = QVBoxLayout()
        info_col.setSpacing(4)
        self.song_title = QLabel("Sin reproducción")
        self.song_title.setObjectName("TitleMd")
        self.song_title.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.song_title.setCursor(Qt.CursorShape.PointingHandCursor)
        self.song_title.setToolTip("Abrir reproductor completo")
        self.song_title.installEventFilter(self)

        self.song_artist = QLabel("Abre Spotify, YouTube o tu navegador")
        self.song_artist.setObjectName("Subtitle")
        self.song_artist.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.song_artist.setCursor(Qt.CursorShape.PointingHandCursor)
        self.song_artist.installEventFilter(self)

        self.lyric_preview = QLabel("♪ Letras sincronizadas listas")
        self.lyric_preview.setObjectName("Badge")
        self.lyric_preview.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        self.lyric_preview.setCursor(Qt.CursorShape.PointingHandCursor)
        self.lyric_preview.installEventFilter(self)

        self.media_progress = QProgressBar()
        self.media_progress.setRange(0, 1000)
        self.media_progress.setValue(0)
        self.media_progress.setTextVisible(False)
        self.media_progress.setFixedHeight(3)
        self.media_progress.setStyleSheet(
            "QProgressBar { background: rgba(255,255,255,34); border: none; border-radius: 1.5px; }"
            "QProgressBar::chunk { background: #FFFFFF; border-radius: 1.5px; }"
        )

        ctrl_row = QHBoxLayout()
        ctrl_row.setContentsMargins(0, 2, 0, 0)
        ctrl_row.setSpacing(6)
        self.btn_prev = QPushButton()
        self.btn_prev.setObjectName("GhostBtn")
        self.btn_prev.setFixedSize(28, 28)
        self.btn_prev.clicked.connect(on_prev)

        self.btn_play = QPushButton()
        self.btn_play.setObjectName("AccentBtn")
        self.btn_play.setFixedSize(34, 34)
        self.btn_play.setStyleSheet("padding: 0px; border-radius: 17px;")
        self.btn_play.clicked.connect(on_play_pause)

        self.btn_next = QPushButton()
        self.btn_next.setObjectName("GhostBtn")
        self.btn_next.setFixedSize(28, 28)
        self.btn_next.clicked.connect(on_next)

        self.btn_player = QPushButton("Reproductor")
        self.btn_player.setObjectName("ChipBtn")
        self.btn_player.clicked.connect(lambda: on_switch_tab("music"))

        ctrl_row.addWidget(self.btn_prev)
        ctrl_row.addWidget(self.btn_play)
        ctrl_row.addWidget(self.btn_next)
        ctrl_row.addStretch()
        ctrl_row.addWidget(self.btn_player)

        info_col.addWidget(self.song_title)
        info_col.addWidget(self.song_artist)
        info_col.addWidget(self.lyric_preview)
        info_col.addWidget(self.media_progress)
        info_col.addLayout(ctrl_row)
        ml.addLayout(info_col, 1)
        self.hero_stack.addWidget(self.music_card)

        # Index 1: Tarjeta útil en reposo (sin música): Reloj + Fecha + Reunión + Conversor/Gemini
        self.idle_hero_card = QFrame()
        self.idle_hero_card.setObjectName("Card")
        il = QVBoxLayout(self.idle_hero_card)
        il.setContentsMargins(14, 10, 14, 10)
        il.setSpacing(8)

        top_idle = QHBoxLayout()
        top_idle.setSpacing(10)
        self.idle_clock_lbl = QLabel("12:00")
        self.idle_clock_lbl.setStyleSheet("font-size: 26px; font-weight: 700;")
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
        self.btn_idle_music.clicked.connect(lambda: on_switch_tab("music"))

        self.mascot = MascotWidget(next(iter(THEMES.values())), size=74, robot_name=self._robot_name, parent=self.idle_hero_card)
        self.mascot.clicked.connect(self._on_mascot_clicked)

        top_idle.addWidget(self.idle_clock_lbl)
        top_idle.addLayout(date_col, 1)
        top_idle.addWidget(self.mascot)
        top_idle.addWidget(self.btn_idle_music)
        il.addLayout(top_idle)

        cmd_row = QHBoxLayout()
        cmd_row.setSpacing(6)
        self.idle_cmd_in = QLineEdit()
        self.idle_cmd_in.setPlaceholderText("Conversor rápido (1usd to mxn=, 15% of 840=) o pregunta a Gemini...")
        self.idle_cmd_in.textChanged.connect(self._on_idle_cmd_changed)
        self.idle_cmd_in.returnPressed.connect(self._on_idle_cmd_submit)

        self.btn_idle_res = QPushButton("")
        self.btn_idle_res.setObjectName("Badge")
        self.btn_idle_res.setVisible(False)
        self.btn_idle_res.setToolTip("Clic para copiar resultado")
        self.btn_idle_res.clicked.connect(self._copy_idle_conv)

        self.btn_idle_go = QPushButton("Ir")
        self.btn_idle_go.setObjectName("AccentBtn")
        self.btn_idle_go.clicked.connect(self._on_idle_cmd_submit)

        cmd_row.addWidget(self.idle_cmd_in, 1)
        cmd_row.addWidget(self.btn_idle_res)
        cmd_row.addWidget(self.btn_idle_go)
        il.addLayout(cmd_row)

        self.hero_stack.addWidget(self.idle_hero_card)
        self.hero_stack.setCurrentIndex(1)  # Inicia en vista útil sin música
        top_row.addWidget(self.hero_stack, 2)

        # ── 2) Tarjeta Clima (Row 0, Col 2) ──────────────────────────────────
        self.weather_card = QFrame()
        self.weather_card.setObjectName("Card")
        wl = QVBoxLayout(self.weather_card)
        wl.setContentsMargins(14, 12, 14, 12)
        wl.setSpacing(4)

        w_top = QHBoxLayout()
        self.weather_icon_lbl = QLabel()
        self.weather_icon_lbl.setFixedSize(28, 28)
        self.weather_temp_lbl = QLabel("--°")
        self.weather_temp_lbl.setStyleSheet("font-size: 24px; font-weight: 700;")
        w_top.addWidget(self.weather_icon_lbl)
        w_top.addWidget(self.weather_temp_lbl)
        w_top.addStretch()
        btn_w_more = QPushButton("Ver")
        btn_w_more.setObjectName("ChipBtn")
        btn_w_more.clicked.connect(lambda: on_switch_tab("weather"))
        w_top.addWidget(btn_w_more)
        wl.addLayout(w_top)

        self.weather_city_lbl = QLabel("Detectando ciudad...")
        self.weather_city_lbl.setObjectName("TitleMd")
        self.weather_desc_lbl = QLabel("Cargando clima local")
        self.weather_desc_lbl.setObjectName("Subtitle")
        self.weather_meta_lbl = QLabel("Sensación --° • Humedad --%")
        self.weather_meta_lbl.setObjectName("Muted")
        wl.addWidget(self.weather_city_lbl)
        wl.addWidget(self.weather_desc_lbl)
        wl.addStretch()
        wl.addWidget(self.weather_meta_lbl)
        top_row.addWidget(self.weather_card, 1)

        # ── 3) Tarjeta Pomodoro Express (Row 1, Col 0) ───────────────────────
        self.pomo_card = QFrame()
        self.pomo_card.setObjectName("Card")
        pl = QVBoxLayout(self.pomo_card)
        pl.setContentsMargins(14, 12, 14, 12)
        pl.setSpacing(8)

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
        p_mid.setSpacing(10)
        self.mini_arc = _MiniPomoArc()
        p_mid.addWidget(self.mini_arc)
        p_txt_col = QVBoxLayout()
        p_txt_col.setSpacing(1)
        self.pomo_time_lbl = QLabel("25:00")
        self.pomo_time_lbl.setStyleSheet("font-size: 24px; font-weight: 700;")
        self.pomo_streak_lbl = QLabel("Racha hoy: ○ ○ ○ ○")
        self.pomo_streak_lbl.setObjectName("Muted")
        p_txt_col.addWidget(self.pomo_time_lbl)
        p_txt_col.addWidget(self.pomo_streak_lbl)
        p_mid.addLayout(p_txt_col, 1)
        pl.addLayout(p_mid)

        pl.addStretch()

        p_btns = QHBoxLayout()
        self.btn_pomo_toggle = QPushButton("Iniciar")
        self.btn_pomo_toggle.setObjectName("AccentBtn")
        self.btn_pomo_toggle.clicked.connect(on_toggle_pomo)
        btn_pomo_open = QPushButton("Abrir")
        btn_pomo_open.setObjectName("ChipBtn")
        btn_pomo_open.clicked.connect(lambda: on_switch_tab("pomodoro"))
        p_btns.addWidget(self.btn_pomo_toggle, 1)
        p_btns.addWidget(btn_pomo_open)
        pl.addLayout(p_btns)
        bot_row.addWidget(self.pomo_card, 1)

        # ── 4) Tarjeta Hoy: Tareas (Row 1, Col 1) ────────────────────────────
        self.agenda_card = QFrame()
        self.agenda_card.setObjectName("Card")
        al = QVBoxLayout(self.agenda_card)
        al.setContentsMargins(14, 12, 14, 12)
        al.setSpacing(6)

        a_hdr = QHBoxLayout()
        a_t = QLabel("Tareas de Hoy")
        a_t.setObjectName("TitleMd")
        a_hdr.addWidget(a_t)
        a_hdr.addStretch()
        btn_todos_hdr = QPushButton("Abrir")
        btn_todos_hdr.setObjectName("ChipBtn")
        btn_todos_hdr.clicked.connect(lambda: on_switch_tab("todos"))
        a_hdr.addWidget(btn_todos_hdr)
        al.addLayout(a_hdr)

        self.top_tasks_lbl = QLabel("• Sin tareas pendientes")
        self.top_tasks_lbl.setObjectName("Subtitle")
        self.top_tasks_lbl.setWordWrap(True)
        al.addWidget(self.top_tasks_lbl)

        self.todos_summary_lbl = QLabel("0 pendientes")
        self.todos_summary_lbl.setObjectName("Muted")
        al.addWidget(self.todos_summary_lbl)
        al.addStretch()

        btn_todos = QPushButton("Ver lista de actividades")
        btn_todos.setObjectName("ChipBtn")
        btn_todos.clicked.connect(lambda: on_switch_tab("todos"))
        al.addWidget(btn_todos)
        bot_row.addWidget(self.agenda_card, 1)

        # ── 5) Tarjeta Centro Rápido: Gemini, Captura & Salud (Row 1, Col 2)
        self.tools_card = QFrame()
        self.tools_card.setObjectName("Card")
        tl = QVBoxLayout(self.tools_card)
        tl.setContentsMargins(14, 12, 14, 12)
        tl.setSpacing(6)

        t_hdr = QHBoxLayout()
        self.tools_title_lbl = QLabel("IA, Captura y Clip")
        self.tools_title_lbl.setObjectName("TitleMd")
        t_hdr.addWidget(self.tools_title_lbl)
        t_hdr.addStretch()
        btn_clip_open = QPushButton("Clip")
        btn_clip_open.setObjectName("ChipBtn")
        btn_clip_open.clicked.connect(lambda: on_switch_tab("clipboard"))
        t_hdr.addWidget(btn_clip_open)
        tl.addLayout(t_hdr)

        self.btn_gemini_quick = QPushButton("Preguntar a Gemini")
        self.btn_gemini_quick.setObjectName("ChipBtn")
        self.btn_gemini_quick.clicked.connect(lambda: on_switch_tab("gemini"))

        cap_row = QHBoxLayout()
        cap_row.setSpacing(6)
        self.btn_snip_region = QPushButton("Capturar Región")
        self.btn_snip_region.clicked.connect(on_snip_region)
        cap_row.addWidget(self.btn_snip_region, 1)

        self.clip_count_lbl = QLabel("0 elementos en clip • Alt+Shift+S")
        self.clip_count_lbl.setObjectName("Muted")
        self.proc_metrics_lbl = QLabel("Proceso: calculando...")
        self.proc_metrics_lbl.setObjectName("Muted")
        self.proc_metrics_lbl.setStyleSheet("font-size: 10px; color: rgba(255, 255, 255, 92);")
        self._raw_song_title = "Sin reproducción"
        self._raw_song_artist = "Abre Spotify, YouTube o tu navegador"
        self._raw_lyric_preview = "♪ Letras sincronizadas listas"

        # Tarjeta efímera de Portapapeles Reciente (visible 5 min tras copiar)
        self.recent_clip_card = QFrame()
        self.recent_clip_card.setObjectName("CardAlt")
        self.recent_clip_card.setMaximumHeight(0)
        self.recent_clip_card.setVisible(False)
        rcl = QHBoxLayout(self.recent_clip_card)
        rcl.setContentsMargins(8, 5, 8, 5)
        rcl.setSpacing(6)
        self.rc_thumb = QLabel()
        self.rc_thumb.setFixedSize(26, 26)
        self.rc_thumb.setAlignment(Qt.AlignmentFlag.AlignCenter)
        rcl.addWidget(self.rc_thumb)

        rc_txt = QVBoxLayout()
        rc_txt.setSpacing(0)
        self.rc_title = QLabel("Recién copiado")
        self.rc_title.setObjectName("Subtitle")
        self.rc_title.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.rc_meta = QLabel("Visible 5 min en Inicio")
        self.rc_meta.setObjectName("Muted")
        rc_txt.addWidget(self.rc_title)
        rc_txt.addWidget(self.rc_meta)
        rcl.addLayout(rc_txt, 1)

        self.btn_rc_copy = QPushButton("Copiar")
        self.btn_rc_copy.setObjectName("ChipBtn")
        self.btn_rc_copy.setStyleSheet("padding: 3px 7px; font-size: 11px;")
        self.btn_rc_copy.clicked.connect(self._handle_copy_recent_clip)
        self.btn_rc_shelf = QPushButton("+Est")
        self.btn_rc_shelf.setObjectName("ChipBtn")
        self.btn_rc_shelf.setStyleSheet("padding: 3px 7px; font-size: 11px;")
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

    def set_modules_state(self, gemini: bool, pomodoro: bool, shelf: bool, weather: bool) -> None:
        self._gemini_enabled = bool(gemini)
        self._pomodoro_enabled = bool(pomodoro)
        self._shelf_enabled = bool(shelf)
        self._weather_enabled = bool(weather)

        self.weather_card.setVisible(self._weather_enabled)
        self.pomo_card.setVisible(self._pomodoro_enabled)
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

    def set_diagnostics_visible(self, visible: bool) -> None:
        self.proc_metrics_lbl.setVisible(bool(visible))

    def set_album_glow(self, color: Optional[QColor]) -> None:
        tk = resolve_tokens(self._theme) if self._theme is not None else resolve_tokens("dynamic_oled")
        self.music_card.set_glow(color, float(tk.get("accent_glow_alpha", 0.20)))

    def apply_theme(self, theme: ThemeSpec) -> None:
        self._theme = theme
        tk = resolve_tokens(theme)
        btn_fg = str(tk["btn_primary_fg"])
        txt_p = str(tk["text_primary"])
        self.btn_prev.setIcon(get_icon("prev", 15, txt_p))
        self.btn_next.setIcon(get_icon("next", 15, txt_p))
        self.btn_play.setIcon(get_icon("play", 15, btn_fg))
        self.btn_gemini_quick.setIcon(get_icon("gemini", 14, txt_p))
        self.btn_snip_region.setIcon(get_icon("screenshot", 14, txt_p))
        self.art_label.setStyleSheet("background: transparent; border: none; border-radius: 12px;")
        self.mini_arc.set_data(self.mini_arc._prog, str(tk["accent_semantic"]), str(tk["divider"]))
        self.mascot.set_theme(theme)
        self.music_card.set_glow(
            self.music_card._glow_px and QColor(theme.accent) if False else None,
            float(tk.get("accent_glow_alpha", 0.20)),
        ) if self.music_card._glow_px is None else self.music_card.update()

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

        self._raw_song_title = snap.title
        self._raw_song_artist = snap.artist or snap.app_name or "Reproductor"
        if active_lyric:
            self._raw_lyric_preview = f"♪ {active_lyric}"
        else:
            self._raw_lyric_preview = f"Fuente: {snap.app_name or snap.source}"
        self._refresh_elided_media_labels()

        tk = resolve_tokens(theme)
        self.btn_play.setIcon(get_icon("pause" if snap.is_playing else "play", 15, str(tk["btn_primary_fg"])))
        if artwork is not None and not artwork.isNull():
            self.art_label.setPixmap(_round_pixmap(artwork, 64, 12))
        else:
            self.art_label.setPixmap(get_icon("music", 26, str(tk["text_secondary"])).pixmap(26, 26))

    def _refresh_elided_media_labels(self) -> None:
        avail_t = max(140, self.song_title.width() if self.song_title.width() > 40 else 280)
        avail_l = max(140, avail_t - 16)
        self.song_title.setText(
            self.song_title.fontMetrics().elidedText(self._raw_song_title, Qt.TextElideMode.ElideRight, avail_t)
        )
        self.song_artist.setText(
            self.song_artist.fontMetrics().elidedText(self._raw_song_artist, Qt.TextElideMode.ElideRight, avail_t)
        )
        self.lyric_preview.setText(
            self.lyric_preview.fontMetrics().elidedText(self._raw_lyric_preview, Qt.TextElideMode.ElideRight, avail_l)
        )

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._refresh_elided_media_labels()

    def update_position(self, pos_ms: int, dur_ms: int) -> None:
        if dur_ms > 0:
            val = int(max(0, min(1000, round((max(0, pos_ms) / dur_ms) * 1000))))
            self.media_progress.setValue(val)
        else:
            self.media_progress.setValue(0)

    def update_weather(self, weather: dict, theme: ThemeSpec) -> None:
        if not weather:
            return
        if weather.get("error"):
            self.weather_temp_lbl.setText("--°C")
            self.weather_city_lbl.setText("Sin conexión")
            self.weather_desc_lbl.setText(str(weather["error"]))
            self.weather_meta_lbl.setText("Verifica tu red")
            self.weather_icon_lbl.setPixmap(get_icon("weather_cloud", 26, theme.text_muted).pixmap(26, 26))
            return
        self.weather_temp_lbl.setText(f"{weather.get('temp', '--')}°C")
        self.weather_city_lbl.setText(str(weather.get("city", "Mi Ciudad")))
        self.weather_desc_lbl.setText(str(weather.get("condition", "")))
        feels = weather.get("feels_like", "--")
        hum = weather.get("humidity", "--")
        self.weather_meta_lbl.setText(f"Sensación {feels}° • Humedad {hum}%")
        icon_name = wmo_to_icon_name(int(weather.get("code", 0)), bool(weather.get("is_day", True)))
        self.weather_icon_lbl.setPixmap(get_icon(icon_name, 26, theme.text_primary).pixmap(26, 26))

    def update_pomodoro(
        self,
        rem_sec: int,
        total_sec: int,
        mode_label: str,
        is_running: bool,
        sessions_today: int = 0,
    ) -> None:
        m, s = divmod(max(0, rem_sec), 60)
        self.pomo_time_lbl.setText(f"{m:02d}:{s:02d}")
        self.pomo_mode_badge.setText(mode_label)
        self.btn_pomo_toggle.setText("Pausar" if is_running else "Iniciar")
        dots = " ".join("●" if i < min(4, sessions_today % 5) else "○" for i in range(4))
        self.pomo_streak_lbl.setText(f"Ciclos: {dots} ({sessions_today})")
        prog = (rem_sec / total_sec) if total_sec > 0 else 1.0
        tk = resolve_tokens(self._theme) if self._theme is not None else resolve_tokens("dynamic_oled")
        self.mini_arc.set_data(prog, str(tk["accent_semantic"]), str(tk["divider"]))

    def update_todos_summary(
        self, pending_todos: int, done_todos: int, top_titles: list[str]
    ) -> None:
        if top_titles:
            lines = [f"• {t[:34]}{'…' if len(t) > 34 else ''}" for t in top_titles[:3]]
            self.top_tasks_lbl.setText("\n".join(lines))
        else:
            self.top_tasks_lbl.setText("• Todas tus actividades completadas")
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
        """Muestra u oculta con animación suave el elemento recién copiado (efímero en Inicio)."""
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
        col_ico = self._theme.text_secondary if self._theme else "#F5F5F7"
        if kind == "image" and clip.get("image_path"):
            px = load_thumb(str(clip["image_path"]), 26, 26, expand=True)
            if not px.isNull():
                self.rc_thumb.setPixmap(px)
            else:
                self.rc_thumb.setPixmap(get_icon("screenshot", 16, col_ico).pixmap(16, 16))
            self.rc_title.setText(str(clip.get("content_text") or "Imagen copiada"))
        else:
            self.rc_thumb.setPixmap(get_icon("clipboard", 16, col_ico).pixmap(16, 16))
            one_line = " ".join(str(clip.get("content_text") or "").split())
            if len(one_line) > 34:
                one_line = one_line[:31].rstrip() + "…"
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
