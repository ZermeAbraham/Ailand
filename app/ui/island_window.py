"""Ventana principal Dynamic Island v3.0 (Modos Completo/Minimalista, Píldora Rápida, Bolita, Nieve y Audio-Reactivo)."""

from __future__ import annotations

import ctypes
import gc
import logging
import math
import os
import random
import shutil
import subprocess
import threading
import time
import zipfile
from ctypes import wintypes
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Optional

from PySide6.QtCore import (
    Property,
    QAbstractNativeEventFilter,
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
    ANIM_CLICK_PULSE_MS,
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
    COMPACT_IDLE_H,
    COMPACT_IDLE_W,
    COMPACT_PILL_H,
    COMPACT_PILL_LYRIC_H,
    COMPACT_PILL_MAX_W,
    COMPACT_PILL_MINI_W,
    COMPACT_PILL_MIN_W,
    DEFAULT_OTP_PASTE_HOTKEY,
    EXPANDED_HUB_H,
    EXPANDED_HUB_W,
    EXPANDED_HWND_H,
    EXPANDED_HWND_W,
    FLOAT_TOP_MARGIN,
    FULLSCREEN_MICRO_H,
    FULLSCREEN_MICRO_W,
    GAME_BAR_H,
    GAME_BAR_W,
    HOTKEY_ID_DISP_1,
    HOTKEY_ID_DISP_2,
    HOTKEY_ID_DISP_3,
    HOTKEY_ID_DISP_4,
    HOTKEY_ID_DISP_5,
    HOTKEY_ID_DISCORD_HUD,
    HOTKEY_ID_GEMINI_QUICK,
    HOTKEY_ID_HDR_TOGGLE,
    HOTKEY_ID_ORB_MODE,
    HOTKEY_ID_OTP_PASTE,
    HOTKEY_ID_PERF_OVERLAY,
    HOTKEY_ID_SCREENSHOT,
    HOTKEY_ID_UI_MODE,
    HOVER_OPEN_DELAY_MS,
    MINIMAL_HUB_H,
    MINIMAL_HUB_W,
    MINIMAL_HWND_H,
    MINIMAL_HWND_W,
    NOTCH_TOP_MARGIN,
    OLED_GAMING_OPACITY,
    OLED_PIXEL_SHIFT_MS,
    ORB_DIAMETER,
    QUICK_ASK_W,
    RECENT_CLIP_HOME_TTL_SEC,
    TOAST_PILL_H,
    parse_hotkey_spec,
    TOAST_PILL_W,
    VRAM_ALERT_DURATION_MS,
    VRAM_ALERT_H,
    VRAM_ALERT_W,
    WINDOW_SHADOW_MARGIN,
)
from app.glass import (
    AURA_ATTACK_BASS,
    AURA_ATTACK_HIGH,
    AURA_ATTACK_MID,
    AURA_DECAY_BASS,
    AURA_DECAY_HIGH,
    AURA_DECAY_MID,
    AURA_DRIFT_SPEED,
    DEFAULT_NECTAR_PRIMARY,
    DEFAULT_NECTAR_SECONDARY,
    DEFAULT_NECTAR_TERTIARY,
    AlbumAuraState,
    LiquidGlassRenderer,
    extract_album_palette_and_wash,
    lerp_color,
)
from app.icons import get_icon
from app.services.audio_meter_service import AudioMeterService
from app.services.clipboard_service import ClipboardService
from app.services.context_service import (
    IDLE_CONTEXT,
    ActivityContext,
    ContextService,
    ContextualSuggestion,
)
from app.services.converter_service import SmartConverterService
from app.services.discord_service import DiscordService, DiscordVoiceState
from app.services.download_monitor import DownloadMonitorService, DownloadProgress
from app.services.gemini_service import GeminiService
from app.services.lyrics_service import LyricLine, LyricsService, make_cache_key
from app.services.media_service import MediaService, MediaSnapshot
from app.services.notification_service import NotificationItem, NotificationService
from app.services.pomodoro_service import PomodoroService
from app.services.screenshot_service import ScreenshotService
from app.services.shelf_ocr_service import ShelfOcrService
from app.services.system_monitor import SystemMonitorService, prettify_game_name
from app.services.telemetry_service import ProcessTelemetry
from app.services.updater_service import UpdateInfo, UpdaterService
from app.services.weather_service import WeatherService
from app.services.win32_windows import (
    close_launchers_for_game,
    close_process_cleanly,
    focus_app_by_aumid,
    launch_or_focus_playnite,
)
from app.crypto import dpapi_decrypt_b64, dpapi_encrypt_b64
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
from app.ui.compact_pill import (
    ToastAction,
    compute_toast_action_rects,
    paint_compact_pill_content,
    paint_fullscreen_micro,
    paint_orb_content,
    resolve_compact_lyric_text,
)
from app.ui.home_tab import HomeTab
from app.ui.mascot import IDLE_SLEEP_SEC, get_idle_seconds
from app.ui.motion import (
    SlidingNavCapsule,
    lerp_rect_clamped,
    spring_expand,
    spring_game_open,
    spring_micro,
    spring_orb_bounce,
)
from app.ui.music_tab import MusicTab
from app.ui.perf_overlay import PerfOverlayWindow
from app.ui.pomodoro_tab import PomodoroTab
from app.ui.quick_ask_widget import QuickAskWidget
from app.ui.todos_tab import TodosTab
from modules.display_audio import (
    DisplayAudioManager,
    detect_screen_is_oled,
)
from modules.game_library import GameLibraryScanner, launch_game
from modules.game_tracker import GameTracker
from modules.gamepad_monitor import GamepadMonitor
from modules.otp_reader import (
    OTP_TTL_MS,
    OtpReader,
    is_imap_provider_available,
    test_imap_connection,
)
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
_HOTKEY_TO_DISPLAY_SLOT: dict[int, int] = {
    HOTKEY_ID_DISP_1: 0,
    HOTKEY_ID_DISP_2: 1,
    HOTKEY_ID_DISP_3: 2,
    HOTKEY_ID_DISP_4: 3,
    HOTKEY_ID_DISP_5: 4,
}
_PIXEL_SHIFT_OFFSETS: tuple[tuple[int, int], ...] = (
    (0, 0),
    (1, 0),
    (2, 1),
    (1, 2),
    (0, 1),
    (-1, 2),
    (-2, 1),
    (-1, 0),
)

_IMAGE_EXTS: frozenset[str] = frozenset({".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif"})
_ARCHIVE_EXTS: frozenset[str] = frozenset({".rar", ".7z", ".tar", ".gz"})
_INSTALLER_EXTS: frozenset[str] = frozenset({".exe", ".msi", ".msix"})
_MAX_ZIP_EXTRACT_FILES = 500
_MAX_ZIP_EXTRACT_BYTES = 512 * 1024 * 1024


_SCREENSHOT_NOTIF_MARKERS: tuple[str, ...] = (
    "snipping",
    "recortes",
    "screenclipping",
    "screen sketch",
    "captura guardada",
    "screenshot saved",
    "recorte copiado",
    "copied to clipboard",
)


def _raise_topmost_noactivate(hwnd: int) -> None:
    """Re-eleva la isla sobre overlays de Windows sin robar foco (HWND_TOPMOST | SWP_NOACTIVATE)."""
    if not hwnd:
        return
    try:
        ctypes.windll.user32.SetWindowPos(int(hwnd), -1, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0010)
    except Exception:
        pass


def _is_screenshot_system_notification(item: NotificationItem) -> bool:
    blob = f"{item.source_app} {item.title} {item.body}".lower()
    return any(marker in blob for marker in _SCREENSHOT_NOTIF_MARKERS)


def _extract_zip_safely(zip_path: Path, cancel_event: Optional[threading.Event] = None) -> Optional[Path]:
    """Extrae un archivo ZIP en una subcarpeta segura previniendo Zip Slip, zip-bombs y bloqueos UI."""
    if not zip_path.exists() or not zip_path.is_file():
        return None
    target_dir = zip_path.parent / zip_path.stem
    idx = 1
    while target_dir.exists() and any(target_dir.iterdir()):
        target_dir = zip_path.parent / f"{zip_path.stem}_{idx}"
        idx += 1
    target_dir.mkdir(parents=True, exist_ok=True)
    target_root = target_dir.resolve()

    try:
        with zipfile.ZipFile(zip_path, "r") as zf:
            infos = zf.infolist()
            if len(infos) > _MAX_ZIP_EXTRACT_FILES:
                log.warning("ZIP excede límite de archivos (%s)", len(infos))
                return None
            total_uncompressed = 0
            for info in infos:
                total_uncompressed += max(0, int(info.file_size))
                if total_uncompressed > _MAX_ZIP_EXTRACT_BYTES:
                    log.warning("ZIP excede límite de tamaño descomprimido")
                    return None
                dest = (target_root / info.filename).resolve()
                if dest != target_root and target_root not in dest.parents:
                    log.warning("ZIP rechazado por ruta insegura (Zip Slip): %s", info.filename)
                    return None
            for info in infos:
                if cancel_event is not None and cancel_event.is_set():
                    shutil.rmtree(target_dir, ignore_errors=True)
                    return None
                dest = (target_root / info.filename).resolve()
                if info.is_dir():
                    dest.mkdir(parents=True, exist_ok=True)
                    continue
                dest.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(info, "r") as src, open(dest, "wb") as dst:
                    while True:
                        if cancel_event is not None and cancel_event.is_set():
                            dst.close()
                            shutil.rmtree(target_dir, ignore_errors=True)
                            return None
                        chunk = src.read(65536)
                        if not chunk:
                            break
                        dst.write(chunk)
        return target_dir
    except Exception as exc:
        shutil.rmtree(target_dir, ignore_errors=True)
        log.warning("Error extrayendo ZIP (%s): %s", zip_path, exc)
        return None


def _reveal_in_explorer(file_path: str) -> None:
    try:
        norm = os.path.normpath(str(file_path))
        if os.path.isdir(norm):
            subprocess.Popen(["explorer.exe", norm])
        else:
            subprocess.Popen(["explorer.exe", f"/select,{norm}"])
    except Exception as exc:
        log.debug("No se pudo revelar en Explorador (%s): %s", file_path, exc)


class GlobalHotkeyFilter(QAbstractNativeEventFilter):
    """Captura WM_HOTKEY en Windows para Ailand y perfiles de monitores (Ctrl+Alt+Shift+1..5)."""

    def __init__(
        self,
        on_screenshot_hotkey,
        on_gemini_quick=None,
        on_toggle_ui_mode=None,
        on_toggle_orb=None,
        on_switch_display_profile=None,
        on_toggle_perf_overlay=None,
        on_toggle_hdr=None,
        on_power_resume=None,
        on_paste_otp=None,
        on_toggle_discord_hud=None,
    ) -> None:
        super().__init__()
        self._on_shot = on_screenshot_hotkey
        self._on_gemini_quick = on_gemini_quick
        self._on_toggle_ui_mode = on_toggle_ui_mode
        self._on_toggle_orb = on_toggle_orb
        self._on_switch_display_profile = on_switch_display_profile
        self._on_toggle_perf_overlay = on_toggle_perf_overlay
        self._on_toggle_hdr = on_toggle_hdr
        self._on_power_resume = on_power_resume
        self._on_paste_otp = on_paste_otp
        self._on_toggle_discord_hud = on_toggle_discord_hud

    def nativeEventFilter(self, eventType, message):
        if eventType in (b"windows_generic_MSG", b"windows_dispatcher_MSG"):
            msg = wintypes.MSG.from_address(int(message))
            if msg.message == 0x0218 and int(msg.wParam) in (7, 18):  # WM_POWERBROADCAST (Resume)
                if self._on_power_resume is not None:
                    QTimer.singleShot(250, self._on_power_resume)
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
                if msg.wParam == HOTKEY_ID_PERF_OVERLAY and self._on_toggle_perf_overlay is not None:
                    QTimer.singleShot(0, self._on_toggle_perf_overlay)
                    return True, 0
                if msg.wParam == HOTKEY_ID_HDR_TOGGLE and self._on_toggle_hdr is not None:
                    QTimer.singleShot(0, lambda: self._on_toggle_hdr(None))
                    return True, 0
                if msg.wParam == HOTKEY_ID_OTP_PASTE and self._on_paste_otp is not None:
                    QTimer.singleShot(0, self._on_paste_otp)
                    return True, 0
                if msg.wParam == HOTKEY_ID_DISCORD_HUD and self._on_toggle_discord_hud is not None:
                    QTimer.singleShot(0, self._on_toggle_discord_hud)
                    return True, 0
                slot_idx = _HOTKEY_TO_DISPLAY_SLOT.get(int(msg.wParam))
                if slot_idx is not None and self._on_switch_display_profile is not None:
                    QTimer.singleShot(0, lambda idx=slot_idx: self._on_switch_display_profile(idx))
                    return True, 0
        return False, 0


class IslandWindow(QWidget):
    """Dynamic Island flotante siempre visible arriba al centro con morph fluido 60fps."""

    request_quit = Signal()
    theme_changed = Signal(object)
    _zip_extract_done = Signal(str, str)

    def __init__(self, storage: StorageManager, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.storage = storage
        self._shutdown_done = False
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
        self._music_aura_intensity = max(0, min(100, int(storage.get_setting("music_aura_intensity", 35))))
        self._fullscreen_behavior = str(storage.get_setting("fullscreen_behavior", "micro"))
        self._game_mode_action = str(storage.get_setting("game_mode_action", "suspend_hide"))
        self._contextual_mode = bool(storage.get_setting("contextual_mode", True))
        self._contextual_suggestions = bool(storage.get_setting("contextual_suggestions", True))
        self._gamepad_haptics = bool(storage.get_setting("gamepad_haptics", True))
        self._auto_close_launchers = bool(storage.get_setting("auto_close_launchers", False))
        self._otp_reader_enabled = bool(storage.get_setting("otp_reader_enabled", False))
        self._otp_allow_any_app = bool(storage.get_setting("otp_allow_any_app", False))
        self._otp_paste_hotkey = str(
            storage.get_setting("otp_paste_hotkey", DEFAULT_OTP_PASTE_HOTKEY) or DEFAULT_OTP_PASTE_HOTKEY
        )
        self._otp_paste_hotkey_registered = False
        self._last_external_hwnd = 0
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
        self._compact_resizing = False
        self._current_tab_id = "home"
        self._clipboard_dirty = False
        self._last_listener_status: tuple[str, bool] = ("Escuchando notificaciones...", True)
        self._paused_for_game = False
        self._gaming_mode_active = False
        self._oled_care_active = False
        self._oled_monitor_name = ""
        self._gamer_hub_mode = False
        self._manual_desktop_override = False
        self._connected_controller_count = 0
        self._game_bar_over_paused_game = False
        self._active_game_name = ""
        self._auto_gamer_from_game = False
        self._game_session_started_mono = 0.0
        self._current_context: ActivityContext = IDLE_CONTEXT
        self._pending_todos_count = 0
        self._last_own_screenshot_mono = 0.0
        self._last_screenshot_toast_mono = 0.0
        self._pending_ext_screenshot: Optional[dict] = None
        self._ext_screenshot_timer = QTimer(self)
        self._ext_screenshot_timer.setSingleShot(True)
        self._ext_screenshot_timer.timeout.connect(self._show_pending_ext_screenshot_toast)
        self._bg_cancel_event = threading.Event()
        self._bg_threads: list[threading.Thread] = []
        self._discord_game_hide_timer = QTimer(self)
        self._discord_game_hide_timer.setSingleShot(True)
        self._discord_game_hide_timer.setInterval(10_000)
        self._discord_game_hide_timer.timeout.connect(self._finalize_delayed_game_hide)
        self._discord_joined_for_game = False
        self._discord_hud_over_paused_game = False
        self._discord_game_pending_name = ""
        self._screenshot_editor = None
        self._active_download: Optional[DownloadProgress] = None
        self._oled_pixel_shift_idx = 0
        self._oled_pixel_shift: tuple[int, int] = (0, 0)
        self._pre_fs_state: Optional[str] = None
        self._last_wheel_mono = 0.0

        # Estado visual del morph y fade solapado
        self._state = "compact"  # "compact" | "toast" | "expanded" | "quick_ask" | "orb" | "fullscreen_micro" | "game_bar" | "vram_alert"
        self._current_rect = QRectF()
        self._last_painted_rect = QRectF()
        self._start_rect = QRectF()
        self._target_rect = QRectF()
        self._collapse_snapshot: Optional[QPixmap] = None
        self._collapse_snapshot_rect = QRectF()
        self._expand_snapshot: Optional[QPixmap] = None
        self._expand_snapshot_rect = QRectF()
        self._morph_kind: str = ""
        self._morph_progress: float = 1.0
        self._raw_morph_progress: float = 1.0
        self._overlap_fade_started: bool = False
        self._glass = LiquidGlassRenderer()
        self._last_collapse_mono = 0.0
        self._outside_ticks = 0
        self._active_tab_fade_anim: Optional[QVariantAnimation] = None
        self._active_fade_target: Optional[QWidget] = None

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

        # Transición de colores de Aura del Álbum (base Nectar Wine oscuro)
        self._aura_from_p = QColor(DEFAULT_NECTAR_PRIMARY)
        self._aura_from_s = QColor(DEFAULT_NECTAR_SECONDARY)
        self._aura_from_t = QColor(DEFAULT_NECTAR_TERTIARY)
        self._aura_to_p = QColor(DEFAULT_NECTAR_PRIMARY)
        self._aura_to_s = QColor(DEFAULT_NECTAR_SECONDARY)
        self._aura_to_t = QColor(DEFAULT_NECTAR_TERTIARY)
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
        self._toast_category: str = "info"
        self._toast_badge: str = ""
        self._toast_actions: list[ToastAction] = []
        self._toast_hovered_idx: int = -1
        self._toast_paused_remaining_ms: int = 0
        self._toast_hover_paused: bool = False
        self._toast_started_mono: float = 0.0
        self._toast_duration_ms: int = 2800
        self._toast_banner_timer = QTimer(self)
        self._toast_banner_timer.setSingleShot(True)
        self._toast_banner_timer.timeout.connect(self._hide_toast_banner)
        self._next_event_title: str = ""
        self._anim_phase = 0.0
        self._wave_level = 0.0
        self._audio_peak = 0.0
        self._audio_bands: list[float] = [0.0] * 8
        self._audio_beat = 0.0
        self._aura_bass = 0.0
        self._aura_mid = 0.0
        self._aura_high = 0.0
        self._aura_drift_phase = 0.0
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
        self._pending_launcher_game = ""
        self._launcher_close_timer = QTimer(self)
        self._launcher_close_timer.setSingleShot(True)
        self._launcher_close_timer.setInterval(4500)
        self._launcher_close_timer.timeout.connect(self._close_pending_launchers)
        self._perf_overlay: Optional[PerfOverlayWindow] = None
        self._perf_overlay_enabled: bool = False
        self._gamer_isolated: bool = False
        self._last_batteries: dict = {}
        self._active_vram_alert: Optional[dict] = None

        # Host interno recortado que anima dentro del HWND de tamaño máximo fijo (DWM sin resize)
        self._pill_clip_host = QWidget(self)
        self._pill_clip_host.setObjectName("PillClipHost")
        self._pill_clip_host.setAutoFillBackground(False)
        self._pill_clip_host.setStyleSheet("QWidget#PillClipHost { background: transparent; border: none; }")
        self._pill_clip_host.hide()

        # Animación principal de morph sobre widget interno (OutCubic ~200 ms)
        self._morph_anim = QPropertyAnimation(self, b"morphProgress", self)
        self._morph_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._morph_anim.setStartValue(0.0)
        self._morph_anim.setEndValue(1.0)
        self._morph_anim.finished.connect(self._on_morph_finished)

        # Timers
        self._toast_timer = QTimer(self)
        self._toast_timer.setSingleShot(True)
        self._toast_timer.timeout.connect(self._end_toast)

        self._toast_phase_timer = QTimer(self)
        self._toast_phase_timer.setSingleShot(True)
        self._pending_phase_toast: Optional[tuple[str, str, int, str, str]] = None
        self._toast_phase_timer.timeout.connect(self._fire_pending_phase_toast)

        self._hover_timer = QTimer(self)
        self._hover_timer.setSingleShot(True)
        self._hover_timer.setInterval(HOVER_OPEN_DELAY_MS)
        self._hover_timer.timeout.connect(self._on_hover_open_timeout)

        self._leave_watch_timer = QTimer(self)
        self._leave_watch_timer.setInterval(100)
        self._leave_watch_timer.timeout.connect(self._check_cursor_leave)

        self._compact_pulse_timer = QTimer(self)
        self._compact_pulse_timer.setInterval(40)
        self._compact_pulse_timer.timeout.connect(self._on_compact_pulse)

        self._pixel_shift_timer = QTimer(self)
        self._pixel_shift_timer.setTimerType(Qt.TimerType.VeryCoarseTimer)
        self._pixel_shift_timer.setInterval(OLED_PIXEL_SHIFT_MS)
        self._pixel_shift_timer.timeout.connect(self._on_oled_pixel_shift_tick)

        self._vram_alert_timer = QTimer(self)
        self._vram_alert_timer.setSingleShot(True)
        self._vram_alert_timer.setInterval(VRAM_ALERT_DURATION_MS)
        self._vram_alert_timer.timeout.connect(self._dismiss_vram_alert)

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
        self._game_bar_widget = None
        self._vram_alert_widget = None
        self._settings_window = None
        self.home_tab = None
        self.music_tab = None
        self.todos_tab = None
        self.pomodoro_tab = None
        self.stack = None

        self._connect_services()
        self.otp_reader.set_allow_any_app(self._otp_allow_any_app)
        if self._otp_reader_enabled and not self.notifications.listener_enabled:
            self.notifications.set_listener_enabled(True)
        self.notifications.set_fast_poll(self._otp_reader_enabled)
        self.otp_reader.set_notification_permission(self.notifications.access_status_label)
        self._apply_stored_imap_config()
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
        if self._gaming_mode_active:
            return 0.0
        if self._state in ("compact", "toast", "orb") or self._aura_enabled():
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
        if self._gaming_mode_active:
            return False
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
        if self._game_bar_widget is not None:
            return self._game_bar_widget
        from app.ui.game_bar_widget import GamerHubWidget

        self._game_bar_widget = GamerHubWidget(
            on_select_profile=self.switch_display_profile,
            on_open_playnite=self._on_open_playnite,
            on_close=self.collapse_game_bar,
            on_play_pause=self.media.toggle_play_pause,
            on_prev=self.media.prev_track,
            on_next=self.media.next_track,
            on_volume_action=MediaService.system_volume,
            on_focus_media_app=self.focus_media_app,
            on_open_desktop_hub=self.switch_to_desktop_mode,
            on_launch_game=self._on_launch_game,
            on_toggle_perf_overlay=self.toggle_perf_overlay,
            on_toggle_hdr=self.toggle_monitor_hdr,
            on_quick_capture_profile=self._quick_capture_display_profile,
            on_open_display_settings=self.open_display_settings,
            parent=self._pill_clip_host,
        )
        self._game_bar_widget.hide()
        oled_t = self._oled_gaming_theme()
        self._game_bar_widget.setStyleSheet(build_stylesheet(oled_t, self._font_scale))
        self._game_bar_widget.apply_theme(oled_t)
        self._game_bar_widget.set_game_context(self._gaming_mode_active, self._active_game_name)
        self._game_bar_widget.set_perf_overlay_active(self._perf_overlay_enabled)
        self._game_bar_widget.set_games(self.game_library.get_top_games(limit=8))
        self._game_bar_widget.set_display_profiles(
            self.display_audio.list_profile_entries(),
            self.display_audio.detect_active_profile(),
        )
        self._game_bar_widget.set_hdr_monitors(self.display_audio.list_monitors_hdr())
        self._game_bar_widget.update_media(self.media.snapshot, self.media.artwork, oled_t)
        if self._last_batteries:
            self._game_bar_widget.update_batteries(self._last_batteries)
        return self._game_bar_widget

    def _destroy_game_bar_widget(self) -> None:
        gb = self._game_bar_widget
        if gb is None:
            return
        gb.hide()
        gb.setParent(None)
        gb.deleteLater()
        self._game_bar_widget = None

    def _ensure_vram_alert_widget(self):
        if self._vram_alert_widget is not None:
            return self._vram_alert_widget
        from app.ui.game_bar_widget import ResourceAlertWidget

        self._vram_alert_widget = ResourceAlertWidget(
            on_kill_process=self._close_alert_bottleneck_process,
            on_dismiss=self._dismiss_vram_alert,
            parent=self._pill_clip_host,
        )
        self._vram_alert_widget.hide()
        oled_t = self._oled_gaming_theme()
        self._vram_alert_widget.setStyleSheet(build_stylesheet(oled_t, self._font_scale))
        self._vram_alert_widget.apply_theme(oled_t)
        return self._vram_alert_widget

    def _destroy_vram_alert_widget(self) -> None:
        va = self._vram_alert_widget
        if va is None:
            return
        va.hide()
        va.setParent(None)
        va.deleteLater()
        self._vram_alert_widget = None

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
        self.context_service.context_changed.connect(self._on_context_changed)
        self.context_service.suggestion_ready.connect(self._on_contextual_suggestion)
        self.context_service.configure(self._contextual_mode, self._contextual_suggestions)
        self.context_service.start()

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

    def _hide_toast_banner(self) -> None:
        if self._hub_container is not None and hasattr(self, "_toast_banner"):
            self._toast_banner.setVisible(False)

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
        self._aura_from_t = QColor(self._aura_to_t)
        self._aura_to_p = aura.primary
        self._aura_to_s = aura.secondary
        self._aura_to_t = QColor(aura.tertiary) if aura.tertiary is not None else QColor(aura.secondary)
        self._aura_wash = aura.wash_pixmap
        self._dynamic_accent = aura.accent_hex

        self._aura_anim.stop()
        self._aura_anim.start()

        if self._minimal_hub is not None and self._aura_enabled():
            self._minimal_hub.set_aura_colors(self._aura_to_p, self._aura_to_s)
        if self._hub_container is not None and self._aura_enabled():
            self.home_tab.set_aura_colors(self._aura_to_p, self._aura_to_s)
            self.music_tab.set_aura_colors(self._aura_to_p, self._aura_to_s)
        if self._aura_enabled():
            self._theme = self._window_theme_for(self._theme_id)
            self._apply_theme_everywhere()
            self.update()
        elif self._state in ("compact", "toast", "orb"):
            self.update()

    def _on_aura_tick(self, val: float) -> None:
        t = float(val)
        p_col = lerp_color(self._aura_from_p, self._aura_to_p, t)
        s_col = lerp_color(self._aura_from_s, self._aura_to_s, t)
        t_col = lerp_color(self._aura_from_t, self._aura_to_t, t)
        self._glass.set_album_aura(p_col, s_col, self._aura_wash, tertiary=t_col)
        if self._minimal_hub is not None and self._aura_enabled():
            self._minimal_hub.set_aura_colors(p_col, s_col)
        if self._hub_container is not None and self._aura_enabled():
            self.home_tab.set_aura_colors(p_col, s_col)
            self.music_tab.set_aura_colors(p_col, s_col)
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
        if self._game_bar_widget is not None:
            self._game_bar_widget.update_media(snap, self.media.artwork, self._oled_gaming_theme())
        if snap.source != self._last_media_source:
            prev_src = self._last_media_source
            self._last_media_source = snap.source
            if snap.source == "none" and prev_src != "none":
                self._update_album_aura_from_art(None)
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
        if self._game_bar_widget is not None:
            self._game_bar_widget.update_media(snap, art, self._oled_gaming_theme())
        if self._state == "compact":
            self._refresh_compact_geometry()
            self.update()
        elif self._state == "orb":
            self.update()

    def _on_media_position(self, pos_ms: int, dur_ms: int) -> None:
        if self._hub_container is not None:
            self.home_tab.update_position(pos_ms, dur_ms)
            self.music_tab.update_position(pos_ms, dur_ms)
        if self._minimal_hub is not None:
            self._minimal_hub.update_position(pos_ms, dur_ms)
        if self._game_bar_widget is not None:
            self._game_bar_widget.update_position(pos_ms, dur_ms)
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
        if (
            self._contextual_suggestions
            and item.get("item_type") == "image"
            and item.get("from_os_clipboard", False)
            and not (self._gamer_isolated or self._gaming_mode_active or self._paused_for_game)
            and (time.monotonic() - self._last_own_screenshot_mono) > 2.0
            and int(item.get("width", 0) or 0) >= 120
            and int(item.get("height", 0) or 0) >= 80
        ):
            img_path = str(item.get("image_path") or "")
            if img_path and Path(img_path).exists():
                self._last_screenshot_toast_mono = time.monotonic()
                self._pending_ext_screenshot = dict(item)
                self._ext_screenshot_timer.start(260)

    def _show_pending_ext_screenshot_toast(self) -> None:
        item = self._pending_ext_screenshot
        self._pending_ext_screenshot = None
        if not item or self._shutdown_done:
            return
        if self._gamer_isolated or self._gaming_mode_active or self._paused_for_game:
            return
        img_path = str(item.get("image_path") or "")
        if not img_path or not Path(img_path).exists():
            return
        self._last_screenshot_toast_mono = time.monotonic()
        self.show_toast(
            "Captura detectada",
            f"{item.get('width')}×{item.get('height')} px • Lista para editar",
            duration_ms=6500,
            category="screenshot",
            actions=[
                ToastAction("edit", "Editar", True, lambda p=img_path: self.open_screenshot_editor(p)),
                ToastAction("shelf", "Estante", False, lambda p=img_path: self._add_file_to_shelf_with_toast(p)),
            ],
        )

    def _add_file_to_shelf_with_toast(self, path: str) -> None:
        if self._modules.get("shelf", True) and path and Path(path).exists():
            self.shelf_ocr.add_files([path], temporary=True)
            self.show_toast("Guardado en Estante", Path(path).name, duration_ms=2200, category="shelf")

    def open_screenshot_editor(self, image_path: str) -> None:
        """Abre el editor rápido de capturas (0 MB cuando se cierra)."""
        from app.ui.screenshot_editor import ScreenshotEditorDialog

        if not image_path or not Path(image_path).exists():
            return
        if self._screenshot_editor is not None:
            try:
                self._screenshot_editor.close()
            except RuntimeError:
                pass
            self._screenshot_editor = None
        if self._state in ("expanded", "quick_ask"):
            self.collapse()
        dlg = ScreenshotEditorDialog(image_path=image_path)
        dlg.image_copied.connect(lambda _img: setattr(self, "_last_own_screenshot_mono", time.monotonic()))
        dlg.image_saved.connect(self._on_editor_image_saved)
        dlg.send_to_shelf.connect(self._add_file_to_shelf_with_toast)
        dlg.closed.connect(lambda: setattr(self, "_screenshot_editor", None))
        self._screenshot_editor = dlg
        dlg.show()
        dlg.raise_()
        dlg.activateWindow()

    def _on_editor_image_saved(self, path: str, _img) -> None:
        self._last_own_screenshot_mono = time.monotonic()
        self._on_clipboard_changed()
        self.show_toast("Captura editada", Path(path).name, duration_ms=2400, category="screenshot")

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

    def _on_screenshot_done(self, path: str, _img) -> None:
        now_m = time.monotonic()
        self._last_own_screenshot_mono = now_m
        self._last_screenshot_toast_mono = now_m
        self._suppress_auto_collapse = False
        self.show()
        self._on_clipboard_changed()
        fname = path.replace("\\", "/").split("/")[-1]
        if self._contextual_suggestions:
            self.show_toast(
                "Captura lista",
                fname,
                duration_ms=6500,
                category="screenshot",
                actions=[
                    ToastAction("edit", "Editar", True, lambda p=path: self.open_screenshot_editor(p)),
                    ToastAction("shelf", "Estante", False, lambda p=path: self._add_file_to_shelf_with_toast(p)),
                ],
            )
        else:
            self.show_toast("Captura guardada y copiada", fname, category="screenshot")

    def _on_screenshot_cancelled(self) -> None:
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
                for w in (
                    self._quick_ask_widget,
                    self._game_bar_widget,
                    self._vram_alert_widget,
                    self._minimal_hub,
                    self._hub_container,
                )
                if w is not None and w.isVisible()
            ),
            None,
        )
        self._capture_collapse_snapshot(visible_w)
        self._hide_all_child_widgets()

        hwnd_rect, target_pill = self._window_geometry_for_state("orb")
        start_rect = QRectF(self._current_rect) if self._current_rect.width() > 0 else QRectF(target_pill)
        self._state = "orb"
        self._morph_kind = "to_orb"
        self._raw_morph_progress = 0.0
        self._overlap_fade_started = False
        self._orb_spin_last_mono = time.monotonic()
        self._update_snow_state()
        self._update_pulse_rate()
        self._atomic_set_geometry(hwnd_rect, start_rect, start_rect, target_pill)
        self._start_morph(ANIM_ORB_ENTER_MS, QEasingCurve.Type.Linear)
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
        self._overlap_fade_started = False
        self._atomic_set_geometry(hwnd_rect, start_rect, start_rect, target_pill)
        self._animate_oled_mix()
        self._update_pulse_rate()
        self._start_morph(ANIM_ORB_EXIT_MS, QEasingCurve.Type.OutCubic)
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
            self._audio_bands = [0.0] * 8
            self._audio_beat = 0.0
            self._aura_bass = 0.0
            self._aura_mid = 0.0
            self._aura_high = 0.0
            self.audio_meter.release()

    def set_music_aura_intensity(self, pct: int) -> None:
        self._music_aura_intensity = max(0, min(100, int(pct)))
        self.storage.set_setting("music_aura_intensity", self._music_aura_intensity)
        self.update()

    def set_default_currency(self, code: str) -> None:
        clean = self.converter.set_default_currency(code)
        self.show_toast("Moneda predeterminada", clean, duration_ms=2200, category="info")

    def _on_raw_toast_for_otp(self, aumid: str, app_name: str, title: str, body: str) -> None:
        if not self._otp_reader_enabled:
            return
        self.otp_reader.on_notification(aumid, app_name, title, body)

    def set_notif_listener_enabled(self, enabled: bool) -> None:
        enabled = bool(enabled)
        self.notifications.set_listener_enabled(enabled)
        if self._settings_window is not None:
            self._settings_window.settings_tab.sync_privacy_switches(
                self.notifications.listener_enabled,
                self._otp_reader_enabled,
            )

    def set_otp_reader_enabled(self, enabled: bool) -> None:
        enabled = bool(enabled)
        self._otp_reader_enabled = enabled
        self.storage.set_setting("otp_reader_enabled", enabled)
        if enabled and not self.notifications.listener_enabled:
            self.notifications.set_listener_enabled(True)
        self.notifications.set_fast_poll(enabled)
        if not enabled:
            self.otp_reader.expire_and_wipe()
        self._apply_stored_imap_config()
        if self._settings_window is not None:
            self._settings_window.settings_tab.sync_privacy_switches(
                self.notifications.listener_enabled,
                self._otp_reader_enabled,
            )

    def set_otp_allow_any_app(self, enabled: bool) -> None:
        enabled = bool(enabled)
        self._otp_allow_any_app = enabled
        self.storage.set_setting("otp_allow_any_app", enabled)
        self.otp_reader.set_allow_any_app(enabled)

    def test_otp_notification_demo(self) -> None:
        if not self._otp_reader_enabled:
            self.set_otp_reader_enabled(True)
        self.otp_reader._recent_codes.pop(self.otp_reader._code_dedup_key("482910"), None)
        self.otp_reader.on_notification(
            "Microsoft.YourPhone_8wekyb3d8bbwe!App",
            "Enlace Móvil (Prueba)",
            "Verificación de seguridad",
            "Tu código de verificación de un solo uso es 482-910. Válido por 10 minutos.",
        )

    def get_otp_imap_config_summary(self) -> dict:
        watcher = self.otp_reader.imap_watcher
        return {
            "enabled": bool(self.storage.get_setting("otp_imap_enabled", False)),
            "provider": str(self.storage.get_setting("otp_imap_provider", "gmail") or "gmail"),
            "host": str(self.storage.get_setting("otp_imap_host", "") or ""),
            "port": int(self.storage.get_setting("otp_imap_port", 993) or 993),
            "email": str(self.storage.get_setting("otp_imap_email", "") or ""),
            "has_password": bool(self.storage.get_setting("otp_imap_password_dpapi", "")),
            "status_text": watcher.status_text if watcher is not None else "Sin cuenta configurada",
            "connected": bool(watcher.is_connected) if watcher is not None else False,
        }

    def _apply_stored_imap_config(self) -> None:
        imap_enabled = bool(self.storage.get_setting("otp_imap_enabled", False))
        prov = str(self.storage.get_setting("otp_imap_provider", "gmail") or "gmail").strip().lower()
        host = str(self.storage.get_setting("otp_imap_host", "") or "").strip()
        port = int(self.storage.get_setting("otp_imap_port", 993) or 993)
        email_addr = str(self.storage.get_setting("otp_imap_email", "") or "").strip()
        pwd_blob = str(self.storage.get_setting("otp_imap_password_dpapi", "") or "")
        pwd = dpapi_decrypt_b64(pwd_blob) if pwd_blob else ""
        active = bool(self._otp_reader_enabled and imap_enabled and host and email_addr and pwd)
        if active and not is_imap_provider_available(prov, host)[0]:
            active = False
        self.otp_reader.configure_imap(active, host, email_addr, pwd, port=port, provider=prov)

    def configure_otp_imap(self, cfg: dict) -> None:
        prov = str(cfg.get("provider") or "gmail").strip().lower()
        host = str(cfg.get("host") or "").strip()
        port = max(1, min(65535, int(cfg.get("port") or 993)))
        email_addr = str(cfg.get("email") or "").strip()
        enabled = bool(cfg.get("enabled", True))
        ok_prov, _err = is_imap_provider_available(prov, host)
        if not ok_prov or not enabled:
            self.clear_otp_imap_account()
            return

        raw_pwd = str(cfg.get("password") or "").strip()
        keep_existing = bool(cfg.get("keep_existing_password", False))
        if raw_pwd:
            blob = dpapi_encrypt_b64(raw_pwd, description="AilandImapAppPassword")
            if blob:
                self.storage.set_setting("otp_imap_password_dpapi", blob)
        elif not keep_existing:
            self.storage.set_setting("otp_imap_password_dpapi", "")

        self.storage.set_setting("otp_imap_enabled", True)
        self.storage.set_setting("otp_imap_provider", prov)
        self.storage.set_setting("otp_imap_host", host)
        self.storage.set_setting("otp_imap_port", port)
        self.storage.set_setting("otp_imap_email", email_addr)

        if not self._otp_reader_enabled:
            self._otp_reader_enabled = True
            self.storage.set_setting("otp_reader_enabled", True)
        if not self.notifications.listener_enabled:
            self.notifications.set_listener_enabled(True)
        self.notifications.set_fast_poll(True)
        if self._settings_window is not None:
            self._settings_window.settings_tab.sync_privacy_switches(
                self.notifications.listener_enabled,
                self._otp_reader_enabled,
            )

        self._apply_stored_imap_config()

    def clear_otp_imap_account(self) -> None:
        self.storage.set_setting("otp_imap_enabled", False)
        self.storage.set_setting("otp_imap_host", "")
        self.storage.set_setting("otp_imap_email", "")
        self.storage.set_setting("otp_imap_password_dpapi", "")
        self.otp_reader.configure_imap(False, "", "", "", port=993, provider="")

    def test_otp_imap_connection(
        self,
        provider: str,
        host: str,
        port: int,
        email_addr: str,
        password: str,
    ) -> tuple[bool, str]:
        pwd = (password or "").strip()
        if not pwd:
            if self.storage.is_closed:
                return False, "Almacenamiento cerrado"
            blob = str(self.storage.get_setting("otp_imap_password_dpapi", "") or "")
            pwd = dpapi_decrypt_b64(blob) if blob else ""
        return test_imap_connection(host, email_addr, pwd, port=port, provider=provider)

    def _own_hwnds(self) -> set[int]:
        own: set[int] = set()
        for w in (self, self._settings_window, self._perf_overlay):
            if w is not None:
                try:
                    own.add(int(w.winId()))
                except Exception:
                    pass
        return own

    def _capture_external_foreground_hwnd(self) -> int:
        own = self._own_hwnds()
        try:
            fg = int(ctypes.windll.user32.GetForegroundWindow() or 0)
            if fg and fg not in own:
                self._last_external_hwnd = fg
                return fg
        except Exception:
            pass
        if self._last_external_hwnd and self._last_external_hwnd not in own:
            try:
                if ctypes.windll.user32.IsWindow(wintypes.HWND(self._last_external_hwnd)):
                    return int(self._last_external_hwnd)
            except Exception:
                pass
        return 0

    def register_otp_paste_hotkey(self, hwnd: Optional[int] = None) -> tuple[bool, str]:
        target_hwnd = int(hwnd if hwnd is not None else self.winId())
        self.unregister_otp_paste_hotkey(target_hwnd)
        parsed = parse_hotkey_spec(self._otp_paste_hotkey)
        if parsed is None:
            return False, "Atajo inválido"
        mods, vk, canonical = parsed
        self._otp_paste_hotkey = canonical
        if vk == 0:
            return True, "Desactivado"
        try:
            ok = bool(ctypes.windll.user32.RegisterHotKey(target_hwnd, HOTKEY_ID_OTP_PASTE, mods, vk))
        except Exception:
            ok = False
        self._otp_paste_hotkey_registered = ok
        return ok, (canonical if ok else f"Ocupado en Windows ({canonical})")

    def unregister_otp_paste_hotkey(self, hwnd: Optional[int] = None) -> None:
        target_hwnd = int(hwnd if hwnd is not None else self.winId())
        if self._otp_paste_hotkey_registered:
            try:
                ctypes.windll.user32.UnregisterHotKey(target_hwnd, HOTKEY_ID_OTP_PASTE)
            except Exception:
                pass
            self._otp_paste_hotkey_registered = False

    def set_otp_paste_hotkey(self, spec: str) -> tuple[bool, str]:
        parsed = parse_hotkey_spec(spec)
        if parsed is None:
            return False, "Usa modificador + tecla (ej. Ctrl+Alt+Shift+V)"
        _mods, vk, canonical = parsed
        prev_hotkey = self._otp_paste_hotkey
        was_registered = self._otp_paste_hotkey_registered
        self._otp_paste_hotkey = canonical
        ok, msg = self.register_otp_paste_hotkey()
        if vk != 0 and not ok and was_registered:
            # Rollback para no perder un atajo que sí funcionaba si Windows rechazó el nuevo
            self._otp_paste_hotkey = prev_hotkey
            self.register_otp_paste_hotkey()
            return False, f"{msg}; se mantuvo {prev_hotkey}"
        self.storage.set_setting("otp_paste_hotkey", canonical)
        if vk == 0:
            return True, "Atajo desactivado"
        return ok, (f"Activo: {msg}" if ok else msg)

    def paste_active_otp_by_hotkey(self) -> bool:
        if self._gamer_isolated or self._gaming_mode_active or self._paused_for_game:
            return False
        if not self.otp_reader.has_active_otp:
            return False
        target_hwnd = self._capture_external_foreground_hwnd()
        ok = self.otp_reader.paste_active_otp(target_hwnd=target_hwnd)
        if ok:
            self._toast_timer.stop()
            if self._state == "toast":
                self.collapse()
        return ok

    def _on_imap_status_changed(self, text: str, connected: bool) -> None:
        if self._settings_window is not None:
            self._settings_window.settings_tab.set_imap_status(text, connected)

    def _on_otp_diagnostic_updated(self, diag: dict) -> None:
        if self._settings_window is not None:
            self._settings_window.settings_tab.update_otp_diagnostic(diag)

    def apply_privacy_preferences(self, notif_enabled: bool, otp_enabled: bool) -> None:
        self.set_notif_listener_enabled(bool(notif_enabled))
        self.set_otp_reader_enabled(bool(otp_enabled))

    def set_gamepad_haptics(self, enabled: bool) -> None:
        self._gamepad_haptics = bool(enabled)
        self.storage.set_setting("gamepad_haptics", self._gamepad_haptics)
        self.gamepad_monitor.set_haptics_enabled(self._gamepad_haptics)

    def set_auto_close_launchers(self, enabled: bool) -> None:
        self._auto_close_launchers = bool(enabled)
        self.storage.set_setting("auto_close_launchers", self._auto_close_launchers)
        if not self._auto_close_launchers:
            self._launcher_close_timer.stop()

    def set_fullscreen_behavior(self, mode: str) -> None:
        self._fullscreen_behavior = mode if mode in ("micro", "hide", "off") else "micro"
        self.storage.set_setting("fullscreen_behavior", self._fullscreen_behavior)
        self._configure_system_monitor()

    def set_game_mode_action(self, action: str) -> None:
        self._game_mode_action = (
            action if action in ("suspend_hide", "gamer_hud", "quit", "off") else "suspend_hide"
        )
        self.storage.set_setting("game_mode_action", self._game_mode_action)
        self._configure_system_monitor()

    def set_contextual_mode(self, enabled: bool) -> None:
        self._contextual_mode = bool(enabled)
        self.storage.set_setting("contextual_mode", self._contextual_mode)
        self.context_service.set_enabled(self._contextual_mode)
        if not self._contextual_mode:
            self._current_context = IDLE_CONTEXT
        if self._state == "compact":
            self._refresh_compact_geometry()
            self.update()

    def set_contextual_suggestions(self, enabled: bool) -> None:
        self._contextual_suggestions = bool(enabled)
        self.storage.set_setting("contextual_suggestions", self._contextual_suggestions)
        self.context_service.set_suggestions_enabled(self._contextual_suggestions)

    def _on_context_changed(self, ctx: object) -> None:
        if not isinstance(ctx, ActivityContext):
            return
        self._current_context = ctx if self._contextual_mode else IDLE_CONTEXT
        if self._state == "compact" and self.media.snapshot.source == "none" and not self.pomodoro.is_running:
            self._refresh_compact_geometry()
            self.update()

    def _on_contextual_suggestion(self, sugg: object) -> None:
        if not isinstance(sugg, ContextualSuggestion):
            return
        if not self._contextual_suggestions:
            return
        if self._gamer_isolated or self._gaming_mode_active or self._paused_for_game:
            return

        def _accept() -> None:
            if sugg.action_id == "start_pomodoro":
                if self._modules.get("pomodoro", True):
                    self.pomodoro.set_mode("focus")
                    self.pomodoro.start()
                    self.show_toast("Enfoque iniciado", "25:00 • ¡Tú puedes!", duration_ms=2200, category="context_focus")
            elif sugg.action_id == "start_break":
                if self._modules.get("pomodoro", True):
                    self.pomodoro.set_mode("short_break")
                    self.pomodoro.start()
                    self.show_toast("Descanso iniciado", "5:00 • Estira y hidrátate", duration_ms=2200, category="context_break")
            elif sugg.action_id == "pause_music":
                if self.media.snapshot.is_playing:
                    self.media.toggle_play_pause()
                    self.show_toast("Música pausada", "Buena llamada", duration_ms=2000, category="music")

        def _dismiss() -> None:
            self.context_service.dismiss_suggestion(sugg.kind)

        self.show_toast(
            sugg.title,
            sugg.subtitle,
            duration_ms=7500,
            category=sugg.category,
            actions=[
                ToastAction(sugg.action_id, sugg.primary_label, True, _accept),
                ToastAction("dismiss", sugg.secondary_label, False, _dismiss),
            ],
        )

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
        if (
            self._paused_for_game
            or self._gaming_mode_active
            or self._state in ("game_bar", "vram_alert")
            or self._fullscreen_behavior == "off"
        ):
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
                        for w in (
                            self._quick_ask_widget,
                            self._game_bar_widget,
                            self._vram_alert_widget,
                            self._minimal_hub,
                            self._hub_container,
                        )
                        if w is not None and w.isVisible()
                    ),
                    None,
                )
                self._capture_collapse_snapshot(visible_w)
                self._hide_all_child_widgets()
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
                self._overlap_fade_started = False
                self._update_snow_state()
                self._update_pulse_rate()
                self._atomic_set_geometry(hwnd_rect, start_rect, start_rect, target_pill)
                self._start_morph(ANIM_MICRO_ENTER_MS, QEasingCurve.Type.OutCubic)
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
                self._overlap_fade_started = False
                self._atomic_set_geometry(hwnd_rect, start_rect, start_rect, target_pill)
                self._animate_oled_mix()
                self._update_pulse_rate()
                self._start_morph(ANIM_MICRO_EXIT_MS, QEasingCurve.Type.OutCubic)
                self.update()

    def _on_download_updated(self, dl: object) -> None:
        if self._gamer_isolated or self._gaming_mode_active or self._paused_for_game:
            self._active_download = None
            return
        self._active_download = dl if isinstance(dl, DownloadProgress) and dl.active else None
        if self._state == "compact":
            self._refresh_compact_geometry()
            self._update_pulse_rate()
            self.update()

    def _on_file_downloaded(self, file_path: str) -> None:
        if self._gamer_isolated or self._gaming_mode_active or self._paused_for_game:
            return
        name = os.path.basename(file_path)
        ext = Path(file_path).suffix.lower()
        if self._modules.get("shelf", True):
            added = self.shelf_ocr.add_files([file_path], temporary=True)
            if added > 0:
                self._clip_pulse = 1.0
                self._clip_pulse_anim.stop()
                self._clip_pulse_anim.start()
                self.notifications.push_notification(
                    "Estante",
                    "Descarga guardada en Estante",
                    name,
                    category="shelf",
                    trigger_toast=False,
                )

        if not self._contextual_suggestions:
            self.show_toast(
                "Guardado en Estante",
                name,
                duration_ms=2600,
                category="shelf",
                badge_text="SHELF",
            )
            return

        if ext in _IMAGE_EXTS:
            self.show_toast(
                "Imagen descargada",
                name,
                duration_ms=6500,
                category="download",
                actions=[
                    ToastAction("edit", "Editar", True, lambda p=file_path: self.open_screenshot_editor(p)),
                    ToastAction("reveal", "Carpeta", False, lambda p=file_path: _reveal_in_explorer(p)),
                ],
            )
        elif ext == ".zip":
            def _do_extract(p: str = file_path) -> None:
                zp = Path(p)
                self.show_toast("Extrayendo ZIP...", zp.name, duration_ms=2200, category="download")

                def _worker() -> None:
                    out_dir = _extract_zip_safely(zp, cancel_event=self._bg_cancel_event)
                    if not self._bg_cancel_event.is_set():
                        try:
                            self._zip_extract_done.emit(zp.name, str(out_dir) if out_dir is not None else "")
                        except RuntimeError:
                            pass

                t = threading.Thread(target=_worker, name="ailand-zip-extract", daemon=True)
                self._bg_threads = [th for th in self._bg_threads if th.is_alive()]
                self._bg_threads.append(t)
                t.start()

            self.show_toast(
                "Archivo ZIP listo",
                name,
                duration_ms=6500,
                category="download",
                actions=[
                    ToastAction("extract", "Extraer", True, _do_extract),
                    ToastAction("reveal", "Carpeta", False, lambda p=file_path: _reveal_in_explorer(p)),
                ],
            )
        elif ext in _ARCHIVE_EXTS:
            self.show_toast(
                "Archivo comprimido listo",
                name,
                duration_ms=6500,
                category="download",
                actions=[
                    ToastAction("reveal", "Carpeta", True, lambda p=file_path: _reveal_in_explorer(p)),
                    ToastAction("shelf", "Estante", False, lambda: self.expand("shelf")),
                ],
            )
        elif ext in _INSTALLER_EXTS:
            self.show_toast(
                "Instalador descargado",
                name,
                duration_ms=6500,
                category="download",
                actions=[
                    ToastAction("reveal", "Carpeta", True, lambda p=file_path: _reveal_in_explorer(p)),
                    ToastAction("shelf", "Estante", False, lambda: self.expand("shelf")),
                ],
            )
        else:
            def _open_file(p: str = file_path) -> None:
                try:
                    os.startfile(p)
                except OSError:
                    _reveal_in_explorer(p)

            self.show_toast(
                "Descarga completada",
                name,
                duration_ms=6500,
                category="download",
                actions=[
                    ToastAction("open", "Abrir", True, _open_file),
                    ToastAction("reveal", "Carpeta", False, lambda p=file_path: _reveal_in_explorer(p)),
                ],
            )

    def _on_zip_extract_done(self, zip_name: str, out_dir_str: str) -> None:
        if self._shutdown_done:
            return
        if out_dir_str:
            self.show_toast(
                "ZIP extraído",
                Path(out_dir_str).name,
                duration_ms=5200,
                category="download",
                actions=[
                    ToastAction("reveal", "Abrir carpeta", True, lambda d=out_dir_str: _reveal_in_explorer(d)),
                ],
            )
            _reveal_in_explorer(out_dir_str)
        else:
            self.show_toast("No se pudo extraer", zip_name, duration_ms=2800, category="alert")

    def _on_steam_download_completed(self, appid: str, game_name: str) -> None:
        if self._gamer_isolated or self._gaming_mode_active or self._paused_for_game:
            return
        if not self._contextual_suggestions:
            return
        self.show_toast(
            "Listo para jugar",
            f"{game_name} • Actualización completada",
            duration_ms=7500,
            category="gamer",
            actions=[
                ToastAction("play_steam", "Jugar", True, lambda aid=appid: self._launch_steam_appid(aid)),
                ToastAction("dismiss", "Cerrar", False, None),
            ],
        )

    @staticmethod
    def _launch_steam_appid(appid: str) -> None:
        clean = (appid or "").strip()
        if not clean:
            return
        try:
            os.startfile(f"steam://rungameid/{clean}")
        except OSError as exc:
            log.warning("No se pudo iniciar Steam app %s: %s", clean, exc)

    def _on_discord_action_finished(self, ok: bool, message: str, _state: object) -> None:
        if self._shutdown_done or not message:
            return
        if self._state == "toast" and self._toast_category == "discord" and bool(self._toast_actions):
            return
        self.show_toast(
            "Discord" if ok else "Discord — Aviso",
            message,
            duration_ms=2400,
            category="discord" if ok else "alert",
        )

    def open_discord_voice_hud(self) -> None:
        """Menú bajo demanda de voz en Discord (Ctrl+Alt+D). 0% CPU cuando no se usa."""
        if self._state == "toast" and self._toast_category == "discord" and self._discord_hud_over_paused_game:
            self._toast_timer.stop()
            self._end_toast()
            return
        was_paused = self._paused_for_game
        if was_paused:
            self._discord_hud_over_paused_game = True
            self._paused_for_game = False
            self.show()
        self.discord.refresh_voice_state_async()
        st: DiscordVoiceState = self.discord.last_voice_state
        target = self.discord.target_display_name()

        def _mute() -> None:
            self.discord.toggle_mute_async()
            self._maybe_rehide_after_discord_hud()

        def _deaf() -> None:
            self.discord.toggle_deafen_async()
            self._maybe_rehide_after_discord_hud()

        def _hangup() -> None:
            self._discord_joined_for_game = False
            self.discord.leave_voice_async()
            self._maybe_rehide_after_discord_hud()

        def _join() -> None:
            self._discord_joined_for_game = True
            self.discord.join_target_channel_async()
            self._maybe_rehide_after_discord_hud()

        if st.in_call or st.connected:
            mute_lbl = "Desmutear" if st.muted else "Mute"
            deaf_lbl = "Activar" if st.deafened else "Sordo"
            title = f"Discord · {st.channel_name or target}" if st.in_call else "Discord conectado"
            sub = "En llamada • Ctrl+Alt+D para cerrar" if st.in_call else f"Listo • Canal: {target}"
            acts = (
                [
                    ToastAction("mute", mute_lbl, True, _mute),
                    ToastAction("deaf", deaf_lbl, False, _deaf),
                    ToastAction("leave", "Colgar", False, _hangup),
                ]
                if st.in_call
                else [
                    ToastAction("join", "Unirme", True, _join),
                    ToastAction("mute", mute_lbl, False, _mute),
                ]
            )
        else:
            title = f"Discord · {target}"
            sub = "Controles rápidos • Ctrl+Alt+D"
            acts = [
                ToastAction("join", "Unirme", True, _join),
                ToastAction("mute", "Mute", False, _mute),
                ToastAction("leave", "Colgar", False, _hangup),
            ]
        self.show_toast(title, sub, duration_ms=6500, category="discord", actions=acts)
        if was_paused:
            self._paused_for_game = True

    def _maybe_rehide_after_discord_hud(self) -> None:
        if self._discord_hud_over_paused_game:
            self._discord_hud_over_paused_game = False
            if self._paused_for_game:
                self.hide()

    def _finalize_delayed_game_hide(self) -> None:
        if self._shutdown_done or not self._auto_gamer_from_game:
            return
        if self._game_mode_action != "suspend_hide":
            return
        self._discord_game_pending_name = ""
        self._paused_for_game = True
        self._game_bar_over_paused_game = False
        self._morph_anim.stop()
        self._toast_timer.stop()
        self._toast_actions = []
        self._toast_phase_timer.stop()
        self._compact_pulse_timer.stop()
        self._minute_timer.stop()
        self._leave_watch_timer.stop()
        self._telemetry_timer.stop()
        self._update_snow_state()
        self._hide_all_child_widgets()
        if self._state in ("expanded", "quick_ask", "game_bar", "vram_alert", "toast"):
            self._state = "compact"
        self.media.set_game_suspended(True)
        self._sync_gamer_isolation(force_trim=True)
        if self.home_tab is not None:
            self.home_tab._clock_timer.stop()
        self.audio_meter.release()
        self.hide()
        self.telemetry.trim_memory()

    def _on_launch_game(self, entry: object) -> None:
        if launch_game(entry):
            title = str(getattr(entry, "title", "Juego"))
            self.collapse_game_bar()
            self.show_toast("Iniciando juego", title, duration_ms=2600, category="gamepad", badge_text="PLAY")

    def _refresh_oled_monitor_state(self) -> None:
        ref = self._visible_global_rect().center() if self._current_rect.width() > 0 else self.frameGeometry().center()
        scr = QGuiApplication.screenAt(ref) or QGuiApplication.primaryScreen()
        sname = scr.name() if scr else ""
        smodel = scr.model() if scr else ""
        is_oled, label = detect_screen_is_oled(sname, smodel)
        self._oled_care_active = bool(is_oled)
        self._oled_monitor_name = label if is_oled else ""
        if self._oled_care_active or self._gaming_mode_active:
            if not self._pixel_shift_timer.isActive():
                self._pixel_shift_timer.start()
        elif self._pixel_shift_timer.isActive():
            self._pixel_shift_timer.stop()
            self._oled_pixel_shift_idx = 0
            self._oled_pixel_shift = (0, 0)
        self._sync_gaming_opacity()

    def _schedule_launcher_close(self, exe_name: str) -> None:
        if not self._auto_close_launchers:
            return
        self._pending_launcher_game = (exe_name or "").strip()
        self._launcher_close_timer.start()

    def _close_pending_launchers(self) -> None:
        if not self._auto_close_launchers:
            return
        if not (self._paused_for_game or self._gaming_mode_active):
            return
        close_launchers_for_game(self._pending_launcher_game, self.sys_monitor.active_game_path)

    def _on_heavy_game_changed(self, active: bool, exe_name: str) -> None:
        pretty_name = prettify_game_name(exe_name, self.sys_monitor.active_game_path) if active else ""
        if active:
            self._schedule_launcher_close(exe_name)
        elif not self._gaming_mode_active:
            self._launcher_close_timer.stop()
        if self._game_mode_action == "off":
            return
        if active:
            log.info("Juego pesado o sin bordes detectado (%s -> %s) -> acción %s", exe_name, pretty_name, self._game_mode_action)
            if self._game_mode_action == "quit":
                self.request_quit.emit()
                return
            if self._game_mode_action == "gamer_hud":
                self._auto_gamer_from_game = True
                self._game_session_started_mono = time.monotonic()
                self._on_gaming_mode_changed(True, pretty_name)
                self.show_toast(
                    f"Modo Gamer · {pretty_name}",
                    "Recursos aislados • Pulsa Guide o clic para HUD",
                    duration_ms=2600,
                    category="gamer",
                    badge_text="GAMER",
                )
                return
            if not self._paused_for_game:
                self._auto_gamer_from_game = True
                self._game_session_started_mono = time.monotonic()
                self._gaming_mode_active = True
                self._gamer_hub_mode = True
                self._active_game_name = pretty_name
                self.vram_guard.set_active(True)
                self.context_service.set_suspended(True)

                if self.discord.should_prompt_for_game(exe_name, pretty_name):
                    target = self.discord.target_display_name()
                    self._discord_game_pending_name = pretty_name
                    self._discord_game_hide_timer.start(10_000)
                    self._sync_gamer_isolation(force_trim=True)
                    self._apply_theme_everywhere()
                    self.show()

                    def _join_now() -> None:
                        self._discord_joined_for_game = True
                        self._discord_game_hide_timer.stop()
                        self.discord.join_target_channel_async()
                        self._finalize_delayed_game_hide()

                    def _skip_now() -> None:
                        self._discord_game_hide_timer.stop()
                        self._finalize_delayed_game_hide()

                    self.show_toast(
                        f"¿Entrar a voz en {target}?",
                        f"{pretty_name} • Se oculta en 10 s • Ctrl+Alt+D",
                        duration_ms=10_000,
                        category="discord",
                        actions=[
                            ToastAction("join_discord", "Unirme", True, _join_now),
                            ToastAction("skip_discord", "Ahora no", False, _skip_now),
                        ],
                    )
                    return

                self._paused_for_game = True
                self._game_bar_over_paused_game = False
                self._morph_anim.stop()
                self._toast_timer.stop()
                self._toast_phase_timer.stop()
                self._compact_pulse_timer.stop()
                self._minute_timer.stop()
                self._leave_watch_timer.stop()
                self._telemetry_timer.stop()
                self._update_snow_state()
                self._hide_all_child_widgets()
                if self._state in ("expanded", "quick_ask", "game_bar", "vram_alert", "toast"):
                    self._state = "compact"
                self.media.set_game_suspended(True)
                self._sync_gamer_isolation(force_trim=True)
                if self.home_tab is not None:
                    self.home_tab._clock_timer.stop()
                self.audio_meter.release()
                self.hide()
                self.telemetry.trim_memory()
        else:
            self._discord_game_hide_timer.stop()
            self._discord_hud_over_paused_game = False
            was_in_delayed_prompt = bool(self._discord_game_pending_name)
            pending_prev_game = self._discord_game_pending_name
            self._discord_game_pending_name = ""
            if was_in_delayed_prompt and not self._paused_for_game:
                self._auto_gamer_from_game = False
                self._game_session_started_mono = 0.0
                self._gaming_mode_active = False
                self._gamer_hub_mode = self._connected_controller_count > 0
                self._active_game_name = ""
                self.vram_guard.set_active(False)
                self.context_service.set_suspended(False)
                self._sync_gamer_isolation()
                self._glass.clear()
                self._glass.set_album_aura(self._aura_to_p, self._aura_to_s, self._aura_wash, tertiary=self._aura_to_t)
                self._apply_theme_everywhere()
                self._maybe_prompt_discord_hangup(pending_prev_game or "Juego")
                return
            if self._game_mode_action == "gamer_hud" and self._auto_gamer_from_game:
                dur_min = int((time.monotonic() - self._game_session_started_mono) // 60) if self._game_session_started_mono > 0 else 0
                prev_game = self._active_game_name
                self._auto_gamer_from_game = False
                self._game_session_started_mono = 0.0
                self._on_gaming_mode_changed(False, "")
                if not self._maybe_prompt_discord_hangup(prev_game) and dur_min >= 1:
                    self.show_toast(
                        "Modo Gamer finalizado",
                        f"{prev_game} • {dur_min} min",
                        duration_ms=2800,
                        category="gamepad",
                    )
                return
            if self._paused_for_game:
                dur_min = int((time.monotonic() - self._game_session_started_mono) // 60) if self._game_session_started_mono > 0 else 0
                prev_game = self._active_game_name
                self._paused_for_game = False
                self._game_bar_over_paused_game = False
                if self._auto_gamer_from_game:
                    self._auto_gamer_from_game = False
                    self._game_session_started_mono = 0.0
                    self._gaming_mode_active = False
                    self._gamer_hub_mode = self._connected_controller_count > 0
                    self._active_game_name = ""
                    self.vram_guard.set_active(False)
                    self.context_service.set_suspended(False)
                    self._glass.clear()
                    self._glass.set_album_aura(self._aura_to_p, self._aura_to_s, self._aura_wash, tertiary=self._aura_to_t)
                    self._apply_theme_everywhere()
                self.media.set_game_suspended(False)
                self._sync_gamer_isolation()
                self._schedule_next_minute_tick()
                if self.home_tab is not None:
                    if self.home_tab.isVisible():
                        self.home_tab.update_clock()
                        self.home_tab._clock_timer.start()
                self.show()
                self._position_window_for_state(self._state if self._state in ("compact", "orb") else "compact", snap_rect=True)
                self._sync_gaming_opacity()
                self._update_pulse_rate()
                self.update()
                if not self._maybe_prompt_discord_hangup(prev_game) and dur_min >= 1 and prev_game:
                    self.show_toast(
                        "Modo Gamer finalizado",
                        f"{prev_game} • {dur_min} min",
                        duration_ms=2800,
                        category="gamepad",
                    )

    def _maybe_prompt_discord_hangup(self, prev_game: str) -> bool:
        if not self.discord.is_enabled or not self.discord.ask_on_game_exit:
            return False
        if not (self._discord_joined_for_game or self.discord.last_voice_state.in_call):
            return False
        self._discord_joined_for_game = False
        target = self.discord.target_display_name()
        self.show_toast(
            f"{prev_game or 'Juego'} cerrado",
            f"¿Salir de llamada en {target}?",
            duration_ms=9000,
            category="discord",
            actions=[
                ToastAction("hangup_discord", "Colgar", True, self.discord.leave_voice_async),
                ToastAction("stay_discord", "Quedarme", False, None),
            ],
        )
        return True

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
        if snap.source != "none":
            if not self._show_lyrics:
                if self._active_download is not None and self._active_download.active:
                    return 320
                return COMPACT_PILL_MINI_W
            sample_txt = resolve_compact_lyric_text(snap, self._active_lyric_line)
            f = QFont("Segoe UI", 13)
            f.setPixelSize(max(10, int(round(13 * self._font_scale))))
            f.setWeight(QFont.Weight.DemiBold)
            fm = QFontMetricsF(f, self)
            txt_w = math.ceil(max(fm.horizontalAdvance(sample_txt), fm.boundingRect(sample_txt).width())) + 8
            extra = 24 if self.notifications.unread_count > 0 else 16
            raw_w = 8 + 26 + 10 + txt_w + extra
            bucket_w = ((raw_w + 3) // 4) * 4
            return max(COMPACT_PILL_MIN_W, min(COMPACT_PILL_MAX_W, bucket_w))
        if self._active_download is not None and self._active_download.active:
            return 320
        if self._modules["pomodoro"] and self.pomodoro.is_running:
            return 210
        has_weather = bool(
            self._modules["weather"] and self.weather.current_weather and "temp" in self.weather.current_weather
        )
        ctx_active = bool(self._contextual_mode and self._current_context.kind != "idle" and self._current_context.label)
        if ctx_active:
            f_ctx = QFont("Segoe UI", 11)
            f_ctx.setPixelSize(max(9, int(round(11 * self._font_scale))))
            f_ctx.setWeight(QFont.Weight.DemiBold)
            lbl_w = min(92, int(math.ceil(QFontMetricsF(f_ctx, self).horizontalAdvance(self._current_context.label))) + 30)
            base_w = lbl_w + 68 + (52 if has_weather else 0) + (12 if self.notifications.unread_count > 0 else 0)
            return max(COMPACT_IDLE_W, min(268, ((base_w + 3) // 4) * 4))
        return COMPACT_IDLE_W if has_weather else 84

    def _stage_size(self) -> tuple[int, int]:
        """Tamaño fijo del HWND escenario por modo UI; evita resize DWM al expandir/contraer."""
        qa_stage_h = int(round(308 * max(1.0, self._font_scale))) + WINDOW_SHADOW_MARGIN * 2
        gb_stage_h = GAME_BAR_H + WINDOW_SHADOW_MARGIN * 2
        if self._ui_mode == "minimal":
            sw = max(
                COMPACT_PILL_MAX_W + WINDOW_SHADOW_MARGIN * 2,
                MINIMAL_HWND_W,
                QUICK_ASK_W + WINDOW_SHADOW_MARGIN * 2,
                GAME_BAR_W + WINDOW_SHADOW_MARGIN * 2,
                VRAM_ALERT_W + WINDOW_SHADOW_MARGIN * 2,
            )
            sh = max(MINIMAL_HWND_H, qa_stage_h, gb_stage_h)
            return sw, sh
        sw = max(
            EXPANDED_HWND_W,
            COMPACT_PILL_MAX_W + WINDOW_SHADOW_MARGIN * 2,
            GAME_BAR_W + WINDOW_SHADOW_MARGIN * 2,
            VRAM_ALERT_W + WINDOW_SHADOW_MARGIN * 2,
        )
        sh = max(EXPANDED_HWND_H, qa_stage_h, gb_stage_h)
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

    def _prelayout_child_widget(self, widget: Optional[QWidget], target_pill: QRectF) -> None:
        """Pre-dimensiona el widget hijo al tamaño final antes de iniciar la animación."""
        if widget is None:
            return
        top_pad = 0 if self._is_notch_mode else 6
        w = max(40, int(round(target_pill.width())))
        h = max(36, int(round(target_pill.height())) - top_pad)
        widget.setGeometry(0, top_pad, w, h)

    def _position_child_widget(self, widget: Optional[QWidget], pill_rect: QRectF) -> None:
        if widget is None:
            return
        top_pad = 0 if self._is_notch_mode else 6
        host_rect = pill_rect.toAlignedRect()
        self._pill_clip_host.setGeometry(host_rect)
        w = max(40, int(round(pill_rect.width())))
        h = max(36, int(round(pill_rect.height())) - top_pad)
        widget.setGeometry(0, top_pad, w, h)

    def _sync_clip_host_during_morph(self) -> None:
        """Recorta y centra el hijo pre-dimensionado dentro de _pill_clip_host sin relayout."""
        active = self._active_hub_widget()
        host_rect = self._current_rect.toAlignedRect()
        if active is not None and active.isVisible():
            self._pill_clip_host.setGeometry(host_rect)
            top_pad = 0 if self._is_notch_mode else 6
            dx = (host_rect.width() - active.width()) // 2
            active.move(dx, top_pad)
            if not self._pill_clip_host.isVisible():
                self._pill_clip_host.show()
        else:
            if self._pill_clip_host.isVisible():
                self._pill_clip_host.hide()

    def _deferred_post_switch_cleanup(self) -> None:
        QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        QPixmapCache.clear()
        gc.collect()

    def _capture_expand_snapshot(self, hub: Optional[QWidget], target_pill: QRectF) -> None:
        """Renderiza offscreen el hub destino sin mostrarlo en pantalla (elimina flash/lag de morph)."""
        if hub is None:
            self._expand_snapshot = None
            self._expand_snapshot_rect = QRectF()
            return
        self._prelayout_child_widget(hub, target_pill)
        lay = hub.layout()
        if lay is not None:
            lay.activate()
        try:
            px = hub.grab()
        except Exception as exc:
            log.debug("No se pudo capturar snapshot de expansión: %s", exc)
            self._expand_snapshot = None
            self._expand_snapshot_rect = QRectF()
            return
        if px.isNull():
            self._expand_snapshot = None
            self._expand_snapshot_rect = QRectF()
            return
        top_pad = 0 if self._is_notch_mode else 6
        self._expand_snapshot = px
        self._expand_snapshot_rect = QRectF(
            target_pill.left(),
            target_pill.top() + float(top_pad),
            float(hub.width()),
            float(hub.height()),
        )

    def _capture_collapse_snapshot(self, visible_w: Optional[QWidget]) -> None:
        if visible_w is not None and visible_w.width() > 10 and visible_w.height() > 10:
            self._collapse_snapshot = visible_w.grab()
            top_left = (
                self._pill_clip_host.mapTo(self, visible_w.pos())
                if visible_w.parentWidget() is self._pill_clip_host
                else visible_w.pos()
            )
            self._collapse_snapshot_rect = QRectF(
                float(top_left.x()),
                float(top_left.y()),
                float(visible_w.width()),
                float(visible_w.height()),
            )
        else:
            self._collapse_snapshot = None
            self._collapse_snapshot_rect = QRectF()

    def _hide_all_child_widgets(self) -> None:
        for w in (
            self._hub_container,
            self._minimal_hub,
            self._quick_ask_widget,
            self._game_bar_widget,
            self._vram_alert_widget,
        ):
            if w is not None:
                w.setVisible(False)
                w.setGraphicsEffect(None)
        self._pill_clip_host.hide()

    def _start_morph(self, duration_ms: int, easing: QEasingCurve.Type) -> None:
        self._morph_anim.setDuration(max(1, int(duration_ms)))
        self._morph_anim.setEasingCurve(easing)
        self._morph_anim.setStartValue(0.0)
        self._morph_anim.setEndValue(1.0)
        self._morph_anim.start()

    @Property(float)
    def morphProgress(self) -> float:
        return self._morph_progress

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
        elif state == "game_bar":
            pw, ph = GAME_BAR_W, GAME_BAR_H + top_pad
        elif state == "vram_alert":
            pw, ph = VRAM_ALERT_W, VRAM_ALERT_H + top_pad
        elif state == "toast":
            if len(self._toast_actions) >= 3:
                pw, ph = 524, TOAST_PILL_H
            elif len(self._toast_actions) >= 2:
                pw, ph = 484, TOAST_PILL_H
            elif len(self._toast_actions) == 1:
                pw, ph = 464, TOAST_PILL_H
            else:
                pw, ph = TOAST_PILL_W, TOAST_PILL_H
        elif state == "orb":
            pw, ph = ORB_DIAMETER, ORB_DIAMETER
        elif state == "fullscreen_micro":
            pw, ph = FULLSCREEN_MICRO_W, FULLSCREEN_MICRO_H
        else:
            pw = self._compact_pill_width()
            if self._is_lyric_compact_active():
                ph = COMPACT_PILL_LYRIC_H
            elif self._active_download is not None and self._active_download.active:
                ph = COMPACT_PILL_H
            elif self.media.snapshot.source == "none" and not self.pomodoro.is_running:
                ph = COMPACT_IDLE_H
            else:
                ph = COMPACT_PILL_H

        cx = sgeom.center().x() + self._x_offset
        wx = max(sgeom.left() + 4, min(sgeom.right() - hw - 4, cx - hw // 2))
        wy = top_y
        hwnd_rect = QRect(wx, wy, hw, hh)
        shift_x, shift_y = self._oled_pixel_shift if self._gaming_mode_active else (0, 0)
        pill_x = max(2.0, min(float(hw - pw - 2), (hw - pw) / 2.0 + float(shift_x)))
        base_y = 2.0 if state == "fullscreen_micro" else float(top_pad)
        pill_y = max(0.0, min(float(hh - ph - 2), base_y + float(shift_y)))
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
        if self._state != "compact" or self._current_rect.width() <= 0:
            return
        if self._morph_anim.state() == QPropertyAnimation.State.Running and not self._compact_resizing:
            return
        hwnd_rect, new_pill = self._window_geometry_for_state("compact")
        cur_target_w = self._target_rect.width() if self._compact_resizing else self._current_rect.width()
        if abs(new_pill.width() - cur_target_w) >= 2.0 or abs(new_pill.height() - self._current_rect.height()) > 1.5:
            start_rect = QRectF(self._current_rect)
            self._morph_anim.stop()
            self._compact_resizing = True
            self._morph_kind = "compact_resize"
            self._raw_morph_progress = 0.0
            self._overlap_fade_started = False
            self._atomic_set_geometry(hwnd_rect, start_rect, start_rect, new_pill)
            self._start_morph(ANIM_PILL_GLIDE_MS, QEasingCurve.Type.OutCubic)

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
        if self._gamer_hub_mode and tab_id is None and self._state != "expanded":
            self.open_game_bar()
            return
        self.vram_guard.set_live_hud(self._perf_overlay_enabled)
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

        if self._state == "expanded" and self._morph_anim.state() != QPropertyAnimation.State.Running:
            return
        self._reset_transient_overlay_state(clear_toast_text=True, reset_outside_ticks=True)
        self.gamepad_monitor.set_navigation_mode(False)
        if self._quick_ask_widget is not None:
            self._quick_ask_widget.setVisible(False)
        if self._game_bar_widget is not None:
            self._game_bar_widget.setVisible(False)
        if self._vram_alert_widget is not None:
            self._vram_alert_widget.setVisible(False)

        hwnd_rect, target_pill = self._window_geometry_for_state("expanded")
        start_rect = QRectF(self._current_rect)
        self._morph_anim.stop()
        self._state = "expanded"
        self._morph_kind = "expand"
        self._raw_morph_progress = 0.0
        self._overlap_fade_started = False

        hub = self._ensure_minimal_hub() if self._ui_mode == "minimal" else self._ensure_full_hub()
        hub.setVisible(False)
        self._pill_clip_host.hide()
        if self._ui_mode == "minimal":
            self._sync_minimal_hub_state()
        self._capture_expand_snapshot(hub, target_pill)

        self._atomic_set_geometry(hwnd_rect, start_rect, start_rect, target_pill)
        self._animate_aura_mix()
        self._animate_oled_mix()
        self._update_snow_state()
        self._update_pulse_rate()

        self._start_morph(ANIM_EXPAND_MS, QEasingCurve.Type.OutCubic)
        self.activateWindow()
        self._sample_telemetry()
        self._telemetry_timer.start()

    def collapse(self) -> None:
        if self._state in ("compact", "orb", "fullscreen_micro") and self._morph_anim.state() != QPropertyAnimation.State.Running:
            return
        self._last_collapse_mono = time.monotonic()
        self._hotkey_guard = False
        self._compact_resizing = False
        self._stop_active_fade()
        self._hover_timer.stop()
        self._leave_watch_timer.stop()
        self._telemetry_timer.stop()
        self._vram_alert_timer.stop()
        self.vram_guard.set_live_hud(self._perf_overlay_enabled)
        self.gamepad_monitor.set_navigation_mode(False)

        visible_w = next(
            (
                w
                for w in (
                    self._quick_ask_widget,
                    self._game_bar_widget,
                    self._vram_alert_widget,
                    self._minimal_hub,
                    self._hub_container,
                )
                if w is not None and w.isVisible()
            ),
            None,
        )
        self._capture_collapse_snapshot(visible_w)
        self._hide_all_child_widgets()
        self._toast_timer.stop()
        self._toast_title = ""
        self._toast_subtitle = ""
        self._toast_category = "info"
        self._toast_badge = ""
        self._outside_ticks = 0

        hwnd_rect, target_pill = self._window_geometry_for_state("compact")
        start_rect = QRectF(self._current_rect)
        self._morph_anim.stop()
        self._morph_kind = "collapse"
        self._raw_morph_progress = 0.0
        self._overlap_fade_started = False
        self._state = "compact"
        self._atomic_set_geometry(hwnd_rect, start_rect, start_rect, target_pill)
        self._sync_gamer_isolation()
        self._animate_aura_mix()
        if self._is_oled_music_compact():
            # Evita destello del color del álbum durante el colapso a píldora musical OLED
            self._oled_mix_anim.stop()
            self._oled_mix = 1.0
        else:
            self._animate_oled_mix()
        self._update_snow_state()
        self._update_pulse_rate()
        self._sync_gaming_opacity()
        self._start_morph(ANIM_COLLAPSE_MS, QEasingCurve.Type.OutCubic)

    def show_toast(
        self,
        title: str,
        subtitle: str = "",
        duration_ms: int = 2800,
        category: str = "info",
        badge_text: str = "",
        actions: Optional[list[ToastAction]] = None,
    ) -> None:
        cat = category or "info"
        if (self._gamer_isolated or self._gaming_mode_active) and cat not in ("gamepad", "gamer", "display", "vram", "discord"):
            return
        if (self._paused_for_game and cat != "discord") or self._state in ("game_bar", "vram_alert"):
            return
        if self._state == "toast" and self._toast_category == "otp" and cat != "otp":
            return
        if (
            self._state == "toast"
            and bool(self._toast_actions)
            and not actions
            and cat not in ("otp", "discord", "gamer")
        ):
            return
        if self._state in ("orb", "fullscreen_micro", "expanded", "quick_ask") and cat != "otp":
            if self._state == "expanded" and self._hub_container is not None:
                msg = f"{title} — {subtitle}" if subtitle else title
                self._toast_banner.setText(msg)
                self._toast_banner.setVisible(True)
                self._toast_banner_timer.start(max(1, int(duration_ms)))
            return
        if cat == "otp" and self._state in ("expanded", "quick_ask", "orb", "fullscreen_micro"):
            self._hide_all_child_widgets()

        self._toast_title = title
        self._toast_subtitle = subtitle
        self._toast_category = cat
        self._toast_badge = badge_text or ""
        self._toast_actions = list(actions) if actions else []
        self._toast_hovered_idx = -1
        self._toast_hover_paused = False
        self._toast_paused_remaining_ms = 0
        self._toast_started_mono = time.monotonic()
        self._toast_duration_ms = max(1, int(duration_ms))

        self._compact_resizing = False
        self._collapse_snapshot = None
        self._collapse_snapshot_rect = QRectF()
        hwnd_rect, target_pill = self._window_geometry_for_state("toast")
        start_rect = QRectF(self._current_rect)
        self._morph_anim.stop()
        self._state = "toast"
        self._morph_kind = "toast"
        self._raw_morph_progress = 0.0
        self._overlap_fade_started = False
        self._animate_oled_mix()
        self._update_pulse_rate()
        self._atomic_set_geometry(hwnd_rect, start_rect, start_rect, target_pill)
        self._start_morph(200, QEasingCurve.Type.OutCubic)
        self._toast_timer.start(duration_ms)
        if self._toast_actions and self.isVisible():
            _raise_topmost_noactivate(int(self.winId()))
            self.raise_()

    def _end_toast(self) -> None:
        if self._state == "toast":
            self._toast_actions = []
            self._toast_hovered_idx = -1
            self._toast_hover_paused = False
            self.setCursor(Qt.CursorShape.ArrowCursor)
            if self._discord_hud_over_paused_game:
                self._discord_hud_over_paused_game = False
                if self._paused_for_game:
                    self._state = "compact"
                    self.hide()
                    return
            self.collapse()

    def _maybe_start_overlap_fade(self) -> None:
        if self._overlap_fade_started:
            return
        if self._state not in ("expanded", "quick_ask", "game_bar", "vram_alert"):
            return
        if self._morph_kind not in ("expand", "quick_ask", "game_bar", "vram_alert", "mode_switch"):
            return
        dur = max(1, self._morph_anim.duration())
        raw_t = min(1.0, float(self._morph_anim.currentTime()) / float(dur)) if self._morph_anim.state() == QPropertyAnimation.State.Running else self._raw_morph_progress
        if raw_t < 0.28 and self._raw_morph_progress < 0.28:
            return
        # El cross-fade corre en _paint_surface sobre _expand_snapshot (sin QGraphicsOpacityEffect ni flash)
        self._overlap_fade_started = True

    def _on_morph_tick(self, value: float) -> None:
        t = max(0.0, min(1.0, float(value)))
        self._morph_progress = t
        self._raw_morph_progress = t
        kind = self._morph_kind
        if kind == "to_orb":
            k = spring_orb_bounce(t)
        elif kind == "game_bar":
            k = spring_game_open(t)
        elif kind == "expand":
            if self._morph_anim.state() == QPropertyAnimation.State.Running:
                dur = max(1, self._morph_anim.duration())
                raw_t = min(1.0, float(self._morph_anim.currentTime()) / float(dur))
                k = spring_expand(raw_t)
            else:
                k = t
        elif kind in ("to_micro", "from_micro"):
            k = spring_micro(t)
        else:
            # _morph_anim ya aplica QEasingCurve.OutCubic (~200 ms); si es invocación directa, mantenemos linealidad segura
            k = t

        bounds = QRectF(0.0, 0.0, float(max(1, self.width())), float(max(1, self.height())))
        self._current_rect = lerp_rect_clamped(self._start_rect, self._target_rect, k, bounds)
        self._maybe_start_overlap_fade()
        self.update()

    def _on_morph_finished(self) -> None:
        was_compact_resize = self._compact_resizing
        finished_kind = self._morph_kind
        self._compact_resizing = False
        self._collapse_snapshot = None
        self._collapse_snapshot_rect = QRectF()
        self._expand_snapshot = None
        self._expand_snapshot_rect = QRectF()
        self._morph_kind = ""
        self._morph_progress = 1.0
        self._raw_morph_progress = 1.0
        self._current_rect = QRectF(self._target_rect)

        if self._state == "expanded":
            hub = self._ensure_minimal_hub() if self._ui_mode == "minimal" else self._ensure_full_hub()
            self._position_child_widget(hub, self._current_rect)
            hub.setGraphicsEffect(None)
            hub.setVisible(True)
            self._pill_clip_host.show()
            if self._ui_mode == "minimal" and hasattr(hub, "nav_capsule"):
                QTimer.singleShot(0, hub.nav_capsule, hub.nav_capsule.sync_to_active)
            elif self._ui_mode == "full" and getattr(self, "nav_capsule", None) is not None:
                QTimer.singleShot(0, self.nav_capsule, self.nav_capsule.sync_to_active)
            self._outside_ticks = 0
            self._leave_watch_timer.start()
        elif self._state == "quick_ask":
            qa = self._ensure_quick_ask_widget()
            self._position_child_widget(qa, self._current_rect)
            qa.setGraphicsEffect(None)
            qa.setVisible(True)
            self._pill_clip_host.show()
            self._outside_ticks = 0
            self._leave_watch_timer.start()
        elif self._state == "game_bar":
            gb = self._ensure_game_bar_widget()
            self._position_child_widget(gb, self._current_rect)
            gb.setGraphicsEffect(None)
            gb.setVisible(True)
            self._pill_clip_host.show()
            gb.setFocus()
        elif self._state == "vram_alert":
            va = self._ensure_vram_alert_widget()
            self._position_child_widget(va, self._current_rect)
            va.setGraphicsEffect(None)
            va.setVisible(True)
            self._pill_clip_host.show()
        elif self._state == "orb":
            self._pill_clip_host.hide()
            if finished_kind == "to_orb":
                self._trigger_orb_pulse()
            QTimer.singleShot(600, self, self._trim_if_compact)
        elif self._state == "compact":
            self._pill_clip_host.hide()
            if self._paused_for_game and self._game_bar_over_paused_game:
                self._game_bar_over_paused_game = False
                self.hide()
                return
            if not was_compact_resize and finished_kind == "collapse":
                self._last_collapse_mono = time.monotonic()
            self._animate_oled_mix()
            _cur_hwnd, cur_pill = self._window_geometry_for_state("compact")
            if abs(cur_pill.width() - self._current_rect.width()) >= 2.0 or abs(cur_pill.height() - self._current_rect.height()) > 1.5:
                QTimer.singleShot(0, self, self._refresh_compact_geometry)
            QTimer.singleShot(1500, self, self._trim_if_compact)
        self._overlap_fade_started = False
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
        if self._paused_for_game or self._gaming_mode_active or self._state == "fullscreen_micro":
            if self._compact_pulse_timer.isActive():
                self._compact_pulse_timer.stop()
            return
        desired: Optional[int] = None
        if self._drag_hover_visual or self._state == "toast":
            desired = 33
        elif self._state == "orb":
            snap = self.media.snapshot
            spinning = (snap.source != "none" and snap.is_playing) or self._orb_spin_vel > 0.5
            if spinning:
                desired = 33
        elif self._state == "compact":
            if self._active_download is not None and self._active_download.active:
                desired = 40
            snap = self.media.snapshot
            target = 1.0 if snap.is_playing else (0.18 if snap.source != "none" else 0.0)
            has_energy = snap.source != "none" and (
                self._audio_peak > 0.01
                or self._audio_beat > 0.01
                or self._aura_bass > 0.008
                or self._aura_mid > 0.008
                or self._aura_high > 0.008
                or any(b > 0.01 for b in self._audio_bands)
            )
            if snap.is_playing or abs(self._wave_level - target) > 0.01 or has_energy:
                desired = 33 if (snap.is_playing and self._audio_reactive_waves) else 40

        if desired is None:
            if self._compact_pulse_timer.isActive():
                self._compact_pulse_timer.stop()
        else:
            if self._compact_pulse_timer.interval() != desired:
                self._compact_pulse_timer.setInterval(desired)
            if not self._compact_pulse_timer.isActive():
                self._compact_pulse_timer.start()

    def _on_compact_pulse(self) -> None:
        if self._paused_for_game:
            return
        now_mono = time.monotonic()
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
            raw_peak, raw_bands, raw_beat = self.audio_meter.sample_spectrum()
            raw_bass, raw_mid, raw_high = self.audio_meter.trio_bands
            if raw_peak > self._audio_peak:
                self._audio_peak += (raw_peak - self._audio_peak) * 0.72
            else:
                self._audio_peak += (raw_peak - self._audio_peak) * 0.22

            for idx in range(8):
                rb = raw_bands[idx] if idx < len(raw_bands) else 0.0
                cur = self._audio_bands[idx]
                k_atk = 0.74 if rb > cur else 0.24
                self._audio_bands[idx] = cur + (rb - cur) * k_atk

            if raw_beat > self._audio_beat:
                self._audio_beat += (raw_beat - self._audio_beat) * 0.78
            else:
                self._audio_beat += (raw_beat - self._audio_beat) * 0.18

            self._aura_bass += (raw_bass - self._aura_bass) * (
                AURA_ATTACK_BASS if raw_bass > self._aura_bass else AURA_DECAY_BASS
            )
            self._aura_mid += (raw_mid - self._aura_mid) * (
                AURA_ATTACK_MID if raw_mid > self._aura_mid else AURA_DECAY_MID
            )
            self._aura_high += (raw_high - self._aura_high) * (
                AURA_ATTACK_HIGH if raw_high > self._aura_high else AURA_DECAY_HIGH
            )
            self._aura_drift_phase += dt * (AURA_DRIFT_SPEED + self._aura_mid * 0.72 + self._aura_bass * 0.25)
        else:
            self._audio_peak *= 0.72
            self._audio_beat *= 0.70
            self._aura_bass *= 1.0 - AURA_DECAY_BASS
            self._aura_mid *= 1.0 - AURA_DECAY_MID
            self._aura_high *= 1.0 - AURA_DECAY_HIGH
            for idx in range(8):
                self._audio_bands[idx] *= 0.72
                if self._audio_bands[idx] < 0.01:
                    self._audio_bands[idx] = 0.0
            if self._audio_peak < 0.01:
                self._audio_peak = 0.0
            if self._audio_beat < 0.01:
                self._audio_beat = 0.0
            if self._aura_bass < 0.006:
                self._aura_bass = 0.0
            if self._aura_mid < 0.006:
                self._aura_mid = 0.0
            if self._aura_high < 0.006:
                self._aura_high = 0.0
            if not snap.is_playing:
                self.audio_meter.release()

        # Velocidad de fase constante y serena para la línea inferior (el protagonismo rítmico vive en el aura)
        phase_rate = 1.05
        self._anim_phase += dt * phase_rate

        self._update_pulse_rate()
        if self._state in ("compact", "toast") or self._drag_hover_visual or orb_spinning:
            self._update_pill_region()

    # ── Gaming OLED, Game Bar y VRAM Guard (sin animación de ojos/mascota) ──
    def _animate_window_opacity(self, target_opacity: float) -> None:
        target = max(0.20, min(1.0, float(target_opacity)))
        if abs(self.windowOpacity() - target) <= 0.01:
            self.setWindowOpacity(target)
            return
        self._opacity_anim.stop()
        self._opacity_anim.setStartValue(self.windowOpacity())
        self._opacity_anim.setEndValue(target)
        self._opacity_anim.start()

    def _sync_gaming_opacity(self) -> None:
        if self._gaming_mode_active:
            target = 0.94 if self._state in ("game_bar", "vram_alert") else OLED_GAMING_OPACITY
        elif self._state in ("game_bar", "vram_alert") or self._theme_id == "oled_dynamic":
            # En Modo Gaming / OLED Dinámico mantenemos opacidad 1.0 para negro puro #000000 sin coste extra
            target = 1.0
        elif self._oled_care_active and self._oled_idle_sleep and self._state in ("compact", "orb"):
            target = 0.72
        else:
            target = 1.0
        self._animate_window_opacity(target)

    def _on_oled_pixel_shift_tick(self) -> None:
        if not (self._gaming_mode_active or self._oled_care_active):
            self._pixel_shift_timer.stop()
            self._oled_pixel_shift = (0, 0)
            return
        self._oled_pixel_shift_idx = (self._oled_pixel_shift_idx + 1) % len(_PIXEL_SHIFT_OFFSETS)
        self._oled_pixel_shift = _PIXEL_SHIFT_OFFSETS[self._oled_pixel_shift_idx]
        if self._morph_anim.state() != QPropertyAnimation.State.Running:
            self._position_window_for_state(self._state, snap_rect=True)
            active = self._active_hub_widget()
            if active is not None and active.isVisible():
                self._position_child_widget(active, self._current_rect)
        else:
            _hwnd_rect, shifted_pill = self._window_geometry_for_state(self._state)
            self._target_rect = QRectF(shifted_pill)
        self.update()

    def _on_gaming_mode_changed(self, active: bool, game_name: str) -> None:
        active_bool = bool(active)
        self._gaming_mode_active = active_bool
        self._active_game_name = (game_name or "").strip() if active_bool else ""

        if active_bool:
            self._schedule_launcher_close(game_name)
            self._compact_pulse_timer.stop()
            self._snow_timer.stop()
            self._hover_timer.stop()
            self._hover_glow_anim.stop()
            self._aura_anim.stop()
            self._glass.set_hover_glow(0.0)
            self._glass.clear()
            self.vram_guard.set_active(True)
            if self._state in ("expanded", "quick_ask", "fullscreen_micro"):
                self.collapse()
            self._sync_gaming_opacity()
            self._apply_theme_everywhere()
            if self._game_bar_widget is not None:
                self._game_bar_widget.set_game_context(True, self._active_game_name)
            if not self._pixel_shift_timer.isActive():
                self._pixel_shift_timer.start()
        else:
            if not self._paused_for_game:
                self._launcher_close_timer.stop()
            self.vram_guard.set_active(False)
            if not self._oled_care_active:
                self._pixel_shift_timer.stop()
                self._oled_pixel_shift_idx = 0
                self._oled_pixel_shift = (0, 0)
            self._glass.clear()
            self._glass.set_album_aura(self._aura_to_p, self._aura_to_s, self._aura_wash, tertiary=self._aura_to_t)
            self._sync_gaming_opacity()
            self._apply_theme_everywhere()
            if self._game_bar_widget is not None:
                self._game_bar_widget.set_game_context(False, "")
            if self._state in ("compact", "orb"):
                self._position_window_for_state(self._state, snap_rect=True)
            self._update_pulse_rate()
        self._sync_gamer_isolation(force_trim=active_bool)
        self.update()

    def _sync_gamer_isolation(self, force_trim: bool = False, defer_trim: bool = False) -> None:
        """Aísla y recorta memoria al entrar en Modo Gamer; restaura servicios en escritorio."""
        want = bool(
            self._gaming_mode_active
            or self._paused_for_game
            or self._gamer_hub_mode
            or self._state == "game_bar"
        )
        def _do_trim() -> None:
            if not self._shutdown_done:
                self.telemetry.trim_memory()

        if want and not self._gamer_isolated:
            self._gamer_isolated = True
            self._active_download = None
            self._destroy_full_hub()
            self._destroy_minimal_hub()
            self._destroy_quick_ask_widget()
            self._compact_pulse_timer.stop()
            self._snow_timer.stop()
            self._hover_timer.stop()
            self._leave_watch_timer.stop()
            self._telemetry_timer.stop()
            self._minute_timer.stop()
            self._recent_clip_timer.stop()
            self._hover_glow_anim.stop()
            self._aura_anim.stop()
            self._aura_mix_anim.stop()
            self._glass.set_hover_glow(0.0)
            self._glass.clear()
            self.notifications.set_game_suspended(True)
            self.otp_reader.set_suspended(True)
            self.download_monitor.set_game_suspended(True)
            self.clipboard.set_suspended(True)
            self.context_service.set_suspended(True)
            self.audio_meter.release()
            if defer_trim:
                QTimer.singleShot(320, self, _do_trim)
            else:
                self.telemetry.trim_memory()
        elif not want and self._gamer_isolated:
            self._gamer_isolated = False
            self._glass.set_album_aura(self._aura_to_p, self._aura_to_s, self._aura_wash, tertiary=self._aura_to_t)
            self.notifications.set_game_suspended(False)
            self.otp_reader.set_suspended(False)
            self.download_monitor.set_game_suspended(False)
            self.clipboard.set_suspended(not self._modules.get("clipboard", True))
            self.context_service.set_suspended(False)
            self._schedule_next_minute_tick()
            self._update_pulse_rate()
        elif want and force_trim:
            if defer_trim:
                QTimer.singleShot(320, self, _do_trim)
            else:
                self.telemetry.trim_memory()

    def toggle_perf_overlay(self) -> None:
        """Alterna la píldora ultracompacta de temperaturas/rendimiento (Ctrl+Alt+O)."""
        self._perf_overlay_enabled = not self._perf_overlay_enabled
        if self._perf_overlay_enabled:
            if self._perf_overlay is None:
                self._perf_overlay = PerfOverlayWindow()
            metrics = self.vram_guard.read_metrics()
            self._perf_overlay.update_metrics(metrics)
            self._perf_overlay.show()
            self._perf_overlay.reposition()
            self.vram_guard.set_live_hud(True)
        else:
            ov = self._perf_overlay
            self._perf_overlay = None
            if ov is not None:
                try:
                    ov.hide()
                    ov.close()
                    ov.deleteLater()
                except Exception:
                    pass
            self.vram_guard.set_live_hud(self._state == "game_bar")
        if self._game_bar_widget is not None:
            self._game_bar_widget.set_perf_overlay_active(self._perf_overlay_enabled)

    def _on_otp_detected(self, code: str, app_label: str, _target_hwnd: int = 0) -> None:
        if self._gamer_isolated or self._gaming_mode_active or self._paused_for_game:
            return
        self._capture_external_foreground_hwnd()
        ttl_sec = max(5, OTP_TTL_MS // 1000)
        hk = self._otp_paste_hotkey
        hk_hint = f" o {hk}" if hk and hk.lower() != "desactivado" else ""
        self.show_toast(
            f"Código {code}",
            f"Origen: {app_label} • Clic{hk_hint} ({ttl_sec}s)",
            duration_ms=OTP_TTL_MS,
            category="otp",
            badge_text="Pegar",
        )

    def _on_otp_expired(self) -> None:
        if self._state == "toast" and self._toast_category == "otp":
            self.collapse()

    def toggle_game_bar(self) -> None:
        if self._state == "game_bar":
            self.collapse_game_bar()
        else:
            self.open_game_bar(force_over_game=True)

    def open_game_bar(self, force_over_game: bool = False) -> None:
        if self._paused_for_game:
            if not force_over_game:
                return
            self._game_bar_over_paused_game = True
            self.show()
        self._reset_transient_overlay_state(
            clear_toast_text=False,
            stop_hover_and_leave=True,
            reset_outside_ticks=False,
        )

        for w in (self._hub_container, self._minimal_hub, self._quick_ask_widget, self._vram_alert_widget):
            if w is not None:
                w.setVisible(False)
                w.setGraphicsEffect(None)

        created_gb = self._game_bar_widget is None
        gb = self._ensure_game_bar_widget()
        if not created_gb:
            oled_t = self._oled_gaming_theme()
            gb.setStyleSheet(build_stylesheet(oled_t, self._font_scale))
            gb.set_games(self.game_library.get_top_games(limit=8))
            gb.apply_theme(oled_t)
            gb.set_game_context(self._gaming_mode_active, self._active_game_name)
            gb.set_display_profiles(
                self.display_audio.list_profile_entries(),
                self.display_audio.detect_active_profile(),
            )
            gb.set_hdr_monitors(self.display_audio.list_monitors_hdr())
            gb.update_media(self.media.snapshot, self.media.artwork, oled_t)
            if self._last_batteries:
                gb.update_batteries(self._last_batteries)
        gb.switch_tab("perf")
        gb.update_metrics(self.vram_guard.read_metrics())
        if not self._last_batteries:
            self.gamepad_monitor.request_audio_battery_async()
        self.vram_guard.set_live_hud(True)

        hwnd_rect, target_pill = self._window_geometry_for_state("game_bar")
        start_rect = QRectF(self._current_rect) if self._current_rect.width() > 0 else QRectF(target_pill)
        self._morph_anim.stop()
        self._state = "game_bar"
        self._morph_kind = "game_bar"
        self._raw_morph_progress = 0.0
        self._overlap_fade_started = False
        gb.setVisible(False)
        self._pill_clip_host.hide()
        self._capture_expand_snapshot(gb, target_pill)

        self._atomic_set_geometry(hwnd_rect, start_rect, start_rect, target_pill)
        self.gamepad_monitor.set_navigation_mode(True)
        self._sync_gaming_opacity()
        self._sync_gamer_isolation(force_trim=True, defer_trim=True)
        self._update_snow_state()
        self._update_pulse_rate()
        self._start_morph(255, QEasingCurve.Type.Linear)
        self.gamepad_monitor.trigger_haptic("open")
        self.activateWindow()

    def collapse_game_bar(self) -> None:
        if self._state == "game_bar":
            self.gamepad_monitor.trigger_haptic("close")
            self.collapse()

    def _on_batteries_updated(self, payload: dict) -> None:
        self._last_batteries = dict(payload or {})
        if self._game_bar_widget is not None:
            self._game_bar_widget.update_batteries(self._last_batteries)

    def _on_gamepad_right_stick(self, dx: float, dy: float) -> None:
        if self._state == "game_bar" and self._game_bar_widget is not None:
            self._game_bar_widget.scroll_by_right_stick(dx, dy)

    def _on_dpad_action(self, action: str) -> None:
        act = (action or "").strip().lower()
        if self._state == "game_bar" and self._game_bar_widget is not None:
            if act in ("tab_prev", "tab_next"):
                self.gamepad_monitor.trigger_haptic("tab")
            elif act in ("up", "down", "left", "right"):
                self.gamepad_monitor.trigger_haptic("nav")
            elif act == "confirm":
                self.gamepad_monitor.trigger_haptic("confirm")
            elif act == "back":
                self.gamepad_monitor.trigger_haptic("close")
            self._game_bar_widget.navigate(action)
        elif self._state == "vram_alert":
            if act == "confirm":
                self.gamepad_monitor.trigger_haptic("confirm")
                self._close_alert_bottleneck_process()
            elif act == "back":
                self.gamepad_monitor.trigger_haptic("close")
                self._dismiss_vram_alert()

    def switch_to_desktop_mode(self) -> None:
        """Sale del Modo Gamer hacia el hub de escritorio incluso con controles conectados."""
        self._gamer_hub_mode = False
        self._manual_desktop_override = True
        self._game_bar_over_paused_game = False
        if self._state == "game_bar":
            self._morph_anim.stop()
            self.gamepad_monitor.set_navigation_mode(False)
            if self._game_bar_widget is not None:
                self._game_bar_widget.setVisible(False)
                self._game_bar_widget.setGraphicsEffect(None)
        if self._paused_for_game:
            self._sync_gamer_isolation()
            self.hide()
            return
        self._suppress_auto_collapse = True
        try:
            self.expand("home")
            self._sync_gamer_isolation()
            self._update_gamer_return_visibility()
        finally:
            QTimer.singleShot(80, self, lambda: setattr(self, "_suppress_auto_collapse", False))

    def _return_to_gamer_mode(self) -> None:
        self._manual_desktop_override = False
        self._gamer_hub_mode = True
        self._update_gamer_return_visibility()
        self.open_game_bar()
        self._sync_gamer_isolation(force_trim=True)

    def _update_gamer_return_visibility(self) -> None:
        if self._hub_container is not None and getattr(self, "btn_gamer_return", None) is not None:
            self.btn_gamer_return.setVisible(self._connected_controller_count > 0)

    def _on_controller_changed(self, label: str) -> None:
        clean = (label or "").strip()
        if clean:
            self._on_controller_event("connected", clean, max(1, self._connected_controller_count))
        else:
            self._on_controller_event("disconnected", "Control", 0)

    def _fire_pending_phase_toast(self) -> None:
        payload = self._pending_phase_toast
        self._pending_phase_toast = None
        if payload is not None:
            title, sub, dur, cat, badge = payload
            self.show_toast(title, sub, duration_ms=dur, category=cat, badge_text=badge)

    def _on_controller_event(self, event_type: str, label: str, count: int) -> None:
        clean = (label or "").strip() or "Control"
        ev = (event_type or "").strip().lower()
        self._toast_phase_timer.stop()
        self._pending_phase_toast = None

        if ev == "connected":
            self._connected_controller_count = max(1, int(count))
            self._manual_desktop_override = False
            self._gamer_hub_mode = True
            self._destroy_full_hub()
            self._destroy_minimal_hub()
            self.telemetry.trim_memory()
            self._update_gamer_return_visibility()

            self.notifications.push_notification(
                "Gamer Mode",
                clean,
                "Entrando a modo gamer",
                category="gamepad",
                trigger_toast=False,
            )
            self.show_toast(
                clean,
                "Control conectado",
                duration_ms=1900,
                category="gamepad",
                badge_text="PAD",
            )
            sub_phase = (
                f"{clean} • {self._connected_controller_count} controles"
                if self._connected_controller_count > 1
                else f"{clean} listo"
            )
            self._pending_phase_toast = (
                "Entrando a modo gamer",
                sub_phase,
                1800,
                "gamepad",
                "GAMER",
            )
            self._toast_phase_timer.start(1800)
            self._sync_gamer_isolation(force_trim=True)
        else:
            self._connected_controller_count = max(0, int(count))
            self._update_gamer_return_visibility()
            if self._connected_controller_count == 0:
                self._gamer_hub_mode = False
                self._manual_desktop_override = False
                self._sync_gamer_isolation()
                if isinstance(self._last_batteries, dict):
                    self._last_batteries["controllers"] = []
                    self._last_batteries["controller"] = None
                else:
                    self._last_batteries = {"controllers": [], "controller": None}
                if self._game_bar_widget is not None:
                    self._game_bar_widget.update_batteries(self._last_batteries)
                if self._state == "game_bar":
                    self.collapse_game_bar()
                self.notifications.push_notification(
                    "Gamer Mode",
                    "Saliendo de modo gamer",
                    "Controles desconectados • Modo escritorio",
                    category="gamepad",
                    trigger_toast=False,
                )
                self.show_toast(
                    "Saliendo de modo gamer",
                    "Controles desconectados • Modo escritorio",
                    duration_ms=2600,
                    category="gamepad",
                    badge_text="OFF",
                )
            else:
                self.show_toast(
                    f"{clean} desconectado",
                    f"{self._connected_controller_count} control(es) activo(s)",
                    duration_ms=2200,
                    category="gamepad",
                    badge_text="PAD",
                )

    def _on_bluetooth_device_changed(self, connected: bool, dev: dict) -> None:
        info = dict(dev or {})
        name = str(info.get("name") or "Dispositivo Bluetooth")
        pct = info.get("percent")
        if connected:
            badge = f"{int(pct)}%" if pct is not None else "BT ON"
            subtitle = (
                f"Conectado por Bluetooth • Batería {int(pct)}%"
                if pct is not None
                else "Conectado por Bluetooth"
            )
            self.notifications.push_notification(
                "Bluetooth",
                name,
                subtitle,
                category="bluetooth",
                trigger_toast=False,
            )
            self.show_toast(
                name,
                subtitle,
                duration_ms=3400,
                category="bluetooth",
                badge_text=badge,
            )
        else:
            self.notifications.push_notification(
                "Bluetooth",
                f"{name} desconectado",
                "",
                category="bluetooth",
                trigger_toast=False,
            )
            self.show_toast(
                name,
                "Desconectado",
                duration_ms=2600,
                category="bluetooth",
                badge_text="BT OFF",
            )
        if self._game_bar_widget is not None:
            self._game_bar_widget.update_batteries(self.gamepad_monitor.get_batteries())

    def switch_display_profile(self, profile_key: str) -> None:
        if not self._modules.get("monitors", True):
            self.show_toast(
                "Monitores desactivado",
                "Activa el módulo en Ajustes",
                duration_ms=2800,
                category="warning",
                badge_text="OFF",
            )
            return
        if self._game_bar_widget is not None:
            self._game_bar_widget.set_display_switching(True)
        self.display_audio.switch_profile(profile_key)

    def switch_display_profile_slot(self, slot_idx: int) -> None:
        if not self._modules.get("monitors", True):
            self.show_toast(
                "Monitores desactivado",
                "Activa el módulo en Ajustes",
                duration_ms=2800,
                category="warning",
                badge_text="OFF",
            )
            return
        entry = self.display_audio.get_profile_by_slot(slot_idx)
        if entry is None:
            self.show_toast(
                f"Atajo {slot_idx + 1} vacío",
                "Guarda un perfil en Configuración → Pantallas",
                duration_ms=2800,
                category="display",
                badge_text=f"#{slot_idx + 1}",
            )
            return
        self.switch_display_profile(str(entry["id"]))

    def _quick_capture_display_profile(self) -> None:
        n = len(self.display_audio.list_profile_entries()) + 1
        entry = self.display_audio.capture_profile(f"Perfil {n}")
        self.show_toast(
            "Perfil guardado",
            str(entry.get("name") or f"Perfil {n}"),
            duration_ms=2600,
            category="display",
            badge_text="OK",
        )

    def open_display_settings(self) -> None:
        win = self.open_settings_window(open_integrations=False)
        if win is not None:
            win.settings_tab.open_displays()

    def _on_display_profiles_changed(self) -> None:
        if self._game_bar_widget is not None:
            self._game_bar_widget.set_display_profiles(
                self.display_audio.list_profile_entries(),
                self.display_audio.detect_active_profile(),
            )
        if self._settings_window is not None:
            self._settings_window.settings_tab.refresh_display_profiles()

    def toggle_monitor_hdr(self, target_id: Optional[int] = None) -> None:
        if not self._modules.get("monitors", True):
            self.show_toast(
                "Monitores desactivado",
                "Activa el módulo en Ajustes",
                duration_ms=2600,
                category="warning",
                badge_text="OFF",
            )
            return
        ok, msg, new_state = self.display_audio.toggle_monitor_hdr(target_id)
        self.gamepad_monitor.trigger_haptic("toggle")
        if self._game_bar_widget is not None:
            self._game_bar_widget.set_hdr_monitors(self.display_audio.list_monitors_hdr())
            self._game_bar_widget.set_status_text(msg)
        if self._state not in ("game_bar", "vram_alert") and not self._gaming_mode_active:
            self.show_toast(
                "HDR Activado" if (ok and new_state) else ("HDR Desactivado" if ok else "HDR"),
                msg,
                duration_ms=2600,
                category="display" if ok else "warning",
                badge_text="HDR",
            )

    def _on_display_profile_switched(self, ok: bool, info: str) -> None:
        QTimer.singleShot(400, self, self._refresh_oled_monitor_state)
        if self._game_bar_widget is not None:
            self._game_bar_widget.set_display_feedback(ok, info)
            if ok:
                self._game_bar_widget.set_active_display_profile(self.display_audio.detect_active_profile())
                self._game_bar_widget.set_hdr_monitors(self.display_audio.list_monitors_hdr())
        if self._state not in ("game_bar", "vram_alert") and not self._gaming_mode_active:
            cat = "display" if ok else "alert"
            badge = "OK" if ok else "ERR"
            sub = self.display_audio.profile_label(info) if ok else info
            self.show_toast(
                "Pantalla y Audio" if ok else "Error de Perfil",
                sub,
                duration_ms=2800,
                category=cat,
                badge_text=badge,
            )

    def _on_vram_metrics_updated(self, metrics: dict) -> None:
        if self._state == "game_bar" and self._game_bar_widget is not None:
            self._game_bar_widget.update_metrics(metrics)
        if self._perf_overlay is not None and self._perf_overlay_enabled:
            self._perf_overlay.update_metrics(metrics)

    def _on_open_playnite(self) -> None:
        ok, msg = launch_or_focus_playnite()
        if self._game_bar_widget is not None:
            self._game_bar_widget.set_status_text(msg)
        if ok:
            QTimer.singleShot(280, self, self.collapse_game_bar)

    def _on_resource_alert(self, payload: dict) -> None:
        if self._paused_for_game or self._state == "game_bar":
            return
        self._active_vram_alert = dict(payload or {})
        self._hover_timer.stop()
        self._leave_watch_timer.stop()
        self._toast_timer.stop()
        self._stop_active_fade()
        self._compact_resizing = False
        self._collapse_snapshot = None
        self._collapse_snapshot_rect = QRectF()

        for w in (self._hub_container, self._minimal_hub, self._quick_ask_widget, self._game_bar_widget):
            if w is not None:
                w.setVisible(False)
                w.setGraphicsEffect(None)

        va = self._ensure_vram_alert_widget()
        oled_t = self._oled_gaming_theme()
        va.setStyleSheet(build_stylesheet(oled_t, self._font_scale))
        va.apply_theme(oled_t)
        va.set_alert(self._active_vram_alert)

        hwnd_rect, target_pill = self._window_geometry_for_state("vram_alert")
        start_rect = QRectF(self._current_rect) if self._current_rect.width() > 0 else QRectF(target_pill)
        self._morph_anim.stop()
        self._state = "vram_alert"
        self._morph_kind = "vram_alert"
        self._raw_morph_progress = 0.0
        self._overlap_fade_started = False
        va.setVisible(False)
        self._pill_clip_host.hide()
        self._capture_expand_snapshot(va, target_pill)

        self._atomic_set_geometry(hwnd_rect, start_rect, start_rect, target_pill)
        self.gamepad_monitor.set_navigation_mode(True)
        self._sync_gaming_opacity()
        self._sync_gamer_isolation(force_trim=True)
        self._start_morph(ANIM_EXPAND_MS, QEasingCurve.Type.OutCubic)
        self.gamepad_monitor.trigger_haptic("alert")
        self._vram_alert_timer.start(VRAM_ALERT_DURATION_MS)

    def _close_alert_bottleneck_process(self) -> None:
        payload = self._active_vram_alert or {}
        top = payload.get("top_process") if isinstance(payload, dict) else None
        if not isinstance(top, dict) or not top.get("pid"):
            self._dismiss_vram_alert()
            return
        pid = int(top["pid"])
        name = str(top.get("name") or "")
        ok, msg = close_process_cleanly(pid, expected_exe_name=name)
        if self._vram_alert_widget is not None:
            self._vram_alert_widget.set_status(msg)
        self._vram_alert_timer.start(900 if ok else 2000)

    def _dismiss_vram_alert(self) -> None:
        self._vram_alert_timer.stop()
        self._active_vram_alert = None
        if self._state == "vram_alert":
            self.collapse()

    def _trigger_click_pulse(self) -> None:
        self._click_pulse_anim.stop()
        self._click_pulse_anim.start()

    def focus_media_app(self) -> None:
        """Ejecuta pulso táctil (120 ms) y trae al frente la app SMTC cacheada sin consultar WinRT."""
        self._trigger_click_pulse()
        aumid = self.media.cached_source_aumid
        app_name = self.media.snapshot.app_name
        if not aumid and not app_name:
            return
        QTimer.singleShot(
            45,
            lambda a=aumid, n=app_name: focus_app_by_aumid(a, fallback_app_name=n),
        )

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
                if msg.message == 0x0021 and self._state == "toast" and self._toast_category == "otp":
                    # WM_MOUSEACTIVATE -> MA_NOACTIVATE (3): no robar foco de la ventana donde se va a pegar
                    return True, 3
            except Exception:
                pass
        return super().nativeEvent(eventType, message)

    def enterEvent(self, event) -> None:
        self._capture_external_foreground_hwnd()
        if self._state == "toast" and self._toast_actions:
            if self._toast_timer.isActive():
                self._toast_paused_remaining_ms = max(1800, self._toast_timer.remainingTime())
                self._toast_timer.stop()
                self._toast_hover_paused = True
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
        if self._state == "toast" and self._toast_hover_paused:
            self._toast_hover_paused = False
            self._toast_hovered_idx = -1
            self.setCursor(Qt.CursorShape.ArrowCursor)
            rem = max(1500, self._toast_paused_remaining_ms)
            self._toast_started_mono = time.monotonic()
            self._toast_duration_ms = rem
            self._toast_timer.start(rem)
            self.update()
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
        if not self._modules.get("shelf", True) or self._outgoing_drag_active or event.source() is not None:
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
        if event.button() == Qt.MouseButton.RightButton and self._state == "toast":
            self._toast_timer.stop()
            self._toast_actions = []
            self._toast_hovered_idx = -1
            self._toast_hover_paused = False
            self.setCursor(Qt.CursorShape.ArrowCursor)
            self.collapse()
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
            if self._state == "toast" and self._toast_category == "otp" and self.otp_reader.has_active_otp:
                target_hwnd = self._capture_external_foreground_hwnd()
                if self.otp_reader.paste_active_otp(target_hwnd=target_hwnd):
                    self._toast_timer.stop()
                    self.collapse()
                return
            if self._state == "toast" and self._toast_actions:
                rects = compute_toast_action_rects(self._current_rect, self._toast_actions, self._font_scale)
                pos = event.position()
                chosen: Optional[ToastAction] = None
                for act, a_rect in zip(self._toast_actions, rects):
                    if a_rect.contains(pos):
                        chosen = act
                        break
                if chosen is None and self._toast_actions[0].primary:
                    chosen = self._toast_actions[0]
                if chosen is not None:
                    cb = chosen.callback
                    self._toast_timer.stop()
                    self._toast_actions = []
                    self._toast_hovered_idx = -1
                    self._toast_hover_paused = False
                    self.setCursor(Qt.CursorShape.ArrowCursor)
                    if cb is not None:
                        cb()
                    if self._state == "toast":
                        self.collapse()
                    return
            if self._state in ("compact", "toast"):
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
                    and event.position().x() <= self._current_rect.left() + 86.0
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

    def mouseMoveEvent(self, event) -> None:
        if self._drag_active:
            dx = int(event.globalPosition().x()) - self._drag_start_x
            self._x_offset = self._drag_start_offset + dx
            self._position_window_for_state(self._state, snap_rect=True)
            return
        if self._state == "toast" and self._toast_actions:
            rects = compute_toast_action_rects(self._current_rect, self._toast_actions, self._font_scale)
            pos = event.position()
            hov = -1
            for idx, a_rect in enumerate(rects):
                if a_rect.contains(pos):
                    hov = idx
                    break
            if hov != self._toast_hovered_idx:
                self._toast_hovered_idx = hov
                self.setCursor(Qt.CursorShape.PointingHandCursor if hov >= 0 else Qt.CursorShape.ArrowCursor)
                self.update()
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
        p = QPainter(self)
        try:
            anim_running = self._morph_anim.state() == QPropertyAnimation.State.Running or bool(self._morph_kind)
            # Limpiar explícitamente el backing store alfa para impedir ghosting/estelas en morph
            p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
            if (
                not anim_running
                and self._current_rect == self._last_painted_rect
                and event is not None
                and not event.rect().isEmpty()
            ):
                p.fillRect(event.rect(), Qt.GlobalColor.transparent)
            else:
                p.fillRect(0, 0, self.width(), self.height(), Qt.GlobalColor.transparent)
                self._last_painted_rect = QRectF(self._current_rect)
            p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
            self._paint_surface(p, self.width(), self.height())
        finally:
            p.end()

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
        if opacity <= 0.01:
            return
        p.save()
        clip = QPainterPath()
        clip.addRoundedRect(draw_rect, r_val, r_val)
        p.setClipPath(clip)
        p.setOpacity(max(0.0, min(1.0, opacity)))
        toast_prog = 0.0
        if toast_t and self._toast_duration_ms > 0:
            elapsed_ms = (time.monotonic() - self._toast_started_mono) * 1000.0
            toast_prog = max(0.0, min(1.0, 1.0 - elapsed_ms / float(self._toast_duration_ms)))
        paint_compact_pill_content(
            painter=p,
            pill_rect=draw_rect,
            theme=pill_theme,
            media=self.media.snapshot,
            artwork=self.media.artwork,
            active_lyric=self._active_lyric_line,
            weather=self.weather.current_weather if self._modules["weather"] else {},
            pomo_running=bool(self._modules["pomodoro"] and self.pomodoro.is_running),
            pomo_text=self.pomodoro.formatted_time(),
            pomo_progress=pomo_prog,
            next_event_title="",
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
            gaming_mode=self._gaming_mode_active,
            toast_category=self._toast_category if toast_t else "info",
            toast_badge=self._toast_badge if toast_t else "",
            toast_progress=toast_prog,
            download_info=self._active_download,
            audio_bands=self._audio_bands,
            beat_energy=self._audio_beat,
            audio_intensity=self._music_aura_intensity / 100.0,
            toast_actions=self._toast_actions if toast_t else None,
            toast_hovered_idx=self._toast_hovered_idx if toast_t else -1,
            context_label=self._current_context.label if self._contextual_mode else "",
            context_icon=self._current_context.icon_name if self._contextual_mode else "",
            context_accent=self._current_context.accent_hex if self._contextual_mode else "",
            pending_todos=self._pending_todos_count,
        )
        p.restore()

    def _paint_collapse_snapshot_layer(self, p: QPainter, draw_rect: QRectF, opacity: float, r_val: float) -> None:
        if self._collapse_snapshot is None or self._collapse_snapshot.isNull() or opacity <= 0.01:
            return
        p.save()
        clip = QPainterPath()
        clip.addRoundedRect(draw_rect, r_val, r_val)
        p.setClipPath(clip)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        p.setOpacity(max(0.0, min(1.0, opacity)))
        p.drawPixmap(self._collapse_snapshot_rect.topLeft(), self._collapse_snapshot)
        p.restore()

    def _paint_expand_snapshot_layer(self, p: QPainter, draw_rect: QRectF, opacity: float, r_val: float) -> None:
        if self._expand_snapshot is None or self._expand_snapshot.isNull() or opacity <= 0.01:
            return
        p.save()
        clip = QPainterPath()
        clip.addRoundedRect(draw_rect, r_val, r_val)
        p.setClipPath(clip)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        p.setOpacity(max(0.0, min(1.0, opacity)))
        top_pad = 0.0 if self._is_notch_mode else 6.0
        dx = draw_rect.center().x() - self._expand_snapshot_rect.width() * 0.5
        dy = draw_rect.top() + top_pad
        p.drawPixmap(QPointF(dx, dy), self._expand_snapshot)
        p.restore()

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
        """Pinta transiciones orb/micro y devuelve True si completó el frame."""
        if self._morph_kind == "to_orb":
            r_start = r_hub if self._collapse_snapshot is not None else r_pill
            radius = r_start + (r_orb - r_start) * t_prog
            if t_prog < 0.72:
                p.save()
                p.setOpacity(max(0.0, 1.0 - t_prog / 0.72))
                self._glass.paint_island_shell(
                    painter=p,
                    rect=draw_rect,
                    radius=radius,
                    theme=pill_theme,
                    is_compact=True,
                    glass_opacity=self._glass_opacity / 100.0,
                    aura_strength=1.0,
                    oled_mix=self._oled_mix,
                    gaming_oled=self._gaming_mode_active,
                )
                p.restore()
            if t_prog < 0.45:
                fade_out = 1.0 - t_prog / 0.45
                if self._collapse_snapshot is not None:
                    self._paint_collapse_snapshot_layer(p, draw_rect, fade_out, radius)
                else:
                    self._paint_compact_contents(p, draw_rect, pill_theme, pomo_prog, wave_cols, shelf_cnt, fade_out, radius)
            if t_prog >= 0.35:
                p.save()
                p.setOpacity(min(1.0, (t_prog - 0.35) / 0.65))
                paint_orb_content(
                    painter=p,
                    orb_rect=draw_rect,
                    theme=pill_theme,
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
            return True

        if self._morph_kind == "from_orb":
            radius = r_orb + (r_pill - r_orb) * t_prog
            if t_prog > 0.25:
                p.save()
                p.setOpacity(min(1.0, (t_prog - 0.25) / 0.75))
                self._glass.paint_island_shell(
                    painter=p,
                    rect=draw_rect,
                    radius=radius,
                    theme=pill_theme,
                    is_compact=True,
                    glass_opacity=self._glass_opacity / 100.0,
                    aura_strength=1.0,
                    oled_mix=self._oled_mix,
                    gaming_oled=self._gaming_mode_active,
                )
                p.restore()
            if t_prog < 0.45:
                p.save()
                p.setOpacity(max(0.0, 1.0 - t_prog / 0.45))
                paint_orb_content(
                    painter=p,
                    orb_rect=draw_rect,
                    theme=pill_theme,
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
                self._paint_compact_contents(
                    p, draw_rect, pill_theme, pomo_prog, wave_cols, shelf_cnt,
                    min(1.0, (t_prog - 0.40) / 0.60), radius,
                )
            return True

        if self._morph_kind == "to_micro":
            radius = min(draw_rect.height() / 2.0, r_pill)
            if t_prog < 0.75:
                p.save()
                p.setOpacity(max(0.0, 1.0 - t_prog / 0.75))
                self._glass.paint_island_shell(
                    painter=p,
                    rect=draw_rect,
                    radius=radius,
                    theme=pill_theme,
                    is_compact=True,
                    glass_opacity=self._glass_opacity / 100.0,
                    aura_strength=1.0,
                    oled_mix=self._oled_mix,
                    gaming_oled=self._gaming_mode_active,
                )
                p.restore()
            if t_prog < 0.40:
                fade_out = 1.0 - t_prog / 0.40
                if self._collapse_snapshot is not None:
                    self._paint_collapse_snapshot_layer(p, draw_rect, fade_out, radius)
                else:
                    self._paint_compact_contents(p, draw_rect, pill_theme, pomo_prog, wave_cols, shelf_cnt, fade_out, radius)
            if t_prog >= 0.35:
                paint_fullscreen_micro(p, draw_rect, self._theme, opacity=min(1.0, (t_prog - 0.35) / 0.65))
            return True

        if self._morph_kind == "from_micro":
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
                        theme=pill_theme,
                        media=self.media.snapshot,
                        artwork=self.media.artwork,
                        unread_notifs=self.notifications.unread_count,
                        aura_colors=self._glass.aura_colors(),
                        spin_angle=self._orb_spin_angle,
                    )
                    p.restore()
                return True
            if t_prog > 0.20:
                p.save()
                p.setOpacity(min(1.0, (t_prog - 0.20) / 0.80))
                self._glass.paint_island_shell(
                    painter=p,
                    rect=draw_rect,
                    radius=radius,
                    theme=pill_theme,
                    is_compact=True,
                    glass_opacity=self._glass_opacity / 100.0,
                    aura_strength=1.0,
                    oled_mix=self._oled_mix,
                    gaming_oled=self._gaming_mode_active,
                )
                p.restore()
            if t_prog < 0.35:
                paint_fullscreen_micro(p, draw_rect, self._theme, opacity=1.0 - t_prog / 0.35)
            if t_prog >= 0.35:
                self._paint_compact_contents(
                    p, draw_rect, pill_theme, pomo_prog, wave_cols, shelf_cnt,
                    min(1.0, (t_prog - 0.35) / 0.65), radius,
                )
            return True

        return False

    def _paint_surface(self, p: QPainter, surf_w: int, surf_h: int) -> None:
        anim_running = self._morph_anim.state() == QPropertyAnimation.State.Running
        is_animating = anim_running or bool(self._morph_kind)
        t_prog = self._raw_morph_progress if anim_running else (0.0 if self._morph_kind else 1.0)
        eff_theme = self._effective_theme()
        media_theme = self._media_theme()
        pill_theme = self._pill_theme()

        if self._state == "orb" and not is_animating:
            paint_orb_content(
                painter=p,
                orb_rect=self._current_rect,
                theme=pill_theme,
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
        if self._click_pulse > 0.005:
            dx = 2.5 * self._click_pulse
            dy = 1.6 * self._click_pulse
            draw_rect = draw_rect.adjusted(dx, dy, -dx, -dy)
        pomo_prog = (
            (self.pomodoro.remaining_sec / self.pomodoro.total_sec)
            if self.pomodoro.total_sec > 0
            else 0.0
        )
        wave_cols = (
            (QColor(eff_theme.accent), QColor(eff_theme.accent).darker(135))
            if self._gaming_mode_active
            else self._glass.aura_colors()
        )
        shelf_cnt = len(self.shelf_ocr.items) if self._modules["shelf"] else 0

        r_pill = min(draw_rect.height() / 2.0, 22.0)
        r_hub = float(eff_theme.corner_radius)
        r_orb = min(draw_rect.width(), draw_rect.height()) / 2.0

        # Transiciones especiales: Modo Bolita y Pantalla Completa
        if is_animating and self._paint_special_morph_transition(
            p, draw_rect, pill_theme, pomo_prog, wave_cols, shelf_cnt, t_prog, r_pill, r_hub, r_orb
        ):
            return

        is_compact_like = self._state in ("compact", "toast")
        collapsing_non_oled = bool(
            is_animating and self._morph_kind == "collapse" and not self._is_oled_music_compact()
        )
        use_compact_shell = is_compact_like and not collapsing_non_oled
        if self._state == "quick_ask" and not is_animating:
            radius = 24.0
        elif is_animating and self._morph_kind == "expand":
            radius = r_pill + (r_hub - r_pill) * t_prog
        elif is_animating and self._morph_kind == "collapse":
            radius = r_hub + (r_pill - r_hub) * t_prog
        elif is_animating and self._morph_kind in ("quick_ask", "game_bar", "vram_alert"):
            target_r = 24.0 if self._morph_kind == "quick_ask" else 20.0
            radius = r_pill + (target_r - r_pill) * t_prog
        elif is_animating and self._morph_kind == "mode_switch":
            radius = r_hub
        elif self._state in ("game_bar", "vram_alert"):
            radius = 20.0
        elif is_compact_like:
            radius = r_pill
        else:
            radius = r_hub

        is_gaming_surface = bool(
            self._gaming_mode_active
            or self._state in ("game_bar", "vram_alert")
            or (is_animating and self._morph_kind in ("game_bar", "vram_alert"))
        )
        if is_gaming_surface:
            shell_theme = self._oled_gaming_theme()
            shell_aura_strength = 0.0
        elif use_compact_shell:
            # La píldora compacta siempre hereda el estilo de Aura del Álbum
            shell_theme = pill_theme
            shell_aura_strength = 1.0
        else:
            shell_theme = (
                media_theme
                if (self._aura_enabled() and self._aura_strength > 0.001)
                else eff_theme
            )
            shell_aura_strength = self._aura_strength if self._aura_enabled() else 1.0

        aura_reactive = bool(
            use_compact_shell
            and not is_gaming_surface
            and (not is_animating or self._compact_resizing)
            and self.media.snapshot.source != "none"
            and self._audio_reactive_waves
            and (
                self.media.snapshot.is_playing
                or self._aura_bass > 0.006
                or self._aura_mid > 0.006
                or self._aura_high > 0.006
            )
        )
        self._glass.paint_island_shell(
            painter=p,
            rect=draw_rect,
            radius=radius,
            theme=shell_theme,
            is_compact=use_compact_shell,
            glass_opacity=self._glass_opacity / 100.0,
            aura_strength=shell_aura_strength,
            oled_mix=self._oled_mix if (use_compact_shell and not is_gaming_surface) else 0.0,
            drop_burst=self._drop_burst,
            clip_pulse=self._clip_pulse,
            gaming_oled=is_gaming_surface,
            click_pulse=self._click_pulse,
            audio_bass=self._aura_bass,
            audio_mid=self._aura_mid,
            audio_high=self._aura_high,
            audio_phase=self._aura_drift_phase,
            audio_reactive=aura_reactive,
            audio_intensity=self._music_aura_intensity / 100.0,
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
            if t_prog < 0.40:
                self._paint_collapse_snapshot_layer(p, draw_rect, 1.0 - t_prog / 0.40, radius)
            if t_prog >= 0.35:
                self._paint_expand_snapshot_layer(p, draw_rect, min(1.0, (t_prog - 0.35) / 0.65), radius)
            return

        if is_animating and self._morph_kind == "collapse":
            if t_prog < 0.42:
                self._paint_collapse_snapshot_layer(p, draw_rect, 1.0 - t_prog / 0.42, radius)
            if t_prog > 0.48:
                self._paint_compact_contents(
                    p, draw_rect, pill_theme, pomo_prog, wave_cols, shelf_cnt,
                    min(1.0, (t_prog - 0.48) / 0.52), radius,
                )
            return

        if is_animating and self._morph_kind in ("expand", "game_bar", "vram_alert", "quick_ask"):
            if t_prog < 0.32:
                self._paint_compact_contents(
                    p, draw_rect, pill_theme, pomo_prog, wave_cols, shelf_cnt,
                    1.0 - t_prog / 0.32, radius,
                )
            if t_prog >= 0.28:
                self._paint_expand_snapshot_layer(p, draw_rect, min(1.0, (t_prog - 0.28) / 0.72), radius)
            return

        if is_compact_like and (not is_animating or self._compact_resizing):
            self._paint_compact_contents(
                p,
                draw_rect,
                pill_theme,
                pomo_prog,
                wave_cols,
                shelf_cnt,
                1.0,
                radius,
                toast_t=self._toast_title if self._state == "toast" else "",
                toast_s=self._toast_subtitle if self._state == "toast" else "",
            )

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
            self._launcher_close_timer,
            self._toast_timer,
            self._toast_banner_timer,
            self._toast_phase_timer,
            self._hover_timer,
            self._compact_pulse_timer,
            self._pixel_shift_timer,
            self._vram_alert_timer,
            self._minute_timer,
            self._leave_watch_timer,
            self._telemetry_timer,
            self._recent_clip_timer,
            self._ext_screenshot_timer,
            self._discord_game_hide_timer,
            self._snow_timer,
        ):
            _safe_call("stop_timer", timer.stop)
        for anim in (
            self._morph_anim,
            self._aura_anim,
            self._aura_mix_anim,
            self._hover_glow_anim,
            self._oled_mix_anim,
            self._lyric_fade_anim,
            self._drop_burst_anim,
            self._clip_pulse_anim,
            self._orb_pulse_anim,
            self._click_pulse_anim,
            self._opacity_anim,
        ):
            _safe_call("stop_anim", anim.stop)
        _safe_call("stop_active_fade", self._stop_active_fade)
        _safe_call("destroy_quick_ask", lambda: self._destroy_quick_ask_widget(force=True))
        _safe_call("destroy_game_bar", self._destroy_game_bar_widget)
        _safe_call("destroy_vram_alert", self._destroy_vram_alert_widget)
        _safe_call("destroy_full_hub", self._destroy_full_hub)
        _safe_call("destroy_minimal_hub", self._destroy_minimal_hub)
        _safe_call("unregister_otp_paste_hotkey", self.unregister_otp_paste_hotkey)
        _safe_call("otp_reader.shutdown", self.otp_reader.shutdown)
        _safe_call("shelf_ocr.clear_temporary", self.shelf_ocr.clear_temporary)
        if self._perf_overlay is not None:
            ov = self._perf_overlay
            self._perf_overlay = None

            def _close_ov() -> None:
                ov.hide()
                ov.close()
                ov.deleteLater()

            _safe_call("perf_overlay.close", _close_ov)
        if self._screenshot_editor is not None:
            ed = self._screenshot_editor
            self._screenshot_editor = None
            _safe_call("screenshot_editor.close", ed.close)
        if self._settings_window is not None:
            sw = self._settings_window
            self._settings_window = None
            _safe_call("settings_window.close", sw.close)
        self._bg_cancel_event.set()
        for bg_t in list(self._bg_threads):
            if bg_t.is_alive():
                bg_t.join(timeout=1.5)
        self._bg_threads.clear()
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
