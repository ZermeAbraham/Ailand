"""Ventana principal Dynamic Island v3.0 (Modos Completo/Minimalista, Píldora Rápida, Bolita, Nieve y Audio-Reactivo)."""

from __future__ import annotations

import ctypes
import gc
import logging
import math
import random
import time
from typing import Callable, Optional

from PySide6.QtCore import (
    QAbstractNativeEventFilter,
    QEasingCurve,
    QEvent,
    QPointF,
    QRect,
    QRectF,
    QTimer,
    QVariantAnimation,
    Qt,
    Signal,
)
from PySide6.QtGui import (
    QColor,
    QCursor,
    QFont,
    QFontMetricsF,
    QGuiApplication,
    QPainter,
    QPainterPath,
    QPixmap,
    QPixmapCache,
)
from PySide6.QtWidgets import (
    QAbstractScrollArea,
    QApplication,
    QComboBox,
    QFrame,
    QGraphicsOpacityEffect,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QPlainTextEdit,
    QPushButton,
    QSlider,
    QSpinBox,
    QStackedWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from app.config import (
    ANIM_AURA_MIX_MS,
    ANIM_CLIP_PULSE_MS,
    ANIM_COLLAPSE_MS,
    ANIM_DROP_BURST_MS,
    ANIM_EXPAND_MS,
    ANIM_MICRO_ENTER_MS,
    ANIM_MICRO_EXIT_MS,
    ANIM_MODE_SWITCH_MS,
    ANIM_OLED_MIX_MS,
    ANIM_ORB_ENTER_MS,
    ANIM_ORB_EXIT_MS,
    ANIM_PILL_GLIDE_MS,
    ANIM_TAB_FADE_MS,
    COMPACT_HWND_H,
    COMPACT_HWND_W,
    COMPACT_IDLE_H,
    COMPACT_IDLE_W,
    COMPACT_PILL_H,
    COMPACT_PILL_LYRIC_H,
    COMPACT_PILL_MAX_W,
    COMPACT_PILL_MINI_W,
    COMPACT_PILL_MIN_W,
    COMPACT_PILL_W,
    EXPANDED_HUB_H,
    EXPANDED_HUB_W,
    EXPANDED_HWND_H,
    EXPANDED_HWND_W,
    FLOAT_TOP_MARGIN,
    FULLSCREEN_MICRO_H,
    FULLSCREEN_MICRO_W,
    HOTKEY_ID_GEMINI_QUICK,
    HOTKEY_ID_ORB_MODE,
    HOTKEY_ID_SCREENSHOT,
    HOTKEY_ID_UI_MODE,
    MINIMAL_HUB_H,
    MINIMAL_HUB_W,
    MINIMAL_HWND_H,
    MINIMAL_HWND_W,
    NOTCH_TOP_MARGIN,
    ORB_DIAMETER,
    ORB_HWND_SIZE,
    QUICK_ASK_COMPACT_H,
    QUICK_ASK_EXPANDED_H,
    QUICK_ASK_W,
    RECENT_CLIP_HOME_TTL_SEC,
    TOAST_HWND_H,
    TOAST_HWND_W,
    TOAST_PILL_H,
    TOAST_PILL_W,
    WINDOW_SHADOW_MARGIN,
)
from app.glass import (
    AlbumAuraState,
    LiquidGlassRenderer,
    extract_album_palette_and_wash,
    lerp_color,
)
from app.icons import get_icon
from app.services.audio_meter_service import AudioMeterService
from app.services.clipboard_service import ClipboardService
from app.services.converter_service import SmartConverterService
from app.services.gemini_service import GeminiService
from app.services.lyrics_service import LyricLine, LyricsService, make_cache_key
from app.services.media_service import MediaService, MediaSnapshot
from app.services.notification_service import NotificationItem, NotificationService
from app.services.outlook_service import OutlookCalendarService
from app.services.pomodoro_service import PomodoroService
from app.services.screenshot_service import ScreenshotService
from app.services.shelf_ocr_service import ShelfOcrService
from app.services.system_monitor import SystemMonitorService
from app.services.telemetry_service import ProcessTelemetry
from app.services.weather_service import WeatherService
from app.storage import StorageManager
from app.themes import FONT_SCALES, ThemeSpec, build_stylesheet, get_theme
from app.ui.compact_pill import (
    paint_compact_pill_content,
    paint_fullscreen_micro,
    paint_orb_content,
    resolve_compact_lyric_text,
)
from app.ui.home_tab import HomeTab
from app.ui.motion import (
    SlidingNavCapsule,
    lerp_rect_clamped,
    spring_collapse,
    spring_expand,
    spring_micro,
    spring_orb_bounce,
)
from app.ui.music_tab import MusicTab
from app.ui.pomodoro_tab import PomodoroTab
from app.ui.quick_ask_widget import QuickAskWidget
from app.ui.todos_tab import TodosTab

log = logging.getLogger("ailand.island")

_NAV_ICONS = {
    "home": "home",
    "music": "music",
    "todos": "todos",
    "calendar": "calendar",
    "weather": "weather_sun",
    "pomodoro": "pomodoro",
    "clipboard": "clipboard",
    "gemini": "gemini",
    "shelf": "shelf",
}

_FULL_TABS_ORDER = ("home", "music", "todos", "calendar", "weather", "pomodoro", "clipboard", "gemini", "shelf")


class GlobalHotkeyFilter(QAbstractNativeEventFilter):
    """Captura WM_HOTKEY en Windows para Alt+Shift+S, Ctrl+Alt+Espacio, Ctrl+Alt+V y Ctrl+Alt+B."""

    def __init__(
        self,
        on_screenshot_hotkey,
        on_gemini_quick=None,
        on_toggle_ui_mode=None,
        on_toggle_orb=None,
    ) -> None:
        super().__init__()
        self._on_shot = on_screenshot_hotkey
        self._on_gemini_quick = on_gemini_quick
        self._on_toggle_ui_mode = on_toggle_ui_mode
        self._on_toggle_orb = on_toggle_orb

    def nativeEventFilter(self, eventType, message):
        if eventType in (b"windows_generic_MSG", b"windows_dispatcher_MSG"):
            from ctypes import wintypes

            msg = wintypes.MSG.from_address(int(message))
            if msg.message == 0x0312:  # WM_HOTKEY
                if msg.wParam == HOTKEY_ID_SCREENSHOT:
                    QTimer.singleShot(0, self._on_shot)
                    return True, 0
                if msg.wParam == HOTKEY_ID_GEMINI_QUICK and self._on_gemini_quick is not None:
                    QTimer.singleShot(0, self._on_gemini_quick)
                    return True, 0
                if msg.wParam == HOTKEY_ID_UI_MODE and self._on_toggle_ui_mode is not None:
                    QTimer.singleShot(0, self._on_toggle_ui_mode)
                    return True, 0
                if msg.wParam == HOTKEY_ID_ORB_MODE and self._on_toggle_orb is not None:
                    QTimer.singleShot(0, self._on_toggle_orb)
                    return True, 0
        return False, 0


class IslandWindow(QWidget):
    """Dynamic Island flotante siempre visible arriba al centro con morph fluido 60fps."""

    request_quit = Signal()

    def __init__(self, storage: StorageManager, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.storage = storage
        QPixmapCache.setCacheLimit(4096)
        self.setWindowTitle("Ailand")
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setMouseTracking(True)
        self.setAcceptDrops(True)

        # Preferencias persistidas
        self._theme_id = str(storage.get_setting("theme_id", "album_aura"))
        self._dynamic_accent = ""
        self._theme: ThemeSpec = self._window_theme_for(self._theme_id)
        self._ui_mode = str(storage.get_setting("ui_mode", "full"))
        if self._ui_mode not in ("full", "minimal"):
            self._ui_mode = "full"
        self._font_scale_key = str(storage.get_setting("font_scale_key", "normal"))
        if self._font_scale_key not in FONT_SCALES:
            self._font_scale_key = "normal"
        self._font_scale = FONT_SCALES[self._font_scale_key]
        self._is_notch_mode = bool(storage.get_setting("notch_mode", False))
        self._hover_to_open = bool(storage.get_setting("hover_to_open", True))
        self._auto_close_on_leave = bool(storage.get_setting("auto_close_on_leave", True))
        self._glass_opacity = int(storage.get_setting("glass_opacity", 64))
        self._show_lyrics = bool(storage.get_setting("show_lyrics", True))
        self._snow_effect = bool(storage.get_setting("snow_effect", False))
        self._audio_reactive_waves = bool(storage.get_setting("audio_reactive_waves", True))
        self._fullscreen_behavior = str(storage.get_setting("fullscreen_behavior", "micro"))
        self._game_mode_action = str(storage.get_setting("game_mode_action", "suspend_hide"))
        self._x_offset = int(storage.get_setting("x_offset", 0))

        self._outgoing_drag_active = False
        self._drag_local_pos = QPointF(-1.0, -1.0)
        self._drop_burst_pos = QPointF(-1.0, -1.0)

        self._pinned_open = False
        self._suppress_auto_collapse = False
        self._drag_drop_in_progress = False
        self._drag_hover_visual = False
        self._ocr_capture_pending = False
        self._hotkey_guard = False
        self._compact_resizing = False
        self._current_tab_id = "home"
        self._clipboard_dirty = False
        self._last_listener_status: tuple[str, bool] = ("Escuchando notificaciones...", True)
        self._paused_for_game = False
        self._pre_fs_state: Optional[str] = None
        self._last_wheel_mono = 0.0

        # Estado visual del morph y hover/leave
        self._state = "compact"  # "compact" | "toast" | "expanded" | "quick_ask" | "orb" | "fullscreen_micro"
        self._current_rect = QRectF()
        self._start_rect = QRectF()
        self._target_rect = QRectF()
        self._collapse_snapshot: Optional[QPixmap] = None
        self._collapse_snapshot_rect = QRectF()
        self._morph_kind: str = ""
        self._raw_morph_progress: float = 1.0
        self._glass = LiquidGlassRenderer()
        self._last_collapse_mono = 0.0
        self._outside_ticks = 0
        self._active_tab_fade_anim: Optional[QVariantAnimation] = None
        self._active_fade_target: Optional[QWidget] = None

        # Pulsos luminosos discretos (Drop burst, Portapapeles reciente y aterrizaje de Bolita)
        self._drop_burst = 0.0
        self._drop_burst_anim = QVariantAnimation(self)
        self._drop_burst_anim.setDuration(ANIM_DROP_BURST_MS)
        self._drop_burst_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._drop_burst_anim.setStartValue(1.0)
        self._drop_burst_anim.setEndValue(0.0)
        self._drop_burst_anim.valueChanged.connect(self._on_drop_burst_tick)

        self._clip_pulse = 0.0
        self._clip_pulse_anim = QVariantAnimation(self)
        self._clip_pulse_anim.setDuration(ANIM_CLIP_PULSE_MS)
        self._clip_pulse_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._clip_pulse_anim.setStartValue(1.0)
        self._clip_pulse_anim.setEndValue(0.0)
        self._clip_pulse_anim.valueChanged.connect(self._on_clip_pulse_tick)

        self._orb_pulse = 0.0
        self._orb_pulse_anim = QVariantAnimation(self)
        self._orb_pulse_anim.setDuration(360)
        self._orb_pulse_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._orb_pulse_anim.setStartValue(1.0)
        self._orb_pulse_anim.setEndValue(0.0)
        self._orb_pulse_anim.valueChanged.connect(self._on_orb_pulse_tick)

        self._recent_clip: Optional[dict] = None
        self._recent_clip_timer = QTimer(self)
        self._recent_clip_timer.setSingleShot(True)
        self._recent_clip_timer.setInterval(RECENT_CLIP_HOME_TTL_SEC * 1000)
        self._recent_clip_timer.timeout.connect(self._expire_recent_clip)

        # Transición de mezcla Aura <-> Cristal Sobrio
        self._aura_strength = 1.0
        self._aura_mix_anim = QVariantAnimation(self)
        self._aura_mix_anim.setDuration(ANIM_AURA_MIX_MS)
        self._aura_mix_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._aura_mix_anim.valueChanged.connect(self._on_aura_mix_tick)

        # Transición suave hacia modo OLED en píldora musical + crossfade de letras
        self._oled_mix = 0.0
        self._oled_mix_anim = QVariantAnimation(self)
        self._oled_mix_anim.setDuration(ANIM_OLED_MIX_MS)
        self._oled_mix_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._oled_mix_anim.valueChanged.connect(self._on_oled_mix_tick)

        self._lyric_fade = 1.0
        self._lyric_fade_anim = QVariantAnimation(self)
        self._lyric_fade_anim.setDuration(220)
        self._lyric_fade_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._lyric_fade_anim.valueChanged.connect(self._on_lyric_fade_tick)

        # Transición de colores de Aura del Álbum
        self._aura_from_p = QColor(110, 74, 210)
        self._aura_from_s = QColor(46, 155, 224)
        self._aura_to_p = QColor(110, 74, 210)
        self._aura_to_s = QColor(46, 155, 224)
        self._aura_wash = None
        self._aura_anim = QVariantAnimation(self)
        self._aura_anim.setDuration(550)
        self._aura_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._aura_anim.setStartValue(0.0)
        self._aura_anim.setEndValue(1.0)
        self._aura_anim.valueChanged.connect(self._on_aura_tick)

        # Glow al pasar cursor por la píldora compacta
        self._hover_glow_anim = QVariantAnimation(self)
        self._hover_glow_anim.setDuration(180)
        self._hover_glow_anim.valueChanged.connect(self._on_hover_glow_tick)

        # Estado dinámico compartido
        self._active_lyrics: list[LyricLine] = []
        self._active_plain_lyrics: str = ""
        self._lyrics_cache_key: str = ""
        self._lyrics_offset_ms: int = 0
        self._active_lyric_line: str = ""
        self._toast_title: str = ""
        self._toast_subtitle: str = ""
        self._next_event_title: str = ""
        self._anim_phase = 0.0
        self._wave_level = 0.0
        self._audio_peak = 0.0
        self._orb_spin_angle = 0.0
        self._orb_spin_vel = 0.0
        self._orb_spin_last_mono = time.monotonic()
        self._last_media_source = "none"
        self._drag_active = False
        self._drag_start_x = 0
        self._drag_start_offset = 0

        # Efecto Nieve (cero memoria y cero CPU cuando está desactivado)
        self._snow_flakes: list[list[float]] = []
        self._snow_timer = QTimer(self)
        self._snow_timer.setInterval(33)
        self._snow_timer.timeout.connect(self._tick_snow)

        # Servicios
        self.media = MediaService(self)
        self.lyrics = LyricsService(storage, self)
        self.weather = WeatherService(storage, self)
        self.outlook = OutlookCalendarService(storage, self)
        self.clipboard = ClipboardService(storage, self)
        self.screenshot = ScreenshotService(self)
        self.pomodoro = PomodoroService(storage, self)
        self.gemini = GeminiService(storage, self)
        self.converter = SmartConverterService(storage, self)
        self.shelf_ocr = ShelfOcrService(self)
        self.notifications = NotificationService(storage, self)
        self.audio_meter = AudioMeterService()
        self.sys_monitor = SystemMonitorService(self)
        self.telemetry = ProcessTelemetry()

        # Animación principal de morph (curva spring evaluada en _on_morph_tick)
        self._morph_anim = QVariantAnimation(self)
        self._morph_anim.setEasingCurve(QEasingCurve.Type.Linear)
        self._morph_anim.setStartValue(0.0)
        self._morph_anim.setEndValue(1.0)
        self._morph_anim.valueChanged.connect(self._on_morph_tick)
        self._morph_anim.finished.connect(self._on_morph_finished)

        # Timers
        self._toast_timer = QTimer(self)
        self._toast_timer.setSingleShot(True)
        self._toast_timer.timeout.connect(self._end_toast)

        self._hover_timer = QTimer(self)
        self._hover_timer.setSingleShot(True)
        self._hover_timer.setInterval(110)
        self._hover_timer.timeout.connect(self._on_hover_open_timeout)

        self._leave_watch_timer = QTimer(self)
        self._leave_watch_timer.setInterval(100)
        self._leave_watch_timer.timeout.connect(self._check_cursor_leave)

        self._compact_pulse_timer = QTimer(self)
        self._compact_pulse_timer.setInterval(1000)
        self._compact_pulse_timer.timeout.connect(self._on_compact_pulse)
        self._compact_pulse_timer.start()

        self._agenda_refresh_timer = QTimer(self)
        self._agenda_refresh_timer.setInterval(30000)
        self._agenda_refresh_timer.timeout.connect(self._refresh_agenda_widgets)
        self._agenda_refresh_timer.start()

        self._telemetry_timer = QTimer(self)
        self._telemetry_timer.setInterval(2000)
        self._telemetry_timer.timeout.connect(self._sample_telemetry)

        self._periodic_trim_timer = QTimer(self)
        self._periodic_trim_timer.setInterval(180000)
        self._periodic_trim_timer.timeout.connect(self._trim_if_compact)
        self._periodic_trim_timer.start()

        # Contenedores raíz construidos bajo demanda (escenario transparente fijo sin QLayout raíz)
        self._tabs: dict[str, QWidget] = {}
        self._tab_factories: dict[str, Callable[[], QWidget]] = {}
        self._tab_indices: dict[str, int] = {}
        self._nav_buttons: dict[str, QPushButton] = {}
        self._hub_container: Optional[QWidget] = None
        self._minimal_hub = None
        self._quick_ask_widget: Optional[QuickAskWidget] = None
        self._settings_window = None
        self.home_tab = None
        self.music_tab = None
        self.todos_tab = None
        self.pomodoro_tab = None
        self.stack = None

        self._connect_services()
        QApplication.instance().installEventFilter(self)

        self._apply_theme_everywhere()
        self._position_window_for_state("compact", snap_rect=True)
        self._configure_system_monitor()

        QTimer.singleShot(350, self.weather.refresh)
        QTimer.singleShot(600, lambda: self.outlook.sync_all(include_com_if_enabled=False))
        QTimer.singleShot(1800, self._trim_if_compact)

    # ── Helpers de Tema y Aura Selectiva ─────────────────────────────────────
    def _aura_enabled(self) -> bool:
        return self._theme_id == "album_aura"

    def _window_theme_for(self, theme_id: str) -> ThemeSpec:
        if theme_id == "album_aura":
            return get_theme("liquid_glass")
        return get_theme(theme_id)

    def _media_theme(self) -> ThemeSpec:
        if self._aura_enabled():
            return get_theme("album_aura", dynamic_accent=self._dynamic_accent)
        return self._theme

    def _target_aura_strength(self) -> float:
        if self._state in ("compact", "toast", "orb") or self._current_tab_id in ("home", "music"):
            return 1.0
        return 0.0

    def _animate_aura_mix(self) -> None:
        target = self._target_aura_strength()
        if abs(target - self._aura_strength) <= 0.005:
            self._aura_strength = target
            return
        self._aura_mix_anim.stop()
        self._aura_mix_anim.setStartValue(self._aura_strength)
        self._aura_mix_anim.setEndValue(target)
        self._aura_mix_anim.start()

    def _on_aura_mix_tick(self, val: float) -> None:
        self._aura_strength = float(val)
        self.update()

    def _is_oled_music_compact(self) -> bool:
        return bool(
            self._state == "compact"
            and self._show_lyrics
            and self.media.snapshot.source != "none"
            and not self._drag_hover_visual
        )

    def _animate_oled_mix(self) -> None:
        target = 1.0 if self._is_oled_music_compact() else 0.0
        if abs(target - self._oled_mix) <= 0.005:
            self._oled_mix = target
            return
        self._oled_mix_anim.stop()
        self._oled_mix_anim.setStartValue(self._oled_mix)
        self._oled_mix_anim.setEndValue(target)
        self._oled_mix_anim.start()

    def _on_oled_mix_tick(self, val: float) -> None:
        self._oled_mix = float(val)
        self.update()

    def _on_lyric_fade_tick(self, val: float) -> None:
        self._lyric_fade = float(val)
        if self._state == "compact":
            self.update()

    # ── Construcción Lazy de Hubs (Completo, Minimalista, Quick Ask) ─────────
    def _ensure_full_hub(self) -> QWidget:
        if self._hub_container is not None:
            return self._hub_container

        self._hub_container = QWidget(self)
        self._hub_container.hide()
        hub_lay = QVBoxLayout(self._hub_container)
        hub_lay.setContentsMargins(16, 12, 16, 14)
        hub_lay.setSpacing(10)

        nav_row = QHBoxLayout()
        nav_row.setSpacing(4)

        self.brand_dot = QFrame()
        self.brand_dot.setFixedSize(10, 10)
        nav_row.addWidget(self.brand_dot)

        self.nav_capsule = SlidingNavCapsule()
        self.nav_capsule.installEventFilter(self)
        cap_lay = QHBoxLayout(self.nav_capsule)
        cap_lay.setContentsMargins(3, 3, 3, 3)
        cap_lay.setSpacing(2)

        self._nav_buttons.clear()
        tabs_meta = [
            ("home", "Inicio"),
            ("music", "Música"),
            ("todos", "Tareas"),
            ("calendar", "Outlook"),
            ("weather", "Clima"),
            ("pomodoro", "Foco"),
            ("clipboard", "Clip"),
            ("gemini", "Gemini"),
            ("shelf", "Estante"),
        ]
        for tid, label in tabs_meta:
            btn = QPushButton(label)
            btn.setObjectName("NavBtn")
            btn.setProperty("active", tid == self._current_tab_id)
            btn.clicked.connect(lambda _=False, t=tid: self.switch_tab(t))
            self._nav_buttons[tid] = btn
            cap_lay.addWidget(btn)
        self.nav_capsule.set_active_button(self._nav_buttons.get(self._current_tab_id), animate=False)

        nav_row.addWidget(self.nav_capsule, 1)

        self.btn_minimal = QPushButton()
        self.btn_minimal.setObjectName("GhostBtn")
        self.btn_minimal.setFixedSize(26, 26)
        self.btn_minimal.setToolTip("Cambiar a Interfaz Minimalista (Ctrl+Alt+V)")
        self.btn_minimal.clicked.connect(self.toggle_ui_mode)

        self.btn_orb = QPushButton()
        self.btn_orb.setObjectName("GhostBtn")
        self.btn_orb.setFixedSize(26, 26)
        self.btn_orb.setToolTip("Modo Bolita (Ctrl+Alt+B)")
        self.btn_orb.clicked.connect(self.enter_orb_mode)

        self.btn_settings = QPushButton()
        self.btn_settings.setObjectName("GhostBtn")
        self.btn_settings.setFixedSize(26, 26)
        self.btn_settings.setToolTip("Abrir Configuración (app aparte)")
        self.btn_settings.clicked.connect(lambda: self.open_settings_window(False))

        self.btn_notifs = QPushButton()
        self.btn_notifs.setObjectName("GhostBtn")
        self.btn_notifs.setFixedSize(26, 26)
        self.btn_notifs.setToolTip("Notificaciones en tiempo real")
        self.btn_notifs.clicked.connect(lambda: self.switch_tab("notifications"))

        self.btn_pin = QPushButton()
        self.btn_pin.setObjectName("GhostBtn")
        self.btn_pin.setFixedSize(26, 26)
        self.btn_pin.setToolTip("Fijar abierta (desactiva cierre al salir el cursor)")
        self.btn_pin.clicked.connect(self._toggle_pin_open)

        self.btn_collapse = QPushButton()
        self.btn_collapse.setObjectName("GhostBtn")
        self.btn_collapse.setFixedSize(26, 26)
        self.btn_collapse.setToolTip("Contraer isla")
        self.btn_collapse.clicked.connect(self.collapse)

        for b in (
            self.btn_minimal,
            self.btn_orb,
            self.btn_settings,
            self.btn_notifs,
            self.btn_pin,
            self.btn_collapse,
        ):
            nav_row.addWidget(b)
        hub_lay.addLayout(nav_row)

        self.stack = QStackedWidget()
        self.home_tab = HomeTab(
            converter=self.converter,
            on_switch_tab=self.switch_tab,
            on_play_pause=self.media.toggle_play_pause,
            on_prev=self.media.prev_track,
            on_next=self.media.next_track,
            on_toggle_pomo=self.pomodoro.toggle_start_pause,
            on_snip_region=self.screenshot.capture_region,
            on_ocr_snip=self.trigger_ocr_snip,
            on_quick_ask_submit=self._ask_gemini_from_home,
            on_toast=self.show_toast,
            on_copy_recent_clip=self._copy_recent_clip,
            on_dismiss_recent_clip=self._dismiss_recent_clip,
            on_clip_to_shelf=self._send_recent_clip_to_shelf,
        )
        self.music_tab = MusicTab(
            on_play_pause=self.media.toggle_play_pause,
            on_prev=self.media.prev_track,
            on_next=self.media.next_track,
            on_seek=self.media.seek_ms,
            on_volume_action=MediaService.system_volume,
            on_offset_delta=self._adjust_lyrics_offset,
            on_import_lrc=self._import_lrc_for_current,
            on_dialog_state=self._set_suppress_collapse,
            on_toggle_lyrics=self.set_show_lyrics,
            show_lyrics=self._show_lyrics,
        )
        self.todos_tab = TodosTab(self.storage, on_changed=self._refresh_agenda_widgets)
        self.pomodoro_tab = PomodoroTab(self.pomodoro, self.storage)

        self._tabs.clear()
        self._tab_indices.clear()
        for tid, widget in (
            ("home", self.home_tab),
            ("music", self.music_tab),
            ("todos", self.todos_tab),
            ("pomodoro", self.pomodoro_tab),
        ):
            self._tabs[tid] = widget
            self._tab_indices[tid] = self.stack.addWidget(widget)

        self._tab_factories = {
            "calendar": self._make_calendar_tab,
            "weather": self._make_weather_tab,
            "clipboard": self._make_clipboard_tab,
            "gemini": self._make_gemini_tab,
            "shelf": self._make_shelf_tab,
            "notifications": self._make_notifications_tab,
        }
        for tid in ("calendar", "weather", "clipboard", "gemini", "shelf", "notifications"):
            ph = QWidget()
            self._tab_indices[tid] = self.stack.addWidget(ph)

        hub_lay.addWidget(self.stack, 1)

        self._toast_banner = QLabel("")
        self._toast_banner.setObjectName("Badge")
        self._toast_banner.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._toast_banner.setVisible(False)
        hub_lay.addWidget(self._toast_banner)

        return self._hub_container

    def _destroy_full_hub(self) -> None:
        if self._hub_container is None:
            return
        self._stop_active_fade()
        for tid, tab in list(self._tabs.items()):
            try:
                if tid == "calendar":
                    self.outlook.sync_status.disconnect(tab.set_status)
                elif tid == "weather":
                    self.weather.search_results_ready.disconnect(tab.show_search_results)
                elif tid == "gemini":
                    self.gemini.response_ready.disconnect(tab.on_response)
                    self.gemini.stream_chunk.disconnect(tab.on_stream_chunk)
                    self.gemini.error_occurred.disconnect(tab.on_error)
                    self.gemini.model_changed.disconnect(tab._on_model_synced)
                elif tid == "shelf":
                    self.shelf_ocr.shelf_changed.disconnect(tab.refresh)
                    self.shelf_ocr.ocr_error.disconnect(tab.show_ocr_error)
            except (RuntimeError, TypeError):
                pass
        self._hub_container.hide()
        self._hub_container.setParent(None)
        self._hub_container.deleteLater()
        self._hub_container = None
        self.home_tab = None
        self.music_tab = None
        self.todos_tab = None
        self.pomodoro_tab = None
        self.stack = None
        self._toast_banner = None
        self.nav_capsule = None
        self.brand_dot = None
        self.btn_minimal = None
        self.btn_orb = None
        self.btn_settings = None
        self.btn_notifs = None
        self.btn_pin = None
        self.btn_collapse = None
        self._tabs.clear()
        self._tab_indices.clear()
        self._nav_buttons.clear()

    def _ensure_minimal_hub(self):
        if self._minimal_hub is not None:
            return self._minimal_hub
        from app.ui.minimal_hub import MinimalHubWidget

        self._minimal_hub = MinimalHubWidget(
            storage=self.storage,
            outlook=self.outlook,
            pomodoro=self.pomodoro,
            on_play_pause=self.media.toggle_play_pause,
            on_prev=self.media.prev_track,
            on_next=self.media.next_track,
            on_seek=self.media.seek_ms,
            on_open_quick_gemini=self.open_gemini_quick,
            on_open_ocr=self.trigger_ocr_snip,
            on_open_settings=lambda: self.open_settings_window(False),
            on_open_full_tab=self._open_full_tab_from_minimal,
            on_toggle_ui_mode=self.toggle_ui_mode,
            on_enter_orb=self.enter_orb_mode,
            on_changed_agenda=self._refresh_agenda_widgets,
            shelf_ocr=self.shelf_ocr,
            on_drag_state=self._set_outgoing_drag_state,
            on_ocr_file=self.shelf_ocr.run_ocr_on_file,
            on_copy_recent_clip=self._copy_recent_clip,
            on_dismiss_recent_clip=self._dismiss_recent_clip,
            on_clip_to_shelf=self._send_recent_clip_to_shelf,
            parent=self,
        )
        self._minimal_hub.hide()
        self._minimal_hub.nav_capsule.installEventFilter(self)
        self._sync_minimal_hub_state()
        return self._minimal_hub

    def _destroy_minimal_hub(self) -> None:
        if self._minimal_hub is None:
            return
        self._minimal_hub.hide()
        self._minimal_hub.setParent(None)
        self._minimal_hub.deleteLater()
        self._minimal_hub = None

    def _ensure_quick_ask_widget(self) -> QuickAskWidget:
        if self._quick_ask_widget is not None:
            return self._quick_ask_widget
        self._quick_ask_widget = QuickAskWidget(
            gemini=self.gemini,
            converter=self.converter,
            get_context_fn=self._build_gemini_context,
            on_open_full_chat=self._open_full_gemini_from_quick,
            on_close=self.collapse,
            on_toast=self.show_toast,
            parent=self,
        )
        self._quick_ask_widget.hide()
        self._quick_ask_widget.height_changed.connect(self._on_quick_ask_height_changed)
        self._quick_ask_widget.apply_theme(self._theme, self._font_scale)
        return self._quick_ask_widget

    def _destroy_quick_ask_widget(self) -> None:
        qa = self._quick_ask_widget
        if qa is None or getattr(qa, "_is_loading", False):
            return
        for sig, slot in (
            (self.gemini.quick_response_ready, qa.on_quick_response),
            (self.gemini.quick_stream_chunk, qa.on_quick_stream_chunk),
            (self.gemini.quick_error_occurred, qa.on_quick_error),
            (self.gemini.model_changed, qa._on_model_synced),
            (qa.height_changed, self._on_quick_ask_height_changed),
        ):
            try:
                sig.disconnect(slot)
            except (RuntimeError, TypeError):
                pass
        qa.hide()
        qa.setParent(None)
        qa.deleteLater()
        self._quick_ask_widget = None

    def _release_idle_secondary_tabs(self) -> None:
        if self._hub_container is None or self.stack is None:
            return
        for tid in ("calendar", "weather", "clipboard", "gemini", "shelf", "notifications"):
            tab = self._tabs.get(tid)
            if tab is None:
                continue
            if tid == "gemini" and getattr(tab, "_loading_bubble", None) is not None:
                continue
            try:
                if tid == "calendar":
                    self.outlook.sync_status.disconnect(tab.set_status)
                elif tid == "weather":
                    self.weather.search_results_ready.disconnect(tab.show_search_results)
                elif tid == "gemini":
                    self.gemini.response_ready.disconnect(tab.on_response)
                    self.gemini.stream_chunk.disconnect(tab.on_stream_chunk)
                    self.gemini.error_occurred.disconnect(tab.on_error)
                    self.gemini.model_changed.disconnect(tab._on_model_synced)
                elif tid == "shelf":
                    self.shelf_ocr.shelf_changed.disconnect(tab.refresh)
                    self.shelf_ocr.ocr_error.disconnect(tab.show_ocr_error)
            except (RuntimeError, TypeError):
                pass
            idx = self._tab_indices[tid]
            self.stack.removeWidget(tab)
            tab.hide()
            tab.setParent(None)
            tab.deleteLater()
            self.stack.insertWidget(idx, QWidget())
            del self._tabs[tid]

    def _sync_full_hub_state(self) -> None:
        if self._hub_container is None:
            return
        self._apply_theme_everywhere()
        self._refresh_agenda_widgets()
        self._on_clipboard_changed()
        self.home_tab.set_recent_clip(self._recent_clip, animate=False)
        snap = self.media.snapshot
        self.music_tab.update_position(snap.position_ms, snap.duration_ms)
        self.music_tab.set_lyrics_visible(self._show_lyrics)
        if self._active_lyrics:
            self.music_tab.update_lyrics_view(
                self._active_lyrics,
                self._active_plain_lyrics,
                self._lyrics_offset_ms,
                "Sincronizada",
            )
            self._sync_active_lyric_line(snap.position_ms)

    def _sync_minimal_hub_state(self) -> None:
        if self._minimal_hub is None:
            return
        mt = self._media_theme() if self._aura_enabled() else self._theme
        self._minimal_hub.apply_theme(mt, pinned=self._pinned_open, font_scale=self._font_scale)
        self._minimal_hub.update_media(self.media.snapshot, self.media.artwork, self._active_lyric_line, mt)
        self._minimal_hub.update_position(self.media.snapshot.position_ms, self.media.snapshot.duration_ms)
        if self.weather.current_weather:
            self._minimal_hub.update_weather(self.weather.current_weather, mt)
        self._minimal_hub.update_notifications_count(self.notifications.unread_count)
        self._minimal_hub.update_pomodoro(self.pomodoro.remaining_sec, self.pomodoro.is_running)
        self._minimal_hub.update_next_event(self.outlook.get_next_event())
        self._minimal_hub.refresh_shelf()
        self._minimal_hub.set_recent_clip(self._recent_clip, animate=False)

    def _active_hub_widget(self) -> Optional[QWidget]:
        if self._state == "quick_ask":
            return self._quick_ask_widget
        return self._minimal_hub if self._ui_mode == "minimal" else self._hub_container

    # ── Fábricas perezosas del Hub Completo ──────────────────────────────────
    def _make_calendar_tab(self) -> QWidget:
        from app.ui.calendar_tab import CalendarTab

        tab = CalendarTab(
            self.outlook,
            on_dialog_state=self._set_suppress_collapse,
            on_open_settings=self._open_integrations_in_settings,
        )
        self.outlook.sync_status.connect(tab.set_status)
        tab.refresh()
        return tab

    def _make_weather_tab(self) -> QWidget:
        from app.ui.weather_tab import WeatherTab

        tab = WeatherTab(self.weather)
        self.weather.search_results_ready.connect(tab.show_search_results)
        if self.weather.current_weather:
            tab.update_weather(self.weather.current_weather)
        return tab

    def _make_clipboard_tab(self) -> QWidget:
        from app.ui.clipboard_tab import ClipboardTab

        tab = ClipboardTab(
            self.clipboard,
            self.screenshot,
            on_snip_region=self.screenshot.capture_region,
            on_snip_full=self.screenshot.capture_fullscreen,
            on_toast=self.show_toast,
            on_dialog_state=self._set_suppress_collapse,
        )
        tab.refresh()
        self._clipboard_dirty = False
        return tab

    def _make_gemini_tab(self) -> QWidget:
        from app.ui.gemini_tab import GeminiTab

        tab = GeminiTab(
            self.gemini,
            self.converter,
            get_context_fn=self._build_gemini_context,
            on_open_settings=self._open_integrations_in_settings,
            on_toast=self.show_toast,
        )
        self.gemini.response_ready.connect(tab.on_response)
        self.gemini.stream_chunk.connect(tab.on_stream_chunk)
        self.gemini.error_occurred.connect(tab.on_error)
        return tab

    def _make_shelf_tab(self) -> QWidget:
        from app.ui.shelf_tab import ShelfTab

        tab = ShelfTab(
            self.shelf_ocr,
            on_ocr_snip=self.trigger_ocr_snip,
            on_send_to_gemini=self._send_text_to_gemini,
            on_toast=self.show_toast,
            on_drag_state=self._set_outgoing_drag_state,
        )
        self.shelf_ocr.shelf_changed.connect(tab.refresh)
        self.shelf_ocr.ocr_error.connect(tab.show_ocr_error)
        tab.refresh()
        return tab

    def open_settings_window(self, open_integrations: bool = False):
        """Abre la Configuración como ventana independiente estilo app aparte (0 MB al cerrarla)."""
        from app.ui.settings_window import SettingsWindow

        if self._settings_window is None:
            win = SettingsWindow(
                gemini=self.gemini,
                outlook=self.outlook,
                current_theme_id=self._theme_id,
                theme=self._theme,
                font_scale=self._font_scale,
                ui_mode=self._ui_mode,
                font_scale_key=self._font_scale_key,
                is_notch_mode=self._is_notch_mode,
                hover_to_open=self._hover_to_open,
                auto_close_on_leave=self._auto_close_on_leave,
                glass_opacity=self._glass_opacity,
                show_lyrics=self._show_lyrics,
                snow_effect=self._snow_effect,
                audio_reactive_waves=self._audio_reactive_waves,
                fullscreen_behavior=self._fullscreen_behavior,
                game_mode_action=self._game_mode_action,
                clipboard_limits=self.clipboard.get_limits(),
                on_theme_selected=self.set_theme,
                on_ui_mode=self.set_ui_mode,
                on_font_scale=self.set_font_scale,
                on_notch_mode=self.set_notch_mode,
                on_hover_mode=self.set_hover_to_open,
                on_leave_close_mode=self.set_auto_close_on_leave,
                on_glass_opacity=self.set_glass_opacity,
                on_show_lyrics=self.set_show_lyrics,
                on_snow_effect=self.set_snow_effect,
                on_audio_waves=self.set_audio_reactive_waves,
                on_fullscreen_behavior=self.set_fullscreen_behavior,
                on_game_mode_action=self.set_game_mode_action,
                on_clipboard_limits=self.set_clipboard_limits,
                on_toast=self.show_toast,
            )
            win.closed.connect(self._on_settings_window_closed)
            self._settings_window = win
            m = self.telemetry.sample()
            win.update_process_metrics(m.pid, m.process_name, m.ram_mb, m.cpu_percent, m.private_mb)

        if open_integrations:
            self._settings_window.settings_tab.open_integrations()
        self._settings_window.show()
        self._settings_window.raise_()
        self._settings_window.activateWindow()
        return self._settings_window

    def _on_settings_window_closed(self) -> None:
        self._settings_window = None
        QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        QPixmapCache.clear()
        gc.collect()
        QTimer.singleShot(250, self._trim_if_compact)

    def _ask_gemini_from_home(self, prompt_text: str) -> None:
        self.switch_tab("gemini")
        tab = self._ensure_tab("gemini")
        tab.prefill_prompt(prompt_text)
        tab._send_prompt()

    def _open_integrations_in_settings(self) -> None:
        self.open_settings_window(open_integrations=True)

    def _make_notifications_tab(self) -> QWidget:
        from app.ui.notifications_tab import NotificationsTab

        tab = NotificationsTab(self.notifications)
        tab.set_listener_status(*self._last_listener_status)
        tab.refresh()
        return tab

    def _ensure_tab(self, tid: str) -> QWidget:
        self._ensure_full_hub()
        if tid in self._tabs:
            return self._tabs[tid]
        factory = self._tab_factories[tid]
        real = factory()
        idx = self._tab_indices[tid]
        ph = self.stack.widget(idx)
        self.stack.removeWidget(ph)
        ph.deleteLater()
        self.stack.insertWidget(idx, real)
        self._tabs[tid] = real
        if tid == "settings":
            real.apply_theme(self._theme, self._theme_id)
        else:
            real.apply_theme(self._theme)
        return real

    def _connect_services(self) -> None:
        self.media.state_changed.connect(self._on_media_state)
        self.media.artwork_changed.connect(self._on_media_art)
        self.media.position_tick.connect(self._on_media_position)
        self.media.track_changed.connect(self._on_track_changed)

        self.lyrics.lyrics_ready.connect(self._on_lyrics_ready)
        self.weather.weather_updated.connect(self._on_weather_updated)
        self.weather.error_occurred.connect(self._on_weather_error)

        self.outlook.events_updated.connect(self._on_calendar_updated)

        self.clipboard.history_changed.connect(self._on_clipboard_changed)
        self.clipboard.item_captured.connect(self._on_clipboard_item_captured)
        self.clipboard.recent_captured.connect(self._on_recent_clip_captured)

        self.screenshot.prepare_capture.connect(self._on_prepare_screenshot)
        self.screenshot.capture_finished.connect(self._on_screenshot_done)
        self.screenshot.capture_cancelled.connect(self._on_screenshot_cancelled)

        self.pomodoro.tick.connect(self._on_pomodoro_tick)
        self.pomodoro.session_completed.connect(self._on_pomodoro_completed)

        self.shelf_ocr.ocr_finished.connect(self._on_ocr_finished)
        self.shelf_ocr.shelf_changed.connect(self._on_shelf_changed)

        self.notifications.notification_arrived.connect(self._on_realtime_notification)
        self.notifications.notifications_changed.connect(self._on_notifications_count_changed)
        self.notifications.listener_status_changed.connect(self._on_listener_status_changed)

        self.sys_monitor.fullscreen_changed.connect(self._on_fullscreen_changed)
        self.sys_monitor.heavy_game_changed.connect(self._on_heavy_game_changed)

        self._refresh_agenda_widgets()
        self._on_clipboard_changed()
        self._sample_telemetry()

    # ── Gemini Quick Ask, Estante y OCR ──────────────────────────────────────
    def _build_gemini_context(self) -> dict:
        clips = self.clipboard.list_items("all", "")
        latest_txt = ""
        latest_img = ""
        for item in clips:
            if not latest_txt and item["item_type"] == "text":
                latest_txt = item["content_text"]
            if not latest_img and item["item_type"] == "image":
                latest_img = item["image_path"]
            if latest_txt and latest_img:
                break

        pending = [t["title"] for t in self.storage.list_todos("pending")[:6]]
        events = self.outlook.get_upcoming_events(days=2)[:5]
        ev_lines = [f"- {e['start_iso']} {e['title']}" for e in events]
        return {
            "latest_clip_text": latest_txt,
            "latest_image_path": latest_img,
            "todos_summary": "\n".join(f"- {t}" for t in pending),
            "calendar_summary": "\n".join(ev_lines),
        }

    def open_gemini_quick(self) -> None:
        """Abre la píldora compacta Spotlight de consulta rápida (Ctrl+Alt+Espacio)."""
        if self._paused_for_game:
            return
        self._hotkey_guard = True
        self._compact_resizing = False
        self._collapse_snapshot = None
        self._collapse_snapshot_rect = QRectF()
        self._stop_active_fade()
        self._toast_timer.stop()
        self._toast_title = ""
        self._toast_subtitle = ""
        self._outside_ticks = 0

        qa = self._ensure_quick_ask_widget()
        qa.apply_theme(self._theme, self._font_scale)
        qa.prepare_for_open()
        self.gemini.refresh_available_models()
        if self._hub_container is not None:
            self._hub_container.setVisible(False)
        if self._minimal_hub is not None:
            self._minimal_hub.setVisible(False)

        hwnd_rect, target_pill = self._window_geometry_for_state("quick_ask")
        start_rect = QRectF(self._current_rect)
        self._morph_anim.stop()
        self._state = "quick_ask"
        self._morph_kind = "quick_ask"
        qa.setVisible(False)
        self._atomic_set_geometry(hwnd_rect, start_rect, start_rect, target_pill)

        self._update_snow_state()
        self._update_pulse_rate()
        self._morph_anim.setDuration(190)
        self._morph_anim.setEasingCurve(QEasingCurve.Type.Linear)
        self._morph_anim.start()
        self.activateWindow()
        QTimer.singleShot(210, self._focus_quick_ask)

    def _focus_quick_ask(self) -> None:
        if self._state != "quick_ask":
            return
        self.raise_()
        self.activateWindow()
        try:
            ctypes.windll.user32.SetForegroundWindow(int(self.winId()))
        except Exception:
            pass
        if self._quick_ask_widget is not None:
            self._quick_ask_widget.reset_for_open()

    def _on_quick_ask_height_changed(self) -> None:
        if self._state != "quick_ask" or self._quick_ask_widget is None:
            return
        hwnd_rect, pill_rect = self._window_geometry_for_state("quick_ask")
        if self._morph_anim.state() == QVariantAnimation.State.Running:
            self._target_rect = QRectF(pill_rect)
            return
        self._position_child_widget(self._quick_ask_widget, pill_rect)
        self._atomic_set_geometry(hwnd_rect, pill_rect, pill_rect, pill_rect)

    def _open_full_gemini_from_quick(self) -> None:
        if self._quick_ask_widget is not None:
            self._quick_ask_widget.setVisible(False)
        if self._ui_mode == "minimal":
            self.set_ui_mode("full")
        self.expand("gemini")
        QTimer.singleShot(ANIM_EXPAND_MS + 60, self._focus_gemini_prompt)

    def _open_full_tab_from_minimal(self, tab_id: str) -> None:
        if tab_id == "settings":
            self.open_settings_window(False)
            return
        if self._ui_mode != "full":
            self.set_ui_mode("full")
        self.expand(tab_id)

    def _focus_gemini_prompt(self) -> None:
        self.raise_()
        self.activateWindow()
        try:
            ctypes.windll.user32.SetForegroundWindow(int(self.winId()))
        except Exception:
            pass
        if self._hub_container is not None:
            self._ensure_tab("gemini").focus_prompt()

    def trigger_ocr_snip(self) -> None:
        self._ocr_capture_pending = True
        self.screenshot.capture_region()

    def _on_ocr_finished(self, text: str, label: str) -> None:
        if self._ui_mode == "minimal":
            self.set_ui_mode("full")
        shelf = self._ensure_tab("shelf")
        shelf.show_ocr_result(text, label)
        if self._state != "expanded":
            self.expand("shelf")
        else:
            self.switch_tab("shelf")

    def _send_text_to_gemini(self, prompt_text: str) -> None:
        if self._ui_mode == "minimal":
            self.set_ui_mode("full")
        self.switch_tab("gemini")
        self._ensure_tab("gemini").prefill_prompt(prompt_text)

    def _sample_telemetry(self) -> None:
        m = self.telemetry.sample()
        if self._hub_container is not None:
            self.home_tab.update_process_metrics(
                m.pid, m.process_name, m.ram_mb, m.cpu_percent, m.private_mb
            )
        if self._settings_window is not None:
            self._settings_window.update_process_metrics(
                m.pid, m.process_name, m.ram_mb, m.cpu_percent, m.private_mb
            )

    def _trim_if_compact(self) -> None:
        if self._state in ("compact", "orb", "fullscreen_micro") and self._morph_anim.state() != QVariantAnimation.State.Running:
            self._destroy_quick_ask_widget()
            self._release_idle_secondary_tabs()
            QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            QPixmapCache.clear()
            gc.collect()
            self.telemetry.trim_memory()

    def _on_listener_status_changed(self, status: str, connected: bool = True) -> None:
        self._last_listener_status = (status, connected)
        notif_tab = self._tabs.get("notifications")
        if notif_tab is not None:
            notif_tab.set_listener_status(status, connected)

    def _on_realtime_notification(self, item: NotificationItem) -> None:
        notif_tab = self._tabs.get("notifications")
        if notif_tab is not None:
            notif_tab.refresh()
        if self._state not in ("orb", "fullscreen_micro") and not self._paused_for_game:
            self.show_toast(f"{item.source_app}: {item.title}", item.body, duration_ms=3400)

    def _on_notifications_count_changed(self, unread: int) -> None:
        notif_tab = self._tabs.get("notifications")
        if notif_tab is not None:
            notif_tab.refresh()
        if self._minimal_hub is not None:
            self._minimal_hub.update_notifications_count(unread)
        if self._hub_container is not None:
            self._update_bell_icon(unread)
        if self._state == "compact":
            self._refresh_compact_geometry()
            self.update()
        elif self._state == "orb":
            self.update()

    def _update_bell_icon(self, unread: Optional[int] = None) -> None:
        if self._hub_container is None:
            return
        count = self.notifications.unread_count if unread is None else unread
        col = self._theme.warning if count > 0 else (
            self._theme.accent if self._current_tab_id == "notifications" else self._theme.text_secondary
        )
        self.btn_notifs.setIcon(get_icon("bell", 15, col))
        self.btn_notifs.setToolTip(
            f"Notificaciones ({count} sin leer)" if count > 0 else "Notificaciones en tiempo real"
        )

    def _update_settings_icon(self) -> None:
        if self._hub_container is None:
            return
        col = self._theme.accent if self._current_tab_id == "settings" else self._theme.text_secondary
        self.btn_settings.setIcon(get_icon("gear", 15, col))

    # ── Handlers de Servicios y Aura del Álbum ───────────────────────────────
    def _on_track_changed(self, title: str, artist: str, dur_sec: int, local_path: str) -> None:
        if not title:
            self._active_lyrics = []
            self._active_plain_lyrics = ""
            self._active_lyric_line = ""
            self._lyrics_cache_key = ""
            if self._hub_container is not None:
                self.music_tab.update_lyrics_view([], "", 0, "Sin reproducción")
            self._refresh_compact_geometry()
            return
        new_key = make_cache_key(title, artist)
        if new_key == self._lyrics_cache_key and self._active_lyrics:
            return
        self._lyrics_cache_key = new_key
        self._active_lyrics = []
        self._active_plain_lyrics = ""
        self._active_lyric_line = ""
        if self._hub_container is not None:
            self.music_tab.update_lyrics_view([], "", 0, "Buscando letra...")
        self._refresh_compact_geometry()
        if not self.media._preview_active:
            self.lyrics.fetch_lyrics(title, artist, dur_sec, local_path)
        if self._state == "compact":
            snap = self.media.snapshot
            # Si estamos en píldora musical compacta, guardamos el historial sin interrumpir con un toast translúcido
            if self._show_lyrics:
                self.notifications.push_notification(
                    snap.app_name or "Música",
                    title,
                    artist or "Reproduciendo ahora",
                    category="music",
                    trigger_toast=False,
                )
            else:
                self.notifications.notify_song_change(title, artist, snap.app_name or "Música")

    def _on_lyrics_ready(
        self, cache_key: str, lines: list, plain_lyrics: str, offset_ms: int, source_label: str
    ) -> None:
        self._lyrics_cache_key = cache_key
        self._active_lyrics = lines
        self._active_plain_lyrics = plain_lyrics
        self._lyrics_offset_ms = offset_ms
        if self._hub_container is not None:
            self.music_tab.update_lyrics_view(lines, plain_lyrics, offset_ms, source_label)
        self._sync_active_lyric_line(self.media.snapshot.position_ms)
        self._refresh_compact_geometry()

    def _adjust_lyrics_offset(self, delta_ms: int) -> None:
        self._lyrics_offset_ms += delta_ms
        self.lyrics.set_offset_ms(self._lyrics_cache_key, self._lyrics_offset_ms)
        if self._hub_container is not None:
            self.music_tab.offset_lbl.setText(f"Sincronización: {self._lyrics_offset_ms / 1000.0:+.1f}s")
        self._sync_active_lyric_line(self.media.snapshot.position_ms)

    def _import_lrc_for_current(self, path: str) -> None:
        key = self._lyrics_cache_key or "manual::track"
        self.lyrics.import_lrc_file(key, path)

    def _sync_active_lyric_line(self, pos_ms: int) -> None:
        if not self._active_lyrics:
            self._active_lyric_line = ""
            return
        idx = self.lyrics.active_line_index(self._active_lyrics, pos_ms, self._lyrics_offset_ms)
        if self._hub_container is not None:
            self.music_tab.lyrics_widget.set_active_index(idx)
        new_line = self._active_lyrics[idx].text if idx >= 0 else ""
        if new_line != self._active_lyric_line:
            self._active_lyric_line = new_line
            if new_line and self._state == "compact":
                self._lyric_fade_anim.stop()
                self._lyric_fade_anim.setDuration(240)
                self._lyric_fade_anim.setStartValue(0.0)
                self._lyric_fade_anim.setEndValue(1.0)
                self._lyric_fade_anim.start()

    def _update_album_aura_from_art(self, art) -> None:
        aura: AlbumAuraState = extract_album_palette_and_wash(art)
        self._aura_from_p = QColor(self._aura_to_p)
        self._aura_from_s = QColor(self._aura_to_s)
        self._aura_to_p = aura.primary
        self._aura_to_s = aura.secondary
        self._aura_wash = aura.wash_pixmap
        self._dynamic_accent = aura.accent_hex

        self._aura_anim.stop()
        self._aura_anim.start()

        if self._aura_enabled():
            self._apply_media_scope_theme()
            self.update()

    def _on_aura_tick(self, val: float) -> None:
        t = float(val)
        p_col = lerp_color(self._aura_from_p, self._aura_to_p, t)
        s_col = lerp_color(self._aura_from_s, self._aura_to_s, t)
        self._glass.set_album_aura(p_col, s_col, self._aura_wash)
        self.update()

    def _on_hover_glow_tick(self, val: float) -> None:
        self._glass.set_hover_glow(float(val))
        self.update()

    def _on_media_state(self, snap: MediaSnapshot) -> None:
        mt = self._media_theme()
        if self._hub_container is not None:
            self.home_tab.update_media(snap, self.media.artwork, self._active_lyric_line, mt)
            self.music_tab.update_state(snap, self.media.artwork, mt)
        if self._minimal_hub is not None:
            self._minimal_hub.update_media(snap, self.media.artwork, self._active_lyric_line, mt)
        if snap.source != self._last_media_source:
            self._last_media_source = snap.source
            self._animate_oled_mix()
            self._refresh_compact_geometry()
        self._update_pulse_rate()
        if self._state == "compact":
            self._refresh_compact_geometry()
            self.update()
        elif self._state == "orb":
            self.update()

    def _on_media_art(self, art) -> None:
        self._update_album_aura_from_art(art)
        snap = self.media.snapshot
        mt = self._media_theme()
        if self._hub_container is not None:
            self.home_tab.update_media(snap, art, self._active_lyric_line, mt)
            self.music_tab.update_state(snap, art, mt)
        if self._minimal_hub is not None:
            self._minimal_hub.update_media(snap, art, self._active_lyric_line, mt)
        if self._state == "compact":
            self._refresh_compact_geometry()
            self.update()
        elif self._state == "orb":
            self.update()

    def _on_media_position(self, pos_ms: int, dur_ms: int) -> None:
        if self._hub_container is not None:
            self.music_tab.update_position(pos_ms, dur_ms)
        if self._minimal_hub is not None:
            self._minimal_hub.update_position(pos_ms, dur_ms)
        prev_line = self._active_lyric_line
        self._sync_active_lyric_line(pos_ms)
        if self._active_lyric_line != prev_line:
            if self._hub_container is not None:
                self.home_tab.update_media(
                    self.media.snapshot, self.media.artwork, self._active_lyric_line, self._media_theme()
                )
            if self._minimal_hub is not None:
                self._minimal_hub.update_media(
                    self.media.snapshot, self.media.artwork, self._active_lyric_line, self._media_theme()
                )
            if self._state == "compact":
                self._refresh_compact_geometry()
                self.update()

    def _on_weather_updated(self, data: dict) -> None:
        mt = self._media_theme()
        if self._hub_container is not None:
            self.home_tab.update_weather(data, mt)
            w_tab = self._tabs.get("weather")
            if w_tab is not None:
                w_tab.update_weather(data)
        if self._minimal_hub is not None:
            self._minimal_hub.update_weather(data, mt)
        if self._state == "compact":
            self._refresh_compact_geometry()
            self.update()

    def _on_weather_error(self, message: str) -> None:
        if self._hub_container is not None:
            self.home_tab.update_weather({"error": message}, self._media_theme())
            w_tab = self._tabs.get("weather")
            if w_tab is not None:
                w_tab.show_error(message)

    def _on_calendar_updated(self) -> None:
        c_tab = self._tabs.get("calendar")
        if c_tab is not None:
            c_tab.refresh()
        if self._minimal_hub is not None:
            self._minimal_hub.refresh_calendar()
        self._refresh_agenda_widgets()

    def _refresh_agenda_widgets(self) -> None:
        done, total = self.storage.todo_counts()
        pending = max(0, total - done)
        top_titles = [t["title"] for t in self.storage.list_todos("pending")[:2]]
        next_ev = self.outlook.get_next_event()
        self._next_event_title = next_ev.get("title", "") if next_ev else ""
        if self._hub_container is not None:
            self.home_tab.update_agenda(next_ev, pending, done, top_titles)
            self.pomodoro_tab.refresh_tasks()
        if self._minimal_hub is not None:
            self._minimal_hub.update_next_event(next_ev)
            self._minimal_hub.refresh_todos()
            self._minimal_hub.refresh_calendar()
        self.notifications.check_upcoming_events(self.outlook.get_upcoming_events(days=1))
        if self._state == "compact":
            self.update()

    def _on_drop_burst_tick(self, val: float) -> None:
        self._drop_burst = float(val)
        self.update()

    def _trigger_drop_burst(self, pos: Optional[QPointF] = None) -> None:
        if pos is not None and pos.x() >= 0 and pos.y() >= 0:
            self._drop_burst_pos = QPointF(pos)
        else:
            self._drop_burst_pos = QPointF(self._current_rect.center())
        self._drop_burst_anim.stop()
        self._drop_burst_anim.start()

    def _on_clip_pulse_tick(self, val: float) -> None:
        self._clip_pulse = float(val)
        self.update()

    def _trigger_clip_pulse(self) -> None:
        self._clip_pulse_anim.stop()
        self._clip_pulse_anim.start()

    def _on_orb_pulse_tick(self, val: float) -> None:
        self._orb_pulse = float(val)
        if self._state == "orb":
            self.update()

    def _trigger_orb_pulse(self) -> None:
        self._orb_pulse_anim.stop()
        self._orb_pulse_anim.start()

    def _on_shelf_changed(self) -> None:
        if self._minimal_hub is not None:
            self._minimal_hub.refresh_shelf()
        if self._state == "compact":
            self.update()

    def _on_recent_clip_captured(self, item: dict) -> None:
        self._recent_clip = dict(item)
        self._recent_clip_timer.start(RECENT_CLIP_HOME_TTL_SEC * 1000)
        if self._hub_container is not None and self.home_tab is not None:
            self.home_tab.set_recent_clip(self._recent_clip, animate=True)
        if self._minimal_hub is not None:
            self._minimal_hub.set_recent_clip(self._recent_clip, animate=True)
        if self._state == "compact":
            self._trigger_clip_pulse()

    def _expire_recent_clip(self) -> None:
        self._recent_clip = None
        if self._hub_container is not None and self.home_tab is not None:
            self.home_tab.set_recent_clip(None, animate=True)
        if self._minimal_hub is not None:
            self._minimal_hub.set_recent_clip(None, animate=True)

    def _dismiss_recent_clip(self) -> None:
        self._recent_clip_timer.stop()
        self._expire_recent_clip()

    def _copy_recent_clip(self) -> None:
        if not self._recent_clip:
            return
        if self.clipboard.copy_item_to_clipboard(self._recent_clip):
            self.show_toast("Portapapeles", "Elemento copiado nuevamente")

    def _send_recent_clip_to_shelf(self) -> None:
        if not self._recent_clip:
            return
        kind = self._recent_clip.get("item_type", "text")
        added = False
        if kind == "image":
            img_path = str(self._recent_clip.get("image_path") or "")
            if img_path:
                added = self.shelf_ocr.add_files([img_path]) > 0
        else:
            txt = str(self._recent_clip.get("content_text") or "")
            if txt.strip():
                added = self.shelf_ocr.add_text_snippet(txt) is not None
        if added:
            self._trigger_drop_burst()
            if self._ui_mode == "minimal":
                self._ensure_minimal_hub()
                self._minimal_hub.switch_subtab("shelf")
                self._minimal_hub.trigger_drop_burst()
            else:
                self.show_toast("Estante Flotante", "Guardado desde portapapeles")

    def _on_clipboard_item_captured(self, msg: str) -> None:
        # Bonus tipo Nusa: si el texto copiado termina en '=' y es una conversión/cálculo, mostrar resultado
        clips = self.clipboard.list_items("text", "")
        if clips:
            latest = clips[0].get("content_text", "").strip()
            if len(latest) <= 64 and latest.endswith("="):
                res = self.converter.evaluate(latest, require_equals=True)
                if res is not None:
                    self.show_toast(res.result_text, res.detail, duration_ms=3400)
                    return
        self.show_toast("Portapapeles", msg)

    def _on_clipboard_changed(self) -> None:
        clip_tab = self._tabs.get("clipboard")
        if clip_tab is not None:
            if self._current_tab_id == "clipboard" and self._state == "expanded":
                clip_tab.refresh()
                self._clipboard_dirty = False
            else:
                self._clipboard_dirty = True
        total = len(self.clipboard.list_items("all", ""))
        if self._hub_container is not None:
            self.home_tab.update_clipboard_count(total)
        if self._minimal_hub is not None and hasattr(self._minimal_hub, "refresh_more"):
            self._minimal_hub.refresh_more()

    def _on_prepare_screenshot(self) -> None:
        self._suppress_auto_collapse = True
        self.hide()

    def _on_screenshot_done(self, path: str, img) -> None:
        self._suppress_auto_collapse = False
        self.show()
        self._on_clipboard_changed()
        if self._ocr_capture_pending:
            self._ocr_capture_pending = False
            self.shelf_ocr.run_ocr_on_image(img, "Captura de pantalla")
            return
        fname = path.replace("\\", "/").split("/")[-1]
        self.show_toast("Captura guardada y copiada", fname)

    def _on_screenshot_cancelled(self) -> None:
        self._ocr_capture_pending = False
        self._suppress_auto_collapse = False
        self.show()

    def _on_pomodoro_tick(self, rem_sec: int, total_sec: int, mode: str, is_running: bool) -> None:
        lbl = PomodoroService.MODE_LABELS.get(mode, "Enfoque")
        if self._hub_container is not None:
            self.home_tab.update_pomodoro(
                rem_sec, total_sec, lbl, is_running, self.pomodoro.sessions_today
            )
            self.pomodoro_tab.update_state(rem_sec, total_sec, mode, is_running)
        if self._minimal_hub is not None:
            self._minimal_hub.update_pomodoro(rem_sec, is_running)
        if self._state == "compact":
            self.update()

    def _on_pomodoro_completed(self, completed_mode: str, sessions_today: int) -> None:
        title = "¡Enfoque completado!" if completed_mode == "focus" else "¡Descanso terminado!"
        self.show_toast(title, f"Sesiones completadas hoy: {sessions_today}")

    # ── Temas, Fuente, Nieve, Audio-Waves, Modos Completo/Minimal/Bolita ─────
    def set_theme(self, theme_id: str) -> None:
        self._theme_id = theme_id
        self.storage.set_setting("theme_id", theme_id)
        self._theme = self._window_theme_for(theme_id)
        self._apply_theme_everywhere()
        self.update()

    def set_font_scale(self, scale_key: str) -> None:
        if scale_key not in FONT_SCALES:
            return
        self._font_scale_key = scale_key
        self._font_scale = FONT_SCALES[scale_key]
        self.storage.set_setting("font_scale_key", scale_key)
        self._apply_theme_everywhere()
        self._position_window_for_state(self._state, snap_rect=True)
        if self._state in ("expanded", "quick_ask"):
            self._position_child_widget(self._active_hub_widget(), self._current_rect)
        self._refresh_compact_geometry()
        self.update()

    def set_ui_mode(self, mode: str) -> None:
        target = "minimal" if mode == "minimal" else "full"
        if target == self._ui_mode:
            return
        was_expanded = self._state == "expanded"
        old_global_rect = QRectF()
        if was_expanded:
            old_global_rect = QRectF(
                float(self.x()) + self._current_rect.x(),
                float(self.y()) + self._current_rect.y(),
                self._current_rect.width(),
                self._current_rect.height(),
            )
            visible_w = self._minimal_hub if self._ui_mode == "minimal" else self._hub_container
            if visible_w is not None and visible_w.isVisible() and visible_w.width() > 10 and visible_w.height() > 10:
                self._collapse_snapshot = visible_w.grab()
                self._collapse_snapshot_rect = QRectF(visible_w.geometry())
            else:
                self._collapse_snapshot = None
                self._collapse_snapshot_rect = QRectF()

        self._ui_mode = target
        self.storage.set_setting("ui_mode", target)

        if target == "minimal":
            self._destroy_full_hub()
            if was_expanded:
                self._ensure_minimal_hub()
        else:
            self._destroy_minimal_hub()
            if was_expanded:
                self._ensure_full_hub()
                self._sync_full_hub_state()

        QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        QPixmapCache.clear()
        gc.collect()
        self._apply_theme_everywhere()
        if self._settings_window is not None:
            self._settings_window.settings_tab.set_ui_mode_state(target)
        if was_expanded:
            hwnd_rect, target_pill = self._window_geometry_for_state("expanded")
            hub = self._active_hub_widget()
            self._position_child_widget(hub, target_pill)
            if hub is not None:
                hub.setVisible(False)
            mapped_start = QRectF(
                old_global_rect.x() - float(hwnd_rect.x()),
                old_global_rect.y() - float(hwnd_rect.y()),
                old_global_rect.width(),
                old_global_rect.height(),
            )
            bounds = QRectF(0.0, 0.0, float(hwnd_rect.width()), float(hwnd_rect.height()))
            clamped_start = lerp_rect_clamped(mapped_start, mapped_start, 1.0, bounds)
            self._morph_anim.stop()
            self._compact_resizing = False
            self._morph_kind = "mode_switch"
            self._raw_morph_progress = 0.0
            self._atomic_set_geometry(hwnd_rect, clamped_start, clamped_start, target_pill)
            self._morph_anim.setDuration(ANIM_MODE_SWITCH_MS)
            self._morph_anim.setEasingCurve(QEasingCurve.Type.Linear)
            self._morph_anim.start()
        else:
            self._position_window_for_state(self._state, snap_rect=True)
            self._trim_if_compact()
        self.update()

    def toggle_ui_mode(self) -> None:
        nxt = "full" if self._ui_mode == "minimal" else "minimal"
        self.set_ui_mode(nxt)
        self.show_toast(
            "Interfaz cambiada",
            "Modo Minimalista activo" if nxt == "minimal" else "Modo Completo activo",
        )

    def enter_orb_mode(self) -> None:
        if self._state == "orb" and self._morph_anim.state() != QVariantAnimation.State.Running:
            return
        self._stop_active_fade()
        self._morph_anim.stop()
        self._compact_resizing = False
        self._hover_timer.stop()
        self._leave_watch_timer.stop()
        self._telemetry_timer.stop()
        self._toast_timer.stop()
        self._toast_title = ""
        self._toast_subtitle = ""

        visible_w = next(
            (
                w
                for w in (self._quick_ask_widget, self._minimal_hub, self._hub_container)
                if w is not None and w.isVisible()
            ),
            None,
        )
        if visible_w is not None and visible_w.width() > 10 and visible_w.height() > 10:
            self._collapse_snapshot = visible_w.grab()
            self._collapse_snapshot_rect = QRectF(visible_w.geometry())
        else:
            self._collapse_snapshot = None
            self._collapse_snapshot_rect = QRectF()

        for w in (self._hub_container, self._minimal_hub, self._quick_ask_widget):
            if w is not None:
                w.setVisible(False)
                w.setGraphicsEffect(None)

        hwnd_rect, target_pill = self._window_geometry_for_state("orb")
        start_rect = QRectF(self._current_rect) if self._current_rect.width() > 0 else QRectF(target_pill)
        self._state = "orb"
        self._morph_kind = "to_orb"
        self._raw_morph_progress = 0.0
        self._orb_spin_last_mono = time.monotonic()
        self._update_snow_state()
        self._update_pulse_rate()
        self._atomic_set_geometry(hwnd_rect, start_rect, start_rect, target_pill)
        self._morph_anim.setDuration(ANIM_ORB_ENTER_MS)
        self._morph_anim.setEasingCurve(QEasingCurve.Type.Linear)
        self._morph_anim.start()
        self.update()

    def exit_orb_mode(self) -> None:
        if self._state != "orb":
            return
        self._collapse_snapshot = None
        self._collapse_snapshot_rect = QRectF()
        hwnd_rect, target_pill = self._window_geometry_for_state("compact")
        start_rect = QRectF(self._current_rect) if self._current_rect.width() > 0 else QRectF(target_pill)
        self._morph_anim.stop()
        self._state = "compact"
        self._morph_kind = "from_orb"
        self._raw_morph_progress = 0.0
        self._atomic_set_geometry(hwnd_rect, start_rect, start_rect, target_pill)
        self._animate_oled_mix()
        self._update_pulse_rate()
        self._morph_anim.setDuration(ANIM_ORB_EXIT_MS)
        self._morph_anim.setEasingCurve(QEasingCurve.Type.Linear)
        self._morph_anim.start()
        self.update()

    def toggle_orb_mode(self) -> None:
        if self._state == "orb":
            self.exit_orb_mode()
        else:
            self.enter_orb_mode()

    def set_snow_effect(self, enabled: bool) -> None:
        self._snow_effect = bool(enabled)
        self.storage.set_setting("snow_effect", self._snow_effect)
        self._update_snow_state()
        self.update()

    def _update_snow_state(self) -> None:
        active = bool(self._snow_effect and self._state == "expanded" and not self._paused_for_game)
        if active:
            if not self._snow_flakes:
                w = max(180.0, float(self._current_rect.width() or EXPANDED_HUB_W))
                h = max(100.0, float(self._current_rect.height() or EXPANDED_HUB_H))
                self._snow_flakes = [
                    [
                        random.uniform(16.0, w - 16.0),
                        random.uniform(12.0, h - 12.0),
                        random.uniform(1.4, 3.0),
                        random.uniform(0.55, 1.35),
                        random.uniform(-0.35, 0.35),
                        random.uniform(75.0, 175.0),
                    ]
                    for _ in range(26)
                ]
            if not self._snow_timer.isActive():
                self._snow_timer.start()
        else:
            if self._snow_timer.isActive():
                self._snow_timer.stop()
            if self._snow_flakes:
                self._snow_flakes.clear()

    def _tick_snow(self) -> None:
        if not self._snow_effect or self._state != "expanded" or self._paused_for_game:
            self._update_snow_state()
            return
        w = max(180.0, float(self._current_rect.width()))
        h = max(100.0, float(self._current_rect.height()))
        for f in self._snow_flakes:
            f[0] += f[4]
            f[1] += f[3]
            if f[1] > h + 6.0:
                f[1] = 6.0
                f[0] = random.uniform(16.0, w - 16.0)
            if f[0] < 12.0:
                f[0] = w - 14.0
            elif f[0] > w - 12.0:
                f[0] = 14.0
        self.update()

    def set_audio_reactive_waves(self, enabled: bool) -> None:
        self._audio_reactive_waves = bool(enabled)
        self.storage.set_setting("audio_reactive_waves", self._audio_reactive_waves)
        if not self._audio_reactive_waves:
            self._audio_peak = 0.0
            self.audio_meter.release()

    def set_fullscreen_behavior(self, mode: str) -> None:
        self._fullscreen_behavior = mode if mode in ("micro", "hide", "off") else "micro"
        self.storage.set_setting("fullscreen_behavior", self._fullscreen_behavior)
        self._configure_system_monitor()

    def set_game_mode_action(self, action: str) -> None:
        self._game_mode_action = action if action in ("suspend_hide", "quit", "off") else "suspend_hide"
        self.storage.set_setting("game_mode_action", self._game_mode_action)
        self._configure_system_monitor()

    def set_clipboard_limits(self, max_texts: int, max_images: int) -> None:
        applied_t, applied_i = self.clipboard.set_limits(max_texts, max_images)
        self.show_toast(
            "Límite del portapapeles",
            f"Máx. {applied_t} textos • {applied_i} fotos",
        )

    def _configure_system_monitor(self) -> None:
        own = int(self.winId()) if self.internalWinId() else 0
        self.sys_monitor.configure(
            own_hwnd=own,
            watch_fullscreen=(self._fullscreen_behavior != "off"),
            watch_games=(self._game_mode_action != "off"),
        )

    def _on_fullscreen_changed(self, is_fs: bool) -> None:
        if self._paused_for_game or self._fullscreen_behavior == "off":
            return
        if is_fs:
            if self._pre_fs_state is None:
                self._pre_fs_state = self._state if self._state in ("compact", "orb") else "compact"
            if self._fullscreen_behavior == "hide":
                self.hide()
            elif self._fullscreen_behavior == "micro":
                visible_w = next(
                    (
                        w
                        for w in (self._quick_ask_widget, self._minimal_hub, self._hub_container)
                        if w is not None and w.isVisible()
                    ),
                    None,
                )
                if visible_w is not None and visible_w.width() > 10 and visible_w.height() > 10:
                    self._collapse_snapshot = visible_w.grab()
                    self._collapse_snapshot_rect = QRectF(visible_w.geometry())
                else:
                    self._collapse_snapshot = None
                    self._collapse_snapshot_rect = QRectF()
                for w in (self._hub_container, self._minimal_hub, self._quick_ask_widget):
                    if w is not None:
                        w.setVisible(False)
                        w.setGraphicsEffect(None)
                self._hover_timer.stop()
                self._leave_watch_timer.stop()
                self._telemetry_timer.stop()

                hwnd_rect, target_pill = self._window_geometry_for_state("fullscreen_micro")
                start_rect = QRectF(self._current_rect) if self._current_rect.width() > 0 else QRectF(target_pill)
                self._morph_anim.stop()
                self._compact_resizing = False
                self._state = "fullscreen_micro"
                self._morph_kind = "to_micro"
                self._raw_morph_progress = 0.0
                self._update_snow_state()
                self._update_pulse_rate()
                self._atomic_set_geometry(hwnd_rect, start_rect, start_rect, target_pill)
                self._morph_anim.setDuration(ANIM_MICRO_ENTER_MS)
                self._morph_anim.setEasingCurve(QEasingCurve.Type.Linear)
                self._morph_anim.start()
                self.update()
        else:
            restore = self._pre_fs_state or "compact"
            self._pre_fs_state = None
            if not self.isVisible():
                self.show()
            if self._state == "fullscreen_micro":
                self._collapse_snapshot = None
                self._collapse_snapshot_rect = QRectF()
                hwnd_rect, target_pill = self._window_geometry_for_state(restore)
                start_rect = QRectF(self._current_rect) if self._current_rect.width() > 0 else QRectF(target_pill)
                self._morph_anim.stop()
                self._compact_resizing = False
                self._post_micro_state = restore
                self._state = restore
                self._morph_kind = "from_micro"
                self._raw_morph_progress = 0.0
                self._atomic_set_geometry(hwnd_rect, start_rect, start_rect, target_pill)
                self._animate_oled_mix()
                self._update_pulse_rate()
                self._morph_anim.setDuration(ANIM_MICRO_EXIT_MS)
                self._morph_anim.setEasingCurve(QEasingCurve.Type.Linear)
                self._morph_anim.start()
                self.update()

    def _on_heavy_game_changed(self, active: bool, exe_name: str) -> None:
        if self._game_mode_action == "off":
            return
        if active:
            log.info("Juego pesado detectado (%s) -> acción %s", exe_name, self._game_mode_action)
            if self._game_mode_action == "quit":
                self.request_quit.emit()
                return
            if not self._paused_for_game:
                self._paused_for_game = True
                self._compact_pulse_timer.stop()
                self._agenda_refresh_timer.stop()
                self._leave_watch_timer.stop()
                self._telemetry_timer.stop()
                self._update_snow_state()
                self.audio_meter.release()
                self.hide()
                self.telemetry.trim_memory()
        else:
            if self._paused_for_game:
                self._paused_for_game = False
                self._compact_pulse_timer.start()
                self._agenda_refresh_timer.start()
                self.show()
                self._position_window_for_state(self._state if self._state in ("compact", "orb") else "compact", snap_rect=True)
                self._update_pulse_rate()
                self.update()

    def set_notch_mode(self, notch: bool) -> None:
        self._is_notch_mode = bool(notch)
        self.storage.set_setting("notch_mode", self._is_notch_mode)
        self._position_window_for_state(self._state, snap_rect=True)
        if self._state in ("expanded", "quick_ask"):
            self._position_child_widget(self._active_hub_widget(), self._current_rect)
        self.update()

    def set_hover_to_open(self, hover: bool) -> None:
        self._hover_to_open = bool(hover)
        self.storage.set_setting("hover_to_open", self._hover_to_open)

    def set_auto_close_on_leave(self, close_on_leave: bool) -> None:
        self._auto_close_on_leave = bool(close_on_leave)
        self.storage.set_setting("auto_close_on_leave", self._auto_close_on_leave)

    def set_glass_opacity(self, pct: int) -> None:
        self._glass_opacity = int(pct)
        self.storage.set_setting("glass_opacity", self._glass_opacity)
        self.update()

    def set_show_lyrics(self, show_lyrics: bool) -> None:
        self._show_lyrics = bool(show_lyrics)
        self.storage.set_setting("show_lyrics", self._show_lyrics)
        if self._hub_container is not None:
            self.music_tab.set_lyrics_visible(self._show_lyrics)
        if self._settings_window is not None:
            self._settings_window.settings_tab.set_show_lyrics_state(self._show_lyrics)
        self._animate_oled_mix()
        self._refresh_compact_geometry()
        self.update()

    def recenter_island(self) -> None:
        self._x_offset = 0
        self.storage.set_setting("x_offset", 0)
        self._position_window_for_state(self._state, snap_rect=True)
        self.update()

    def _active_brand_accent(self) -> str:
        if self._aura_enabled() and self._current_tab_id in ("home", "music"):
            return self._media_theme().accent
        return self._theme.accent

    def _refresh_nav_icons(self) -> None:
        if self._hub_container is None:
            return
        mt_acc = self._media_theme().accent
        for tid, btn in self._nav_buttons.items():
            is_act = tid == self._current_tab_id
            if is_act:
                col = mt_acc if (self._aura_enabled() and tid in ("home", "music")) else self._theme.accent
            else:
                col = self._theme.text_secondary
            btn.setIcon(get_icon(_NAV_ICONS[tid], 13, col))
        self.brand_dot.setStyleSheet(
            f"background-color: {self._active_brand_accent()}; border-radius: 5px;"
        )
        self.nav_capsule.set_colors(
            self._active_brand_accent(), is_dark=self._theme.is_dark, radius=11.0
        )
        self._update_settings_icon()
        self._update_bell_icon()

    def _apply_media_scope_theme(self) -> None:
        mt = self._media_theme()
        if self._hub_container is not None:
            local_qss = build_stylesheet(mt, self._font_scale) if self._aura_enabled() else ""
            self.home_tab.setStyleSheet(local_qss)
            self.music_tab.setStyleSheet(local_qss)
            self.home_tab.apply_theme(mt)
            self.music_tab.apply_theme(mt)
            self.home_tab.update_media(
                self.media.snapshot, self.media.artwork, self._active_lyric_line, mt
            )
            self.home_tab.update_pomodoro(
                self.pomodoro.remaining_sec,
                self.pomodoro.total_sec,
                PomodoroService.MODE_LABELS.get(self.pomodoro.mode, "Enfoque"),
                self.pomodoro.is_running,
                self.pomodoro.sessions_today,
            )
            self.music_tab.update_state(self.media.snapshot, self.media.artwork, mt)
            if self.weather.current_weather:
                self.home_tab.update_weather(self.weather.current_weather, mt)
            self._refresh_nav_icons()

        if self._minimal_hub is not None:
            self._sync_minimal_hub_state()

    def _apply_theme_everywhere(self) -> None:
        self.setStyleSheet(build_stylesheet(self._theme, self._font_scale))
        self.screenshot.set_accent_color(self._theme.accent)
        self._apply_media_scope_theme()

        if self._hub_container is not None:
            for tid, tab in self._tabs.items():
                if tid in ("home", "music"):
                    continue
                if tid == "settings":
                    tab.apply_theme(self._theme, self._theme_id)
                else:
                    tab.apply_theme(self._theme)

            self.btn_minimal.setIcon(get_icon("minimal", 15, self._theme.text_secondary))
            self.btn_orb.setIcon(get_icon("orb", 15, self._theme.text_secondary))
            self.btn_pin.setIcon(
                get_icon("pin", 15, self._theme.accent if self._pinned_open else self._theme.text_secondary)
            )
            self.btn_collapse.setIcon(get_icon("collapse", 16, self._theme.text_secondary))
            self._refresh_nav_icons()

        if self._quick_ask_widget is not None:
            self._quick_ask_widget.apply_theme(self._theme, self._font_scale)
        if self._settings_window is not None:
            self._settings_window.apply_theme(self._theme, self._theme_id, self._font_scale)

    # ── Geometría Dinámica, Morph 60fps y Hover/Leave ────────────────────────
    def _screen_geometry(self) -> QRect:
        ref = self._visible_global_rect().center() if self._current_rect.width() > 0 else self.frameGeometry().center()
        scr = QGuiApplication.screenAt(ref) or QGuiApplication.primaryScreen()
        return scr.geometry() if scr else QRect(0, 0, 1920, 1080)

    def _is_lyric_compact_active(self) -> bool:
        return bool(self._show_lyrics and self.media.snapshot.source != "none")

    def _compact_pill_width(self) -> int:
        if self._drag_hover_visual:
            return 300
        snap = self.media.snapshot
        if snap.source == "none":
            if self.pomodoro.is_running:
                return 210
            has_weather = bool(self.weather.current_weather and "temp" in self.weather.current_weather)
            return COMPACT_IDLE_W if has_weather else 110
        if not self._show_lyrics:
            return COMPACT_PILL_MINI_W
        sample_txt = resolve_compact_lyric_text(snap, self._active_lyric_line)
        f = QFont("Segoe UI", 13)
        f.setPixelSize(max(10, int(round(13 * self._font_scale))))
        f.setWeight(QFont.Weight.DemiBold)
        fm = QFontMetricsF(f, self)
        txt_w = math.ceil(max(fm.horizontalAdvance(sample_txt), fm.boundingRect(sample_txt).width())) + 8
        extra = 24 if self.notifications.unread_count > 0 else 16
        raw_w = 8 + 26 + 10 + txt_w + extra
        bucket_w = ((raw_w + 7) // 8) * 8
        return max(COMPACT_PILL_MIN_W, min(COMPACT_PILL_MAX_W, bucket_w))

    def _stage_size(self) -> tuple[int, int]:
        """Tamaño fijo del HWND escenario por modo UI; evita resize DWM al expandir/contraer."""
        qa_stage_h = int(round(308 * max(1.0, self._font_scale))) + WINDOW_SHADOW_MARGIN * 2
        if self._ui_mode == "minimal":
            sw = max(
                COMPACT_PILL_MAX_W + WINDOW_SHADOW_MARGIN * 2,
                MINIMAL_HWND_W,
                QUICK_ASK_W + WINDOW_SHADOW_MARGIN * 2,
            )
            sh = max(MINIMAL_HWND_H, qa_stage_h)
            return sw, sh
        sw = max(EXPANDED_HWND_W, COMPACT_PILL_MAX_W + WINDOW_SHADOW_MARGIN * 2)
        sh = max(EXPANDED_HWND_H, qa_stage_h)
        return sw, sh

    def visible_pill_rect(self) -> QRectF:
        return QRectF(self._current_rect)

    def _visible_global_rect(self) -> QRect:
        r = self._current_rect
        return QRect(
            self.x() + int(round(r.x())),
            self.y() + int(round(r.y())),
            max(1, int(round(r.width()))),
            max(1, int(round(r.height()))),
        )

    def _position_child_widget(self, widget: Optional[QWidget], pill_rect: QRectF) -> None:
        if widget is None:
            return
        top_pad = 0 if self._is_notch_mode else 6
        x = int(round(pill_rect.x()))
        y = int(round(pill_rect.y())) + top_pad
        w = max(40, int(round(pill_rect.width())))
        h = max(36, int(round(pill_rect.height())) - top_pad)
        widget.setGeometry(x, y, w, h)

    def _window_geometry_for_state(self, state: str) -> tuple[QRect, QRectF]:
        sgeom = self._screen_geometry()
        top_y = sgeom.top() + (NOTCH_TOP_MARGIN if self._is_notch_mode else FLOAT_TOP_MARGIN)
        hw, hh = self._stage_size()
        top_pad = 0 if self._is_notch_mode else 6

        if state == "expanded":
            if self._ui_mode == "minimal":
                pw, ph = MINIMAL_HUB_W, MINIMAL_HUB_H + top_pad
            else:
                pw, ph = EXPANDED_HUB_W, EXPANDED_HUB_H + top_pad
        elif state == "quick_ask":
            qa_h = self._quick_ask_widget.desired_pill_height() if self._quick_ask_widget else 62
            pw, ph = QUICK_ASK_W, qa_h + top_pad
        elif state == "toast":
            pw, ph = TOAST_PILL_W, TOAST_PILL_H
        elif state == "orb":
            pw, ph = ORB_DIAMETER, ORB_DIAMETER
        elif state == "fullscreen_micro":
            pw, ph = FULLSCREEN_MICRO_W, FULLSCREEN_MICRO_H
        else:
            pw = self._compact_pill_width()
            if self._is_lyric_compact_active():
                ph = COMPACT_PILL_LYRIC_H
            elif self.media.snapshot.source == "none" and not self.pomodoro.is_running:
                ph = COMPACT_IDLE_H
            else:
                ph = COMPACT_PILL_H

        cx = sgeom.center().x() + self._x_offset
        wx = max(sgeom.left() + 4, min(sgeom.right() - hw - 4, cx - hw // 2))
        wy = top_y
        hwnd_rect = QRect(wx, wy, hw, hh)
        pill_x = (hw - pw) / 2.0
        pill_y = 2.0 if state == "fullscreen_micro" else float(top_pad)
        pill_rect = QRectF(pill_x, pill_y, pw, ph)
        return hwnd_rect, pill_rect

    def _atomic_set_geometry(
        self,
        hwnd_rect: QRect,
        current_rect: QRectF,
        start_rect: Optional[QRectF] = None,
        target_rect: Optional[QRectF] = None,
    ) -> None:
        self._current_rect = QRectF(current_rect)
        if start_rect is not None:
            self._start_rect = QRectF(start_rect)
        if target_rect is not None:
            self._target_rect = QRectF(target_rect)

        if self.geometry() == hwnd_rect:
            self.update()
            return

        self.setGeometry(hwnd_rect)
        if self.isVisible():
            self.repaint()

    def _position_window_for_state(self, state: str, snap_rect: bool = True) -> None:
        hwnd_rect, pill_rect = self._window_geometry_for_state(state)
        if snap_rect:
            self._atomic_set_geometry(hwnd_rect, pill_rect, pill_rect, pill_rect)
        else:
            self._atomic_set_geometry(hwnd_rect, self._current_rect)

    def _refresh_compact_geometry(self) -> None:
        if self._state != "compact":
            return
        if self._morph_anim.state() == QVariantAnimation.State.Running and not self._compact_resizing:
            return
        hwnd_rect, new_pill = self._window_geometry_for_state("compact")
        cur_target_w = self._target_rect.width() if self._compact_resizing else self._current_rect.width()
        if abs(new_pill.width() - cur_target_w) >= 4.0 or abs(new_pill.height() - self._current_rect.height()) > 1.5:
            start_rect = QRectF(self._current_rect)
            self._morph_anim.stop()
            self._compact_resizing = True
            self._morph_kind = "compact_resize"
            self._raw_morph_progress = 0.0
            self._atomic_set_geometry(hwnd_rect, start_rect, start_rect, new_pill)
            self._morph_anim.setDuration(ANIM_PILL_GLIDE_MS)
            self._morph_anim.setEasingCurve(QEasingCurve.Type.Linear)
            self._morph_anim.start()

    def _stop_active_fade(self) -> None:
        if self._active_tab_fade_anim is not None:
            try:
                self._active_tab_fade_anim.stop()
                self._active_tab_fade_anim.deleteLater()
            except RuntimeError:
                pass
            self._active_tab_fade_anim = None
        if self._active_fade_target is not None:
            try:
                self._active_fade_target.setGraphicsEffect(None)
            except RuntimeError:
                pass
            self._active_fade_target = None

    def expand(self, tab_id: Optional[str] = None) -> None:
        if self._paused_for_game:
            return
        if self._ui_mode == "full":
            created_full = self._hub_container is None
            self._ensure_full_hub()
            if created_full:
                self._sync_full_hub_state()
            self.switch_tab(tab_id or self._current_tab_id, animate=False)
        elif self._ui_mode == "minimal":
            self._ensure_minimal_hub()
            if tab_id:
                sub = tab_id if tab_id in self._minimal_hub.SUBTABS else "home"
                self._minimal_hub.switch_subtab(sub)

        if self._state == "expanded" and self._morph_anim.state() != QVariantAnimation.State.Running:
            return
        self._compact_resizing = False
        self._collapse_snapshot = None
        self._collapse_snapshot_rect = QRectF()
        self._stop_active_fade()
        self._toast_timer.stop()
        self._toast_title = ""
        self._toast_subtitle = ""
        self._outside_ticks = 0
        if self._quick_ask_widget is not None:
            self._quick_ask_widget.setVisible(False)

        hwnd_rect, target_pill = self._window_geometry_for_state("expanded")
        start_rect = QRectF(self._current_rect)
        self._morph_anim.stop()
        self._state = "expanded"
        self._morph_kind = "expand"
        self._raw_morph_progress = 0.0

        hub = self._ensure_minimal_hub() if self._ui_mode == "minimal" else self._ensure_full_hub()
        hub.setVisible(False)
        self._position_child_widget(hub, target_pill)
        if self._ui_mode == "minimal":
            self._sync_minimal_hub_state()

        self._atomic_set_geometry(hwnd_rect, start_rect, start_rect, target_pill)
        self._animate_aura_mix()
        self._animate_oled_mix()
        self._update_snow_state()
        self._update_pulse_rate()

        self._morph_anim.setDuration(ANIM_EXPAND_MS)
        self._morph_anim.setEasingCurve(QEasingCurve.Type.Linear)
        self._morph_anim.start()
        self.activateWindow()
        self._sample_telemetry()
        self._telemetry_timer.start()

    def collapse(self) -> None:
        if self._state in ("compact", "orb", "fullscreen_micro") and self._morph_anim.state() != QVariantAnimation.State.Running:
            return
        self._last_collapse_mono = time.monotonic()
        self._hotkey_guard = False
        self._compact_resizing = False
        self._stop_active_fade()
        self._hover_timer.stop()
        self._leave_watch_timer.stop()
        self._telemetry_timer.stop()

        visible_w = next(
            (
                w
                for w in (self._quick_ask_widget, self._minimal_hub, self._hub_container)
                if w is not None and w.isVisible()
            ),
            None,
        )
        if visible_w is not None and visible_w.width() > 10 and visible_w.height() > 10:
            self._collapse_snapshot = visible_w.grab()
            self._collapse_snapshot_rect = QRectF(visible_w.geometry())
        else:
            self._collapse_snapshot = None
            self._collapse_snapshot_rect = QRectF()

        for w in (self._hub_container, self._minimal_hub, self._quick_ask_widget):
            if w is not None:
                w.setVisible(False)
                w.setGraphicsEffect(None)
        self._toast_timer.stop()
        self._toast_title = ""
        self._toast_subtitle = ""
        self._outside_ticks = 0

        hwnd_rect, target_pill = self._window_geometry_for_state("compact")
        start_rect = QRectF(self._current_rect)
        self._morph_anim.stop()
        self._morph_kind = "collapse"
        self._raw_morph_progress = 0.0
        self._state = "compact"
        self._atomic_set_geometry(hwnd_rect, start_rect, start_rect, target_pill)
        self._animate_aura_mix()
        self._animate_oled_mix()
        self._update_snow_state()
        self._update_pulse_rate()
        self._morph_anim.setDuration(ANIM_COLLAPSE_MS)
        self._morph_anim.setEasingCurve(QEasingCurve.Type.Linear)
        self._morph_anim.start()

    def show_toast(self, title: str, subtitle: str = "", duration_ms: int = 2800) -> None:
        if self._paused_for_game or self._state in ("orb", "fullscreen_micro"):
            return
        self._toast_title = title
        self._toast_subtitle = subtitle
        if self._state == "expanded" and self._hub_container is not None:
            msg = f"{title} — {subtitle}" if subtitle else title
            self._toast_banner.setText(msg)
            self._toast_banner.setVisible(True)
            QTimer.singleShot(duration_ms, lambda: self._hub_container and self._toast_banner.setVisible(False))
            return
        if self._state in ("expanded", "quick_ask"):
            return

        self._compact_resizing = False
        self._collapse_snapshot = None
        self._collapse_snapshot_rect = QRectF()
        hwnd_rect, target_pill = self._window_geometry_for_state("toast")
        start_rect = QRectF(self._current_rect)
        self._morph_anim.stop()
        self._state = "toast"
        self._morph_kind = "toast"
        self._raw_morph_progress = 0.0
        self._animate_oled_mix()
        self._atomic_set_geometry(hwnd_rect, start_rect, start_rect, target_pill)
        self._morph_anim.setDuration(220)
        self._morph_anim.setEasingCurve(QEasingCurve.Type.Linear)
        self._morph_anim.start()
        self._toast_timer.start(duration_ms)

    def _end_toast(self) -> None:
        if self._state == "toast":
            self.collapse()

    def _on_morph_tick(self, value: float) -> None:
        t = max(0.0, min(1.0, float(value)))
        self._raw_morph_progress = t
        kind = self._morph_kind
        if kind == "to_orb":
            k = spring_orb_bounce(t)
        elif kind in ("to_micro", "from_micro", "compact_resize"):
            k = spring_micro(t)
        elif kind == "collapse":
            k = spring_collapse(t)
        else:
            k = spring_expand(t)

        bounds = QRectF(0.0, 0.0, float(max(1, self.width())), float(max(1, self.height())))
        self._current_rect = lerp_rect_clamped(self._start_rect, self._target_rect, k, bounds)
        self.update()

    def _on_morph_finished(self) -> None:
        was_compact_resize = self._compact_resizing
        finished_kind = self._morph_kind
        self._compact_resizing = False
        self._collapse_snapshot = None
        self._collapse_snapshot_rect = QRectF()
        self._morph_kind = ""
        self._raw_morph_progress = 1.0
        self._current_rect = QRectF(self._target_rect)

        if self._state == "expanded":
            hub = self._ensure_minimal_hub() if self._ui_mode == "minimal" else self._ensure_full_hub()
            self._position_child_widget(hub, self._current_rect)
            self._fade_in_widget(hub, duration_ms=135 if finished_kind == "mode_switch" else 145)
            self._outside_ticks = 0
            self._leave_watch_timer.start()
        elif self._state == "quick_ask":
            qa = self._ensure_quick_ask_widget()
            self._position_child_widget(qa, self._current_rect)
            self._fade_in_widget(qa, duration_ms=110)
            self._outside_ticks = 0
            self._leave_watch_timer.start()
        elif self._state == "orb":
            if finished_kind == "to_orb":
                self._trigger_orb_pulse()
            QTimer.singleShot(600, self._trim_if_compact)
        elif self._state == "compact":
            if not was_compact_resize and finished_kind == "collapse":
                self._last_collapse_mono = time.monotonic()
            self._animate_oled_mix()
            _cur_hwnd, cur_pill = self._window_geometry_for_state("compact")
            if abs(cur_pill.width() - self._current_rect.width()) >= 4.0 or abs(cur_pill.height() - self._current_rect.height()) > 1.5:
                QTimer.singleShot(0, self._refresh_compact_geometry)
            QTimer.singleShot(1500, self._trim_if_compact)
        self._update_pulse_rate()
        self.update()

    def _fade_in_widget(self, target: QWidget, duration_ms: int = ANIM_TAB_FADE_MS) -> None:
        self._stop_active_fade()
        effect = QGraphicsOpacityEffect(target)
        effect.setOpacity(0.0)
        target.setGraphicsEffect(effect)
        target.setVisible(True)
        self._active_fade_target = target

        anim = QVariantAnimation(self)
        anim.setDuration(duration_ms)
        anim.setStartValue(0.0)
        anim.setEndValue(1.0)
        anim.setEasingCurve(QEasingCurve.Type.OutCubic)

        def _on_val(v: float) -> None:
            if self._active_tab_fade_anim is anim and target.graphicsEffect() is effect:
                effect.setOpacity(float(v))

        def _cleanup() -> None:
            if self._active_tab_fade_anim is anim:
                self._active_tab_fade_anim = None
                self._active_fade_target = None
                target.setGraphicsEffect(None)
            anim.deleteLater()

        anim.valueChanged.connect(_on_val)
        anim.finished.connect(_cleanup)
        self._active_tab_fade_anim = anim
        anim.start()

    def switch_tab(self, tab_id: str, animate: bool = True) -> None:
        if self._ui_mode == "minimal" and self._minimal_hub is not None:
            sub = tab_id if tab_id in self._minimal_hub.SUBTABS else "home"
            self._minimal_hub.switch_subtab(sub)
            return
        self._ensure_full_hub()
        if tab_id not in self._tab_indices:
            return
        self._ensure_tab(tab_id)
        target_idx = self._tab_indices[tab_id]
        changed = self.stack.currentIndex() != target_idx
        self._current_tab_id = tab_id
        self.stack.setCurrentIndex(target_idx)

        if tab_id == "clipboard" and self._clipboard_dirty:
            self._tabs["clipboard"].refresh()
            self._clipboard_dirty = False
        if tab_id == "gemini":
            self._tabs["gemini"].sync_history_from_service()
            self.gemini.refresh_available_models()

        for tid, btn in self._nav_buttons.items():
            is_act = tid == tab_id
            btn.setProperty("active", is_act)
            btn.style().unpolish(btn)
            btn.style().polish(btn)

        self._refresh_nav_icons()
        self.nav_capsule.set_active_button(self._nav_buttons.get(tab_id), animate=animate)

        if tab_id == "notifications":
            self.notifications.mark_all_read()
        self._animate_aura_mix()
        if animate and changed and self._hub_container.isVisible():
            w = self.stack.currentWidget()
            if w is not None:
                self._fade_in_widget(w, ANIM_TAB_FADE_MS)

    def step_tab(self, delta: int) -> None:
        if self._ui_mode == "minimal" and self._minimal_hub is not None:
            self._minimal_hub.step_subtab(delta)
            return
        cur = self._current_tab_id if self._current_tab_id in _FULL_TABS_ORDER else "home"
        idx = _FULL_TABS_ORDER.index(cur)
        nxt = _FULL_TABS_ORDER[(idx + delta) % len(_FULL_TABS_ORDER)]
        self.switch_tab(nxt, animate=True)

    def _toggle_pin_open(self) -> None:
        self._pinned_open = not self._pinned_open
        if self._hub_container is not None:
            self.btn_pin.setIcon(
                get_icon("pin", 15, self._theme.accent if self._pinned_open else self._theme.text_secondary)
            )
        if self._minimal_hub is not None and hasattr(self._minimal_hub, "btn_pin"):
            self._minimal_hub.btn_pin.setIcon(
                get_icon("pin", 13, self._theme.accent if self._pinned_open else self._theme.text_secondary)
            )

    def _set_suppress_collapse(self, flag: bool) -> None:
        self._suppress_auto_collapse = flag

    def _set_outgoing_drag_state(self, active: bool) -> None:
        active = bool(active)
        self._outgoing_drag_active = active
        self._suppress_auto_collapse = active
        self.setAcceptDrops(not active)
        self._drag_drop_in_progress = False
        self._drag_hover_visual = False
        self._drag_local_pos = QPointF(-1.0, -1.0)
        if self._minimal_hub is not None:
            self._minimal_hub.set_drag_active(False)
        self.update()

    def _on_hover_open_timeout(self) -> None:
        if (
            self._hover_to_open
            and self._state == "compact"
            and (self._morph_anim.state() != QVariantAnimation.State.Running or self._compact_resizing)
            and (time.monotonic() - self._last_collapse_mono) >= 0.22
        ):
            self.expand()

    def _check_cursor_leave(self) -> None:
        if (
            self._state not in ("expanded", "quick_ask")
            or not self._auto_close_on_leave
            or self._pinned_open
            or self._suppress_auto_collapse
            or self._drag_drop_in_progress
            or self._morph_anim.state() == QVariantAnimation.State.Running
        ):
            self._outside_ticks = 0
            return

        if QApplication.activePopupWidget() is not None:
            self._outside_ticks = 0
            return
        if QApplication.mouseButtons() != Qt.MouseButton.NoButton:
            self._outside_ticks = 0
            return

        padded = self._visible_global_rect().adjusted(-8, -8, 8, 14)
        if self._hotkey_guard:
            if padded.contains(QCursor.pos()):
                self._hotkey_guard = False
            self._outside_ticks = 0
            return

        if not padded.contains(QCursor.pos()):
            self._outside_ticks += 1
            if self._outside_ticks >= 3:
                self.collapse()
        else:
            self._outside_ticks = 0

    def _update_pulse_rate(self) -> None:
        if self._paused_for_game:
            desired = 1500
        elif self._drag_hover_visual:
            desired = 33
        elif self._state == "orb":
            snap = self.media.snapshot
            spinning = (snap.source != "none" and snap.is_playing) or self._orb_spin_vel > 0.5
            desired = 33 if spinning else 1500
        elif self._state == "fullscreen_micro":
            desired = 1500
        else:
            snap = self.media.snapshot
            target = 1.0 if snap.is_playing else (0.18 if snap.source != "none" else 0.0)
            fast = (self._state == "compact") and (
                snap.is_playing or abs(self._wave_level - target) > 0.02
            )
            desired = 40 if fast else 1000
        if self._compact_pulse_timer.interval() != desired:
            self._compact_pulse_timer.setInterval(desired)

    def _on_compact_pulse(self) -> None:
        if self._paused_for_game:
            return
        now_mono = time.monotonic()
        self._anim_phase = now_mono * 2.4
        snap = self.media.snapshot
        target = 1.0 if snap.is_playing else (0.18 if snap.source != "none" else 0.0)
        self._wave_level += (target - self._wave_level) * 0.18
        if abs(target - self._wave_level) < 0.005:
            self._wave_level = target

        dt = min(0.08, max(0.0, now_mono - self._orb_spin_last_mono))
        self._orb_spin_last_mono = now_mono
        target_vel = 48.0 if (self._state == "orb" and snap.source != "none" and snap.is_playing) else 0.0
        if target_vel > self._orb_spin_vel:
            self._orb_spin_vel += (target_vel - self._orb_spin_vel) * 0.24
        else:
            self._orb_spin_vel += (target_vel - self._orb_spin_vel) * 0.16
            if target_vel == 0.0 and self._orb_spin_vel < 0.4:
                self._orb_spin_vel = 0.0
        orb_spinning = False
        if self._orb_spin_vel > 0.0:
            self._orb_spin_angle = (self._orb_spin_angle + self._orb_spin_vel * dt) % 360.0
            orb_spinning = self._state == "orb"

        if self._state == "compact" and self._audio_reactive_waves and snap.is_playing:
            raw_peak = self.audio_meter.sample_peak()
            # Ataque rápido y caída suave para que las ondas sigan el ritmo con fluidez
            if raw_peak > self._audio_peak:
                self._audio_peak += (raw_peak - self._audio_peak) * 0.65
            else:
                self._audio_peak += (raw_peak - self._audio_peak) * 0.22
        else:
            self._audio_peak *= 0.75
            if self._audio_peak < 0.01:
                self._audio_peak = 0.0

        self._update_pulse_rate()
        if self._state == "compact" or self._drag_hover_visual or orb_spinning:
            self.update()

    # ── Rueda del Mouse, Teclado, Drag & Drop y Pintado ──────────────────────
    @staticmethod
    def _widget_consumes_wheel(widget: Optional[QWidget]) -> bool:
        w = widget
        while w is not None:
            if w.objectName() == "NavCapsule":
                return False
            if isinstance(w, (QComboBox, QSpinBox, QSlider)):
                return True
            if w.__class__.__name__ == "SyncedLyricsWidget":
                return True
            if isinstance(w, QAbstractScrollArea):
                sb = w.verticalScrollBar()
                if sb is not None and sb.maximum() > sb.minimum():
                    return True
            w = w.parentWidget()
        return False

    def wheelEvent(self, event) -> None:
        if self._state == "expanded":
            dy = event.angleDelta().y() or event.angleDelta().x()
            if dy != 0:
                under = QApplication.widgetAt(QCursor.pos())
                if not self._widget_consumes_wheel(under):
                    now = time.monotonic()
                    if (now - self._last_wheel_mono) >= 0.10:
                        self._last_wheel_mono = now
                        self.step_tab(-1 if dy > 0 else 1)
                    event.accept()
                    return
        super().wheelEvent(event)

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_Escape and self._state in ("expanded", "quick_ask"):
            self.collapse()
            return
        if (
            event.key() == Qt.Key.Key_V
            and (event.modifiers() & Qt.KeyboardModifier.ControlModifier)
            and self._state == "expanded"
        ):
            fw = QApplication.focusWidget()
            if not isinstance(fw, (QLineEdit, QPlainTextEdit, QTextEdit)):
                if self._paste_to_shelf_from_clipboard():
                    event.accept()
                    return
        super().keyPressEvent(event)

    def _paste_to_shelf_from_clipboard(self) -> bool:
        cb = QGuiApplication.clipboard()
        if cb is None:
            return False
        mime = cb.mimeData()
        if mime is None:
            return False
        summary = ""
        if mime.hasUrls():
            paths = [u.toLocalFile() for u in mime.urls() if u.isLocalFile()]
            if paths:
                added = self.shelf_ocr.add_files(paths)
                if added:
                    summary = f"{added} archivo(s) pegado(s)"
        elif mime.hasImage():
            img = cb.image()
            if not img.isNull() and self.shelf_ocr.add_image(img) is not None:
                summary = "Imagen pegada en Estante"
        if not summary:
            return False
        self._trigger_drop_burst(self._current_rect.center())
        if self._ui_mode == "minimal":
            self._ensure_minimal_hub()
            self._minimal_hub.switch_subtab("shelf")
            self._minimal_hub.trigger_drop_burst()
        else:
            self.switch_tab("shelf")
            self.show_toast("Estante Flotante", summary)
        return True

    def enterEvent(self, event) -> None:
        can_hover = self._state == "compact" and (
            self._morph_anim.state() != QVariantAnimation.State.Running or self._compact_resizing
        )
        if can_hover:
            self._hover_glow_anim.stop()
            self._hover_glow_anim.setStartValue(0.0)
            self._hover_glow_anim.setEndValue(1.0)
            self._hover_glow_anim.start()
            if self._hover_to_open and (time.monotonic() - self._last_collapse_mono) >= 0.22:
                self._hover_timer.start()
        elif self._state == "orb" and self._morph_anim.state() != QVariantAnimation.State.Running:
            self._hover_glow_anim.stop()
            self._hover_glow_anim.setStartValue(self._glass._hover_glow)
            self._hover_glow_anim.setEndValue(1.0)
            self._hover_glow_anim.start()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._hover_timer.stop()
        if self._state in ("compact", "orb"):
            self._hover_glow_anim.stop()
            self._hover_glow_anim.setStartValue(self._glass._hover_glow)
            self._hover_glow_anim.setEndValue(0.0)
            self._hover_glow_anim.start()
        super().leaveEvent(event)

    def _sync_minimal_drag_pos(self, window_pos: QPointF) -> None:
        if self._minimal_hub is not None and self._minimal_hub.isVisible():
            mapped = self._minimal_hub.shelf_page.mapFrom(self, window_pos.toPoint())
            self._minimal_hub.set_drag_pos(QPointF(mapped))

    def dragEnterEvent(self, event) -> None:
        if self._outgoing_drag_active or event.source() is not None:
            event.ignore()
            return
        mime = event.mimeData()
        if mime.hasUrls() or mime.hasImage() or mime.hasText():
            self._drag_drop_in_progress = True
            self._drag_hover_visual = True
            self._drag_local_pos = QPointF(event.position())
            event.acceptProposedAction()
            if self._state in ("compact", "orb"):
                if self._state == "orb":
                    self._state = "compact"
                self._refresh_compact_geometry()
                self._update_pulse_rate()
                self.update()
                QTimer.singleShot(120, self._open_shelf_on_drag)
            elif self._state == "expanded":
                if self._ui_mode == "minimal":
                    hub = self._ensure_minimal_hub()
                    hub.switch_subtab("shelf")
                    hub.set_drag_active(True)
                    self._sync_minimal_drag_pos(self._drag_local_pos)
                else:
                    self.switch_tab("shelf")
                self.update()

    def dragMoveEvent(self, event) -> None:
        if self._outgoing_drag_active or event.source() is not None:
            event.ignore()
            return
        if self._drag_drop_in_progress:
            self._drag_local_pos = QPointF(event.position())
            self._sync_minimal_drag_pos(self._drag_local_pos)
            event.acceptProposedAction()
            self.update()

    def _open_shelf_on_drag(self) -> None:
        if not self._drag_drop_in_progress or self._outgoing_drag_active:
            return
        self._drag_hover_visual = False
        if self._ui_mode == "minimal":
            self.expand("shelf")
            if self._minimal_hub is not None:
                self._minimal_hub.set_drag_active(True)
                self._sync_minimal_drag_pos(self._drag_local_pos)
        else:
            self.expand("shelf")

    def dragLeaveEvent(self, event) -> None:
        self._drag_drop_in_progress = False
        self._drag_hover_visual = False
        self._drag_local_pos = QPointF(-1.0, -1.0)
        if self._minimal_hub is not None:
            self._minimal_hub.set_drag_active(False)
        if self._state == "compact":
            self._refresh_compact_geometry()
            self._update_pulse_rate()
        self.update()
        super().dragLeaveEvent(event)

    def dropEvent(self, event) -> None:
        if self._outgoing_drag_active or event.source() is not None:
            event.ignore()
            return
        drop_pos = QPointF(event.position())
        self._drag_drop_in_progress = False
        self._drag_hover_visual = False
        self._drag_local_pos = QPointF(-1.0, -1.0)
        if self._minimal_hub is not None:
            self._minimal_hub.set_drag_active(False)
        mime = event.mimeData()
        summary = ""
        if mime.hasUrls():
            paths = [u.toLocalFile() for u in mime.urls() if u.isLocalFile()]
            if paths:
                added = self.shelf_ocr.add_files(paths)
                if added:
                    summary = f"{added} archivo(s) agregado(s)"
        elif mime.hasImage():
            img = mime.imageData()
            if img is not None and self.shelf_ocr.add_image(img) is not None:
                summary = "Imagen agregada al estante"
        elif mime.hasText():
            if self.shelf_ocr.add_text_snippet(mime.text()) is not None:
                summary = "Texto guardado en estante"

        if summary:
            self._trigger_drop_burst(drop_pos)
            if self._ui_mode == "minimal":
                if self._state != "expanded":
                    self.expand("shelf")
                else:
                    self._ensure_minimal_hub().switch_subtab("shelf")
                if self._minimal_hub is not None:
                    local_pos = QPointF(
                        self._minimal_hub.shelf_page.mapFrom(self, drop_pos.toPoint())
                    )
                    self._minimal_hub.trigger_drop_burst(local_pos)
            else:
                self.show_toast("Estante Flotante", summary)
            event.acceptProposedAction()
            return

    def contextMenuEvent(self, event) -> None:
        if self._state in ("compact", "orb", "fullscreen_micro"):
            menu = QMenu(self)
            menu.addAction("Expandir Isla", self.expand)
            menu.addAction(
                "Salir de Modo Bolita" if self._state == "orb" else "Modo Bolita (Ctrl+Alt+B)",
                self.toggle_orb_mode,
            )
            menu.addAction("Consulta rápida Gemini (Ctrl+Alt+Espacio)", self.open_gemini_quick)
            menu.addAction(
                "Cambiar a Completa" if self._ui_mode == "minimal" else "Cambiar a Minimalista",
                self.toggle_ui_mode,
            )
            menu.exec(event.globalPos())
            return
        super().contextMenuEvent(event)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            if event.modifiers() & Qt.KeyboardModifier.AltModifier:
                self._drag_active = True
                self._drag_start_x = int(event.globalPosition().x())
                self._drag_start_offset = self._x_offset
                return
            if self._state == "orb":
                self.exit_orb_mode()
                return
            if self._state == "fullscreen_micro":
                self.expand()
                return
            if self._state in ("compact", "toast"):
                self.expand()
                return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if self._drag_active:
            dx = int(event.globalPosition().x()) - self._drag_start_x
            self._x_offset = self._drag_start_offset + dx
            self._position_window_for_state(self._state, snap_rect=True)
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if self._drag_active:
            self._drag_active = False
            self.storage.set_setting("x_offset", self._x_offset)
            return
        super().mouseReleaseEvent(event)

    def eventFilter(self, obj, event) -> bool:
        if event.type() == QEvent.Type.Wheel and self._state == "expanded":
            if getattr(obj, "objectName", lambda: "")() == "NavCapsule":
                dy = event.angleDelta().y() or event.angleDelta().x()
                if dy != 0:
                    now = time.monotonic()
                    if (now - self._last_wheel_mono) >= 0.10:
                        self._last_wheel_mono = now
                        self.step_tab(-1 if dy > 0 else 1)
                    return True
        if (
            self._state in ("expanded", "quick_ask")
            and not self._pinned_open
            and not self._suppress_auto_collapse
            and not self._drag_drop_in_progress
            and event.type() == QEvent.Type.ApplicationDeactivate
        ):
            self.collapse()
        return super().eventFilter(obj, event)

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        self._paint_surface(p, self.width(), self.height())
        p.end()

    def _paint_surface(self, p: QPainter, surf_w: int, surf_h: int) -> None:
        anim_running = self._morph_anim.state() == QVariantAnimation.State.Running
        is_animating = anim_running or bool(self._morph_kind)
        t_prog = self._raw_morph_progress if anim_running else (0.0 if self._morph_kind else 1.0)
        media_theme = self._media_theme()

        if self._state == "orb" and not is_animating:
            paint_orb_content(
                painter=p,
                orb_rect=self._current_rect,
                theme=media_theme,
                media=self.media.snapshot,
                artwork=self.media.artwork,
                unread_notifs=self.notifications.unread_count,
                aura_colors=self._glass.aura_colors(),
                drag_hover=self._drag_hover_visual,
                hover_glow=self._glass._hover_glow,
                anim_phase=self._anim_phase,
                pulse_ring=self._orb_pulse,
                spin_angle=self._orb_spin_angle,
            )
            return

        if self._state == "fullscreen_micro" and not is_animating:
            paint_fullscreen_micro(p, self._current_rect, self._theme)
            return

        draw_rect = self._current_rect
        pomo_prog = (
            (self.pomodoro.remaining_sec / self.pomodoro.total_sec)
            if self.pomodoro.total_sec > 0
            else 0.0
        )
        wave_cols = (
            self._glass.aura_colors()
            if self._aura_enabled()
            else (QColor(media_theme.accent), QColor(media_theme.accent).darker(135))
        )
        shelf_cnt = len(self.shelf_ocr.items)

        def _paint_compact_contents(opacity: float, r_val: float, toast_t: str = "", toast_s: str = "") -> None:
            if opacity <= 0.01:
                return
            p.save()
            clip = QPainterPath()
            clip.addRoundedRect(draw_rect, r_val, r_val)
            p.setClipPath(clip)
            p.setOpacity(max(0.0, min(1.0, opacity)))
            paint_compact_pill_content(
                painter=p,
                pill_rect=draw_rect,
                theme=media_theme,
                media=self.media.snapshot,
                artwork=self.media.artwork,
                active_lyric=self._active_lyric_line,
                weather=self.weather.current_weather,
                pomo_running=self.pomodoro.is_running,
                pomo_text=self.pomodoro.formatted_time(),
                pomo_progress=pomo_prog,
                next_event_title=self._next_event_title,
                anim_phase=self._anim_phase,
                toast_title=toast_t,
                toast_subtitle=toast_s,
                unread_notifs=self.notifications.unread_count,
                show_lyrics=self._show_lyrics,
                wave_colors=wave_cols,
                wave_level=self._wave_level,
                audio_peak=self._audio_peak,
                radius=r_val,
                font_scale=self._font_scale,
                drag_hover=self._drag_hover_visual,
                lyric_alpha=self._lyric_fade,
                shelf_count=shelf_cnt,
                clip_pulse=self._clip_pulse,
                drag_pos_x=self._drag_local_pos.x(),
            )
            p.restore()

        def _paint_snapshot(opacity: float, r_val: float) -> None:
            if (
                self._collapse_snapshot is None
                or self._collapse_snapshot.isNull()
                or opacity <= 0.01
            ):
                return
            p.save()
            clip = QPainterPath()
            clip.addRoundedRect(draw_rect, r_val, r_val)
            p.setClipPath(clip)
            p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
            p.setOpacity(max(0.0, min(1.0, opacity)))
            p.drawPixmap(self._collapse_snapshot_rect.topLeft(), self._collapse_snapshot)
            p.restore()

        r_pill = min(draw_rect.height() / 2.0, 22.0)
        r_hub = float(self._theme.corner_radius)
        r_orb = min(draw_rect.width(), draw_rect.height()) / 2.0

        # Transiciones especiales: Modo Bolita y Pantalla Completa
        if is_animating and self._morph_kind == "to_orb":
            r_start = r_hub if self._collapse_snapshot is not None else r_pill
            radius = r_start + (r_orb - r_start) * t_prog
            if t_prog < 0.72:
                p.save()
                p.setOpacity(max(0.0, 1.0 - t_prog / 0.72))
                self._glass.paint_island_shell(
                    painter=p,
                    rect=draw_rect,
                    radius=radius,
                    theme=media_theme if self._aura_enabled() else self._theme,
                    is_compact=True,
                    glass_opacity=self._glass_opacity / 100.0,
                    aura_strength=1.0,
                    oled_mix=self._oled_mix,
                )
                p.restore()
            if t_prog < 0.45:
                fade_out = 1.0 - t_prog / 0.45
                if self._collapse_snapshot is not None:
                    _paint_snapshot(fade_out, radius)
                else:
                    _paint_compact_contents(fade_out, radius)
            if t_prog >= 0.35:
                p.save()
                p.setOpacity(min(1.0, (t_prog - 0.35) / 0.65))
                paint_orb_content(
                    painter=p,
                    orb_rect=draw_rect,
                    theme=media_theme,
                    media=self.media.snapshot,
                    artwork=self.media.artwork,
                    unread_notifs=self.notifications.unread_count,
                    aura_colors=self._glass.aura_colors(),
                    drag_hover=self._drag_hover_visual,
                    hover_glow=self._glass._hover_glow,
                    anim_phase=self._anim_phase,
                    pulse_ring=0.0,
                    spin_angle=self._orb_spin_angle,
                )
                p.restore()
            return

        if is_animating and self._morph_kind == "from_orb":
            radius = r_orb + (r_pill - r_orb) * t_prog
            if t_prog > 0.25:
                p.save()
                p.setOpacity(min(1.0, (t_prog - 0.25) / 0.75))
                self._glass.paint_island_shell(
                    painter=p,
                    rect=draw_rect,
                    radius=radius,
                    theme=media_theme if self._aura_enabled() else self._theme,
                    is_compact=True,
                    glass_opacity=self._glass_opacity / 100.0,
                    aura_strength=1.0,
                    oled_mix=self._oled_mix,
                )
                p.restore()
            if t_prog < 0.45:
                p.save()
                p.setOpacity(max(0.0, 1.0 - t_prog / 0.45))
                paint_orb_content(
                    painter=p,
                    orb_rect=draw_rect,
                    theme=media_theme,
                    media=self.media.snapshot,
                    artwork=self.media.artwork,
                    unread_notifs=self.notifications.unread_count,
                    aura_colors=self._glass.aura_colors(),
                    drag_hover=self._drag_hover_visual,
                    hover_glow=self._glass._hover_glow,
                    anim_phase=self._anim_phase,
                    pulse_ring=0.0,
                    spin_angle=self._orb_spin_angle,
                )
                p.restore()
            if t_prog >= 0.40:
                _paint_compact_contents(min(1.0, (t_prog - 0.40) / 0.60), radius)
            return

        if is_animating and self._morph_kind == "to_micro":
            radius = min(draw_rect.height() / 2.0, r_pill)
            if t_prog < 0.75:
                p.save()
                p.setOpacity(max(0.0, 1.0 - t_prog / 0.75))
                self._glass.paint_island_shell(
                    painter=p,
                    rect=draw_rect,
                    radius=radius,
                    theme=media_theme if self._aura_enabled() else self._theme,
                    is_compact=True,
                    glass_opacity=self._glass_opacity / 100.0,
                    aura_strength=1.0,
                    oled_mix=self._oled_mix,
                )
                p.restore()
            if t_prog < 0.40:
                fade_out = 1.0 - t_prog / 0.40
                if self._collapse_snapshot is not None:
                    _paint_snapshot(fade_out, radius)
                else:
                    _paint_compact_contents(fade_out, radius)
            if t_prog >= 0.35:
                paint_fullscreen_micro(p, draw_rect, self._theme, opacity=min(1.0, (t_prog - 0.35) / 0.65))
            return

        if is_animating and self._morph_kind == "from_micro":
            radius = min(draw_rect.height() / 2.0, 22.0)
            if self._state == "orb":
                if t_prog < 0.35:
                    paint_fullscreen_micro(p, draw_rect, self._theme, opacity=1.0 - t_prog / 0.35)
                if t_prog >= 0.30:
                    p.save()
                    p.setOpacity(min(1.0, (t_prog - 0.30) / 0.70))
                    paint_orb_content(
                        painter=p,
                        orb_rect=draw_rect,
                        theme=media_theme,
                        media=self.media.snapshot,
                        artwork=self.media.artwork,
                        unread_notifs=self.notifications.unread_count,
                        aura_colors=self._glass.aura_colors(),
                        spin_angle=self._orb_spin_angle,
                    )
                    p.restore()
                return
            if t_prog > 0.20:
                p.save()
                p.setOpacity(min(1.0, (t_prog - 0.20) / 0.80))
                self._glass.paint_island_shell(
                    painter=p,
                    rect=draw_rect,
                    radius=radius,
                    theme=media_theme if self._aura_enabled() else self._theme,
                    is_compact=True,
                    glass_opacity=self._glass_opacity / 100.0,
                    aura_strength=1.0,
                    oled_mix=self._oled_mix,
                )
                p.restore()
            if t_prog < 0.35:
                paint_fullscreen_micro(p, draw_rect, self._theme, opacity=1.0 - t_prog / 0.35)
            if t_prog >= 0.35:
                _paint_compact_contents(min(1.0, (t_prog - 0.35) / 0.65), radius)
            return

        is_compact_like = self._state in ("compact", "toast")
        if self._state == "quick_ask" and not is_animating:
            radius = 24.0
        elif is_animating and self._morph_kind == "expand":
            radius = r_pill + (r_hub - r_pill) * t_prog
        elif is_animating and self._morph_kind == "collapse":
            radius = r_hub + (r_pill - r_hub) * t_prog
        elif is_animating and self._morph_kind == "quick_ask":
            radius = r_pill + (24.0 - r_pill) * t_prog
        elif is_animating and self._morph_kind == "mode_switch":
            radius = r_hub
        elif is_compact_like:
            radius = r_pill
        else:
            radius = r_hub

        shell_theme = (
            media_theme
            if (self._aura_enabled() and self._aura_strength > 0.001)
            else self._theme
        )
        self._glass.paint_island_shell(
            painter=p,
            rect=draw_rect,
            radius=radius,
            theme=shell_theme,
            is_compact=is_compact_like,
            glass_opacity=self._glass_opacity / 100.0,
            aura_strength=self._aura_strength if self._aura_enabled() else 1.0,
            oled_mix=self._oled_mix if is_compact_like else 0.0,
            drop_burst=self._drop_burst,
            clip_pulse=self._clip_pulse,
        )

        # Efecto Nieve opcional (solo cuando está activo y expandido)
        if self._snow_effect and self._state == "expanded" and self._snow_flakes and not is_animating:
            p.save()
            clip = QPainterPath()
            clip.addRoundedRect(draw_rect, radius, radius)
            p.setClipPath(clip)
            p.setPen(Qt.PenStyle.NoPen)
            snow_rgb = (255, 255, 255) if self._theme.is_dark else (120, 150, 210)
            for fx, fy, fr, _vy, _vx, alpha in self._snow_flakes:
                p.setBrush(QColor(snow_rgb[0], snow_rgb[1], snow_rgb[2], int(alpha)))
                p.drawEllipse(QRectF(draw_rect.left() + fx, draw_rect.top() + fy, fr * 2, fr * 2))
            p.restore()

        if is_animating and self._morph_kind == "mode_switch":
            if t_prog < 0.42:
                _paint_snapshot(1.0 - t_prog / 0.42, radius)
            return

        if is_animating and self._morph_kind == "collapse":
            if t_prog < 0.42:
                _paint_snapshot(1.0 - t_prog / 0.42, radius)
            if t_prog > 0.48:
                _paint_compact_contents(min(1.0, (t_prog - 0.48) / 0.52), radius)
            return

        if is_animating and self._morph_kind == "expand" and t_prog < 0.35:
            _paint_compact_contents(1.0 - t_prog / 0.35, radius)
            return

        if is_compact_like and (not is_animating or self._compact_resizing):
            _paint_compact_contents(
                1.0,
                radius,
                toast_t=self._toast_title if self._state == "toast" else "",
                toast_s=self._toast_subtitle if self._state == "toast" else "",
            )

    def shutdown(self) -> None:
        self._collapse_snapshot = None
        self._compact_pulse_timer.stop()
        self._agenda_refresh_timer.stop()
        self._leave_watch_timer.stop()
        self._telemetry_timer.stop()
        self._periodic_trim_timer.stop()
        self._recent_clip_timer.stop()
        self._snow_timer.stop()
        self._oled_mix_anim.stop()
        self._lyric_fade_anim.stop()
        self._drop_burst_anim.stop()
        self._clip_pulse_anim.stop()
        self._orb_pulse_anim.stop()
        self._destroy_quick_ask_widget()
        if self._settings_window is not None:
            try:
                self._settings_window.close()
            except Exception:
                pass
            self._settings_window = None
        self.sys_monitor.stop()
        self.audio_meter.release()
        self.notifications.shutdown()
        self.media.shutdown()
        self.storage.close()
