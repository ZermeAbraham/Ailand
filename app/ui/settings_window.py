"""Ventana independiente de Configuración (OLED Obsidian Minimal / Glass Adaptado), estilo nativo Windows 11 sin semáforos ni sidebar."""

from __future__ import annotations

from typing import Callable, Optional

from PySide6.QtCore import QRectF, Qt, Signal
from PySide6.QtGui import QColor, QGuiApplication, QLinearGradient, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QVBoxLayout, QWidget

from app.config import DEFAULT_OTP_PASTE_HOTKEY
from app.services.gemini_service import GeminiService
from app.themes import ThemeSpec, build_stylesheet, parse_css_color
from app.ui.settings_tab import SettingsTab
from modules.display_audio import DisplayAudioManager


def _clean_settings_qss(theme: ThemeSpec) -> str:
    """QSS unificado minimalista (sin cian eléctrico, sin semáforos macOS y sin cajas agrupadas)."""
    is_dark = theme.is_dark
    seg_bg = "rgba(255, 255, 255, 16)" if is_dark else "rgba(20, 24, 33, 12)"
    seg_active_bg = "#FFFFFF" if is_dark else "#141821"
    seg_active_fg = "#0A0A0D" if is_dark else "#FFFFFF"
    row_sep = "rgba(255, 255, 255, 18)" if is_dark else "rgba(20, 24, 33, 18)"
    keycap_bg = "rgba(255, 255, 255, 18)" if is_dark else "rgba(20, 24, 33, 12)"
    banner_bg = "rgba(255, 255, 255, 14)" if is_dark else "rgba(20, 24, 33, 10)"
    tile_bg = "rgba(255, 255, 255, 10)" if is_dark else "rgba(20, 24, 33, 8)"
    tile_active_bg = "rgba(255, 255, 255, 22)" if is_dark else "rgba(20, 24, 33, 18)"
    tile_active_bdr = "#FFFFFF" if is_dark else "#141821"
    win_btn_hover = "rgba(255, 255, 255, 22)" if is_dark else "rgba(20, 24, 33, 16)"

    return f"""
    QFrame#SettingsRootPane {{
        background-color: transparent;
        border: none;
    }}
    QLabel#MacBrandBadge {{
        background-color: transparent;
        border: none;
        border-radius: 6px;
    }}
    QLabel#MacSidebarTitle {{
        font-size: 13px;
        font-weight: 700;
        color: {theme.text_primary};
    }}
    QLabel#MacSidebarSub {{
        font-size: 11px;
        color: {theme.text_muted};
    }}
    QPushButton#WinCtrlBtn {{
        background-color: transparent;
        border: none;
        border-radius: 8px;
        padding: 0px;
    }}
    QPushButton#WinCtrlBtn:hover {{
        background-color: {win_btn_hover};
    }}
    QPushButton#WinCtrlCloseBtn {{
        background-color: transparent;
        border: none;
        border-radius: 8px;
        padding: 0px;
    }}
    QPushButton#WinCtrlCloseBtn:hover {{
        background-color: rgba(229, 115, 115, 68);
    }}
    QLabel#MacSectionHdr {{
        font-size: 10px;
        font-weight: 700;
        letter-spacing: 0.7px;
        color: {theme.text_muted};
    }}
    QFrame#MacGroup {{
        background-color: transparent;
        border: none;
        border-radius: 0px;
    }}
    QFrame#SettingsRowCard {{
        background-color: {tile_bg};
        border: none;
        border-radius: 12px;
    }}
    QFrame#MacRowSep {{
        background-color: {row_sep};
        border: none;
    }}
    QLabel#MacRowTitle {{
        font-size: 12px;
        font-weight: 600;
        color: {theme.text_primary};
    }}
    QLabel#MacRowSub {{
        font-size: 11px;
        color: {theme.text_muted};
    }}
    QLabel#MacIconPill {{
        background-color: {seg_bg};
        border: none;
        border-radius: 8px;
    }}
    QFrame#MacSegBox {{
        background-color: {seg_bg};
        border: none;
        border-radius: 10px;
    }}
    QPushButton#MacSegBtn {{
        background-color: transparent;
        border: none;
        border-radius: 8px;
        padding: 4px 11px;
        font-size: 11px;
        font-weight: 500;
        color: {theme.text_secondary};
    }}
    QPushButton#MacSegBtn:hover {{
        color: {theme.text_primary};
    }}
    QPushButton#MacSegBtn[active="true"] {{
        background-color: {seg_active_bg};
        border: none;
        color: {seg_active_fg};
        font-weight: 700;
    }}
    QPushButton#MacThemeTile {{
        background-color: {tile_bg};
        border: 1.5px solid transparent;
        border-radius: 12px;
        padding: 0px;
    }}
    QPushButton#MacThemeTile:hover {{
        background-color: {tile_active_bg};
    }}
    QPushButton#MacThemeTile[active="true"] {{
        background-color: {tile_active_bg};
        border: 1.5px solid {tile_active_bdr};
    }}
    QLabel#MacThemeName {{
        font-size: 11px;
        font-weight: 600;
        color: {theme.text_primary};
    }}
    QFrame#MacBanner {{
        background-color: {banner_bg};
        border: none;
        border-radius: 12px;
    }}
    QLabel#MacKeycap {{
        background-color: {keycap_bg};
        border: none;
        border-radius: 7px;
        padding: 3px 9px;
        font-size: 11px;
        font-weight: 600;
        color: {theme.text_secondary};
    }}
    QComboBox {{
        background-color: {seg_bg};
        border: none;
        border-radius: 9px;
        padding: 5px 10px;
        color: {theme.text_primary};
        font-size: 12px;
    }}
    """


class SettingsWindow(QWidget):
    """Ventana independiente de Configuración de Ailand alineada al tema activo (0 MB al cerrarse)."""

    closed = Signal()

    def __init__(
        self,
        gemini: GeminiService,
        current_theme_id: str,
        theme: ThemeSpec,
        font_scale: float,
        ui_mode: str,
        font_scale_key: str,
        is_notch_mode: bool,
        hover_to_open: bool,
        auto_close_on_leave: bool,
        glass_opacity: int,
        show_lyrics: bool,
        snow_effect: bool,
        audio_reactive_waves: bool,
        fullscreen_behavior: str,
        game_mode_action: str,
        clipboard_limits: tuple[int, int],
        on_theme_selected: Callable[[str], None],
        on_ui_mode: Callable[[str], None],
        on_font_scale: Callable[[str], None],
        on_notch_mode: Callable[[bool], None],
        on_hover_mode: Callable[[bool], None],
        on_leave_close_mode: Callable[[bool], None],
        on_glass_opacity: Callable[[int], None],
        on_show_lyrics: Callable[[bool], None],
        on_snow_effect: Callable[[bool], None],
        on_audio_waves: Callable[[bool], None],
        on_fullscreen_behavior: Callable[[str], None],
        on_game_mode_action: Callable[[str], None],
        on_clipboard_limits: Callable[[int, int], None],
        on_toast: Callable[[str, str], None],
        modules_state: Optional[dict[str, bool]] = None,
        on_module_toggled: Optional[Callable[[str, bool], None]] = None,
        on_check_updates: Optional[Callable[[], None]] = None,
        on_install_update: Optional[Callable[[], None]] = None,
        otp_imap_config: Optional[dict] = None,
        on_otp_imap_changed: Optional[Callable[[dict], None]] = None,
        on_otp_imap_cleared: Optional[Callable[[], None]] = None,
        on_otp_imap_test: Optional[Callable[[str, str, int, str, str], tuple[bool, str]]] = None,
        otp_paste_hotkey: str = DEFAULT_OTP_PASTE_HOTKEY,
        on_otp_paste_hotkey_changed: Optional[Callable[[str], tuple[bool, str]]] = None,
        otp_diagnostic: Optional[dict] = None,
        mascot_animations_enabled: bool = True,
        on_mascot_animations_enabled: Optional[Callable[[bool], None]] = None,
        gamepad_haptics: bool = True,
        on_gamepad_haptics: Optional[Callable[[bool], None]] = None,
        auto_close_launchers: bool = False,
        on_auto_close_launchers: Optional[Callable[[bool], None]] = None,
        robot_name: str = "Ailo",
        on_robot_name: Optional[Callable[[str], None]] = None,
        music_aura_intensity: int = 35,
        on_music_aura_intensity: Optional[Callable[[int], None]] = None,
        display_audio: Optional[DisplayAudioManager] = None,
        on_apply_display_profile: Optional[Callable[[str], None]] = None,
        default_currency: Optional[str] = None,
        on_default_currency: Optional[Callable[[str], None]] = None,
        notif_listener_enabled: bool = False,
        on_notif_listener_enabled: Optional[Callable[[bool], None]] = None,
        otp_reader_enabled: bool = False,
        on_otp_reader_enabled: Optional[Callable[[bool], None]] = None,
        otp_allow_any_app: bool = False,
        on_otp_allow_any_app: Optional[Callable[[bool], None]] = None,
        on_recheck_notif_permission: Optional[Callable[[], None]] = None,
        on_test_otp_demo: Optional[Callable[[], None]] = None,
        show_home_diagnostics: bool = True,
        on_show_home_diagnostics: Optional[Callable[[bool], None]] = None,
        contextual_mode: bool = True,
        on_contextual_mode: Optional[Callable[[bool], None]] = None,
        contextual_suggestions: bool = True,
        on_contextual_suggestions: Optional[Callable[[bool], None]] = None,
        app_launch_animations: bool = True,
        on_app_launch_animations: Optional[Callable[[bool], None]] = None,
        app_launch_return_style: str = "crt",
        on_app_launch_return_style: Optional[Callable[[str], None]] = None,
        on_preview_app_launch: Optional[Callable[[str], None]] = None,
        discord_service=None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._theme = theme
        self._font_scale = font_scale
        self._drag_pos = None

        self.setWindowTitle("Ailand — Configuración")
        self.setWindowFlags(Qt.WindowType.Window | Qt.WindowType.FramelessWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        self.resize(800, 580)

        scr = QGuiApplication.primaryScreen()
        if scr is not None:
            g = scr.availableGeometry()
            self.move(g.center().x() - self.width() // 2, g.center().y() - self.height() // 2)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(4, 4, 4, 4)
        outer.setSpacing(0)

        self.settings_tab = SettingsTab(
            gemini=gemini,
            current_theme_id=current_theme_id,
            ui_mode=ui_mode,
            font_scale_key=font_scale_key,
            is_notch_mode=is_notch_mode,
            hover_to_open=hover_to_open,
            auto_close_on_leave=auto_close_on_leave,
            glass_opacity=glass_opacity,
            show_lyrics=show_lyrics,
            snow_effect=snow_effect,
            audio_reactive_waves=audio_reactive_waves,
            fullscreen_behavior=fullscreen_behavior,
            game_mode_action=game_mode_action,
            clipboard_limits=clipboard_limits,
            on_theme_selected=on_theme_selected,
            on_ui_mode=on_ui_mode,
            on_font_scale=on_font_scale,
            on_notch_mode=on_notch_mode,
            on_hover_mode=on_hover_mode,
            on_leave_close_mode=on_leave_close_mode,
            on_glass_opacity=on_glass_opacity,
            on_show_lyrics=on_show_lyrics,
            on_snow_effect=on_snow_effect,
            on_audio_waves=on_audio_waves,
            on_fullscreen_behavior=on_fullscreen_behavior,
            on_game_mode_action=on_game_mode_action,
            on_clipboard_limits=on_clipboard_limits,
            on_dialog_state=lambda _flag: None,
            on_toast=on_toast,
            modules_state=modules_state,
            on_module_toggled=on_module_toggled,
            on_minimize_window=self.showMinimized,
            on_close_window=self.close,
            on_check_updates=on_check_updates,
            on_install_update=on_install_update,
            otp_imap_config=otp_imap_config,
            on_otp_imap_changed=on_otp_imap_changed,
            on_otp_imap_cleared=on_otp_imap_cleared,
            on_otp_imap_test=on_otp_imap_test,
            otp_paste_hotkey=otp_paste_hotkey,
            on_otp_paste_hotkey_changed=on_otp_paste_hotkey_changed,
            otp_diagnostic=otp_diagnostic,
            mascot_animations_enabled=mascot_animations_enabled,
            on_mascot_animations_enabled=on_mascot_animations_enabled,
            gamepad_haptics=gamepad_haptics,
            on_gamepad_haptics=on_gamepad_haptics,
            auto_close_launchers=auto_close_launchers,
            on_auto_close_launchers=on_auto_close_launchers,
            robot_name=robot_name,
            on_robot_name=on_robot_name,
            music_aura_intensity=music_aura_intensity,
            on_music_aura_intensity=on_music_aura_intensity,
            display_audio=display_audio,
            on_apply_display_profile=on_apply_display_profile,
            default_currency=default_currency,
            on_default_currency=on_default_currency,
            notif_listener_enabled=notif_listener_enabled,
            on_notif_listener_enabled=on_notif_listener_enabled,
            otp_reader_enabled=otp_reader_enabled,
            on_otp_reader_enabled=on_otp_reader_enabled,
            otp_allow_any_app=otp_allow_any_app,
            on_otp_allow_any_app=on_otp_allow_any_app,
            on_recheck_notif_permission=on_recheck_notif_permission,
            on_test_otp_demo=on_test_otp_demo,
            show_home_diagnostics=show_home_diagnostics,
            on_show_home_diagnostics=on_show_home_diagnostics,
            contextual_mode=contextual_mode,
            on_contextual_mode=on_contextual_mode,
            contextual_suggestions=contextual_suggestions,
            on_contextual_suggestions=on_contextual_suggestions,
            app_launch_animations=app_launch_animations,
            on_app_launch_animations=on_app_launch_animations,
            app_launch_return_style=app_launch_return_style,
            on_app_launch_return_style=on_app_launch_return_style,
            on_preview_app_launch=on_preview_app_launch,
            discord_service=discord_service,
            parent=self,
        )
        outer.addWidget(self.settings_tab, 1)
        self.apply_theme(theme, current_theme_id, font_scale)

    def apply_theme(self, theme: ThemeSpec, active_theme_id: str, font_scale: float) -> None:
        self._theme = theme
        self._font_scale = font_scale
        self.setStyleSheet(build_stylesheet(theme, font_scale) + "\n" + _clean_settings_qss(theme))
        self.settings_tab.apply_theme(theme, active_theme_id)
        self.update()

    def update_process_metrics(
        self, pid: int, name: str, ram_mb: float, cpu_pct: float, private_mb: float = 0.0
    ) -> None:
        self.settings_tab.update_process_metrics(pid, name, ram_mb, cpu_pct, private_mb)

    def set_update_status(
        self,
        text: str,
        has_update: bool = False,
        downloading: bool = False,
        progress: int = 0,
    ) -> None:
        self.settings_tab.set_update_status(text, has_update=has_update, downloading=downloading, progress=progress)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton and event.position().y() <= 54:
            self._drag_pos = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if self._drag_pos is not None and (event.buttons() & Qt.MouseButton.LeftButton):
            self.move(event.globalPosition().toPoint() - self._drag_pos)
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        self._drag_pos = None
        super().mouseReleaseEvent(event)

    def closeEvent(self, event) -> None:
        try:
            self.settings_tab.cleanup()
        except Exception:
            pass
        self.setStyleSheet("")
        self.closed.emit()
        super().closeEvent(event)

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        r = QRectF(4.0, 4.0, self.width() - 8.0, self.height() - 8.0)
        clip = QPainterPath()
        clip.addRoundedRect(r, 18.0, 18.0)
        t = self._theme
        if not t.is_dark:
            bg = QColor("#F5F5F7")
            p.fillPath(clip, bg)
            p.setPen(QPen(QColor(20, 24, 33, 28), 1.0))
        elif t.is_translucent:
            grad = QLinearGradient(r.topLeft(), r.bottomLeft())
            grad.setColorAt(0.0, QColor(24, 24, 29, 234))
            grad.setColorAt(1.0, QColor(14, 14, 18, 240))
            p.fillPath(clip, grad)
            spec = QLinearGradient(r.topLeft(), r.bottomRight())
            spec.setColorAt(0.0, QColor(255, 255, 255, 52))
            spec.setColorAt(0.5, QColor(255, 255, 255, 18))
            spec.setColorAt(1.0, QColor(255, 255, 255, 32))
            p.setPen(QPen(spec, 1.0))
        else:
            bg = parse_css_color(t.window_bg, "#000000")
            p.fillPath(clip, bg)
            p.setPen(QPen(QColor(255, 255, 255, 24), 1.0))
        p.drawRoundedRect(r.adjusted(0.5, 0.5, -0.5, -0.5), 18.0, 18.0)
        p.end()
