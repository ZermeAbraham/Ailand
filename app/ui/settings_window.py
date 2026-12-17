"""Ventana independiente de Configuración estilo macOS System Settings (0 MB al cerrarla)."""

from __future__ import annotations

from typing import Callable, Optional

from PySide6.QtCore import QRectF, Qt, Signal
from PySide6.QtGui import QColor, QGuiApplication, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QVBoxLayout, QWidget

from app.config import DEFAULT_OTP_PASTE_HOTKEY
from app.services.gemini_service import GeminiService
from app.themes import ThemeSpec, accent_foreground_color, build_stylesheet
from app.ui.settings_tab import SettingsTab
from modules.display_audio import DisplayAudioManager


def _macos_settings_qss(theme: ThemeSpec) -> str:
    """QSS sobrio tipo macOS / Nusa para la ventana de Configuración."""
    is_dark = theme.is_dark
    sidebar_bg = "#161618" if is_dark else "#E9E9EE"
    content_bg = "#1E1E21" if is_dark else "#F5F5F7"
    group_bg = "#26262A" if is_dark else "#FFFFFF"
    seg_bg = "#1A1A1D" if is_dark else "#E2E2E8"
    seg_active = "#36363B" if is_dark else "#FFFFFF"
    row_sep = "rgba(255, 255, 255, 18)" if is_dark else "rgba(0, 0, 0, 18)"
    group_border = "rgba(255, 255, 255, 24)" if is_dark else "rgba(0, 0, 0, 22)"
    side_hover = "rgba(255, 255, 255, 14)" if is_dark else "rgba(0, 0, 0, 12)"
    side_active = theme.accent if is_dark else "rgba(0, 0, 0, 16)"
    side_active_txt = accent_foreground_color(theme) if is_dark else theme.text_primary
    keycap_bg = "#1A1A1D" if is_dark else "#EFEFF4"
    divider = "rgba(255, 255, 255, 20)" if is_dark else "rgba(0, 0, 0, 20)"

    return f"""
    QFrame#MacSidebar {{
        background-color: {sidebar_bg};
        border-right: 1px solid {divider};
        border-top-left-radius: 16px;
        border-bottom-left-radius: 16px;
    }}
    QFrame#MacContentPane {{
        background-color: {content_bg};
        border-top-right-radius: 16px;
        border-bottom-right-radius: 16px;
    }}
    QLabel#MacBrandBadge {{
        background-color: {theme.accent_soft};
        border-radius: 7px;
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
    QPushButton#MacSideBtn {{
        background-color: transparent;
        border: none;
        border-radius: 8px;
        padding: 5px 10px;
        text-align: left;
        font-size: 12px;
        font-weight: 500;
        color: {theme.text_secondary};
    }}
    QPushButton#MacSideBtn:hover {{
        background-color: {side_hover};
        color: {theme.text_primary};
    }}
    QPushButton#MacSideBtn[active="true"] {{
        background-color: {side_active};
        color: {side_active_txt};
        font-weight: 600;
    }}
    QPushButton#MacTrafficClose {{
        background-color: #FF5F57;
        border: 1px solid rgba(0, 0, 0, 45);
        border-radius: 6px;
        padding: 0px;
        color: transparent;
        font-size: 10px;
        font-weight: 700;
    }}
    QPushButton#MacTrafficClose:hover {{
        color: #4D0000;
    }}
    QPushButton#MacTrafficMin {{
        background-color: #FEBC2E;
        border: 1px solid rgba(0, 0, 0, 45);
        border-radius: 6px;
        padding: 0px;
        color: transparent;
        font-size: 10px;
        font-weight: 700;
    }}
    QPushButton#MacTrafficMin:hover {{
        color: #5C3D00;
    }}
    QLabel#MacPageTitle {{
        font-size: 18px;
        font-weight: 700;
        color: {theme.text_primary};
    }}
    QLabel#MacSectionHdr {{
        font-size: 11px;
        font-weight: 700;
        letter-spacing: 0.4px;
        color: {theme.text_muted};
    }}
    QFrame#MacGroup {{
        background-color: {group_bg};
        border: 1px solid {group_border};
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
        background-color: {theme.accent_soft};
        border-radius: 7px;
    }}
    QFrame#MacSegBox {{
        background-color: {seg_bg};
        border: 1px solid {group_border};
        border-radius: 8px;
    }}
    QPushButton#MacSegBtn {{
        background-color: transparent;
        border: none;
        border-radius: 6px;
        padding: 4px 10px;
        font-size: 11px;
        font-weight: 500;
        color: {theme.text_secondary};
    }}
    QPushButton#MacSegBtn:hover {{
        color: {theme.text_primary};
    }}
    QPushButton#MacSegBtn[active="true"] {{
        background-color: {seg_active};
        border: 1px solid {group_border};
        color: {theme.text_primary};
        font-weight: 600;
    }}
    QPushButton#MacThemeTile {{
        background-color: {seg_bg};
        border: 1.5px solid {group_border};
        border-radius: 10px;
        padding: 0px;
    }}
    QPushButton#MacThemeTile:hover {{
        border-color: {theme.accent};
    }}
    QPushButton#MacThemeTile[active="true"] {{
        background-color: {theme.accent_soft};
        border: 1.5px solid {theme.accent};
    }}
    QLabel#MacThemeName {{
        font-size: 11px;
        font-weight: 600;
        color: {theme.text_primary};
    }}
    QFrame#MacBanner {{
        background-color: {theme.accent_soft};
        border: 1px solid {theme.accent};
        border-radius: 10px;
    }}
    QLabel#MacKeycap {{
        background-color: {keycap_bg};
        border: 1px solid {group_border};
        border-radius: 6px;
        padding: 3px 8px;
        font-size: 11px;
        font-weight: 600;
        color: {theme.text_secondary};
    }}
    QComboBox {{
        background-color: {seg_bg};
        border: 1px solid {group_border};
        border-radius: 7px;
        padding: 4px 10px;
        color: {theme.text_primary};
        font-size: 12px;
    }}
    QComboBox QAbstractItemView {{
        background-color: {group_bg};
        color: {theme.text_primary};
        selection-background-color: {theme.accent};
    }}
    """


class SettingsWindow(QWidget):
    """Ventana nativa independiente estilo macOS para la configuración de Ailand (0 MB al cerrarse)."""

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
        self.resize(820, 560)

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
            parent=self,
        )
        outer.addWidget(self.settings_tab, 1)
        self.apply_theme(theme, current_theme_id, font_scale)

    def apply_theme(self, theme: ThemeSpec, active_theme_id: str, font_scale: float) -> None:
        self._theme = theme
        self._font_scale = font_scale
        self.setStyleSheet(build_stylesheet(theme, font_scale) + "\n" + _macos_settings_qss(theme))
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
        if event.button() == Qt.MouseButton.LeftButton and event.position().y() <= 44:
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
        self.setStyleSheet("")
        self.closed.emit()
        super().closeEvent(event)

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        r = QRectF(4.0, 4.0, self.width() - 8.0, self.height() - 8.0)
        bg = QColor("#1E1E21") if self._theme.is_dark else QColor("#F5F5F7")
        clip = QPainterPath()
        clip.addRoundedRect(r, 16.0, 16.0)
        p.fillPath(clip, bg)
        border = QColor(255, 255, 255, 34) if self._theme.is_dark else QColor(0, 0, 0, 30)
        p.setPen(QPen(border, 1.0))
        p.drawRoundedRect(r, 16.0, 16.0)
        p.end()
