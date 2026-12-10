"""Ventana independiente de Configuración estilo app aparte (se destruye al cerrar para consumir 0 MB)."""

from __future__ import annotations

from typing import Callable, Optional

from PySide6.QtCore import QRectF, Qt, Signal
from PySide6.QtGui import QColor, QGuiApplication, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from app.icons import get_icon
from app.services.gemini_service import GeminiService
from app.services.outlook_service import OutlookCalendarService
from app.themes import ThemeSpec, build_stylesheet
from app.ui.settings_tab import SettingsTab


class SettingsWindow(QWidget):
    """Ventana nativa independiente para la configuración de Ailand (0 MB cuando se cierra)."""

    closed = Signal()

    def __init__(
        self,
        gemini: GeminiService,
        outlook: OutlookCalendarService,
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
        self.resize(790, 560)

        scr = QGuiApplication.primaryScreen()
        if scr is not None:
            g = scr.availableGeometry()
            self.move(g.center().x() - self.width() // 2, g.center().y() - self.height() // 2)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(14, 12, 14, 14)
        outer.setSpacing(8)

        # Barra de título arrastrable estilo app compañera
        self.title_bar = QFrame()
        self.title_bar.setObjectName("CardAlt")
        tl = QHBoxLayout(self.title_bar)
        tl.setContentsMargins(12, 6, 8, 6)
        tl.setSpacing(8)

        self.ico_lbl = QLabel()
        self.ico_lbl.setFixedSize(18, 18)
        title_lbl = QLabel("Configuración de Ailand")
        title_lbl.setObjectName("TitleMd")
        sub_lbl = QLabel("v3.1")
        sub_lbl.setObjectName("Muted")

        self.btn_min = QPushButton("—")
        self.btn_min.setObjectName("GhostBtn")
        self.btn_min.setFixedSize(26, 26)
        self.btn_min.clicked.connect(self.showMinimized)

        self.btn_close = QPushButton("×")
        self.btn_close.setObjectName("GhostBtn")
        self.btn_close.setFixedSize(26, 26)
        self.btn_close.clicked.connect(self.close)

        tl.addWidget(self.ico_lbl)
        tl.addWidget(title_lbl)
        tl.addWidget(sub_lbl)
        tl.addStretch()
        tl.addWidget(self.btn_min)
        tl.addWidget(self.btn_close)
        outer.addWidget(self.title_bar)

        self.settings_tab = SettingsTab(
            gemini=gemini,
            outlook=outlook,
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
            parent=self,
        )
        outer.addWidget(self.settings_tab, 1)
        self.apply_theme(theme, current_theme_id, font_scale)

    def apply_theme(self, theme: ThemeSpec, active_theme_id: str, font_scale: float) -> None:
        self._theme = theme
        self._font_scale = font_scale
        self.setStyleSheet(build_stylesheet(theme, font_scale))
        self.ico_lbl.setPixmap(get_icon("gear", 16, theme.accent).pixmap(16, 16))
        self.settings_tab.apply_theme(theme, active_theme_id)
        self.update()

    def update_process_metrics(
        self, pid: int, name: str, ram_mb: float, cpu_pct: float, private_mb: float = 0.0
    ) -> None:
        self.settings_tab.update_process_metrics(pid, name, ram_mb, cpu_pct, private_mb)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton and event.position().y() <= 46:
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
        bg = QColor("#0E1320") if self._theme.is_dark else QColor(self._theme.window_bg)
        bg.setAlpha(246)
        clip = QPainterPath()
        clip.addRoundedRect(r, 20.0, 20.0)
        p.fillPath(clip, bg)
        p.setPen(QPen(QColor(self._theme.border_color), 1.2))
        p.drawRoundedRect(r, 20.0, 20.0)
        p.end()
