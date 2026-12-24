"""Ventana principal Dynamic Island v3.0 (Modos Completo/Minimalista, Píldora Rápida, Bolita, Nieve y Audio-Reactivo)."""

from __future__ import annotations

import ctypes
import gc
import logging
import os
import threading
import time
from ctypes import wintypes
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Optional

from PySide6.QtCore import (
    Property,
    QEasingCurve,
    QEvent,
    QPointF,
    QPropertyAnimation,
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
    QGuiApplication,
    QPainter,
    QPixmapCache,
)
from PySide6.QtWidgets import (
    QAbstractScrollArea,
    QApplication,
    QComboBox,
    QFrame,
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
    ANIM_CLICK_PULSE_MS,
    ANIM_CLIP_PULSE_MS,
    ANIM_DROP_BURST_MS,
    ANIM_EXPAND_MS,
    ANIM_MODE_SWITCH_MS,
    ANIM_TAB_FADE_MS,
    HOVER_OPEN_DELAY_MS,
    RECENT_CLIP_HOME_TTL_SEC,
)
from app.glass import LiquidGlassRenderer
from app.icons import get_icon
from app.services.archive_utils import extract_zip_safely as _extract_zip_safely
from app.services.audio_meter_service import AudioMeterService
from app.services.clipboard_service import ClipboardService
from app.services.context_service import ContextService
from app.services.converter_service import SmartConverterService
from app.services.discord_service import DiscordService
from app.services.download_monitor import DownloadMonitorService
from app.services.gemini_service import GeminiService
from app.services.lyrics_service import LyricsService
from app.services.media_service import MediaService, MediaSnapshot
from app.services.notification_service import NotificationItem, NotificationService
from app.services.pomodoro_service import PomodoroService
from app.services.screenshot_service import ScreenshotService
from app.services.shelf_ocr_service import ShelfOcrService
from app.services.system_monitor import SystemMonitorService
from app.services.telemetry_service import ProcessTelemetry
from app.services.updater_service import UpdateInfo, UpdaterService
from app.services.weather_service import WeatherService
from app.services.win32_helpers import (
    is_screenshot_system_notification as _is_screenshot_system_notification,
    raise_topmost_noactivate as _raise_topmost_noactivate,
    reveal_in_explorer as _reveal_in_explorer,
)
from app.storage import StorageManager
from app.themes import (
    FONT_SCALES,
    ThemeSpec,
    blend_high_contrast_icon_color,
    build_stylesheet,
    get_theme,
    make_oled_gaming_theme,
    normalize_theme_id,
)
from app.ui.compact_pill import ToastAction
from app.ui.home_tab import HomeTab
from app.ui.controllers import DelegateAttr
from app.ui.controllers.app_launch_controller import AppLaunchController
from app.ui.controllers.contextual_actions_controller import ContextualActionsController
from app.ui.controllers.gaming_controller import GamingController
from app.ui.controllers.media_aura_controller import MediaAuraController
from app.ui.controllers.morph_renderer import MorphRenderer
from app.ui.controllers.otp_controller import OtpController
from app.ui.hotkey_filter import GlobalHotkeyFilter as GlobalHotkeyFilter
from app.ui.mascot import IDLE_SLEEP_SEC, get_idle_seconds
from app.ui.motion import SlidingNavCapsule, lerp_rect_clamped
from app.ui.music_tab import MusicTab
from app.ui.pomodoro_tab import PomodoroTab
from app.ui.quick_ask_widget import QuickAskWidget
from app.ui.todos_tab import TodosTab
from modules.display_audio import DisplayAudioManager
from modules.game_library import GameLibraryScanner
from modules.game_tracker import GameTracker
from modules.gamepad_monitor import GamepadMonitor
from modules.otp_reader import OtpReader
from modules.vram_guard import VramGuard

log = logging.getLogger("ailand.island")

_NAV_ICONS = {
    "home": "home",
    "music": "music",
    "todos": "todos",
    "weather": "weather_sun",
    "pomodoro": "pomodoro",
    "clipboard": "clipboard",
    "gemini": "gemini",
    "shelf": "shelf",
}

_FULL_TABS_ORDER = ("home", "music", "todos", "weather", "pomodoro", "clipboard", "gemini", "shelf")


class IslandWindow(QWidget):
    """Dynamic Island flotante siempre visible arriba al centro con morph fluido 60fps."""

    request_quit = Signal()
    theme_changed = Signal(object)
    _zip_extract_done = Signal(str, str)

    # Atributos y timers delegados 1:1 a GamingController (compatibilidad Facade)
    _game_mode_action = DelegateAttr("gaming", "game_mode_action")
    _gamepad_haptics = DelegateAttr("gaming", "gamepad_haptics")
    _auto_close_launchers = DelegateAttr("gaming", "auto_close_launchers")
    _paused_for_game = DelegateAttr("gaming", "paused_for_game")
    _gaming_mode_active = DelegateAttr("gaming", "gaming_mode_active")
    _oled_care_active = DelegateAttr("gaming", "oled_care_active")
    _oled_monitor_name = DelegateAttr("gaming", "oled_monitor_name")
    _gamer_hub_mode = DelegateAttr("gaming", "gamer_hub_mode")
    _manual_desktop_override = DelegateAttr("gaming", "manual_desktop_override")
    _connected_controller_count = DelegateAttr("gaming", "connected_controller_count")
    _game_bar_over_paused_game = DelegateAttr("gaming", "game_bar_over_paused_game")
    _active_game_name = DelegateAttr("gaming", "active_game_name")
    _auto_gamer_from_game = DelegateAttr("gaming", "auto_gamer_from_game")
    _game_session_started_mono = DelegateAttr("gaming", "game_session_started_mono")
    _oled_pixel_shift_idx = DelegateAttr("gaming", "oled_pixel_shift_idx")
    _oled_pixel_shift = DelegateAttr("gaming", "oled_pixel_shift")
    _pending_launcher_game = DelegateAttr("gaming", "pending_launcher_game")
    _perf_overlay = DelegateAttr("gaming", "perf_overlay")
    _perf_overlay_enabled = DelegateAttr("gaming", "perf_overlay_enabled")
    _gamer_isolated = DelegateAttr("gaming", "gamer_isolated")
    _last_batteries = DelegateAttr("gaming", "last_batteries")
    _active_vram_alert = DelegateAttr("gaming", "active_vram_alert")
    _pending_phase_toast = DelegateAttr("gaming", "pending_phase_toast")
    _game_bar_widget = DelegateAttr("gaming", "game_bar_widget")
    _vram_alert_widget = DelegateAttr("gaming", "vram_alert_widget")
    _pixel_shift_timer = DelegateAttr("gaming", "pixel_shift_timer")
    _vram_alert_timer = DelegateAttr("gaming", "vram_alert_timer")
    _launcher_close_timer = DelegateAttr("gaming", "launcher_close_timer")
    _toast_phase_timer = DelegateAttr("gaming", "toast_phase_timer")

    # Atributos, timers e hilos delegados 1:1 a ContextualActionsController (compatibilidad Facade)
    _contextual_mode = DelegateAttr("contextual", "contextual_mode")
    _contextual_suggestions = DelegateAttr("contextual", "contextual_suggestions")
    _current_context = DelegateAttr("contextual", "current_context")
    _last_own_screenshot_mono = DelegateAttr("contextual", "last_own_screenshot_mono")
    _last_screenshot_toast_mono = DelegateAttr("contextual", "last_screenshot_toast_mono")
    _pending_ext_screenshot = DelegateAttr("contextual", "pending_ext_screenshot")
    _screenshot_editor = DelegateAttr("contextual", "screenshot_editor")
    _active_download = DelegateAttr("contextual", "active_download")
    _discord_joined_for_game = DelegateAttr("contextual", "discord_joined_for_game")
    _discord_hud_over_paused_game = DelegateAttr("contextual", "discord_hud_over_paused_game")
    _discord_game_pending_name = DelegateAttr("contextual", "discord_game_pending_name")
    _toast_title = DelegateAttr("contextual", "toast_title")
    _toast_subtitle = DelegateAttr("contextual", "toast_subtitle")
    _toast_category = DelegateAttr("contextual", "toast_category")
    _toast_badge = DelegateAttr("contextual", "toast_badge")
    _toast_actions = DelegateAttr("contextual", "toast_actions")
    _toast_hovered_idx = DelegateAttr("contextual", "toast_hovered_idx")
    _toast_paused_remaining_ms = DelegateAttr("contextual", "toast_paused_remaining_ms")
    _toast_hover_paused = DelegateAttr("contextual", "toast_hover_paused")
    _toast_started_mono = DelegateAttr("contextual", "toast_started_mono")
    _toast_duration_ms = DelegateAttr("contextual", "toast_duration_ms")
    _toast_timer = DelegateAttr("contextual", "toast_timer")
    _toast_banner_timer = DelegateAttr("contextual", "toast_banner_timer")
    _ext_screenshot_timer = DelegateAttr("contextual", "ext_screenshot_timer")
    _discord_game_hide_timer = DelegateAttr("contextual", "discord_game_hide_timer")
    _bg_cancel_event = DelegateAttr("contextual", "bg_cancel_event")
    _bg_threads = DelegateAttr("contextual", "bg_threads")

    # Atributos delegados 1:1 a OtpController (compatibilidad Facade)
    _otp_reader_enabled = DelegateAttr("otp", "otp_reader_enabled")
    _otp_allow_any_app = DelegateAttr("otp", "otp_allow_any_app")
    _otp_paste_hotkey = DelegateAttr("otp", "otp_paste_hotkey")
    _otp_paste_hotkey_registered = DelegateAttr("otp", "otp_paste_hotkey_registered")
    _last_external_hwnd = DelegateAttr("otp", "last_external_hwnd")

    # Atributos, animaciones y timer delegados 1:1 a MediaAuraController (compatibilidad Facade)
    _dynamic_accent = DelegateAttr("media_aura", "dynamic_accent")
    _show_lyrics = DelegateAttr("media_aura", "show_lyrics")
    _audio_reactive_waves = DelegateAttr("media_aura", "audio_reactive_waves")
    _music_aura_intensity = DelegateAttr("media_aura", "music_aura_intensity")
    _aura_strength = DelegateAttr("media_aura", "aura_strength")
    _aura_mix_anim = DelegateAttr("media_aura", "aura_mix_anim")
    _oled_mix = DelegateAttr("media_aura", "oled_mix")
    _oled_mix_anim = DelegateAttr("media_aura", "oled_mix_anim")
    _lyric_fade = DelegateAttr("media_aura", "lyric_fade")
    _lyric_fade_anim = DelegateAttr("media_aura", "lyric_fade_anim")
    _aura_from_p = DelegateAttr("media_aura", "aura_from_p")
    _aura_from_s = DelegateAttr("media_aura", "aura_from_s")
    _aura_from_t = DelegateAttr("media_aura", "aura_from_t")
    _aura_to_p = DelegateAttr("media_aura", "aura_to_p")
    _aura_to_s = DelegateAttr("media_aura", "aura_to_s")
    _aura_to_t = DelegateAttr("media_aura", "aura_to_t")
    _aura_wash = DelegateAttr("media_aura", "aura_wash")
    _aura_anim = DelegateAttr("media_aura", "aura_anim")
    _active_lyrics = DelegateAttr("media_aura", "active_lyrics")
    _active_plain_lyrics = DelegateAttr("media_aura", "active_plain_lyrics")
    _lyrics_cache_key = DelegateAttr("media_aura", "lyrics_cache_key")
    _lyrics_offset_ms = DelegateAttr("media_aura", "lyrics_offset_ms")
    _active_lyric_line = DelegateAttr("media_aura", "active_lyric_line")
    _anim_phase = DelegateAttr("media_aura", "anim_phase")
    _wave_level = DelegateAttr("media_aura", "wave_level")
    _audio_peak = DelegateAttr("media_aura", "audio_peak")
    _audio_bands = DelegateAttr("media_aura", "audio_bands")
    _audio_beat = DelegateAttr("media_aura", "audio_beat")
    _aura_bass = DelegateAttr("media_aura", "aura_bass")
    _aura_mid = DelegateAttr("media_aura", "aura_mid")
    _aura_high = DelegateAttr("media_aura", "aura_high")
    _aura_drift_phase = DelegateAttr("media_aura", "aura_drift_phase")
    _orb_spin_angle = DelegateAttr("media_aura", "orb_spin_angle")
    _orb_spin_vel = DelegateAttr("media_aura", "orb_spin_vel")
    _orb_spin_last_mono = DelegateAttr("media_aura", "orb_spin_last_mono")
    _last_media_source = DelegateAttr("media_aura", "last_media_source")
    _compact_pulse_timer = DelegateAttr("media_aura", "compact_pulse_timer")

    # Atributos, animaciones y timer delegados 1:1 a MorphRenderer (compatibilidad Facade)
    _current_rect = DelegateAttr("renderer", "current_rect")
    _last_painted_rect = DelegateAttr("renderer", "last_painted_rect")
    _start_rect = DelegateAttr("renderer", "start_rect")
    _target_rect = DelegateAttr("renderer", "target_rect")
    _collapse_snapshot = DelegateAttr("renderer", "collapse_snapshot")
    _collapse_snapshot_rect = DelegateAttr("renderer", "collapse_snapshot_rect")
    _expand_snapshot = DelegateAttr("renderer", "expand_snapshot")
    _expand_snapshot_rect = DelegateAttr("renderer", "expand_snapshot_rect")
    _morph_kind = DelegateAttr("renderer", "morph_kind")
    _morph_progress = DelegateAttr("renderer", "morph_progress")
    _raw_morph_progress = DelegateAttr("renderer", "raw_morph_progress")
    _overlap_fade_started = DelegateAttr("renderer", "overlap_fade_started")
    _compact_resizing = DelegateAttr("renderer", "compact_resizing")
    _active_tab_fade_anim = DelegateAttr("renderer", "active_tab_fade_anim")
    _active_fade_target = DelegateAttr("renderer", "active_fade_target")
    _last_collapse_mono = DelegateAttr("renderer", "last_collapse_mono")
    _pre_fs_state = DelegateAttr("renderer", "pre_fs_state")
    _snow_effect = DelegateAttr("renderer", "snow_effect")
    _snow_flakes = DelegateAttr("renderer", "snow_flakes")
    _morph_anim = DelegateAttr("renderer", "morph_anim")
    _snow_timer = DelegateAttr("renderer", "snow_timer")

    # Atributos y servicio delegados 1:1 a AppLaunchController (compatibilidad Facade)
    _app_launch_animations = DelegateAttr("app_launch", "animations_enabled")
    _app_launch_return_style = DelegateAttr("app_launch", "return_style")
    _app_launch_event = DelegateAttr("app_launch", "active_event")
    _app_launch_progress = DelegateAttr("app_launch", "progress")
    app_launch_service = DelegateAttr("app_launch", "service")

    def __init__(self, storage: StorageManager, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.storage = storage
        self._shutdown_done = False
        self.gaming = GamingController(self)
        self.contextual = ContextualActionsController(self)
        self.otp = OtpController(self)
        self.media_aura = MediaAuraController(self)
        self.renderer = MorphRenderer(self)
        self.app_launch = AppLaunchController(self)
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
        self._theme_id = normalize_theme_id(str(storage.get_setting("theme_id", "album_aura")))
        self._show_home_diagnostics = bool(storage.get_setting("show_home_diagnostics", True))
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
        self._fullscreen_behavior = str(storage.get_setting("fullscreen_behavior", "micro"))
        self._x_offset = int(storage.get_setting("x_offset", 0))
        self._modules: dict[str, bool] = {
            "gemini": bool(storage.get_setting("module_gemini", True)),
            "pomodoro": bool(storage.get_setting("module_pomodoro", True)),
            "shelf": bool(storage.get_setting("module_shelf", True)),
            "weather": bool(storage.get_setting("module_weather", True)),
            "gaming_hub": bool(storage.get_setting("module_gaming_hub", True)),
            "monitors": bool(storage.get_setting("module_monitors", True)),
        }

        self._outgoing_drag_active = False
        self._drag_local_pos = QPointF(-1.0, -1.0)
        self._drop_burst_pos = QPointF(-1.0, -1.0)

        self._pinned_open = False
        self._suppress_auto_collapse = False
        self._drag_drop_in_progress = False
        self._drag_hover_visual = False
        self._ocr_capture_pending = False
        self._hotkey_guard = False
        self._current_tab_id = "home"
        self._clipboard_dirty = False
        self._last_listener_status: tuple[str, bool] = ("Escuchando notificaciones...", True)
        self._pending_todos_count = 0
        self._last_wheel_mono = 0.0

        # Estado visual compartido
        self._state = "compact"  # "compact" | "toast" | "expanded" | "quick_ask" | "orb" | "fullscreen_micro" | "game_bar" | "vram_alert"
        self._glass = LiquidGlassRenderer()
        self._outside_ticks = 0

        # Estado de reposo para atenuación OLED Care (sin animación de ojos/mascota)
        self._oled_idle_sleep: bool = False

        # Micro-pulso táctil (120 ms) al hacer clic en portada/reproductor
        self._click_pulse: float = 0.0
        self._click_pulse_anim = QPropertyAnimation(self, b"clickPulse", self)
        self._click_pulse_anim.setDuration(ANIM_CLICK_PULSE_MS)
        self._click_pulse_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._click_pulse_anim.setKeyValueAt(0.0, 0.0)
        self._click_pulse_anim.setKeyValueAt(0.35, 1.0)
        self._click_pulse_anim.setKeyValueAt(1.0, 0.0)

        # Transición suave de opacidad OLED en modo gaming
        self._opacity_anim = QPropertyAnimation(self, b"windowOpacity", self)
        self._opacity_anim.setDuration(260)
        self._opacity_anim.setEasingCurve(QEasingCurve.Type.OutCubic)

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

        # Glow al pasar cursor por la píldora compacta
        self._hover_glow_anim = QVariantAnimation(self)
        self._hover_glow_anim.setDuration(180)
        self._hover_glow_anim.valueChanged.connect(self._on_hover_glow_tick)

        # Estado dinámico compartido
        self._next_event_title: str = ""
        self._drag_active = False
        self._drag_start_x = 0
        self._drag_start_offset = 0

        # Servicios
        self.media = MediaService(self)
        self.lyrics = LyricsService(storage, self)
        self.weather = WeatherService(storage, self)
        self.clipboard = ClipboardService(storage, self)
        self.screenshot = ScreenshotService(self)
        self.pomodoro = PomodoroService(storage, self)
        self.gemini = GeminiService(storage, self)
        self.converter = SmartConverterService(storage, self)
        self.shelf_ocr = ShelfOcrService(self)
        self.notifications = NotificationService(storage, self)
        self._last_listener_status = (
            self.notifications.listener_status_text,
            self.notifications.listener_connected,
        )
        self.audio_meter = AudioMeterService()
        self.sys_monitor = SystemMonitorService(self)
        self.context_service = ContextService(
            own_hwnd_provider=lambda: int(self.winId()) if self.isVisible() else 0,
            state_provider=lambda: {
                "pomodoro_running": self.pomodoro.is_running,
                "pomodoro_enabled": self._modules.get("pomodoro", True),
                "media_playing": self.media.snapshot.is_playing,
                "can_suggest": not (
                    self._gamer_isolated
                    or self._gaming_mode_active
                    or self._paused_for_game
                    or self._state in ("expanded", "quick_ask", "game_bar", "vram_alert", "toast")
                ),
            },
            parent=self,
        )
        self.telemetry = ProcessTelemetry()
        self.updater = UpdaterService(self)
        self._updater_silent_check = True
        self.download_monitor = DownloadMonitorService(parent=self)
        self.game_library = GameLibraryScanner()

        # Módulos gaming integrados (0% CPU en reposo)
        self.game_tracker = GameTracker(parent=self)
        self.gamepad_monitor = GamepadMonitor(parent=self)
        self.gamepad_monitor.set_haptics_enabled(self._gamepad_haptics)
        self.vram_guard = VramGuard(parent=self)
        self.display_audio = DisplayAudioManager(parent=self)
        self.discord = DiscordService(storage, parent=self)
        self.otp_reader = OtpReader(parent=self)

        # Host interno recortado que anima dentro del HWND de tamaño máximo fijo (DWM sin resize)
        self._pill_clip_host = QWidget(self)
        self._pill_clip_host.setObjectName("PillClipHost")
        self._pill_clip_host.setAutoFillBackground(False)
        self._pill_clip_host.setStyleSheet("QWidget#PillClipHost { background: transparent; border: none; }")
        self._pill_clip_host.hide()

        # Timers
        self._hover_timer = QTimer(self)
        self._hover_timer.setSingleShot(True)
        self._hover_timer.setInterval(HOVER_OPEN_DELAY_MS)
        self._hover_timer.timeout.connect(self._on_hover_open_timeout)

        self._leave_watch_timer = QTimer(self)
        self._leave_watch_timer.setInterval(100)
        self._leave_watch_timer.timeout.connect(self._check_cursor_leave)

        self._minute_timer = QTimer(self)
        self._minute_timer.setSingleShot(True)
        self._minute_timer.timeout.connect(self._on_minute_tick)

        self._telemetry_timer = QTimer(self)
        self._telemetry_timer.setInterval(2000)
        self._telemetry_timer.timeout.connect(self._sample_telemetry)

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
        self.otp.init_reader_state()
        app_inst = QApplication.instance()
        if app_inst is not None:
            app_inst.applicationStateChanged.connect(self._on_application_state_changed)

        self._apply_theme_everywhere()
        self._position_window_for_state("compact", snap_rect=True)
        self._configure_system_monitor()
        self._schedule_next_minute_tick()
        self._update_pulse_rate()

        if self._modules["weather"]:
            QTimer.singleShot(350, self, self.weather.refresh)
        QTimer.singleShot(1800, self, self._trim_if_compact)

    # ── Helpers de Tema y Aura Selectiva ─────────────────────────────────────
    def _oled_gaming_theme(self) -> ThemeSpec:
        return make_oled_gaming_theme(self._theme)

    def _effective_theme(self) -> ThemeSpec:
        return self._oled_gaming_theme() if self._gaming_mode_active else self._theme

    def _pill_theme(self) -> ThemeSpec:
        """La píldora compacta siempre usa la estética de Aura del Álbum (excepto en modo juego OLED activo)."""
        if self._gaming_mode_active:
            return self._oled_gaming_theme()
        return get_theme("album_aura", dynamic_accent=self._dynamic_accent)

    def _aura_enabled(self) -> bool:
        return self._theme_id in ("album_aura", "oled_dynamic") and not self._gaming_mode_active

    def _window_theme_for(self, theme_id: str) -> ThemeSpec:
        if theme_id in ("album_aura", "oled_dynamic"):
            return get_theme(theme_id, dynamic_accent=self._dynamic_accent)
        return get_theme(theme_id)

    def _media_theme(self) -> ThemeSpec:
        if self._gaming_mode_active:
            return self._effective_theme()
        if self._aura_enabled():
            return get_theme(self._theme_id, dynamic_accent=self._dynamic_accent)
        return self._theme

    def _target_aura_strength(self) -> float:
        return self.media_aura.target_aura_strength()

    def _animate_aura_mix(self) -> None:
        self.media_aura.animate_aura_mix()

    def _on_aura_mix_tick(self, val: float) -> None:
        self.media_aura.on_aura_mix_tick(val)

    def _is_oled_music_compact(self) -> bool:
        return self.media_aura.is_oled_music_compact()

    def _animate_oled_mix(self) -> None:
        self.media_aura.animate_oled_mix()

    def _on_oled_mix_tick(self, val: float) -> None:
        self.media_aura.on_oled_mix_tick(val)

    def _on_lyric_fade_tick(self, val: float) -> None:
        self.media_aura.on_lyric_fade_tick(val)

    # ── Construcción Lazy de Hubs (Completo, Minimalista, Quick Ask) ─────────
    def _ensure_full_hub(self) -> QWidget:
        if self._hub_container is not None:
            return self._hub_container

        self._hub_container = QWidget(self._pill_clip_host)
        self._hub_container.hide()
        hub_lay = QVBoxLayout(self._hub_container)
        hub_lay.setContentsMargins(16, 12, 16, 14)
        hub_lay.setSpacing(10)

        nav_row = QHBoxLayout()
        nav_row.setSpacing(4)

        self.brand_dot = QFrame(self._hub_container)
        self.brand_dot.setFixedSize(0, 0)
        self.brand_dot.setVisible(False)

        self.nav_capsule = SlidingNavCapsule(self._hub_container)
        self.nav_capsule.installEventFilter(self)
        cap_lay = QHBoxLayout(self.nav_capsule)
        cap_lay.setContentsMargins(3, 3, 3, 3)
        cap_lay.setSpacing(2)

        self._nav_buttons.clear()
        tabs_meta = [
            ("home", "Inicio"),
            ("music", "Música"),
            ("todos", "Tareas"),
            ("weather", "Clima"),
            ("pomodoro", "Foco"),
            ("clipboard", "Clip"),
            ("gemini", "Gemini"),
            ("shelf", "Estante"),
        ]
        for tid, label in tabs_meta:
            btn = QPushButton(label, self.nav_capsule)
            btn.setObjectName("NavBtn")
            btn.setProperty("active", tid == self._current_tab_id)
            self._nav_buttons[tid] = btn
            cap_lay.addWidget(btn)
            if tid in self._modules:
                btn.setVisible(self._modules[tid])
            btn.clicked.connect(lambda _=False, t=tid: self.switch_tab(t))
        self.nav_capsule.set_active_button(self._nav_buttons.get(self._current_tab_id), animate=False)

        nav_row.addWidget(self.nav_capsule, 1)

        self.btn_minimal = QPushButton(self._hub_container)
        self.btn_minimal.setObjectName("GhostBtn")
        self.btn_minimal.setFixedSize(26, 26)
        self.btn_minimal.setToolTip("Cambiar a Interfaz Minimalista (Ctrl+Alt+V)")
        self.btn_minimal.clicked.connect(self.toggle_ui_mode)

        self.btn_orb = QPushButton(self._hub_container)
        self.btn_orb.setObjectName("GhostBtn")
        self.btn_orb.setFixedSize(26, 26)
        self.btn_orb.setToolTip("Modo Bolita (Ctrl+Alt+S)")
        self.btn_orb.clicked.connect(self.enter_orb_mode)

        self.btn_settings = QPushButton(self._hub_container)
        self.btn_settings.setObjectName("GhostBtn")
        self.btn_settings.setFixedSize(26, 26)
        self.btn_settings.setToolTip("Abrir Configuración (app aparte)")
        self.btn_settings.clicked.connect(lambda: self.open_settings_window(False))

        self.btn_notifs = QPushButton(self._hub_container)
        self.btn_notifs.setObjectName("GhostBtn")
        self.btn_notifs.setFixedSize(26, 26)
        self.btn_notifs.setToolTip("Notificaciones en tiempo real")
        self.btn_notifs.clicked.connect(lambda: self.switch_tab("notifications"))

        self.btn_pin = QPushButton(self._hub_container)
        self.btn_pin.setObjectName("GhostBtn")
        self.btn_pin.setFixedSize(26, 26)
        self.btn_pin.setToolTip("Fijar abierta (desactiva cierre al salir el cursor)")
        self.btn_pin.clicked.connect(self._toggle_pin_open)

        self.btn_gamer_return = QPushButton(self._hub_container)
        self.btn_gamer_return.setObjectName("GhostBtn")
        self.btn_gamer_return.setFixedSize(26, 26)
        self.btn_gamer_return.setToolTip("Volver a Modo Gamer")
        self.btn_gamer_return.clicked.connect(self._return_to_gamer_mode)

        self.btn_collapse = QPushButton(self._hub_container)
        self.btn_collapse.setObjectName("GhostBtn")
        self.btn_collapse.setFixedSize(26, 26)
        self.btn_collapse.setToolTip("Contraer isla")
        self.btn_collapse.clicked.connect(self.collapse)

        for b in (
            self.btn_gamer_return,
            self.btn_minimal,
            self.btn_orb,
            self.btn_settings,
            self.btn_notifs,
            self.btn_pin,
            self.btn_collapse,
        ):
            nav_row.addWidget(b)
        self.btn_gamer_return.setVisible(self._connected_controller_count > 0)
        hub_lay.addLayout(nav_row)

        self.stack = QStackedWidget(self._hub_container)
        self.home_tab = HomeTab(
            converter=self.converter,
            on_switch_tab=self.switch_tab,
            on_play_pause=self.media.toggle_play_pause,
            on_prev=self.media.prev_track,
            on_next=self.media.next_track,
            on_toggle_pomo=self.pomodoro.toggle_start_pause,
            on_snip_region=self.screenshot.capture_region,
            on_quick_ask_submit=self._ask_gemini_from_home,
            on_toast=self.show_toast,
            on_copy_recent_clip=self._copy_recent_clip,
            on_dismiss_recent_clip=self._dismiss_recent_clip,
            on_clip_to_shelf=self._send_recent_clip_to_shelf,
            on_focus_media_app=self.focus_media_app,
            parent=self.stack,
        )
        self.home_tab.set_modules_state(
            gemini=self._modules["gemini"],
            pomodoro=self._modules["pomodoro"],
            shelf=self._modules["shelf"],
            weather=self._modules["weather"],
        )
        self.home_tab.set_diagnostics_visible(self._show_home_diagnostics)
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
            on_focus_media_app=self.focus_media_app,
            parent=self.stack,
        )
        self.todos_tab = TodosTab(self.storage, on_changed=self._refresh_todos_widgets, parent=self.stack)
        self.pomodoro_tab = PomodoroTab(self.pomodoro, self.storage, parent=self.stack)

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
            "weather": self._make_weather_tab,
            "clipboard": self._make_clipboard_tab,
            "gemini": self._make_gemini_tab,
            "shelf": self._make_shelf_tab,
            "notifications": self._make_notifications_tab,
        }
        for tid in ("weather", "clipboard", "gemini", "shelf", "notifications"):
            ph = QWidget(self.stack)
            self._tab_indices[tid] = self.stack.addWidget(ph)

        hub_lay.addWidget(self.stack, 1)

        self._toast_banner = QLabel("", self._hub_container)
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
                if tid == "weather":
                    self.weather.search_results_ready.disconnect(tab.show_search_results)
                elif tid == "gemini":
                    self.gemini.response_ready.disconnect(tab.on_response)
                    self.gemini.stream_chunk.disconnect(tab.on_stream_chunk)
                    self.gemini.error_occurred.disconnect(tab.on_error)
                    self.gemini.model_changed.disconnect(tab._on_model_synced)
                elif tid == "shelf":
                    self.shelf_ocr.shelf_changed.disconnect(tab.refresh)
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
        self.btn_gamer_return = None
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
            pomodoro=self.pomodoro,
            on_play_pause=self.media.toggle_play_pause,
            on_prev=self.media.prev_track,
            on_next=self.media.next_track,
            on_seek=self.media.seek_ms,
            on_open_quick_gemini=self.open_gemini_quick,
            on_snip_region=self.screenshot.capture_region,
            on_open_settings=lambda: self.open_settings_window(False),
            on_open_full_tab=self._open_full_tab_from_minimal,
            on_toggle_ui_mode=self.toggle_ui_mode,
            on_enter_orb=self.enter_orb_mode,
            on_changed_todos=self._refresh_todos_widgets,
            shelf_ocr=self.shelf_ocr,
            on_drag_state=self._set_outgoing_drag_state,
            on_copy_recent_clip=self._copy_recent_clip,
            on_dismiss_recent_clip=self._dismiss_recent_clip,
            on_clip_to_shelf=self._send_recent_clip_to_shelf,
            on_focus_media_app=self.focus_media_app,
            on_toast=self.show_toast,
            parent=self._pill_clip_host,
        )
        self._minimal_hub.hide()
        self._minimal_hub.nav_capsule.installEventFilter(self)
        self._minimal_hub.set_modules_state(
            gemini=self._modules["gemini"],
            pomodoro=self._modules["pomodoro"],
            shelf=self._modules["shelf"],
            weather=self._modules["weather"],
        )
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
            gemini_enabled=self._modules["gemini"],
            on_open_settings=self._open_integrations_in_settings,
            parent=self._pill_clip_host,
        )
        self._quick_ask_widget.hide()
        self._quick_ask_widget.height_changed.connect(self._on_quick_ask_height_changed)
        self._quick_ask_widget.apply_theme(self._effective_theme(), self._font_scale)
        return self._quick_ask_widget

    def _ensure_game_bar_widget(self):
        return self.gaming.ensure_game_bar_widget()

    def _destroy_game_bar_widget(self) -> None:
        self.gaming.destroy_game_bar_widget()

    def _ensure_vram_alert_widget(self):
        return self.gaming.ensure_vram_alert_widget()

    def _destroy_vram_alert_widget(self) -> None:
        self.gaming.destroy_vram_alert_widget()

    def _destroy_quick_ask_widget(self, force: bool = False) -> None:
        qa = self._quick_ask_widget
        if qa is None or (not force and getattr(qa, "_is_loading", False)):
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
        for tid in ("weather", "clipboard", "gemini", "shelf", "notifications"):
            tab = self._tabs.get(tid)
            if tab is None:
                continue
            if tid == "gemini" and getattr(tab, "_loading_bubble", None) is not None:
                continue
            try:
                if tid == "weather":
                    self.weather.search_results_ready.disconnect(tab.show_search_results)
                elif tid == "gemini":
                    self.gemini.response_ready.disconnect(tab.on_response)
                    self.gemini.stream_chunk.disconnect(tab.on_stream_chunk)
                    self.gemini.error_occurred.disconnect(tab.on_error)
                    self.gemini.model_changed.disconnect(tab._on_model_synced)
                elif tid == "shelf":
                    self.shelf_ocr.shelf_changed.disconnect(tab.refresh)
            except (RuntimeError, TypeError):
                pass
            idx = self._tab_indices[tid]
            self.stack.removeWidget(tab)
            tab.hide()
            tab.setParent(None)
            tab.deleteLater()
            self.stack.insertWidget(idx, QWidget(self.stack))
            del self._tabs[tid]

    def _sync_full_hub_state(self) -> None:
        if self._hub_container is None:
            return
        self._apply_theme_everywhere()
        self._refresh_todos_widgets()
        self._on_clipboard_changed()
        self.home_tab.set_recent_clip(self._recent_clip, animate=False)
        snap = self.media.snapshot
        self.home_tab.update_position(snap.position_ms, snap.duration_ms)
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
        p_col, s_col = self._glass.aura_colors()
        self._minimal_hub.set_aura_colors(p_col, s_col)
        self._minimal_hub.apply_theme(mt, pinned=self._pinned_open, font_scale=self._font_scale)
        self._minimal_hub.update_media(self.media.snapshot, self.media.artwork, self._active_lyric_line, mt)
        self._minimal_hub.update_position(self.media.snapshot.position_ms, self.media.snapshot.duration_ms)
        if self.weather.current_weather:
            self._minimal_hub.update_weather(self.weather.current_weather, mt)
        self._minimal_hub.update_notifications_count(self.notifications.unread_count)
        self._minimal_hub.update_pomodoro(self.pomodoro.remaining_sec, self.pomodoro.is_running)
        self._minimal_hub.update_todos_summary()
        self._minimal_hub.refresh_shelf()
        self._minimal_hub.set_recent_clip(self._recent_clip, animate=False)

    def _active_hub_widget(self) -> Optional[QWidget]:
        if self._state == "quick_ask":
            return self._quick_ask_widget
        if self._state == "game_bar":
            return self._game_bar_widget
        if self._state == "vram_alert":
            return self._vram_alert_widget
        return self._minimal_hub if self._ui_mode == "minimal" else self._hub_container

    # ── Fábricas perezosas del Hub Completo ──────────────────────────────────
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
            on_drag_state=self._set_outgoing_drag_state,
            on_edit_image=self.open_screenshot_editor,
            on_preview_image=self.open_image_preview,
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
            on_toast=self.show_toast,
            on_drag_state=self._set_outgoing_drag_state,
        )
        self.shelf_ocr.shelf_changed.connect(tab.refresh)
        tab.refresh()
        return tab

    def _build_settings_window_kwargs(self) -> dict[str, Any]:
        return {
            "gemini": self.gemini,
            "current_theme_id": self._theme_id,
            "theme": self._theme,
            "font_scale": self._font_scale,
            "ui_mode": self._ui_mode,
            "font_scale_key": self._font_scale_key,
            "is_notch_mode": self._is_notch_mode,
            "hover_to_open": self._hover_to_open,
            "auto_close_on_leave": self._auto_close_on_leave,
            "glass_opacity": self._glass_opacity,
            "show_lyrics": self._show_lyrics,
            "snow_effect": self._snow_effect,
            "audio_reactive_waves": self._audio_reactive_waves,
            "fullscreen_behavior": self._fullscreen_behavior,
            "game_mode_action": self._game_mode_action,
            "clipboard_limits": self.clipboard.get_limits(),
            "modules_state": dict(self._modules),
            "on_theme_selected": self.set_theme,
            "on_ui_mode": self.set_ui_mode,
            "on_font_scale": self.set_font_scale,
            "on_notch_mode": self.set_notch_mode,
            "on_hover_mode": self.set_hover_to_open,
            "on_leave_close_mode": self.set_auto_close_on_leave,
            "on_glass_opacity": self.set_glass_opacity,
            "on_show_lyrics": self.set_show_lyrics,
            "on_snow_effect": self.set_snow_effect,
            "on_audio_waves": self.set_audio_reactive_waves,
            "on_fullscreen_behavior": self.set_fullscreen_behavior,
            "on_game_mode_action": self.set_game_mode_action,
            "on_clipboard_limits": self.set_clipboard_limits,
            "on_module_toggled": self.set_module_enabled,
            "on_toast": self.show_toast,
            "on_check_updates": lambda: self.check_for_updates(silent=False),
            "on_install_update": self.install_pending_update,
            "gamepad_haptics": self._gamepad_haptics,
            "on_gamepad_haptics": self.set_gamepad_haptics,
            "auto_close_launchers": self._auto_close_launchers,
            "on_auto_close_launchers": self.set_auto_close_launchers,
            "music_aura_intensity": self._music_aura_intensity,
            "on_music_aura_intensity": self.set_music_aura_intensity,
            "display_audio": self.display_audio,
            "on_apply_display_profile": self.switch_display_profile,
            "default_currency": self.converter.get_default_currency(),
            "on_default_currency": self.set_default_currency,
            "notif_listener_enabled": self.notifications.listener_enabled,
            "on_notif_listener_enabled": self.set_notif_listener_enabled,
            "otp_reader_enabled": self._otp_reader_enabled,
            "on_otp_reader_enabled": self.set_otp_reader_enabled,
            "otp_allow_any_app": self._otp_allow_any_app,
            "on_otp_allow_any_app": self.set_otp_allow_any_app,
            "on_recheck_notif_permission": self.notifications.recheck_listener,
            "on_test_otp_demo": self.test_otp_notification_demo,
            "otp_imap_config": self.get_otp_imap_config_summary(),
            "on_otp_imap_changed": self.configure_otp_imap,
            "on_otp_imap_cleared": self.clear_otp_imap_account,
            "on_otp_imap_test": self.test_otp_imap_connection,
            "otp_paste_hotkey": self._otp_paste_hotkey,
            "on_otp_paste_hotkey_changed": self.set_otp_paste_hotkey,
            "otp_diagnostic": self.otp_reader.get_diagnostic_snapshot(),
            "show_home_diagnostics": self._show_home_diagnostics,
            "on_show_home_diagnostics": self.set_show_home_diagnostics,
            "contextual_mode": self._contextual_mode,
            "on_contextual_mode": self.set_contextual_mode,
            "contextual_suggestions": self._contextual_suggestions,
            "on_contextual_suggestions": self.set_contextual_suggestions,
            "app_launch_animations": self._app_launch_animations,
            "on_app_launch_animations": self.set_app_launch_animations,
            "app_launch_return_style": self._app_launch_return_style,
            "on_app_launch_return_style": self.set_app_launch_return_style,
            "on_preview_app_launch": self.preview_app_launch,
            "discord_service": self.discord,
        }

    def open_settings_window(self, open_integrations: bool = False):
        """Abre la Configuración como ventana independiente estilo app aparte (0 MB al cerrarla)."""
        from app.ui.settings_window import SettingsWindow

        if self._settings_window is None:
            win = SettingsWindow(**self._build_settings_window_kwargs())
            win.closed.connect(self._on_settings_window_closed)
            self._settings_window = win
            m = self.telemetry.sample()
            win.update_process_metrics(m.pid, m.process_name, m.ram_mb, m.cpu_percent, m.private_mb)
            if self.updater.latest_info is not None:
                win.set_update_status(
                    f"Nueva versión disponible: v{self.updater.latest_info.version}",
                    has_update=True,
                )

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
        QTimer.singleShot(250, self, self._trim_if_compact)

    def _ask_gemini_from_home(self, prompt_text: str) -> None:
        self.switch_tab("gemini")
        tab = self._ensure_tab("gemini")
        tab.prefill_prompt(prompt_text)
        tab._send_prompt()

    def _open_integrations_in_settings(self) -> None:
        self.open_settings_window(open_integrations=True)

    def _make_notifications_tab(self) -> QWidget:
        from app.ui.notifications_tab import NotificationsTab

        tab = NotificationsTab(
            self.notifications,
            on_open_integrations=self._open_integrations_in_settings,
        )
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

        self.clipboard.history_changed.connect(self._on_clipboard_changed)
        self.clipboard.item_captured.connect(self._on_clipboard_item_captured)
        self.clipboard.recent_captured.connect(self._on_recent_clip_captured)

        self.screenshot.prepare_capture.connect(self._on_prepare_screenshot)
        self.screenshot.about_to_copy.connect(self.contextual._stamp_own_copy)
        self.screenshot.capture_finished.connect(self._on_screenshot_done)
        self.screenshot.capture_cancelled.connect(self._on_screenshot_cancelled)

        self.pomodoro.tick.connect(self._on_pomodoro_tick)
        self.pomodoro.session_completed.connect(self._on_pomodoro_completed)

        self.shelf_ocr.shelf_changed.connect(self._on_shelf_changed)

        self.notifications.notification_arrived.connect(self._on_realtime_notification)
        self.notifications.raw_toast_with_aumid.connect(self._on_raw_toast_for_otp)
        self.notifications.notifications_changed.connect(self._on_notifications_count_changed)
        self.notifications.listener_status_changed.connect(self._on_listener_status_changed)
        self.notifications.access_status_changed.connect(self.otp_reader.set_notification_permission)
        self.otp_reader.otp_detected.connect(self._on_otp_detected)
        self.otp_reader.otp_expired.connect(self._on_otp_expired)
        self.otp_reader.diagnostic_updated.connect(self._on_otp_diagnostic_updated)
        if self.otp_reader.imap_watcher is not None:
            self.otp_reader.imap_watcher.status_changed.connect(self._on_imap_status_changed)

        self.sys_monitor.fullscreen_changed.connect(self._on_fullscreen_changed)
        self.sys_monitor.heavy_game_changed.connect(self._on_heavy_game_changed)
        self.sys_monitor.game_process_exited.connect(self.gaming.on_game_process_exited)
        self.discord.voice_state_updated.connect(self.contextual.on_discord_voice_state_updated)
        self.context_service.context_changed.connect(self._on_context_changed)
        self.context_service.suggestion_ready.connect(self._on_contextual_suggestion)
        self.context_service.configure(self._contextual_mode, self._contextual_suggestions)
        self.context_service.start()
        self.app_launch.start()

        self.game_tracker.gaming_mode_changed.connect(self._on_gaming_mode_changed)
        self.gamepad_monitor.combo_triggered.connect(self.toggle_game_bar)
        self.gamepad_monitor.dpad_action.connect(self._on_dpad_action)
        self.gamepad_monitor.right_stick_scroll.connect(self._on_gamepad_right_stick)
        self.gamepad_monitor.batteries_updated.connect(self._on_batteries_updated)
        self.gamepad_monitor.controller_event.connect(self._on_controller_event)
        self.gamepad_monitor.bluetooth_device_changed.connect(self._on_bluetooth_device_changed)
        self.vram_guard.resource_alert.connect(self._on_resource_alert)
        self.vram_guard.metrics_updated.connect(self._on_vram_metrics_updated)
        self.display_audio.profile_switched.connect(self._on_display_profile_switched)
        self.display_audio.profiles_changed.connect(self._on_display_profiles_changed)

        self.updater.check_started.connect(self._on_updater_check_started)
        self.updater.update_available.connect(self._on_updater_available)
        self.updater.up_to_date.connect(self._on_updater_up_to_date)
        self.updater.check_failed.connect(self._on_updater_failed)
        self.updater.download_progress.connect(self._on_updater_progress)
        self.updater.download_ready.connect(self._on_updater_ready)
        self.updater.download_failed.connect(self._on_updater_failed)

        self.download_monitor.download_updated.connect(self._on_download_updated)
        self.download_monitor.file_downloaded.connect(self._on_file_downloaded)
        self.download_monitor.steam_download_completed.connect(self._on_steam_download_completed)
        self._zip_extract_done.connect(self._on_zip_extract_done)
        self.discord.action_finished.connect(self._on_discord_action_finished)

        self._refresh_oled_monitor_state()

        if self._modules.get("gaming_hub", True):
            self.game_tracker.start()
            self.gamepad_monitor.start()
            self.vram_guard.set_idle_watch(True)

        self._refresh_todos_widgets()
        self._on_clipboard_changed()
        self._sample_telemetry()
        if os.environ.get("AILAND_NO_AUTO_UPDATE") != "1":
            QTimer.singleShot(8000, self, lambda: self.check_for_updates(silent=True))

    def check_for_updates(self, silent: bool = False) -> None:
        if self._shutdown_done:
            return
        self._updater_silent_check = bool(silent)
        self.updater.check_for_updates(silent=silent)

    def install_pending_update(self) -> None:
        if self.updater.downloaded_path:
            ok, msg = self.updater.apply_update_and_restart(self.updater.downloaded_path)
            self.show_toast("Actualización", msg, duration_ms=3200, category="info")
            if ok:
                self.request_quit.emit()
            return
        if self.updater.latest_info is not None:
            self.updater.download_latest()

    def _on_updater_check_started(self) -> None:
        if self._settings_window is not None:
            self._settings_window.set_update_status(
                "Buscando actualizaciones en GitHub...",
                has_update=False,
                downloading=False,
            )

    def _on_updater_available(self, info_obj: object) -> None:
        info = info_obj if isinstance(info_obj, UpdateInfo) else None
        if info is None:
            return
        if self._settings_window is not None:
            self._settings_window.set_update_status(
                f"Disponible: Ailand v{info.version} ({info.asset_name})",
                has_update=True,
            )
        self.notifications.push_notification(
            "Actualización disponible",
            f"Ailand v{info.version}",
            "Lista para descargar desde Configuración → Sistema",
            category="info",
            trigger_toast=False,
        )
        self.show_toast(
            f"Nueva versión v{info.version}",
            "Abre Configuración → Sistema para actualizar",
            duration_ms=4200,
            category="info",
            badge_text="UPD",
        )

    def _on_updater_up_to_date(self, version: str) -> None:
        if self._settings_window is not None:
            self._settings_window.set_update_status(f"Tienes la última versión (v{version}).", has_update=False)
        if not self._updater_silent_check:
            self.show_toast("Ailand actualizado", f"Ya tienes v{version}", duration_ms=2600, category="info")

    def _on_updater_progress(self, pct: int) -> None:
        if self._settings_window is not None:
            self._settings_window.set_update_status(
                f"Descargando actualización... {pct}%",
                has_update=False,
                downloading=True,
                progress=pct,
            )

    def _on_updater_ready(self, path: str) -> None:
        ok, msg = self.updater.apply_update_and_restart(path)
        if self._settings_window is not None:
            self._settings_window.set_update_status(msg, has_update=not ok, downloading=False)
        self.show_toast("Actualización lista", msg, duration_ms=3400, category="info")
        if ok:
            self.request_quit.emit()

    def _on_updater_failed(self, err: str) -> None:
        if self._settings_window is not None:
            self._settings_window.set_update_status(f"Error: {err}", has_update=bool(self.updater.latest_info))
        if not self._updater_silent_check:
            self.show_toast("Error al actualizar", err, duration_ms=3000, category="info")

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
        return {
            "latest_clip_text": latest_txt,
            "latest_image_path": latest_img,
            "todos_summary": "\n".join(f"- {t}" for t in pending),
        }

    def _reset_transient_overlay_state(
        self,
        *,
        clear_toast_text: bool = True,
        stop_hover_and_leave: bool = False,
        reset_outside_ticks: bool = True,
    ) -> None:
        if stop_hover_and_leave:
            self._hover_timer.stop()
            self._leave_watch_timer.stop()
        self.app_launch.cancel(restore_compact=False)
        self._toast_timer.stop()
        self._toast_banner_timer.stop()
        self._vram_alert_timer.stop()
        self._stop_active_fade()
        self._compact_resizing = False
        self._collapse_snapshot = None
        self._collapse_snapshot_rect = QRectF()
        if clear_toast_text:
            self._toast_title = ""
            self._toast_subtitle = ""
        if reset_outside_ticks:
            self._outside_ticks = 0

    # ── Puentes de módulo para helpers re-exportados (monkeypatch-safe) ──────
    def _raise_topmost(self) -> None:
        _raise_topmost_noactivate(int(self.winId()))

    def _reveal_path(self, path: str) -> None:
        _reveal_in_explorer(path)

    def _extract_zip(self, zip_path: Path, cancel_event: Optional[threading.Event] = None) -> Optional[Path]:
        return _extract_zip_safely(zip_path, cancel_event=cancel_event)

    def _hide_toast_banner(self) -> None:
        self.contextual.hide_toast_banner()

    def open_gemini_quick(self) -> None:
        """Abre la píldora compacta Spotlight de consulta rápida (Ctrl+Alt+Espacio)."""
        if self._paused_for_game:
            return
        self._hotkey_guard = True
        self._reset_transient_overlay_state(clear_toast_text=True, reset_outside_ticks=True)

        qa = self._ensure_quick_ask_widget()
        qa.apply_theme(self._theme, self._font_scale)
        qa.prepare_for_open()
        if self._modules.get("gemini", True):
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
        self._raw_morph_progress = 0.0
        self._overlap_fade_started = False
        qa.setVisible(False)
        self._pill_clip_host.hide()
        self._capture_expand_snapshot(qa, target_pill)
        self._atomic_set_geometry(hwnd_rect, start_rect, start_rect, target_pill)

        self._update_snow_state()
        self._update_pulse_rate()
        self._morph_anim.setDuration(190)
        self._morph_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._morph_anim.start()
        self.activateWindow()
        QTimer.singleShot(210, self, self._focus_quick_ask)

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
        self._pill_clip_host.setGeometry(pill_rect.toAlignedRect())
        self._atomic_set_geometry(hwnd_rect, pill_rect, pill_rect, pill_rect)

    def _open_full_gemini_from_quick(self) -> None:
        if self._quick_ask_widget is not None:
            self._quick_ask_widget.setVisible(False)
        if self._ui_mode == "minimal":
            self.set_ui_mode("full")
        self.expand("gemini")
        QTimer.singleShot(ANIM_EXPAND_MS + 60, self, self._focus_gemini_prompt)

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

    def _send_text_to_gemini(self, prompt_text: str) -> None:
        if not self._modules.get("gemini", True):
            self.show_toast("Gemini desactivado", "Actívalo en Configuración → Módulos")
            return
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
        if self._shutdown_done:
            return
        if self._state in ("compact", "orb", "fullscreen_micro") and self._morph_anim.state() != QVariantAnimation.State.Running:
            self._destroy_quick_ask_widget()
            self._destroy_game_bar_widget()
            self._destroy_vram_alert_widget()
            self._release_idle_secondary_tabs()
            QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            self.telemetry.trim_memory()

    def _schedule_next_minute_tick(self) -> None:
        if self._paused_for_game:
            self._minute_timer.stop()
            return
        now = datetime.now()
        ms_left = max(1000, (60 - now.second) * 1000 - (now.microsecond // 1000) + 80)
        self._minute_timer.start(ms_left)

    def _on_minute_tick(self) -> None:
        if self._paused_for_game:
            return
        new_sleep = get_idle_seconds() >= IDLE_SLEEP_SEC
        if new_sleep != self._oled_idle_sleep:
            self._oled_idle_sleep = new_sleep
            self._sync_gaming_opacity()
        if self._minimal_hub is not None and self._minimal_hub.isVisible():
            self._minimal_hub.i_clock.setText(datetime.now().strftime("%H:%M"))
        if self._state == "compact" and not self._is_oled_music_compact():
            self.update()
        self._schedule_next_minute_tick()

    def _on_listener_status_changed(self, status: str, connected: bool = True) -> None:
        self._last_listener_status = (status, connected)
        notif_tab = self._tabs.get("notifications")
        if notif_tab is not None:
            notif_tab.set_listener_status(status, connected)

    def _on_realtime_notification(self, item: NotificationItem) -> None:
        if self._gamer_isolated or self._gaming_mode_active or self._paused_for_game:
            return
        notif_tab = self._tabs.get("notifications")
        if notif_tab is not None:
            notif_tab.refresh()
        if (
            _is_screenshot_system_notification(item)
            and (time.monotonic() - self._last_screenshot_toast_mono) < 6.0
        ):
            return
        if self._state == "toast" and (self._toast_category == "otp" or bool(self._toast_actions)):
            return
        if self._state not in ("orb", "fullscreen_micro") and not self._paused_for_game:
            badge = (item.source_app or "")[:10].upper()
            self.show_toast(
                item.title,
                item.body,
                duration_ms=3400,
                category=item.category or "info",
                badge_text=badge,
            )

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
        eff = self._effective_theme()
        idle_hex, active_hex = self._expanded_chrome_icon_colors()
        count = self.notifications.unread_count if unread is None else unread
        col = eff.warning if count > 0 else (
            active_hex if self._current_tab_id == "notifications" else idle_hex
        )
        self.btn_notifs.setIcon(get_icon("bell", 15, col))
        self.btn_notifs.setToolTip(
            f"Notificaciones ({count} sin leer)" if count > 0 else "Notificaciones en tiempo real"
        )

    def _update_settings_icon(self) -> None:
        if self._hub_container is None:
            return
        idle_hex, active_hex = self._expanded_chrome_icon_colors()
        col = active_hex if self._current_tab_id == "settings" else idle_hex
        self.btn_settings.setIcon(get_icon("gear", 15, col))

    # ── Handlers de Servicios y Aura del Álbum (delegados a MediaAuraController) ─
    def _on_track_changed(self, title: str, artist: str, dur_sec: int, local_path: str) -> None:
        self.media_aura.on_track_changed(title, artist, dur_sec, local_path)

    def _on_lyrics_ready(
        self, cache_key: str, lines: list, plain_lyrics: str, offset_ms: int, source_label: str
    ) -> None:
        self.media_aura.on_lyrics_ready(cache_key, lines, plain_lyrics, offset_ms, source_label)

    def _adjust_lyrics_offset(self, delta_ms: int) -> None:
        self.media_aura.adjust_lyrics_offset(delta_ms)

    def _import_lrc_for_current(self, path: str) -> None:
        self.media_aura.import_lrc_for_current(path)

    def _sync_active_lyric_line(self, pos_ms: int) -> None:
        self.media_aura.sync_active_lyric_line(pos_ms)

    def _update_album_aura_from_art(self, art) -> None:
        self.media_aura.update_album_aura_from_art(art)

    def _on_aura_tick(self, val: float) -> None:
        self.media_aura.on_aura_tick(val)

    def _on_hover_glow_tick(self, val: float) -> None:
        self._glass.set_hover_glow(float(val))
        self.update()

    def _on_media_state(self, snap: MediaSnapshot) -> None:
        self.media_aura.on_media_state(snap)

    def _on_media_art(self, art) -> None:
        self.media_aura.on_media_art(art)

    def _on_media_position(self, pos_ms: int, dur_ms: int) -> None:
        self.media_aura.on_media_position(pos_ms, dur_ms)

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

    def _refresh_todos_widgets(self) -> None:
        done, total = self.storage.todo_counts()
        pending = max(0, total - done)
        prev_pending = self._pending_todos_count
        self._pending_todos_count = pending
        top_titles = [t["title"] for t in self.storage.list_todos("pending")[:2]]
        if self._hub_container is not None:
            self.home_tab.update_todos_summary(pending, done, top_titles)
            self.pomodoro_tab.refresh_tasks()
        if self._minimal_hub is not None:
            self._minimal_hub.update_todos_summary()
            self._minimal_hub.refresh_todos()
        if self._state == "compact" and (pending != prev_pending or True):
            self._refresh_compact_geometry()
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
            self._refresh_compact_geometry()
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
        self.contextual.maybe_queue_external_screenshot(item)

    def _show_pending_ext_screenshot_toast(self) -> None:
        self.contextual.show_pending_ext_screenshot_toast()

    def _add_file_to_shelf_with_toast(self, path: str) -> None:
        self.contextual.add_file_to_shelf_with_toast(path)

    def open_image_preview(self, image_path: str) -> None:
        self.contextual.open_image_preview(image_path)

    def open_screenshot_editor(self, image_path: str, image=None) -> None:
        self.contextual.open_screenshot_editor(image_path, image=image)

    def _on_editor_image_saved(self, path: str, _img) -> None:
        self.contextual.on_editor_image_saved(path, _img)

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
        self.contextual.on_prepare_screenshot()

    def _on_screenshot_done(self, path: str, _img) -> None:
        self.contextual.on_screenshot_done(path, _img)

    def _on_screenshot_cancelled(self) -> None:
        self.contextual.on_screenshot_cancelled()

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
            self._refresh_compact_geometry()
            self.update()

    def _on_pomodoro_completed(self, completed_mode: str, sessions_today: int) -> None:
        title = "¡Enfoque completado!" if completed_mode == "focus" else "¡Descanso terminado!"
        self.show_toast(title, f"Sesiones completadas hoy: {sessions_today}")

    # ── Temas, Fuente, Nieve, Audio-Waves, Modos Completo/Minimal/Bolita ─────
    def set_theme(self, theme_id: str) -> None:
        canon = normalize_theme_id(theme_id)
        self._theme_id = canon
        self.storage.set_setting("theme_id", canon)
        self._theme = self._window_theme_for(canon)
        self._animate_oled_mix()
        self._sync_gaming_opacity()
        self._apply_theme_everywhere()
        self.update()

    def set_show_home_diagnostics(self, show: bool) -> None:
        self._show_home_diagnostics = bool(show)
        self.storage.set_setting("show_home_diagnostics", self._show_home_diagnostics)
        if self._hub_container is not None and self.home_tab is not None:
            self.home_tab.set_diagnostics_visible(self._show_home_diagnostics)

    def set_font_scale(self, scale_key: str) -> None:
        if scale_key not in FONT_SCALES:
            return
        self._font_scale_key = scale_key
        self._font_scale = FONT_SCALES[scale_key]
        self.storage.set_setting("font_scale_key", scale_key)
        self._apply_theme_everywhere()
        self._position_window_for_state(self._state, snap_rect=True)
        if self._state in ("expanded", "quick_ask", "game_bar", "vram_alert"):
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
            self._capture_collapse_snapshot(visible_w)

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

        if was_expanded:
            QTimer.singleShot(320, self, self._deferred_post_switch_cleanup)
        else:
            QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            QPixmapCache.clear()
            gc.collect()
        if not (target == "full" and was_expanded):
            self._apply_theme_everywhere()
        if self._settings_window is not None:
            self._settings_window.settings_tab.set_ui_mode_state(target)
        if was_expanded:
            hwnd_rect, target_pill = self._window_geometry_for_state("expanded")
            hub = self._active_hub_widget()
            if hub is not None:
                hub.setVisible(False)
            self._pill_clip_host.hide()
            self._capture_expand_snapshot(hub, target_pill)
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
            self._overlap_fade_started = False
            self._atomic_set_geometry(hwnd_rect, clamped_start, clamped_start, target_pill)
            self._start_morph(ANIM_MODE_SWITCH_MS, QEasingCurve.Type.OutCubic)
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
        self.renderer.enter_orb_mode()

    def exit_orb_mode(self) -> None:
        self.renderer.exit_orb_mode()

    def toggle_orb_mode(self) -> None:
        self.renderer.toggle_orb_mode()

    def set_snow_effect(self, enabled: bool) -> None:
        self.renderer.set_snow_effect(enabled)

    def _update_snow_state(self) -> None:
        self.renderer.update_snow_state()

    def _tick_snow(self) -> None:
        self.renderer.tick_snow()

    def set_audio_reactive_waves(self, enabled: bool) -> None:
        self.media_aura.set_audio_reactive_waves(enabled)

    def set_music_aura_intensity(self, pct: int) -> None:
        self.media_aura.set_music_aura_intensity(pct)

    def set_default_currency(self, code: str) -> None:
        clean = self.converter.set_default_currency(code)
        self.show_toast("Moneda predeterminada", clean, duration_ms=2200, category="info")

    # ── OTP / IMAP / DPAPI / Atajo global (delegados a OtpController) ─────────
    def _on_raw_toast_for_otp(self, aumid: str, app_name: str, title: str, body: str) -> None:
        self.otp.on_raw_toast_for_otp(aumid, app_name, title, body)

    def set_notif_listener_enabled(self, enabled: bool) -> None:
        self.otp.set_notif_listener_enabled(enabled)

    def set_otp_reader_enabled(self, enabled: bool) -> None:
        self.otp.set_otp_reader_enabled(enabled)

    def set_otp_allow_any_app(self, enabled: bool) -> None:
        self.otp.set_otp_allow_any_app(enabled)

    def test_otp_notification_demo(self) -> None:
        self.otp.test_otp_notification_demo()

    def get_otp_imap_config_summary(self) -> dict:
        return self.otp.get_otp_imap_config_summary()

    def _apply_stored_imap_config(self) -> None:
        self.otp.apply_stored_imap_config()

    def configure_otp_imap(self, cfg: dict) -> None:
        self.otp.configure_otp_imap(cfg)

    def clear_otp_imap_account(self) -> None:
        self.otp.clear_otp_imap_account()

    def test_otp_imap_connection(
        self,
        provider: str,
        host: str,
        port: int,
        email_addr: str,
        password: str,
    ) -> tuple[bool, str]:
        return self.otp.test_otp_imap_connection(provider, host, port, email_addr, password)

    def _own_hwnds(self) -> set[int]:
        return self.otp.own_hwnds()

    def _capture_external_foreground_hwnd(self) -> int:
        return self.otp.capture_external_foreground_hwnd()

    def register_otp_paste_hotkey(self, hwnd: Optional[int] = None) -> tuple[bool, str]:
        return self.otp.register_otp_paste_hotkey(hwnd)

    def unregister_otp_paste_hotkey(self, hwnd: Optional[int] = None) -> None:
        self.otp.unregister_otp_paste_hotkey(hwnd)

    def set_otp_paste_hotkey(self, spec: str) -> tuple[bool, str]:
        return self.otp.set_otp_paste_hotkey(spec)

    def paste_active_otp_by_hotkey(self) -> bool:
        return self.otp.paste_active_otp_by_hotkey()

    def _on_imap_status_changed(self, text: str, connected: bool) -> None:
        self.otp.on_imap_status_changed(text, connected)

    def _on_otp_diagnostic_updated(self, diag: dict) -> None:
        self.otp.on_otp_diagnostic_updated(diag)

    def apply_privacy_preferences(self, notif_enabled: bool, otp_enabled: bool) -> None:
        self.otp.apply_privacy_preferences(notif_enabled, otp_enabled)

    def set_gamepad_haptics(self, enabled: bool) -> None:
        self.gaming.set_gamepad_haptics(enabled)

    def set_auto_close_launchers(self, enabled: bool) -> None:
        self.gaming.set_auto_close_launchers(enabled)

    def set_fullscreen_behavior(self, mode: str) -> None:
        self._fullscreen_behavior = mode if mode in ("micro", "hide", "off") else "micro"
        self.storage.set_setting("fullscreen_behavior", self._fullscreen_behavior)
        self._configure_system_monitor()

    def set_game_mode_action(self, action: str) -> None:
        self.gaming.set_game_mode_action(action)

    def set_contextual_mode(self, enabled: bool) -> None:
        self.contextual.set_contextual_mode(enabled)

    def set_contextual_suggestions(self, enabled: bool) -> None:
        self.contextual.set_contextual_suggestions(enabled)

    def set_app_launch_animations(self, enabled: bool) -> None:
        self.app_launch.set_animations_enabled(enabled)

    def set_app_launch_return_style(self, style: str) -> None:
        self.app_launch.set_return_style(style)

    def preview_app_launch(self, preset: str = "discord") -> None:
        self.app_launch.preview(preset)

    def _on_context_changed(self, ctx: object) -> None:
        self.contextual.on_context_changed(ctx)

    def _on_contextual_suggestion(self, sugg: object) -> None:
        self.contextual.on_contextual_suggestion(sugg)

    def set_clipboard_limits(self, max_texts: int, max_images: int) -> None:
        applied_t, applied_i = self.clipboard.set_limits(max_texts, max_images)
        self.show_toast(
            "Límite del portapapeles",
            f"Máx. {applied_t} textos • {applied_i} fotos",
        )

    def set_module_enabled(self, module_id: str, enabled: bool) -> None:
        if module_id not in self._modules:
            return
        enabled = bool(enabled)
        self._modules[module_id] = enabled
        self.storage.set_setting(f"module_{module_id}", enabled)

        if module_id == "pomodoro" and not enabled and self.pomodoro.is_running:
            self.pomodoro.pause()
        elif module_id == "weather" and enabled and not self.weather.current_weather:
            self.weather.refresh()
        elif module_id == "gaming_hub":
            if enabled:
                self.game_tracker.start()
                self.gamepad_monitor.start()
                self.vram_guard.set_idle_watch(True)
            else:
                self.game_tracker.stop()
                self.gamepad_monitor.stop()
                self.vram_guard.stop()
                self._gamer_hub_mode = False
                if self._state in ("game_bar", "vram_alert"):
                    self.collapse()
        elif module_id == "monitors":
            if not enabled:
                self.display_audio.stop()

        if not enabled and self._hub_container is not None and module_id in self._tabs:
            tab = self._tabs.get(module_id)
            if tab is not None:
                try:
                    if module_id == "weather":
                        self.weather.search_results_ready.disconnect(tab.show_search_results)
                    elif module_id == "gemini":
                        self.gemini.response_ready.disconnect(tab.on_response)
                        self.gemini.stream_chunk.disconnect(tab.on_stream_chunk)
                        self.gemini.error_occurred.disconnect(tab.on_error)
                        self.gemini.model_changed.disconnect(tab._on_model_synced)
                    elif module_id == "shelf":
                        self.shelf_ocr.shelf_changed.disconnect(tab.refresh)
                except (RuntimeError, TypeError):
                    pass
                idx = self._tab_indices[module_id]
                self.stack.removeWidget(tab)
                tab.hide()
                tab.setParent(None)
                tab.deleteLater()
                self.stack.insertWidget(idx, QWidget(self.stack))
                del self._tabs[module_id]
            if self._current_tab_id == module_id:
                self.switch_tab("home", animate=False)

        if self._hub_container is not None:
            btn = self._nav_buttons.get(module_id)
            if btn is not None:
                btn.setVisible(enabled)
            if self.home_tab is not None:
                self.home_tab.set_modules_state(
                    gemini=self._modules["gemini"],
                    pomodoro=self._modules["pomodoro"],
                    shelf=self._modules["shelf"],
                    weather=self._modules["weather"],
                )
            self.nav_capsule.sync_to_active()

        if self._minimal_hub is not None:
            self._minimal_hub.set_modules_state(
                gemini=self._modules["gemini"],
                pomodoro=self._modules["pomodoro"],
                shelf=self._modules["shelf"],
                weather=self._modules["weather"],
            )
            self._minimal_hub.nav_capsule.sync_to_active()

        if self._quick_ask_widget is not None:
            self._quick_ask_widget.set_gemini_enabled(self._modules["gemini"])

        if self._state == "compact":
            self._refresh_compact_geometry()
        self.update()

    def _configure_system_monitor(self) -> None:
        own = int(self.winId()) if self.internalWinId() else 0
        self.sys_monitor.configure(
            own_hwnd=own,
            watch_fullscreen=(self._fullscreen_behavior != "off"),
            watch_games=(self._game_mode_action != "off"),
        )

    def _on_fullscreen_changed(self, is_fs: bool) -> None:
        self.renderer.on_fullscreen_changed(is_fs)

    def _on_download_updated(self, dl: object) -> None:
        self.contextual.on_download_updated(dl)

    def _on_file_downloaded(self, file_path: str) -> None:
        self.contextual.on_file_downloaded(file_path)

    def _on_zip_extract_done(self, zip_name: str, out_dir_str: str) -> None:
        self.contextual.on_zip_extract_done(zip_name, out_dir_str)

    def _on_steam_download_completed(self, appid: str, game_name: str) -> None:
        self.contextual.on_steam_download_completed(appid, game_name)

    @staticmethod
    def _launch_steam_appid(appid: str) -> None:
        ContextualActionsController.launch_steam_appid(appid)

    def _on_discord_action_finished(self, ok: bool, message: str, _state: object) -> None:
        self.contextual.on_discord_action_finished(ok, message, _state)

    def open_discord_voice_hud(self) -> None:
        self.contextual.open_discord_voice_hud()

    def _maybe_rehide_after_discord_hud(self) -> None:
        self.contextual.maybe_rehide_after_discord_hud()

    def _finalize_delayed_game_hide(self) -> None:
        self.gaming.finalize_delayed_game_hide()

    def _on_launch_game(self, entry: object) -> None:
        self.gaming.on_launch_game(entry)

    def _refresh_oled_monitor_state(self) -> None:
        self.gaming.refresh_oled_monitor_state()

    def _schedule_launcher_close(self, exe_name: str) -> None:
        self.gaming.schedule_launcher_close(exe_name)

    def _close_pending_launchers(self) -> None:
        self.gaming.close_pending_launchers()

    def _on_heavy_game_changed(self, active: bool, exe_name: str) -> None:
        self.gaming.on_heavy_game_changed(active, exe_name)

    def _maybe_prompt_discord_hangup(self, prev_game: str) -> bool:
        return self.contextual.maybe_prompt_discord_hangup(prev_game)

    def set_notch_mode(self, notch: bool) -> None:
        self._is_notch_mode = bool(notch)
        self.storage.set_setting("notch_mode", self._is_notch_mode)
        self._position_window_for_state(self._state, snap_rect=True)
        if self._state in ("expanded", "quick_ask", "game_bar", "vram_alert"):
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
        self.media_aura.set_show_lyrics(show_lyrics)

    def recenter_island(self) -> None:
        self._x_offset = 0
        self.storage.set_setting("x_offset", 0)
        self._position_window_for_state(self._state, snap_rect=True)
        self.update()

    def _active_brand_accent(self) -> str:
        if self._aura_enabled():
            return self._media_theme().accent
        return self._theme.accent

    def _expanded_chrome_icon_colors(self) -> tuple[str, str]:
        """Devuelve (idle_hex, active_hex) con alto contraste en barra superior expandida."""
        eff = self._effective_theme()
        if eff.is_dark:
            album_accent = (
                self._media_theme().accent
                if (self._aura_enabled() and self.media.snapshot.source != "none")
                else ""
            )
            idle_hex = (
                blend_high_contrast_icon_color("#EDF1F7", album_accent, mix=0.35, min_luma=0.78)
                if album_accent
                else "#E4E8F0"
            )
            active_hex = blend_high_contrast_icon_color(
                "#FFFFFF",
                self._active_brand_accent(),
                mix=0.78,
                min_luma=0.68,
            )
            return idle_hex, active_hex
        return "#363E4E", eff.accent

    def _refresh_top_bar_icons(self) -> None:
        if self._hub_container is None:
            return
        idle_hex, active_hex = self._expanded_chrome_icon_colors()
        self.btn_minimal.setIcon(get_icon("minimal", 15, idle_hex))
        self.btn_orb.setIcon(get_icon("orb", 15, idle_hex))
        self.btn_pin.setIcon(get_icon("pin", 15, active_hex if self._pinned_open else idle_hex))
        self.btn_collapse.setIcon(get_icon("collapse", 16, idle_hex))
        if getattr(self, "btn_gamer_return", None) is not None:
            self.btn_gamer_return.setIcon(get_icon("gamepad", 15, idle_hex))
            self.btn_gamer_return.setVisible(self._connected_controller_count > 0)
        self._update_settings_icon()
        self._update_bell_icon()

    def _refresh_nav_icons(self) -> None:
        if self._hub_container is None:
            return
        eff = self._effective_theme()
        fg_act = eff.text_primary
        fg_sec, _active_hex = self._expanded_chrome_icon_colors()
        for tid, btn in self._nav_buttons.items():
            is_act = tid == self._current_tab_id
            btn.setIcon(get_icon(_NAV_ICONS[tid], 13, fg_act if is_act else fg_sec))
        self.nav_capsule.set_indicator_style("pill" if eff.is_translucent else "dot")
        self.nav_capsule.set_colors(
            self._active_brand_accent(),
            is_dark=eff.is_dark,
            radius=11.0,
            dot_color="#FFFFFF" if eff.is_dark else "#141821",
        )
        self._refresh_top_bar_icons()

    def _apply_media_scope_theme(self) -> None:
        mt = self._media_theme()
        if self._hub_container is not None:
            self.home_tab.setStyleSheet("")
            self.music_tab.setStyleSheet("")
            p_col, s_col = self._glass.aura_colors()
            if self._aura_enabled():
                self.home_tab.set_aura_colors(p_col, s_col)
                self.music_tab.set_aura_colors(p_col, s_col)
            self.home_tab.apply_theme(mt)
            self.music_tab.apply_theme(mt)
            self.home_tab.update_media(
                self.media.snapshot, self.media.artwork, self._active_lyric_line, mt
            )
            self.home_tab.update_position(self.media.snapshot.position_ms, self.media.snapshot.duration_ms)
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
        eff = self._effective_theme()
        self.setStyleSheet(build_stylesheet(eff, self._font_scale))
        self.screenshot.set_accent_color(eff.accent)
        self._apply_media_scope_theme()

        if self._hub_container is not None:
            for tid, tab in self._tabs.items():
                if tid in ("home", "music"):
                    continue
                if tid == "settings":
                    tab.apply_theme(eff, self._theme_id)
                else:
                    tab.apply_theme(eff)

            self._refresh_nav_icons()

        if self._quick_ask_widget is not None:
            self._quick_ask_widget.apply_theme(eff, self._font_scale)
        if self._game_bar_widget is not None or self._vram_alert_widget is not None:
            oled_t = self._oled_gaming_theme()
            oled_qss = build_stylesheet(oled_t, self._font_scale)
            if self._game_bar_widget is not None:
                self._game_bar_widget.setStyleSheet(oled_qss)
                self._game_bar_widget.apply_theme(oled_t)
            if self._vram_alert_widget is not None:
                self._vram_alert_widget.setStyleSheet(oled_qss)
                self._vram_alert_widget.apply_theme(oled_t)
        if self._settings_window is not None:
            self._settings_window.apply_theme(eff, self._theme_id, self._font_scale)
        self.theme_changed.emit(eff)

    # ── Geometría Dinámica, Morph 60fps y Snapshots (delegados a MorphRenderer) ─
    def _screen_geometry(self) -> QRect:
        return self.renderer.screen_geometry()

    def _is_lyric_compact_active(self) -> bool:
        return self.renderer.is_lyric_compact_active()

    def _compact_pill_width(self) -> int:
        return self.renderer.compact_pill_width()

    def _stage_size(self) -> tuple[int, int]:
        return self.renderer.stage_size()

    def visible_pill_rect(self) -> QRectF:
        return self.renderer.visible_pill_rect()

    def _visible_global_rect(self) -> QRect:
        return self.renderer.visible_global_rect()

    def _prelayout_child_widget(self, widget: Optional[QWidget], target_pill: QRectF) -> None:
        self.renderer.prelayout_child_widget(widget, target_pill)

    def _position_child_widget(self, widget: Optional[QWidget], pill_rect: QRectF) -> None:
        self.renderer.position_child_widget(widget, pill_rect)

    def _sync_clip_host_during_morph(self) -> None:
        self.renderer.sync_clip_host_during_morph()

    def _deferred_post_switch_cleanup(self) -> None:
        QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        QPixmapCache.clear()
        gc.collect()

    def _capture_expand_snapshot(self, hub: Optional[QWidget], target_pill: QRectF) -> None:
        self.renderer.capture_expand_snapshot(hub, target_pill)

    def _capture_collapse_snapshot(self, visible_w: Optional[QWidget]) -> None:
        self.renderer.capture_collapse_snapshot(visible_w)

    def _hide_all_child_widgets(self) -> None:
        self.renderer.hide_all_child_widgets()

    def _start_morph(self, duration_ms: int, easing: QEasingCurve.Type) -> None:
        self.renderer.start_morph(duration_ms, easing)

    @Property(float)
    def morphProgress(self) -> float:
        r = getattr(self, "renderer", None)
        return r.morph_progress if r is not None else 1.0

    @morphProgress.setter
    def morphProgress(self, value: float) -> None:
        self._on_morph_tick(float(value))

    @Property(float)
    def clickPulse(self) -> float:
        return self._click_pulse

    @clickPulse.setter
    def clickPulse(self, value: float) -> None:
        self._click_pulse = max(0.0, min(1.0, float(value)))
        self.update()

    def _window_geometry_for_state(self, state: str) -> tuple[QRect, QRectF]:
        return self.renderer.window_geometry_for_state(state)

    def _atomic_set_geometry(
        self,
        hwnd_rect: QRect,
        current_rect: QRectF,
        start_rect: Optional[QRectF] = None,
        target_rect: Optional[QRectF] = None,
    ) -> None:
        self.renderer.atomic_set_geometry(hwnd_rect, current_rect, start_rect=start_rect, target_rect=target_rect)

    def _position_window_for_state(self, state: str, snap_rect: bool = True) -> None:
        self.renderer.position_window_for_state(state, snap_rect=snap_rect)

    def _refresh_compact_geometry(self) -> None:
        self.renderer.refresh_compact_geometry()

    def _stop_active_fade(self) -> None:
        self.renderer.stop_active_fade()

    def expand(self, tab_id: Optional[str] = None) -> None:
        self.renderer.expand(tab_id)

    def collapse(self) -> None:
        self.renderer.collapse()

    def show_toast(
        self,
        title: str,
        subtitle: str = "",
        duration_ms: int = 2800,
        category: str = "info",
        badge_text: str = "",
        actions: Optional[list[ToastAction]] = None,
        on_dismiss=None,
        force_over_launch: bool = False,
    ) -> None:
        self.contextual.show_toast(
            title,
            subtitle,
            duration_ms=duration_ms,
            category=category,
            badge_text=badge_text,
            actions=actions,
            on_dismiss=on_dismiss,
            force_over_launch=force_over_launch,
        )

    def _end_toast(self) -> None:
        self.contextual.end_toast()

    def _maybe_start_overlap_fade(self) -> None:
        self.renderer.maybe_start_overlap_fade()

    def _on_morph_tick(self, value: float) -> None:
        self.renderer.on_morph_tick(value)

    def _on_morph_finished(self) -> None:
        self.renderer.on_morph_finished()

    def _fade_in_widget(self, target: QWidget, duration_ms: int = ANIM_TAB_FADE_MS) -> None:
        self.renderer.fade_in_widget(target, duration_ms=duration_ms)

    def switch_tab(self, tab_id: str, animate: bool = True) -> None:
        if tab_id in self._modules and not self._modules[tab_id]:
            tab_id = "home"
        if self._ui_mode == "minimal" and self._minimal_hub is not None:
            sub = tab_id if tab_id in self._minimal_hub.visible_subtabs() else "home"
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
        QTimer.singleShot(0, self.nav_capsule, self.nav_capsule.sync_to_active)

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
        enabled_tabs = [t for t in _FULL_TABS_ORDER if self._modules.get(t, True)]
        if not enabled_tabs:
            enabled_tabs = ["home"]
        cur = self._current_tab_id if self._current_tab_id in enabled_tabs else enabled_tabs[0]
        idx = enabled_tabs.index(cur)
        nxt = enabled_tabs[(idx + delta) % len(enabled_tabs)]
        self.switch_tab(nxt, animate=True)

    def _toggle_pin_open(self) -> None:
        self._pinned_open = not self._pinned_open
        idle_hex, active_hex = self._expanded_chrome_icon_colors()
        pin_col = active_hex if self._pinned_open else idle_hex
        if self._hub_container is not None:
            self.btn_pin.setIcon(get_icon("pin", 15, pin_col))
        if self._minimal_hub is not None and hasattr(self._minimal_hub, "btn_pin"):
            self._minimal_hub.btn_pin.setIcon(get_icon("pin", 13, pin_col))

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
            and not self._gaming_mode_active
            and self._state == "compact"
            and (self._morph_anim.state() != QPropertyAnimation.State.Running or self._compact_resizing)
            and (time.monotonic() - self._last_collapse_mono) >= 0.15
            and self._visible_global_rect().adjusted(-8, -8, 8, 8).contains(QCursor.pos())
        ):
            self.expand()

    def _check_cursor_leave(self) -> None:
        if (
            self._state not in ("expanded", "quick_ask")
            or not self._auto_close_on_leave
            or self._pinned_open
            or self._suppress_auto_collapse
            or self._drag_drop_in_progress
            or self._morph_anim.state() == QPropertyAnimation.State.Running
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
        self.media_aura.update_pulse_rate()

    def _on_compact_pulse(self) -> None:
        self.media_aura.on_compact_pulse()

    # ── Gaming OLED, Game Bar y VRAM Guard (delegados a GamingController) ───
    def _animate_window_opacity(self, target_opacity: float) -> None:
        self.gaming.animate_window_opacity(target_opacity)

    def _sync_gaming_opacity(self) -> None:
        self.gaming.sync_gaming_opacity()

    def _on_oled_pixel_shift_tick(self) -> None:
        self.gaming.on_oled_pixel_shift_tick()

    def _on_gaming_mode_changed(self, active: bool, game_name: str) -> None:
        self.gaming.on_gaming_mode_changed(active, game_name)

    def _sync_gamer_isolation(self, force_trim: bool = False, defer_trim: bool = False) -> None:
        self.gaming.sync_gamer_isolation(force_trim=force_trim, defer_trim=defer_trim)

    def toggle_perf_overlay(self) -> None:
        self.gaming.toggle_perf_overlay()

    def _on_otp_detected(self, code: str, app_label: str, _target_hwnd: int = 0) -> None:
        self.otp.on_otp_detected(code, app_label, _target_hwnd)

    def _on_otp_expired(self) -> None:
        self.otp.on_otp_expired()

    def toggle_game_bar(self) -> None:
        self.gaming.toggle_game_bar()

    def open_game_bar(self, force_over_game: bool = False) -> None:
        self.gaming.open_game_bar(force_over_game=force_over_game)

    def collapse_game_bar(self) -> None:
        self.gaming.collapse_game_bar()

    def _on_batteries_updated(self, payload: dict) -> None:
        self.gaming.on_batteries_updated(payload)

    def _on_gamepad_right_stick(self, dx: float, dy: float) -> None:
        self.gaming.on_gamepad_right_stick(dx, dy)

    def _on_dpad_action(self, action: str) -> None:
        self.gaming.on_dpad_action(action)

    def switch_to_desktop_mode(self) -> None:
        self.gaming.switch_to_desktop_mode()

    def _return_to_gamer_mode(self) -> None:
        self.gaming.return_to_gamer_mode()

    def _update_gamer_return_visibility(self) -> None:
        self.gaming.update_gamer_return_visibility()

    def _on_controller_changed(self, label: str) -> None:
        self.gaming.on_controller_changed(label)

    def _fire_pending_phase_toast(self) -> None:
        self.gaming.fire_pending_phase_toast()

    def _on_controller_event(self, event_type: str, label: str, count: int) -> None:
        self.gaming.on_controller_event(event_type, label, count)

    def _on_bluetooth_device_changed(self, connected: bool, dev: dict) -> None:
        self.gaming.on_bluetooth_device_changed(connected, dev)

    def switch_display_profile(self, profile_key: str) -> None:
        self.gaming.switch_display_profile(profile_key)

    def switch_display_profile_slot(self, slot_idx: int) -> None:
        self.gaming.switch_display_profile_slot(slot_idx)

    def _quick_capture_display_profile(self) -> None:
        self.gaming.quick_capture_display_profile()

    def open_display_settings(self) -> None:
        self.gaming.open_display_settings()

    def _on_display_profiles_changed(self) -> None:
        self.gaming.on_display_profiles_changed()

    def toggle_monitor_hdr(self, target_id: Optional[int] = None) -> None:
        self.gaming.toggle_monitor_hdr(target_id)

    def _on_display_profile_switched(self, ok: bool, info: str) -> None:
        self.gaming.on_display_profile_switched(ok, info)

    def _on_vram_metrics_updated(self, metrics: dict) -> None:
        self.gaming.on_vram_metrics_updated(metrics)

    def _on_open_playnite(self) -> None:
        self.gaming.on_open_playnite()

    def _on_resource_alert(self, payload: dict) -> None:
        self.gaming.on_resource_alert(payload)

    def _close_alert_bottleneck_process(self) -> None:
        self.gaming.close_alert_bottleneck_process()

    def _dismiss_vram_alert(self) -> None:
        self.gaming.dismiss_vram_alert()

    def _trigger_click_pulse(self) -> None:
        self._click_pulse_anim.stop()
        self._click_pulse_anim.start()

    def focus_media_app(self) -> None:
        self.media_aura.focus_media_app()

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
        if event.key() == Qt.Key.Key_Escape and self._state in ("expanded", "quick_ask", "game_bar", "vram_alert"):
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

    def nativeEvent(self, eventType, message):
        if eventType in (b"windows_generic_MSG", b"windows_dispatcher_MSG"):
            try:
                msg = wintypes.MSG.from_address(int(message))
                if (
                    msg.message == 0x0021
                    and self._state == "toast"
                    and (self._toast_category == "otp" or bool(self._toast_actions))
                ):
                    # WM_MOUSEACTIVATE -> MA_NOACTIVATE (3): no robar foco al juego ni a la app OTP
                    return True, 3
            except Exception:
                pass
        return super().nativeEvent(eventType, message)

    def enterEvent(self, event) -> None:
        self._capture_external_foreground_hwnd()
        if self.contextual.pause_toast_on_enter():
            super().enterEvent(event)
            return
        if self._gaming_mode_active:
            super().enterEvent(event)
            return
        can_hover = self._state == "compact" and (
            self._morph_anim.state() != QPropertyAnimation.State.Running or self._compact_resizing
        )
        if can_hover:
            self._hover_glow_anim.stop()
            self._hover_glow_anim.setStartValue(0.0)
            self._hover_glow_anim.setEndValue(1.0)
            self._hover_glow_anim.start()
            if self._hover_to_open and (time.monotonic() - self._last_collapse_mono) >= 0.15:
                self._hover_timer.start()
        elif self._state == "orb" and self._morph_anim.state() != QPropertyAnimation.State.Running:
            self._hover_glow_anim.stop()
            self._hover_glow_anim.setStartValue(self._glass._hover_glow)
            self._hover_glow_anim.setEndValue(1.0)
            self._hover_glow_anim.start()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._hover_timer.stop()
        self.contextual.resume_toast_on_leave()
        if self._state in ("compact", "orb"):
            self._hover_glow_anim.stop()
            self._hover_glow_anim.setStartValue(self._glass._hover_glow)
            self._hover_glow_anim.setEndValue(0.0)
            self._hover_glow_anim.start()
        elif self._glass._hover_glow > 0.0:
            self._hover_glow_anim.stop()
            self._glass.set_hover_glow(0.0)
        super().leaveEvent(event)

    def _sync_minimal_drag_pos(self, window_pos: QPointF) -> None:
        if self._minimal_hub is not None and self._minimal_hub.isVisible():
            mapped = self._minimal_hub.shelf_page.mapFrom(self, window_pos.toPoint())
            self._minimal_hub.set_drag_pos(QPointF(mapped))

    def dragEnterEvent(self, event) -> None:
        if not self._modules.get("shelf", True) or self._outgoing_drag_active or event.source() is not None:
            event.ignore()
            return
        mime = event.mimeData()
        if mime.hasUrls() or mime.hasImage() or mime.hasText():
            self._drag_drop_in_progress = True
            self._drag_hover_visual = True
            self._drag_local_pos = QPointF(event.position())
            event.acceptProposedAction()
            if self._state in ("compact", "orb", "app_launch"):
                if self._state == "app_launch":
                    self.app_launch.cancel(restore_compact=False)
                if self._state in ("orb", "app_launch"):
                    self._state = "compact"
                self._refresh_compact_geometry()
                self._update_pulse_rate()
                self.update()
                QTimer.singleShot(120, self, self._open_shelf_on_drag)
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
        if not self._modules.get("shelf", True) or self._outgoing_drag_active or event.source() is not None:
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
                "Salir de Modo Bolita" if self._state == "orb" else "Modo Bolita (Ctrl+Alt+S)",
                self.toggle_orb_mode,
            )
            menu.addAction("Consulta rápida Gemini (Ctrl+Alt+Espacio)", self.open_gemini_quick)
            menu.addAction("Alternar HDR Monitores (Ctrl+Alt+Shift+H)", lambda: self.toggle_monitor_hdr(None))
            menu.addAction(
                "Cambiar a Completa" if self._ui_mode == "minimal" else "Cambiar a Minimalista",
                self.toggle_ui_mode,
            )
            menu.exec(event.globalPos())
            return
        super().contextMenuEvent(event)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.RightButton and self.contextual.handle_toast_right_click():
            return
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
            if self._state == "app_launch":
                if self.app_launch.is_discord_connecting:
                    self.discord.cancel_pending_actions()
                    self.app_launch.cancel(restore_compact=True)
                    return
                self.app_launch.cancel(restore_compact=True)
                self.expand()
                return
            if self._state == "toast" and self._toast_category == "otp" and self.otp_reader.has_active_otp:
                target_hwnd = self._capture_external_foreground_hwnd()
                if self.otp_reader.paste_active_otp(target_hwnd=target_hwnd):
                    self._toast_timer.stop()
                    self.collapse()
                return
            if self.contextual.handle_toast_action_click(event.position()):
                return
            if self._state in ("compact", "toast"):
                if self._state == "compact" and self._gamer_hub_mode:
                    self.open_game_bar()
                    return
                if self._state == "compact" and self.media.snapshot.source != "none":
                    cover_zone = QRectF(
                        self._current_rect.left(),
                        self._current_rect.top(),
                        42.0,
                        self._current_rect.height(),
                    )
                    if cover_zone.contains(event.position()):
                        self.focus_media_app()
                        return
                elif (
                    self._state == "compact"
                    and self.media.snapshot.source == "none"
                    and not (self._modules.get("pomodoro", True) and self.pomodoro.is_running)
                    and self._idle_left_zone_contains(event.position().x())
                ):
                    ctx_kind = self._current_context.kind if self._contextual_mode else "idle"
                    if ctx_kind in ("study", "coding") and self._modules.get("pomodoro", True):
                        self.expand("pomodoro")
                        return
                    if ctx_kind in ("creative", "writing") and self._modules.get("shelf", True):
                        self.expand("shelf")
                        return
                    if ctx_kind == "idle" and self._pending_todos_count > 0:
                        self.expand("todos")
                        return
                self.expand()
                return
        super().mousePressEvent(event)

    def _idle_left_zone_contains(self, x_pos: float) -> bool:
        from app.ui.compact_pill import compute_idle_left_zone_width

        ctx_lbl = self._current_context.label if self._contextual_mode else ""
        left_w = compute_idle_left_zone_width(
            context_label=ctx_lbl,
            font_scale=self._font_scale,
            gaming_mode=self._gaming_mode_active,
            pending_todos=self._pending_todos_count,
        )
        return x_pos <= self._current_rect.left() + 14.0 + left_w

    def mouseMoveEvent(self, event) -> None:
        if self._drag_active:
            dx = int(event.globalPosition().x()) - self._drag_start_x
            self._x_offset = self._drag_start_offset + dx
            self._position_window_for_state(self._state, snap_rect=True)
            return
        if self.contextual.handle_toast_hover_move(event.position()):
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if self._drag_active:
            self._drag_active = False
            self.storage.set_setting("x_offset", self._x_offset)
            self._refresh_oled_monitor_state()
            return
        super().mouseReleaseEvent(event)

    def _on_application_state_changed(self, app_state: Qt.ApplicationState) -> None:
        if app_state != Qt.ApplicationState.ApplicationInactive:
            return
        state = getattr(self, "_state", None)
        morph_anim = getattr(self, "_morph_anim", None)
        if (
            state in ("expanded", "quick_ask")
            and not self._pinned_open
            and not self._suppress_auto_collapse
            and not self._drag_drop_in_progress
            and (morph_anim is None or morph_anim.state() != QPropertyAnimation.State.Running)
        ):
            self.collapse()

    def _update_pill_region(self) -> None:
        if (
            self._morph_anim.state() != QPropertyAnimation.State.Running
            and not self._morph_kind
            and self._state != "app_launch"
            and self._current_rect == self._last_painted_rect
            and self._current_rect.width() > 0.0
        ):
            dirty = self._current_rect.toAlignedRect().adjusted(-20, -20, 20, 20).intersected(self.rect())
            if not dirty.isEmpty():
                self.update(dirty)
                return
        self.update()

    def eventFilter(self, obj, event) -> bool:
        state = getattr(self, "_state", None)
        if state is None:
            return False
        if event.type() == QEvent.Type.Wheel and state == "expanded":
            if getattr(obj, "objectName", lambda: "")() == "NavCapsule":
                dy = event.angleDelta().y() or event.angleDelta().x()
                if dy != 0:
                    now = time.monotonic()
                    if (now - self._last_wheel_mono) >= 0.10:
                        self._last_wheel_mono = now
                        self.step_tab(-1 if dy > 0 else 1)
                    return True
        morph_anim = getattr(self, "_morph_anim", None)
        if (
            state in ("expanded", "quick_ask")
            and not self._pinned_open
            and not self._suppress_auto_collapse
            and not self._drag_drop_in_progress
            and (morph_anim is None or morph_anim.state() != QPropertyAnimation.State.Running)
            and event.type() == QEvent.Type.ApplicationDeactivate
        ):
            self.collapse()
        return super().eventFilter(obj, event)

    def showEvent(self, event) -> None:
        super().showEvent(event)

    def hideEvent(self, event) -> None:
        super().hideEvent(event)

    def paintEvent(self, event) -> None:
        self.renderer.paint_event(event)

    def _paint_compact_contents(
        self,
        p: QPainter,
        draw_rect: QRectF,
        pill_theme: ThemeSpec,
        pomo_prog: float,
        wave_cols: tuple[QColor, QColor],
        shelf_cnt: int,
        opacity: float,
        r_val: float,
        toast_t: str = "",
        toast_s: str = "",
    ) -> None:
        self.renderer.paint_compact_contents(
            p, draw_rect, pill_theme, pomo_prog, wave_cols, shelf_cnt, opacity, r_val,
            toast_t=toast_t, toast_s=toast_s,
        )

    def _paint_collapse_snapshot_layer(self, p: QPainter, draw_rect: QRectF, opacity: float, r_val: float) -> None:
        self.renderer.paint_collapse_snapshot_layer(p, draw_rect, opacity, r_val)

    def _paint_expand_snapshot_layer(self, p: QPainter, draw_rect: QRectF, opacity: float, r_val: float) -> None:
        self.renderer.paint_expand_snapshot_layer(p, draw_rect, opacity, r_val)

    def _paint_special_morph_transition(
        self,
        p: QPainter,
        draw_rect: QRectF,
        pill_theme: ThemeSpec,
        pomo_prog: float,
        wave_cols: tuple[QColor, QColor],
        shelf_cnt: int,
        t_prog: float,
        r_pill: float,
        r_hub: float,
        r_orb: float,
    ) -> bool:
        return self.renderer.paint_special_morph_transition(
            p, draw_rect, pill_theme, pomo_prog, wave_cols, shelf_cnt, t_prog, r_pill, r_hub, r_orb
        )

    def _paint_surface(self, p: QPainter, surf_w: int, surf_h: int) -> None:
        self.renderer.paint_surface(p, surf_w, surf_h)

    def closeEvent(self, event) -> None:
        self.shutdown()
        super().closeEvent(event)

    def shutdown(self) -> None:
        if getattr(self, "_shutdown_done", False):
            return
        self._shutdown_done = True

        def _safe_call(name: str, fn: Callable[[], object]) -> None:
            try:
                fn()
            except Exception as exc:
                log.warning("Error durante apagado en '%s': %s", name, exc)

        app_inst = QApplication.instance()
        if app_inst is not None:
            _safe_call(
                "disconnect_app_state",
                lambda: app_inst.applicationStateChanged.disconnect(self._on_application_state_changed),
            )
            _safe_call("removeEventFilter", lambda: app_inst.removeEventFilter(self))
        self._collapse_snapshot = None
        self._expand_snapshot = None
        for timer in (
            self._hover_timer,
            self._minute_timer,
            self._leave_watch_timer,
            self._telemetry_timer,
            self._recent_clip_timer,
        ):
            _safe_call("stop_timer", timer.stop)
        for anim in (
            self._hover_glow_anim,
            self._drop_burst_anim,
            self._clip_pulse_anim,
            self._orb_pulse_anim,
            self._click_pulse_anim,
            self._opacity_anim,
        ):
            _safe_call("stop_anim", anim.stop)
        _safe_call("renderer.shutdown", self.renderer.shutdown)
        _safe_call("app_launch.shutdown", self.app_launch.shutdown)
        _safe_call("gaming.shutdown", self.gaming.shutdown)
        _safe_call("contextual.shutdown", self.contextual.shutdown)
        _safe_call("media_aura.shutdown", self.media_aura.shutdown)
        _safe_call("otp.shutdown", self.otp.shutdown)
        _safe_call("destroy_quick_ask", lambda: self._destroy_quick_ask_widget(force=True))
        _safe_call("destroy_full_hub", self._destroy_full_hub)
        _safe_call("destroy_minimal_hub", self._destroy_minimal_hub)
        _safe_call("otp_reader.shutdown", self.otp_reader.shutdown)
        _safe_call("shelf_ocr.clear_temporary", self.shelf_ocr.clear_temporary)
        if self._settings_window is not None:
            sw = self._settings_window
            self._settings_window = None
            _safe_call("settings_window.close", sw.close)
        _safe_call("discord.shutdown", self.discord.shutdown)
        _safe_call("context_service.stop", self.context_service.stop)
        _safe_call("pomodoro.shutdown", self.pomodoro.shutdown)
        _safe_call("clipboard.shutdown", self.clipboard.shutdown)
        _safe_call("screenshot.shutdown", self.screenshot.shutdown)
        _safe_call("weather.shutdown", self.weather.shutdown)
        _safe_call("lyrics.shutdown", self.lyrics.shutdown)
        _safe_call("converter.shutdown", self.converter.shutdown)
        _safe_call("gemini.shutdown", self.gemini.shutdown)
        _safe_call("updater.shutdown", self.updater.shutdown)
        _safe_call("game_tracker.stop", self.game_tracker.stop)
        _safe_call("gamepad_monitor.stop", self.gamepad_monitor.stop)
        _safe_call("vram_guard.stop", self.vram_guard.stop)
        _safe_call("display_audio.stop", self.display_audio.stop)
        _safe_call("sys_monitor.stop", self.sys_monitor.stop)
        _safe_call("download_monitor.stop", self.download_monitor.stop)
        _safe_call("audio_meter.shutdown", self.audio_meter.shutdown)
        _safe_call("notifications.shutdown", self.notifications.shutdown)
        _safe_call("media.shutdown", self.media.shutdown)
        _safe_call("storage.close", self.storage.close)
