"""Panel de Configuración sobrio estilo macOS System Settings / Nusa con gestión de módulos."""

from __future__ import annotations

import subprocess
import threading
from typing import Callable, Optional

from PySide6.QtCore import QEasingCurve, QRectF, Qt, QVariantAnimation, Signal
from PySide6.QtGui import QColor, QGuiApplication, QPainter, QPixmap, QStandardItemModel
from PySide6.QtWidgets import (
    QAbstractButton,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSlider,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from app.config import (
    APP_VERSION,
    DEFAULT_OTP_PASTE_HOTKEY,
    OTP_PASTE_HOTKEY_PRESETS,
    parse_hotkey_spec,
    resource_path,
)
from app.icons import get_icon
from app.services.converter_service import SUPPORTED_CURRENCIES, detect_system_currency
from app.services.gemini_service import GeminiService
from app.services.system_monitor import is_startup_enabled, set_startup_enabled
from app.services.telemetry_service import ProcessTelemetry
from app.themes import FONT_SCALE_LABELS, FONT_SCALES, THEMES, ThemeSpec, normalize_theme_id
from app.ui.motion import SlidingNavCapsule
from modules.display_audio import DisplayAudioManager, list_audio_devices, list_displays
from modules.otp_reader import (
    GMAIL_APP_PASSWORD_URL,
    IMAP_PRESETS,
    IMAP_UNAVAILABLE_PROVIDERS,
    is_imap_provider_available,
    test_imap_connection,
)


class MacToggleSwitch(QAbstractButton):
    """Interruptor animado estilo macOS/iOS (38x22) pintado con QPainter."""

    def __init__(self, checked: bool = False, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setCheckable(True)
        self.setChecked(bool(checked))
        self.setFixedSize(40, 22)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

        self._pos = 1.0 if self.isChecked() else 0.0
        self._accent = QColor("#0A84FF")
        self._is_dark = True

        self._anim = QVariantAnimation(self)
        self._anim.setDuration(150)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._anim.valueChanged.connect(self._on_anim_val)

        self.toggled.connect(self._animate_to_state)

    def _on_anim_val(self, val: float) -> None:
        self._pos = float(val)
        self.update()

    def _animate_to_state(self, checked: bool) -> None:
        target = 1.0 if checked else 0.0
        self._anim.stop()
        self._anim.setStartValue(self._pos)
        self._anim.setEndValue(target)
        self._anim.start()

    def set_checked_silent(self, checked: bool) -> None:
        checked = bool(checked)
        self.blockSignals(True)
        self.setChecked(checked)
        self.blockSignals(False)
        self._anim.stop()
        self._pos = 1.0 if checked else 0.0
        self.update()

    def apply_theme(self, accent_hex: str, is_dark: bool) -> None:
        c = QColor(accent_hex)
        if c.isValid():
            self._accent = c
        self._is_dark = bool(is_dark)
        self.update()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        w = float(self.width())
        h = float(self.height())
        r = h / 2.0
        t = max(0.0, min(1.0, self._pos))

        off_col = QColor(255, 255, 255, 38) if self._is_dark else QColor(20, 24, 33, 46)
        on_col = QColor("#FFFFFF") if self._is_dark else QColor("#141821")
        track = QColor(
            int(off_col.red() + (on_col.red() - off_col.red()) * t),
            int(off_col.green() + (on_col.green() - off_col.green()) * t),
            int(off_col.blue() + (on_col.blue() - off_col.blue()) * t),
            int(off_col.alpha() + (on_col.alpha() - off_col.alpha()) * t),
        )

        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(track)
        p.drawRoundedRect(QRectF(0.0, 0.0, w, h), r, r)

        knob_d = h - 4.0
        knob_x = 2.0 + t * (w - knob_d - 4.0)
        # Thumb oscuro sobre pista blanca ON para contraste inmediato (estilo OLED minimal)
        if self._is_dark:
            k_off = QColor(255, 255, 255, 210)
            k_on = QColor("#0A0A0D")
        else:
            k_off = QColor("#FFFFFF")
            k_on = QColor("#FFFFFF")
        knob_col = QColor(
            int(k_off.red() + (k_on.red() - k_off.red()) * t),
            int(k_off.green() + (k_on.green() - k_off.green()) * t),
            int(k_off.blue() + (k_on.blue() - k_off.blue()) * t),
            int(k_off.alpha() + (k_on.alpha() - k_off.alpha()) * t),
        )
        p.setBrush(knob_col)
        p.drawEllipse(QRectF(knob_x, 2.0, knob_d, knob_d))
        p.end()


class MacSegmentedControl(QFrame):
    """Control segmentado sobrio estilo macOS."""

    def __init__(
        self,
        options: list[tuple[object, str]],
        initial_val: object,
        callback: Callable[[object], None],
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("MacSegBox")
        self._callback = callback
        self._buttons: dict[object, QPushButton] = {}
        self._active_val = initial_val

        lay = QHBoxLayout(self)
        lay.setContentsMargins(3, 3, 3, 3)
        lay.setSpacing(2)

        for val, label in options:
            btn = QPushButton(label)
            btn.setObjectName("MacSegBtn")
            btn.setProperty("active", val == initial_val)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _=False, v=val: self._select(v))
            self._buttons[val] = btn
            lay.addWidget(btn)

    def _select(self, val: object) -> None:
        self.set_active(val)
        self._callback(val)

    def set_active(self, val: object) -> None:
        self._active_val = val
        for k, btn in self._buttons.items():
            btn.setProperty("active", k == val)
            btn.style().unpolish(btn)
            btn.style().polish(btn)

    def refresh_styles(self) -> None:
        for btn in self._buttons.values():
            btn.style().unpolish(btn)
            btn.style().polish(btn)


class MacSettingsGroup(QFrame):
    """Grupo de ajustes estilo macOS con filas alineadas y divisores hairline."""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setObjectName("MacGroup")
        self._lay = QVBoxLayout(self)
        self._lay.setContentsMargins(0, 0, 0, 0)
        self._lay.setSpacing(0)
        self._row_count = 0

    def add_row(
        self,
        title: str,
        control: QWidget,
        subtitle: str = "",
        icon_widget: Optional[QLabel] = None,
    ) -> QWidget:
        if self._row_count > 0:
            sep = QFrame()
            sep.setObjectName("MacRowSep")
            sep.setFixedHeight(1)
            self._lay.addWidget(sep)

        row = QWidget()
        hl = QHBoxLayout(row)
        hl.setContentsMargins(4, 11, 4, 11)
        hl.setSpacing(12)

        if icon_widget is not None:
            hl.addWidget(icon_widget, 0, Qt.AlignmentFlag.AlignVCenter)

        txt_col = QVBoxLayout()
        txt_col.setContentsMargins(0, 0, 0, 0)
        txt_col.setSpacing(1)
        t_lbl = QLabel(title)
        t_lbl.setObjectName("MacRowTitle")
        txt_col.addWidget(t_lbl)
        if subtitle:
            s_lbl = QLabel(subtitle)
            s_lbl.setObjectName("MacRowSub")
            s_lbl.setWordWrap(True)
            txt_col.addWidget(s_lbl)
        hl.addLayout(txt_col, 1)
        hl.addWidget(control, 0, Qt.AlignmentFlag.AlignVCenter)

        self._lay.addWidget(row)
        self._row_count += 1
        return row

    def add_custom_row(self, widget: QWidget) -> None:
        if self._row_count > 0:
            sep = QFrame()
            sep.setObjectName("MacRowSep")
            sep.setFixedHeight(1)
            self._lay.addWidget(sep)
        self._lay.addWidget(widget)
        self._row_count += 1


class SettingsTab(QWidget):
    """Panel de configuración sobrio tipo macOS System Settings (con sidebar y módulos)."""

    _imap_test_done = Signal(bool, str)

    _SECTIONS = (
        ("general", "General", "gear"),
        ("appearance", "Apariencia", "palette"),
        ("displays", "Pantallas", "monitor"),
        ("modules", "Módulos", "todos"),
        ("integrations", "Integraciones", "gemini"),
        ("system", "Sistema", "orb"),
    )

    def __init__(
        self,
        gemini: GeminiService,
        current_theme_id: str,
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
        on_dialog_state: Callable[[bool], None],
        on_toast: Callable[[str, str], None],
        modules_state: Optional[dict[str, bool]] = None,
        on_module_toggled: Optional[Callable[[str, bool], None]] = None,
        on_minimize_window: Optional[Callable[[], None]] = None,
        on_close_window: Optional[Callable[[], None]] = None,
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
        self.gemini = gemini
        self._current_theme_id = normalize_theme_id(current_theme_id)
        self._on_theme_selected = on_theme_selected
        self._on_clipboard_limits = on_clipboard_limits
        self._clip_limits = (int(clipboard_limits[0]), int(clipboard_limits[1]))
        self._on_dialog_state = on_dialog_state
        self._on_toast = on_toast
        self._modules_state: dict[str, bool] = dict(
            modules_state
            or {
                "gemini": True,
                "pomodoro": True,
                "shelf": True,
                "weather": True,
                "gaming_hub": True,
                "monitors": True,
            }
        )
        self._on_module_toggled = on_module_toggled
        self._on_check_updates = on_check_updates
        self._on_install_update = on_install_update
        self._on_gamepad_haptics = on_gamepad_haptics
        self._on_auto_close_launchers = on_auto_close_launchers
        self._robot_name = (robot_name or "").strip() or "Ailo"
        self._on_robot_name = on_robot_name
        self._music_aura_intensity = max(0, min(100, int(music_aura_intensity)))
        self._on_music_aura_intensity = on_music_aura_intensity
        self._display_audio = display_audio
        self._on_apply_display_profile = on_apply_display_profile
        self._default_currency = (default_currency or "").strip().upper() or detect_system_currency()
        self._on_default_currency = on_default_currency
        self._notif_listener_enabled = bool(notif_listener_enabled)
        self._on_notif_listener_enabled = on_notif_listener_enabled
        self._otp_reader_enabled = bool(otp_reader_enabled)
        self._on_otp_reader_enabled = on_otp_reader_enabled
        self._otp_allow_any_app = bool(otp_allow_any_app)
        self._on_otp_allow_any_app = on_otp_allow_any_app
        self._on_recheck_notif_permission = on_recheck_notif_permission
        self._on_test_otp_demo = on_test_otp_demo
        self._show_home_diagnostics = bool(show_home_diagnostics)
        self._on_show_home_diagnostics = on_show_home_diagnostics
        self._contextual_mode = bool(contextual_mode)
        self._on_contextual_mode = on_contextual_mode
        self._contextual_suggestions = bool(contextual_suggestions)
        self._on_contextual_suggestions = on_contextual_suggestions
        self._app_launch_animations = bool(app_launch_animations)
        self._on_app_launch_animations = on_app_launch_animations
        self._app_launch_return_style = (
            "smooth" if str(app_launch_return_style).strip().lower() == "smooth" else "crt"
        )
        self._on_app_launch_return_style = on_app_launch_return_style
        self._on_preview_app_launch = on_preview_app_launch
        self._discord_service = discord_service
        self._otp_imap_config: dict = dict(otp_imap_config or {})
        self._on_otp_imap_changed = on_otp_imap_changed
        self._on_otp_imap_cleared = on_otp_imap_cleared
        self._on_otp_imap_test = on_otp_imap_test
        self._otp_paste_hotkey = (otp_paste_hotkey or DEFAULT_OTP_PASTE_HOTKEY).strip()
        self._on_otp_paste_hotkey_changed = on_otp_paste_hotkey_changed
        self._otp_diagnostic: dict = dict(otp_diagnostic or {})
        self._mascot_animations_enabled = bool(mascot_animations_enabled)
        self._on_mascot_animations_enabled = on_mascot_animations_enabled
        self._imap_testing = False
        self._imap_test_done.connect(self._on_imap_test_finished)
        self._theme: Optional[ThemeSpec] = None
        self._current_section = "general"
        self._switches: list[MacToggleSwitch] = []
        self._seg_controls: list[MacSegmentedControl] = []

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        self.content_pane = QFrame()
        self.content_pane.setObjectName("SettingsRootPane")
        cp = QVBoxLayout(self.content_pane)
        cp.setContentsMargins(24, 16, 20, 14)
        cp.setSpacing(10)

        # ── Encabezado minimalista nativo de Windows 11 (sin semáforos macOS) ──
        top_hdr = QHBoxLayout()
        top_hdr.setContentsMargins(0, 0, 0, 0)
        top_hdr.setSpacing(10)

        self.brand_ico = QLabel()
        self.brand_ico.setFixedSize(26, 26)
        self.brand_ico.setObjectName("MacBrandBadge")
        self.brand_ico.setAlignment(Qt.AlignmentFlag.AlignCenter)
        b_txt = QVBoxLayout()
        b_txt.setSpacing(0)
        b_title = QLabel("Ailand")
        b_title.setObjectName("MacSidebarTitle")
        b_sub = QLabel(f"v{APP_VERSION} • Configuración")
        b_sub.setObjectName("MacSidebarSub")
        b_txt.addWidget(b_title)
        b_txt.addWidget(b_sub)
        top_hdr.addWidget(self.brand_ico)
        top_hdr.addLayout(b_txt)
        top_hdr.addStretch()

        self.btn_mac_min: Optional[QPushButton] = None
        self.btn_mac_close: Optional[QPushButton] = None
        if on_minimize_window is not None:
            self.btn_mac_min = QPushButton()
            self.btn_mac_min.setObjectName("WinCtrlBtn")
            self.btn_mac_min.setFixedSize(28, 28)
            self.btn_mac_min.setToolTip("Minimizar")
            self.btn_mac_min.setCursor(Qt.CursorShape.PointingHandCursor)
            self.btn_mac_min.clicked.connect(on_minimize_window)
            top_hdr.addWidget(self.btn_mac_min)
        if on_close_window is not None:
            self.btn_mac_close = QPushButton()
            self.btn_mac_close.setObjectName("WinCtrlCloseBtn")
            self.btn_mac_close.setFixedSize(28, 28)
            self.btn_mac_close.setToolTip("Cerrar Configuración")
            self.btn_mac_close.setCursor(Qt.CursorShape.PointingHandCursor)
            self.btn_mac_close.clicked.connect(on_close_window)
            top_hdr.addWidget(self.btn_mac_close)
        cp.addLayout(top_hdr)

        # ── Barra de pestañas horizontal unificada con la isla ──
        self.nav_capsule = SlidingNavCapsule()
        self.nav_capsule.setFixedHeight(30)
        tab_lay = QHBoxLayout(self.nav_capsule)
        tab_lay.setContentsMargins(0, 0, 0, 0)
        tab_lay.setSpacing(14)

        self._nav_btns: dict[str, QPushButton] = {}
        self._section_indices: dict[str, int] = {}
        for sid, label, _ico in self._SECTIONS:
            btn = QPushButton(label)
            btn.setObjectName("NavBtn")
            btn.setProperty("active", sid == self._current_section)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _=False, s=sid: self.select_section(s))
            self._nav_btns[sid] = btn
            tab_lay.addWidget(btn)
        tab_lay.addStretch()
        self.nav_capsule.set_active_button(self._nav_btns.get(self._current_section), animate=False)
        cp.addWidget(self.nav_capsule)

        hdr_sep = QFrame()
        hdr_sep.setObjectName("MacRowSep")
        hdr_sep.setFixedHeight(1)
        cp.addWidget(hdr_sep)

        self.section_title_lbl = QLabel("General")
        self.section_title_lbl.setVisible(False)

        self.stack = QStackedWidget()
        self._build_general_page(
            is_notch_mode=is_notch_mode,
            hover_to_open=hover_to_open,
            auto_close_on_leave=auto_close_on_leave,
            fullscreen_behavior=fullscreen_behavior,
            game_mode_action=game_mode_action,
            gamepad_haptics=gamepad_haptics,
            auto_close_launchers=auto_close_launchers,
            on_notch_mode=on_notch_mode,
            on_hover_mode=on_hover_mode,
            on_leave_close_mode=on_leave_close_mode,
            on_fullscreen_behavior=on_fullscreen_behavior,
            on_game_mode_action=on_game_mode_action,
        )
        self._build_appearance_page(
            current_theme_id=current_theme_id,
            ui_mode=ui_mode,
            font_scale_key=font_scale_key,
            glass_opacity=glass_opacity,
            show_lyrics=show_lyrics,
            snow_effect=snow_effect,
            audio_reactive_waves=audio_reactive_waves,
            on_ui_mode=on_ui_mode,
            on_font_scale=on_font_scale,
            on_glass_opacity=on_glass_opacity,
            on_show_lyrics=on_show_lyrics,
            on_snow_effect=on_snow_effect,
            on_audio_waves=on_audio_waves,
        )
        self._build_displays_page()
        self._build_modules_page()
        self._build_integrations_page()
        self._build_system_page()

        cp.addWidget(self.stack, 1)
        foot_sep = QFrame()
        foot_sep.setObjectName("MacRowSep")
        foot_sep.setFixedHeight(1)
        cp.addWidget(foot_sep)
        foot_hint = QLabel("Configuración local")
        foot_hint.setObjectName("MacSidebarSub")
        cp.addWidget(foot_hint)
        root.addWidget(self.content_pane, 1)

        self.select_section("general")

    @staticmethod
    def _wrap_scroll(inner: QWidget) -> QScrollArea:
        sc = QScrollArea()
        sc.setWidgetResizable(True)
        sc.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        sc.setStyleSheet("QScrollArea { background: transparent; border: none; }")
        sc.viewport().setAutoFillBackground(False)
        inner.setObjectName("MacScrollInner")
        inner.setStyleSheet("QWidget#MacScrollInner { background: transparent; }")
        sc.setWidget(inner)
        return sc

    @staticmethod
    def _section_label(text: str) -> QLabel:
        lbl = QLabel(text.upper())
        lbl.setObjectName("MacSectionHdr")
        lbl.setContentsMargins(4, 10, 0, 2)
        return lbl

    def _make_switch(self, initial: bool, callback: Callable[[bool], None]) -> MacToggleSwitch:
        sw = MacToggleSwitch(initial)
        sw.toggled.connect(callback)
        self._switches.append(sw)
        return sw

    def _make_seg(
        self,
        options: list[tuple[object, str]],
        initial_val: object,
        callback: Callable[[object], None],
    ) -> MacSegmentedControl:
        seg = MacSegmentedControl(options, initial_val, callback)
        self._seg_controls.append(seg)
        return seg

    # ── Página 1: General ────────────────────────────────────────────────────
    def _build_general_page(
        self,
        is_notch_mode: bool,
        hover_to_open: bool,
        auto_close_on_leave: bool,
        fullscreen_behavior: str,
        game_mode_action: str,
        gamepad_haptics: bool,
        auto_close_launchers: bool,
        on_notch_mode: Callable[[bool], None],
        on_hover_mode: Callable[[bool], None],
        on_leave_close_mode: Callable[[bool], None],
        on_fullscreen_behavior: Callable[[str], None],
        on_game_mode_action: Callable[[str], None],
    ) -> None:
        inner = QWidget()
        vl = QVBoxLayout(inner)
        vl.setContentsMargins(0, 2, 6, 8)
        vl.setSpacing(10)

        vl.addWidget(self._section_label("Comportamiento de la Isla"))
        g1 = MacSettingsGroup()
        self._notch_seg = self._make_seg(
            [(False, "Flotante"), (True, "Notch")], is_notch_mode, on_notch_mode
        )
        g1.add_row("Posición en pantalla", self._notch_seg, "Alineación en el borde superior")

        self._hover_seg = self._make_seg(
            [(True, "Cursor"), (False, "Clic")], hover_to_open, on_hover_mode
        )
        g1.add_row("Modo de apertura", self._hover_seg, "Expandir al pasar el cursor o solo al hacer clic")

        self._leave_sw = self._make_switch(auto_close_on_leave, on_leave_close_mode)
        g1.add_row(
            "Contraer panel al retirar el cursor",
            self._leave_sw,
            "Solo contrae la cápsula de Ailand al salir con el cursor (no cierra programas externos)",
        )

        self._startup_sw = self._make_switch(is_startup_enabled(), self._on_toggle_startup)
        g1.add_row("Iniciar con Windows", self._startup_sw, "Arranque automático en segundo plano")

        self.currency_combo = QComboBox()
        for cur_code in SUPPORTED_CURRENCIES:
            self.currency_combo.addItem(cur_code, cur_code)
        cidx = self.currency_combo.findData(self._default_currency)
        if cidx >= 0:
            self.currency_combo.setCurrentIndex(cidx)
        self.currency_combo.currentTextChanged.connect(self._on_currency_changed)
        g1.add_row(
            "Moneda predeterminada",
            self.currency_combo,
            "Detectada desde la configuración regional (MXN, USD, EUR, etc.)",
        )
        vl.addWidget(g1)

        vl.addWidget(self._section_label("Inteligencia Contextual"))
        g_ctx = MacSettingsGroup()
        self._ctx_mode_sw = self._make_switch(
            self._contextual_mode,
            lambda v: self._on_contextual_mode(v) if self._on_contextual_mode else None,
        )
        g_ctx.add_row(
            "Isla contextual en reposo",
            self._ctx_mode_sw,
            "Muestra chips sutiles de Estudio, Código, Diseño, En llamada o pendientes",
        )
        self._ctx_sugg_sw = self._make_switch(
            self._contextual_suggestions,
            lambda v: self._on_contextual_suggestions(v) if self._on_contextual_suggestions else None,
        )
        g_ctx.add_row(
            "Avisos y acciones discretas",
            self._ctx_sugg_sw,
            "Sugiere editar capturas, acciones tras descargar, Pomodoro y descansos con cooldown",
        )
        vl.addWidget(g_ctx)

        vl.addWidget(self._section_label("Gaming y Pantalla Completa"))
        g2 = MacSettingsGroup()
        self._fs_seg = self._make_seg(
            [("micro", "Micro-barra"), ("hide", "Ocultar"), ("off", "Normal")],
            fullscreen_behavior,
            on_fullscreen_behavior,
        )
        g2.add_row("Apps en pantalla completa", self._fs_seg, "Videos, streams o ventanas maximizadas")

        self._game_seg = self._make_seg(
            [("suspend_hide", "Gamer + Ocultar"), ("gamer_hud", "Gamer OLED"), ("quit", "Cerrar"), ("off", "No")],
            game_mode_action,
            on_game_mode_action,
        )
        g2.add_row("Al detectar juego pesado", self._game_seg, "Activa Modo Gamer automáticamente al abrir juegos")

        self._haptics_sw = self._make_switch(
            gamepad_haptics,
            lambda v: self._on_gamepad_haptics(v) if self._on_gamepad_haptics else None,
        )
        g2.add_row(
            "Respuesta háptica en controles",
            self._haptics_sw,
            "Vibración suave en DualSense/Xbox al abrir, navegar y confirmar",
        )

        self._launchers_sw = self._make_switch(
            auto_close_launchers,
            lambda v: self._on_auto_close_launchers(v) if self._on_auto_close_launchers else None,
        )
        g2.add_row(
            "Cerrar launchers al abrir juegos",
            self._launchers_sw,
            "Desactivado por defecto. Cierra ventanas de Steam (steam.exe/steamwebhelper.exe) y Playnite (playnite.desktopapp.exe), y finaliza Epic Games (epicgameslauncher.exe/epicwebhelper.exe).",
        )
        vl.addWidget(g2)

        vl.addWidget(self._section_label("Historial del Portapapeles"))
        g3 = MacSettingsGroup()
        self._clip_txt_seg = self._make_seg(
            [(15, "15"), (30, "30"), (50, "50")],
            self._clip_limits[0],
            self._set_clip_max_texts,
        )
        g3.add_row("Límite de textos guardados", self._clip_txt_seg)

        self._clip_img_seg = self._make_seg(
            [(5, "5"), (10, "10"), (20, "20")],
            self._clip_limits[1],
            self._set_clip_max_images,
        )
        g3.add_row("Límite de imágenes guardadas", self._clip_img_seg)
        vl.addWidget(g3)

        vl.addStretch()
        self._section_indices["general"] = self.stack.addWidget(self._wrap_scroll(inner))

    # ── Página 2: Apariencia ─────────────────────────────────────────────────
    def _build_appearance_page(
        self,
        current_theme_id: str,
        ui_mode: str,
        font_scale_key: str,
        glass_opacity: int,
        show_lyrics: bool,
        snow_effect: bool,
        audio_reactive_waves: bool,
        on_ui_mode: Callable[[str], None],
        on_font_scale: Callable[[str], None],
        on_glass_opacity: Callable[[int], None],
        on_show_lyrics: Callable[[bool], None],
        on_snow_effect: Callable[[bool], None],
        on_audio_waves: Callable[[bool], None],
    ) -> None:
        inner = QWidget()
        vl = QVBoxLayout(inner)
        vl.setContentsMargins(0, 2, 6, 8)
        vl.setSpacing(10)

        vl.addWidget(self._section_label("Tema Visual"))
        themes_group = MacSettingsGroup()
        themes_wrap = QWidget()
        th_lay = QHBoxLayout(themes_wrap)
        th_lay.setContentsMargins(12, 12, 12, 12)
        th_lay.setSpacing(8)
        self._theme_cards: dict[str, QPushButton] = {}
        for tid in ("album_aura", "oled_dynamic", "liquid_glass", "obsidian", "minimal_slate", "minimal_snow"):
            spec = THEMES[tid]
            card_btn = QPushButton()
            card_btn.setObjectName("MacThemeTile")
            card_btn.setProperty("active", tid == current_theme_id)
            card_btn.setToolTip(spec.subtitle)
            card_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            card_btn.setMinimumHeight(74)
            card_btn.clicked.connect(lambda _=False, t=tid: self._choose_theme(t))

            cl = QVBoxLayout(card_btn)
            cl.setContentsMargins(8, 8, 8, 8)
            cl.setSpacing(6)
            sw = QFrame()
            sw.setFixedHeight(24)
            sw.setStyleSheet(self._swatch_css(spec))
            lbl = QLabel(spec.name)
            lbl.setObjectName("MacThemeName")
            lbl.setWordWrap(True)
            lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            cl.addWidget(sw)
            cl.addWidget(lbl)

            self._theme_cards[tid] = card_btn
            th_lay.addWidget(card_btn, 1)
        themes_group.add_custom_row(themes_wrap)
        vl.addWidget(themes_group)

        vl.addWidget(self._section_label("Interfaz y Tipografía"))
        g_ui = MacSettingsGroup()
        self._ui_seg = self._make_seg(
            [("full", "Completa"), ("minimal", "Minimalista")], ui_mode, on_ui_mode
        )
        g_ui.add_row("Modo de interfaz", self._ui_seg, "Atajo global: Ctrl+Alt+V")

        self._font_seg = self._make_seg(
            [(k, FONT_SCALE_LABELS[k]) for k in FONT_SCALES], font_scale_key, on_font_scale
        )
        g_ui.add_row("Tamaño de fuente", self._font_seg)
        self._home_diag_sw = self._make_switch(
            self._show_home_diagnostics,
            self._handle_home_diagnostics_toggle,
        )
        g_ui.add_row(
            "Mostrar diagnóstico de proceso en Inicio",
            self._home_diag_sw,
            "Muestra Ailand • PID • MB • CPU al pie del inicio",
        )
        vl.addWidget(g_ui)

        vl.addWidget(self._section_label("Píldora y Efectos"))
        g_fx = MacSettingsGroup()
        self._lyrics_sw = self._make_switch(show_lyrics, on_show_lyrics)
        g_fx.add_row("Letras dinámicas en píldora", self._lyrics_sw, "Muestra la letra sincronizada al reproducir")

        self._waves_sw = self._make_switch(audio_reactive_waves, on_audio_waves)
        g_fx.add_row("Ondas reactivas al audio", self._waves_sw, "Pulso WASAPI en tiempo real mientras suena música")

        aura_box = QWidget()
        aul = QHBoxLayout(aura_box)
        aul.setContentsMargins(0, 0, 0, 0)
        aul.setSpacing(8)
        self.music_intensity_slider = QSlider(Qt.Orientation.Horizontal)
        self.music_intensity_slider.setRange(0, 100)
        self.music_intensity_slider.setFixedWidth(160)
        self.music_intensity_slider.setValue(self._music_aura_intensity)
        self.music_intensity_lbl = QLabel(f"{self._music_aura_intensity}%")
        self.music_intensity_lbl.setObjectName("MacRowSub")
        self.music_intensity_lbl.setFixedWidth(34)
        self.music_intensity_lbl.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.music_intensity_slider.valueChanged.connect(
            lambda v: (
                self.music_intensity_lbl.setText(f"{v}%"),
                self._on_music_aura_intensity(v) if self._on_music_aura_intensity else None,
            )
        )
        aul.addWidget(self.music_intensity_slider)
        aul.addWidget(self.music_intensity_lbl)
        g_fx.add_row(
            "Intensidad del efecto musical",
            aura_box,
            "Controla el brillo difuminado y las ondas inferiores (35% = discreto)",
        )

        self._snow_sw = self._make_switch(snow_effect, on_snow_effect)
        g_fx.add_row("Efecto nieve en panel abierto", self._snow_sw, "Desactivado = 0% CPU extra")

        self._app_launch_sw = self._make_switch(
            self._app_launch_animations,
            lambda v: self._on_app_launch_animations(v) if self._on_app_launch_animations else None,
        )
        g_fx.add_row(
            "Animaciones al abrir aplicaciones y juegos",
            self._app_launch_sw,
            "Pulso breve en apps ligeras; giro y píldora en apps pesadas/juegos (0% CPU en reposo)",
        )

        lr_box = QWidget()
        lrl = QHBoxLayout(lr_box)
        lrl.setContentsMargins(0, 0, 0, 0)
        lrl.setSpacing(8)
        self._app_launch_ret_seg = self._make_seg(
            [("crt", "TV CRT"), ("smooth", "Suave")],
            self._app_launch_return_style,
            lambda v: self._on_app_launch_return_style(str(v)) if self._on_app_launch_return_style else None,
        )
        lrl.addWidget(self._app_launch_ret_seg)
        if self._on_preview_app_launch is not None:
            self.btn_test_app_launch = QPushButton("Probar")
            self.btn_test_app_launch.setObjectName("ChipBtn")
            self.btn_test_app_launch.setToolTip("Probar animación de apertura de Discord en la isla")
            self.btn_test_app_launch.clicked.connect(lambda: self._on_preview_app_launch("discord"))
            lrl.addWidget(self.btn_test_app_launch)
        g_fx.add_row(
            "Cierre de animación de apertura",
            lr_box,
            "TV CRT apaga con línea fosforescente (juegos/fullscreen se quedan ocultos)",
        )

        op_box = QWidget()
        op_lay = QHBoxLayout(op_box)
        op_lay.setContentsMargins(0, 0, 0, 0)
        op_lay.setSpacing(8)
        self.glass_slider = QSlider(Qt.Orientation.Horizontal)
        self.glass_slider.setRange(20, 90)
        self.glass_slider.setFixedWidth(160)
        self.glass_slider.setValue(glass_opacity)
        self.glass_val_lbl = QLabel(f"{glass_opacity}%")
        self.glass_val_lbl.setObjectName("MacRowSub")
        self.glass_val_lbl.setFixedWidth(34)
        self.glass_val_lbl.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.glass_slider.valueChanged.connect(
            lambda v: (self.glass_val_lbl.setText(f"{v}%"), on_glass_opacity(v))
        )
        op_lay.addWidget(self.glass_slider)
        op_lay.addWidget(self.glass_val_lbl)
        g_fx.add_row("Opacidad del cristal", op_box)
        vl.addWidget(g_fx)

        vl.addStretch()
        self._section_indices["appearance"] = self.stack.addWidget(self._wrap_scroll(inner))

    # ── Página 3: Módulos ────────────────────────────────────────────────────
    def _build_modules_page(self) -> None:
        inner = QWidget()
        vl = QVBoxLayout(inner)
        vl.setContentsMargins(0, 2, 6, 8)
        vl.setSpacing(10)

        intro = QLabel(
            "Activa o desactiva módulos completos para aligerar la barra de pestañas, evitar consultas de red y despejar la vista Inicio."
        )
        intro.setObjectName("MacRowSub")
        intro.setWordWrap(True)
        vl.addWidget(intro)

        vl.addWidget(self._section_label("Módulos opcionales"))
        gm = MacSettingsGroup()
        self._module_switches: dict[str, MacToggleSwitch] = {}
        self._module_icons: dict[str, tuple[QLabel, str]] = {}

        specs = [
            (
                "gemini",
                "gemini",
                "Gemini API",
                "Chat de IA y consultas rápidas (Ctrl+Alt+Espacio conserva el conversor local).",
            ),
            (
                "pomodoro",
                "pomodoro",
                "Pomodoro",
                "Temporizador de enfoque, anillo en píldora y registro diario.",
            ),
            (
                "shelf",
                "shelf",
                "Estante (Drop Shelf)",
                "Zona flotante Drag & Drop para archivos temporales e imágenes.",
            ),
            (
                "weather",
                "weather_sun",
                "Clima",
                "Pronóstico local en píldora e Inicio (0 peticiones de red al desactivar).",
            ),
            (
                "gaming_hub",
                "gamepad",
                "Modo Gamer y Vigilante de Salud",
                "Detección de juegos/control, Xbox Game Bar y alertas de CPU/GPU/VRAM/Temp (0% CPU al desactivar).",
            ),
            (
                "monitors",
                "monitor",
                "Perfiles de Monitores y Audio",
                "Atajos Ctrl+Alt+Shift+1..5 y conmutación TV/Escritorio integrada.",
            ),
        ]
        for mid, ico_name, title, desc in specs:
            ico_lbl = QLabel()
            ico_lbl.setFixedSize(28, 28)
            ico_lbl.setObjectName("MacIconPill")
            ico_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self._module_icons[mid] = (ico_lbl, ico_name)

            sw = self._make_switch(
                self._modules_state.get(mid, True),
                lambda checked, m=mid: self._toggle_module(m, checked),
            )
            self._module_switches[mid] = sw
            gm.add_row(title, sw, desc, icon_widget=ico_lbl)

        vl.addWidget(gm)
        vl.addStretch()
        self._section_indices["modules"] = self.stack.addWidget(self._wrap_scroll(inner))

    # ── Página 2b: Pantallas y Perfiles de Audio ─────────────────────────────
    def _build_displays_page(self) -> None:
        inner = QWidget()
        vl = QVBoxLayout(inner)
        vl.setContentsMargins(0, 2, 6, 8)
        vl.setSpacing(10)

        vl.addWidget(self._section_label("Guardar disposición actual"))
        gc = MacSettingsGroup()

        self.disp_live_lbl = QLabel("Detectando monitores activos...")
        self.disp_live_lbl.setObjectName("MacRowSub")
        self.disp_live_lbl.setWordWrap(True)
        live_wrap = QWidget()
        ll = QHBoxLayout(live_wrap)
        ll.setContentsMargins(4, 8, 4, 8)
        ll.addWidget(self.disp_live_lbl, 1)
        btn_refresh_disp = QPushButton("Detectar")
        btn_refresh_disp.setObjectName("ChipBtn")
        btn_refresh_disp.clicked.connect(self.refresh_display_profiles)
        ll.addWidget(btn_refresh_disp)
        gc.add_custom_row(live_wrap)

        name_wrap = QWidget()
        nl = QHBoxLayout(name_wrap)
        nl.setContentsMargins(4, 8, 4, 8)
        nl.setSpacing(8)
        n_lbl = QLabel("Nombre:")
        n_lbl.setObjectName("MacRowTitle")
        self.disp_name_in = QLineEdit()
        self.disp_name_in.setPlaceholderText("Ej. Escritorio, TV, Trabajo, Juego...")
        self.disp_name_in.returnPressed.connect(self._create_display_profile)
        nl.addWidget(n_lbl)
        nl.addWidget(self.disp_name_in, 1)
        gc.add_custom_row(name_wrap)

        audio_wrap = QWidget()
        al = QHBoxLayout(audio_wrap)
        al.setContentsMargins(4, 8, 4, 8)
        al.setSpacing(8)
        a_lbl = QLabel("Audio:")
        a_lbl.setObjectName("MacRowTitle")
        self.disp_audio_combo = QComboBox()
        self.disp_audio_combo.setMinimumWidth(190)
        self.btn_disp_save = QPushButton("Guardar disposición actual")
        self.btn_disp_save.setObjectName("AccentBtn")
        self.btn_disp_save.clicked.connect(self._create_display_profile)
        al.addWidget(a_lbl)
        al.addWidget(self.disp_audio_combo, 1)
        al.addWidget(self.btn_disp_save)
        gc.add_custom_row(audio_wrap)
        vl.addWidget(gc)

        vl.addWidget(self._section_label("Perfiles guardados (los 5 primeros usan Ctrl+Alt+Shift+1..5)"))
        self.disp_list_group = MacSettingsGroup()
        self.disp_list_container = QWidget()
        self.disp_list_lay = QVBoxLayout(self.disp_list_container)
        self.disp_list_lay.setContentsMargins(12, 10, 12, 10)
        self.disp_list_lay.setSpacing(8)
        self.disp_list_group.add_custom_row(self.disp_list_container)
        vl.addWidget(self.disp_list_group)

        vl.addStretch()
        self.refresh_display_profiles()
        self._section_indices["displays"] = self.stack.addWidget(self._wrap_scroll(inner))

    def _populate_audio_combo(self) -> None:
        if not hasattr(self, "disp_audio_combo"):
            return
        cur_id = self.disp_audio_combo.currentData()
        self.disp_audio_combo.clear()
        self.disp_audio_combo.addItem("Audio predeterminado actual", "")
        try:
            for dev in list_audio_devices():
                did = str(dev.get("id") or "")
                dname = str(dev.get("name") or did)
                tag = " (Predeterminado)" if dev.get("is_default") else ""
                self.disp_audio_combo.addItem(f"{dname}{tag}", did)
        except Exception:
            pass
        if cur_id:
            idx = self.disp_audio_combo.findData(cur_id)
            if idx >= 0:
                self.disp_audio_combo.setCurrentIndex(idx)

    def refresh_display_profiles(self) -> None:
        if not hasattr(self, "disp_list_lay"):
            return
        self._populate_audio_combo()
        try:
            live = [d for d in list_displays() if d.get("active")]
            if live:
                names = ", ".join(str(d.get("name") or "Monitor") for d in live[:4])
                self.disp_live_lbl.setText(f"{len(live)} monitor(es) activo(s): {names}")
            else:
                self.disp_live_lbl.setText("No se detectaron monitores activos.")
        except Exception:
            self.disp_live_lbl.setText("No se pudo consultar DisplayConfig.")

        while self.disp_list_lay.count():
            it = self.disp_list_lay.takeAt(0)
            w = it.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()

        entries = self._display_audio.list_profile_entries() if self._display_audio else []
        if not entries:
            self.disp_empty_lbl = QLabel(
                "No tienes perfiles guardados aún.\n"
                "1. Configura tus monitores y dispositivo de audio en Windows.\n"
                "2. Escribe un nombre arriba y pulsa «Guardar disposición actual».",
                self.disp_list_container,
            )
            self.disp_empty_lbl.setObjectName("MacRowSub")
            self.disp_empty_lbl.setWordWrap(True)
            self.disp_list_lay.addWidget(self.disp_empty_lbl)
            return

        for idx, entry in enumerate(entries):
            pid = str(entry.get("id") or "")
            pname = str(entry.get("name") or pid)
            mons = list(entry.get("monitors") or [])
            aud = entry.get("audio") if isinstance(entry.get("audio"), dict) else None
            aud_name = str(aud.get("name") or "Audio actual") if aud else "Sin cambio de audio"
            slot_txt = f"Ctrl+Alt+Shift+{idx + 1}" if idx < 5 else "Sin atajo"

            row = QFrame(self.disp_list_container)
            row.setObjectName("SettingsRowCard")
            rl = QHBoxLayout(row)
            rl.setContentsMargins(10, 8, 10, 8)
            rl.setSpacing(6)

            info_col = QVBoxLayout()
            info_col.setSpacing(1)
            t_lbl = QLabel(pname, row)
            t_lbl.setObjectName("MacRowTitle")
            s_lbl = QLabel(f"{len(mons)} monitor(es)  •  {aud_name}  •  {slot_txt}", row)
            s_lbl.setObjectName("MacRowSub")
            s_lbl.setWordWrap(True)
            info_col.addWidget(t_lbl)
            info_col.addWidget(s_lbl)
            rl.addLayout(info_col, 1)

            btn_apply = QPushButton("Aplicar", row)
            btn_apply.setObjectName("AccentBtn")
            btn_apply.clicked.connect(lambda _=False, p=pid: self._apply_display_profile(p))
            btn_over = QPushButton("Sobrescribir", row)
            btn_over.setObjectName("ChipBtn")
            btn_over.setToolTip("Actualiza este perfil con la disposición actual de pantallas y audio")
            btn_over.clicked.connect(lambda _=False, p=pid: self._overwrite_display_profile(p))
            btn_ren = QPushButton("Renombrar", row)
            btn_ren.setObjectName("ChipBtn")
            btn_ren.clicked.connect(lambda _=False, p=pid, cur=pname: self._rename_display_profile(p, cur))
            btn_del = QPushButton("Borrar", row)
            btn_del.setObjectName("ChipBtn")
            btn_del.clicked.connect(lambda _=False, p=pid: self._delete_display_profile(p))

            for b in (btn_apply, btn_over, btn_ren, btn_del):
                rl.addWidget(b)
            self.disp_list_lay.addWidget(row)

    def _create_display_profile(self) -> None:
        if self._display_audio is None:
            return
        name = self.disp_name_in.text().strip()
        if not name:
            self._on_toast("Pantallas", "Escribe un nombre para el perfil.")
            return
        audio_id = str(self.disp_audio_combo.currentData() or "").strip() or None
        entry = self._display_audio.capture_profile(name, audio_id=audio_id)
        self.disp_name_in.clear()
        self.refresh_display_profiles()
        self._on_toast("Perfil guardado", str(entry.get("name") or name))

    def _apply_display_profile(self, profile_id: str) -> None:
        if self._on_apply_display_profile is not None:
            self._on_apply_display_profile(profile_id)
        elif self._display_audio is not None:
            self._display_audio.switch_profile(profile_id)

    def _overwrite_display_profile(self, profile_id: str) -> None:
        if self._display_audio is None:
            return
        audio_id = str(self.disp_audio_combo.currentData() or "").strip() or None
        updated = self._display_audio.overwrite_profile(profile_id, audio_id=audio_id)
        self.refresh_display_profiles()
        if updated:
            self._on_toast("Perfil actualizado", str(updated.get("name") or profile_id))

    def _rename_display_profile(self, profile_id: str, current_name: str) -> None:
        if self._display_audio is None:
            return
        new_name, ok = QInputDialog.getText(
            self, "Renombrar perfil", "Nuevo nombre del perfil:", text=current_name
        )
        if ok and new_name.strip():
            if self._display_audio.rename_profile(profile_id, new_name.strip()):
                self.refresh_display_profiles()
                self._on_toast("Perfil renombrado", new_name.strip())

    def _delete_display_profile(self, profile_id: str) -> None:
        if self._display_audio is None:
            return
        if self._display_audio.delete_profile(profile_id):
            self.refresh_display_profiles()
            self._on_toast("Pantallas", "Perfil eliminado.")

    # ── Página 4: Integraciones ──────────────────────────────────────────────
    def _build_integrations_page(self) -> None:
        inner = QWidget()
        vl = QVBoxLayout(inner)
        vl.setContentsMargins(0, 2, 6, 8)
        vl.setSpacing(10)

        self._build_gemini_group(vl)
        self._build_discord_group(vl)
        self._build_otp_privacy_group(vl)
        self._build_otp_imap_group(vl)
        self._build_otp_diagnostic_group(vl)

        vl.addStretch()
        self._update_integrations_summary()
        self._section_indices["integrations"] = self.stack.addWidget(self._wrap_scroll(inner))

    def _build_gemini_group(self, vl: QVBoxLayout) -> None:
        self.gemini_disabled_banner = QFrame()
        self.gemini_disabled_banner.setObjectName("MacBanner")
        bl = QHBoxLayout(self.gemini_disabled_banner)
        bl.setContentsMargins(14, 10, 14, 10)
        bl.setSpacing(10)
        b_msg = QLabel("El módulo Gemini API está desactivado actualmente.")
        b_msg.setObjectName("MacRowSub")
        btn_enable_gem = QPushButton("Activar módulo")
        btn_enable_gem.setObjectName("AccentBtn")
        btn_enable_gem.clicked.connect(lambda: self._set_module_from_banner("gemini", True))
        bl.addWidget(b_msg, 1)
        bl.addWidget(btn_enable_gem)
        self.gemini_disabled_banner.setVisible(not self._modules_state.get("gemini", True))
        vl.addWidget(self.gemini_disabled_banner)

        vl.addWidget(self._section_label("Google Gemini API"))
        gi = MacSettingsGroup()

        self.int_status_badge = QLabel()
        self.int_status_badge.setObjectName("Badge")
        gi.add_row(
            "Estado de la clave",
            self.int_status_badge,
            "Se guarda cifrada localmente con Windows DPAPI en tu PC",
        )

        key_wrap = QWidget()
        kw = QHBoxLayout(key_wrap)
        kw.setContentsMargins(4, 8, 4, 8)
        kw.setSpacing(8)
        k_lbl = QLabel("API Key:")
        k_lbl.setObjectName("MacRowTitle")
        self.key_in = QLineEdit()
        self.key_in.setEchoMode(QLineEdit.EchoMode.Password)
        self.key_in.setPlaceholderText("Pega tu clave de Google AI Studio...")
        self.key_in.setText(self.gemini.get_api_key())
        self.btn_eye_key = QPushButton()
        self.btn_eye_key.setObjectName("GhostBtn")
        self.btn_eye_key.setFixedSize(28, 28)
        self.btn_eye_key.setToolTip("Mostrar / ocultar clave")
        self.btn_eye_key.clicked.connect(lambda: self._toggle_echo(self.key_in))
        btn_save_key = QPushButton("Guardar")
        btn_save_key.setObjectName("AccentBtn")
        btn_save_key.clicked.connect(self._save_gemini_key)
        kw.addWidget(k_lbl)
        kw.addWidget(self.key_in, 1)
        kw.addWidget(self.btn_eye_key)
        kw.addWidget(btn_save_key)
        gi.add_custom_row(key_wrap)

        vl.addWidget(gi)

    def _build_discord_group(self, vl: QVBoxLayout) -> None:
        if self._discord_service is None:
            return
        cfg = self._discord_service.get_config()
        vl.addWidget(self._section_label("Discord (Local RPC — Voz en juegos)"))
        gd = MacSettingsGroup()

        self._discord_enabled_sw = self._make_switch(
            bool(cfg.get("enabled", False)),
            lambda v: self._discord_service.save_config(enabled=bool(v)),
        )
        gd.add_row(
            "Activar integración Discord",
            self._discord_enabled_sw,
            "Atajo global en juego o escritorio: Ctrl + Alt + D (Mute, Ensordecer, Colgar). 0% CPU en reposo.",
        )

        id_wrap = QWidget()
        idl = QHBoxLayout(id_wrap)
        idl.setContentsMargins(4, 8, 4, 8)
        idl.setSpacing(8)
        id_lbl = QLabel("Client ID:")
        id_lbl.setObjectName("MacRowTitle")
        self.discord_client_id_in = QLineEdit()
        self.discord_client_id_in.setPlaceholderText("ID de tu app en Discord Developer Portal")
        self.discord_client_id_in.setText(str(cfg.get("client_id") or ""))
        idl.addWidget(id_lbl)
        idl.addWidget(self.discord_client_id_in, 1)
        gd.add_custom_row(id_wrap)

        sec_wrap = QWidget()
        sl = QHBoxLayout(sec_wrap)
        sl.setContentsMargins(4, 8, 4, 8)
        sl.setSpacing(8)
        sec_lbl = QLabel("Client Secret:")
        sec_lbl.setObjectName("MacRowTitle")
        self.discord_secret_in = QLineEdit()
        self.discord_secret_in.setEchoMode(QLineEdit.EchoMode.Password)
        self.discord_secret_in.setPlaceholderText(
            "Guardado con DPAPI (escribe para cambiarlo)"
            if cfg.get("has_secret")
            else "Se cifra localmente con Windows DPAPI"
        )
        self.btn_eye_discord = QPushButton()
        self.btn_eye_discord.setObjectName("GhostBtn")
        self.btn_eye_discord.setFixedSize(28, 28)
        self.btn_eye_discord.clicked.connect(lambda: self._toggle_echo(self.discord_secret_in))
        self.btn_discord_connect = QPushButton("Conectar y cargar canales")
        self.btn_discord_connect.setObjectName("ChipBtn")
        self.btn_discord_connect.clicked.connect(self._on_discord_connect_clicked)
        sl.addWidget(sec_lbl)
        sl.addWidget(self.discord_secret_in, 1)
        sl.addWidget(self.btn_eye_discord)
        sl.addWidget(self.btn_discord_connect)
        gd.add_custom_row(sec_wrap)

        ch_wrap = QWidget()
        chl = QHBoxLayout(ch_wrap)
        chl.setContentsMargins(4, 8, 4, 8)
        chl.setSpacing(8)
        ch_lbl = QLabel("Canal objetivo:")
        ch_lbl.setObjectName("MacRowTitle")
        self.discord_channel_combo = QComboBox()
        cur_cid = str(cfg.get("target_channel_id") or "")
        cur_gid = str(cfg.get("target_guild_id") or "")
        cur_g = str(cfg.get("target_guild_name") or "")
        cur_c = str(cfg.get("target_channel_name") or "")
        if cur_cid:
            disp = f"{cur_g} · {cur_c}".strip(" ·") or cur_cid
            self.discord_channel_combo.addItem(disp, (cur_g, cur_gid, cur_cid, cur_c))
        else:
            self.discord_channel_combo.addItem("Sin seleccionar (conecta primero)", ("", "", "", ""))
        self.discord_channel_combo.currentIndexChanged.connect(self._on_discord_channel_picked)
        chl.addWidget(ch_lbl)
        chl.addWidget(self.discord_channel_combo, 1)
        gd.add_custom_row(ch_wrap)

        url_wrap = QWidget()
        ul = QHBoxLayout(url_wrap)
        ul.setContentsMargins(4, 8, 4, 8)
        ul.setSpacing(8)
        u_lbl = QLabel("Enlace respaldo:")
        u_lbl.setObjectName("MacRowTitle")
        self.discord_url_in = QLineEdit()
        self.discord_url_in.setPlaceholderText("https://discord.com/channels/... (opcional)")
        self.discord_url_in.setText(str(cfg.get("channel_url") or ""))
        self.discord_url_in.editingFinished.connect(
            lambda: self._discord_service.save_config(channel_url=self.discord_url_in.text())
        )
        ul.addWidget(u_lbl)
        ul.addWidget(self.discord_url_in, 1)
        gd.add_custom_row(url_wrap)

        games_wrap = QWidget()
        gl = QHBoxLayout(games_wrap)
        gl.setContentsMargins(4, 8, 4, 8)
        gl.setSpacing(8)
        g_lbl = QLabel("Juegos aviso:")
        g_lbl.setObjectName("MacRowTitle")
        self.discord_games_in = QLineEdit()
        self.discord_games_in.setPlaceholderText("cs2.exe, valorant, rocketleague.exe")
        self.discord_games_in.setText(", ".join(cfg.get("trigger_games") or []))
        btn_save_dgames = QPushButton("Guardar")
        btn_save_dgames.setObjectName("ChipBtn")
        btn_save_dgames.clicked.connect(self._save_discord_settings_ui)
        gl.addWidget(g_lbl)
        gl.addWidget(self.discord_games_in, 1)
        gl.addWidget(btn_save_dgames)
        gd.add_custom_row(games_wrap)

        self._discord_start_sw = self._make_switch(
            bool(cfg.get("ask_on_game_start", True)),
            lambda v: self._discord_service.save_config(ask_on_game_start=bool(v)),
        )
        gd.add_row(
            "Preguntar al abrir juego (10s)",
            self._discord_start_sw,
            "Mantiene la isla visible 10 s mostrando [Unirme] / [Ahora no] antes de ocultarla",
        )

        self._discord_exit_sw = self._make_switch(
            bool(cfg.get("ask_on_game_exit", True)),
            lambda v: self._discord_service.save_config(ask_on_game_exit=bool(v)),
        )
        gd.add_row(
            "Preguntar si colgar al cerrar juego",
            self._discord_exit_sw,
            "Al cerrar el juego pregunta [Colgar] / [Quedarme] si sigues en llamada",
        )

        from app.services.discord_service import (
            is_discord_windows_startup_enabled,
            set_discord_windows_startup_enabled,
        )

        def _toggle_discord_only_from_ailand(only_from_ailand: bool) -> None:
            ok = set_discord_windows_startup_enabled(not bool(only_from_ailand))
            if not ok:
                self._discord_no_autostart_sw.blockSignals(True)
                self._discord_no_autostart_sw.setChecked(not bool(only_from_ailand))
                self._discord_no_autostart_sw.blockSignals(False)
                self._on_toast("Discord", "No se pudo actualizar el inicio automático en Windows.")
                return
            msg = (
                "Discord ya no iniciará con Windows (ábrelo desde Ailand)."
                if only_from_ailand
                else "Inicio automático de Discord restaurado."
            )
            self._on_toast("Discord", msg)

        self._discord_no_autostart_sw = self._make_switch(
            not is_discord_windows_startup_enabled(),
            _toggle_discord_only_from_ailand,
        )
        gd.add_row(
            "Abrir Discord solo desde Ailand",
            self._discord_no_autostart_sw,
            "Desactiva el inicio automático de Discord con Windows para no tenerlo en segundo plano",
        )

        self._discord_close_after_sw = self._make_switch(
            bool(cfg.get("close_after_call", False)),
            lambda v: self._discord_service.save_config(close_after_call=bool(v)),
        )
        gd.add_row(
            "Cerrar Discord al colgar (si lo abrió Ailand)",
            self._discord_close_after_sw,
            "Al desconectarte de voz, cierra Discord automáticamente para liberar RAM",
        )

        self.discord_status_lbl = QLabel(
            "Credenciales locales cifradas con DPAPI (no se suben a GitHub ni se borran al actualizar). "
            "Para autorizar, mantén Discord de escritorio abierto y configura Redirect URI: http://127.0.0.1 "
            "en Discord Developer Portal → OAuth2."
        )
        self.discord_status_lbl.setObjectName("MacRowSub")
        self.discord_status_lbl.setWordWrap(True)
        gd.add_custom_row(self.discord_status_lbl)

        self._discord_service.channels_loaded.connect(self._on_discord_channels_loaded)
        self._discord_service.action_finished.connect(self._on_discord_action_feedback)
        vl.addWidget(gd)

    def _save_discord_settings_ui(self) -> None:
        if self._discord_service is None:
            return
        from app.services.discord_service import parse_discord_channel_url

        raw_url = self.discord_url_in.text().strip()
        if raw_url and parse_discord_channel_url(raw_url) == ("", ""):
            if hasattr(self, "discord_status_lbl"):
                self.discord_status_lbl.setText("Enlace de canal inválido. Usa https://discord.com/channels/<guild>/<channel>")
            self._on_toast("Discord", "Enlace de canal inválido.")
            return
        games = [g.strip() for g in self.discord_games_in.text().split(",") if g.strip()]
        self._discord_service.save_config(
            client_id=self.discord_client_id_in.text().strip(),
            client_secret=self.discord_secret_in.text().strip() or None,
            channel_url=raw_url,
            trigger_games=games,
        )
        if self.discord_secret_in.text().strip():
            self.discord_secret_in.clear()
            self.discord_secret_in.setPlaceholderText("Guardado con DPAPI (escribe para cambiarlo)")
        self._on_toast("Discord", "Configuración guardada localmente.")

    def cleanup(self) -> None:
        """Desconecta señales persistentes para evitar fugas al cerrar SettingsWindow."""
        ds = getattr(self, "_discord_service", None)
        if ds is not None:
            for sig, slot in (
                (ds.channels_loaded, self._on_discord_channels_loaded),
                (ds.action_finished, self._on_discord_action_feedback),
            ):
                try:
                    sig.disconnect(slot)
                except (RuntimeError, TypeError):
                    pass

    def _on_discord_connect_clicked(self) -> None:
        if self._discord_service is None:
            return
        self._save_discord_settings_ui()
        if hasattr(self, "btn_discord_connect"):
            self.btn_discord_connect.setEnabled(False)
            self.btn_discord_connect.setText("Conectando...")
        self.discord_status_lbl.setText("Conectando con Discord Local RPC...")
        self._discord_service.authorize_and_load_channels_async()

    def _on_discord_channels_loaded(self, channels: list) -> None:
        if not hasattr(self, "discord_channel_combo"):
            return
        self.discord_channel_combo.blockSignals(True)
        self.discord_channel_combo.clear()
        best_idx = 0
        cfg = self._discord_service.get_config() if self._discord_service else {}
        saved_cid = str(cfg.get("target_channel_id") or "")
        for idx, ch in enumerate(channels):
            gid = str(ch.get("guild_id") or "")
            gname = str(ch.get("guild_name") or "")
            cid = str(ch.get("channel_id") or "")
            cname = str(ch.get("channel_name") or "")
            self.discord_channel_combo.addItem(f"{gname} · {cname}", (gname, gid, cid, cname))
            if (saved_cid and cid == saved_cid) or (not saved_cid and "pordos" in gname.lower()):
                best_idx = idx
        if self.discord_channel_combo.count() > 0:
            self.discord_channel_combo.setCurrentIndex(best_idx)
            self._on_discord_channel_picked(best_idx)
        self.discord_channel_combo.blockSignals(False)

    def _on_discord_channel_picked(self, _idx: int) -> None:
        if self._discord_service is None or not hasattr(self, "discord_channel_combo"):
            return
        data = self.discord_channel_combo.currentData()
        if isinstance(data, tuple) and len(data) == 4:
            gname, gid, cid, cname = data
            self._discord_service.save_config(
                target_guild_name=str(gname),
                target_guild_id=str(gid),
                target_channel_id=str(cid),
                target_channel_name=str(cname),
            )
        elif isinstance(data, tuple) and len(data) == 3:
            gname, cid, cname = data
            self._discord_service.save_config(
                target_guild_name=str(gname),
                target_channel_id=str(cid),
                target_channel_name=str(cname),
            )

    def _on_discord_action_feedback(self, ok: bool, msg: str, _state: object) -> None:
        if hasattr(self, "btn_discord_connect"):
            self.btn_discord_connect.setEnabled(True)
            self.btn_discord_connect.setText("Conectar y cargar canales")
        if hasattr(self, "discord_status_lbl"):
            self.discord_status_lbl.setText(msg if msg else ("Conectado" if ok else "Error"))

    def _build_otp_privacy_group(self, vl: QVBoxLayout) -> None:
        vl.addWidget(self._section_label("Privacidad: Notificaciones y Códigos OTP (2FA)"))
        go = MacSettingsGroup()
        self._notif_listener_sw = self._make_switch(
            self._notif_listener_enabled,
            self._handle_notif_listener_toggle,
        )
        go.add_row(
            "Leer notificaciones de Windows",
            self._notif_listener_sw,
            "Desactivado por defecto. Lee avisos de Windows en tiempo real en RAM para mostrarlos en la isla (requiere permiso de Windows).",
        )

        self._otp_reader_sw = self._make_switch(
            self._otp_reader_enabled,
            self._handle_otp_reader_toggle,
        )
        go.add_row(
            "Detectar códigos OTP (2FA) en RAM",
            self._otp_reader_sw,
            "Desactivado por defecto. Extrae códigos de verificación en RAM por 30s sin guardarlos en BD ni en el historial Win+V.",
        )

        self._otp_any_app_sw = self._make_switch(
            self._otp_allow_any_app,
            self._handle_otp_allow_any_app_toggle,
        )
        go.add_row(
            "Aceptar OTP de cualquier app de notificaciones",
            self._otp_any_app_sw,
            "Desactivado por defecto (lista permitida estricta). Actívalo si tu app de banco/SMS/2FA aparece como 'No' en Diagnóstico.",
        )

        self.otp_win_badge = QLabel("Activo" if self._otp_reader_enabled else "Desactivado")
        self.otp_win_badge.setObjectName("Badge")
        go.add_row(
            "Estado del lector OTP",
            self.otp_win_badge,
            "Qué sale de tu equipo: nada de notificaciones/OTP; solo salen consultas explícitas a Gemini, Clima, Divisas, Letras y GitHub Releases.",
        )

        hk_box = QWidget()
        hkl = QHBoxLayout(hk_box)
        hkl.setContentsMargins(0, 0, 0, 0)
        hkl.setSpacing(6)
        self.otp_hotkey_combo = QComboBox()
        self.otp_hotkey_combo.setEditable(True)
        self.otp_hotkey_combo.setMinimumWidth(165)
        for preset in OTP_PASTE_HOTKEY_PRESETS:
            self.otp_hotkey_combo.addItem(preset)
        self.otp_hotkey_combo.setCurrentText(self._otp_paste_hotkey)
        self.btn_save_otp_hotkey = QPushButton("Aplicar")
        self.btn_save_otp_hotkey.setObjectName("ChipBtn")
        self.btn_save_otp_hotkey.clicked.connect(self._save_otp_paste_hotkey)
        hkl.addWidget(self.otp_hotkey_combo)
        hkl.addWidget(self.btn_save_otp_hotkey)
        go.add_row(
            "Atajo global para pegar OTP",
            hk_box,
            "Pega el código activo en la ventana actual sin usar Win+V (también puedes pulsar sobre la isla).",
        )
        vl.addWidget(go)

    def _build_otp_imap_group(self, vl: QVBoxLayout) -> None:
        vl.addWidget(self._section_label("Correo OTP en tiempo real (IMAP IDLE)"))
        gm = MacSettingsGroup()

        imap_cfg = self._otp_imap_config
        cur_prov = str(imap_cfg.get("provider") or "gmail").strip().lower()
        if cur_prov not in IMAP_PRESETS or cur_prov in IMAP_UNAVAILABLE_PROVIDERS:
            cur_prov = "gmail"

        self.imap_provider_combo = QComboBox()
        for pid, (plabel, _phost) in IMAP_PRESETS.items():
            self.imap_provider_combo.addItem(plabel, pid)
        model = self.imap_provider_combo.model()
        if isinstance(model, QStandardItemModel):
            for idx in range(self.imap_provider_combo.count()):
                pid = str(self.imap_provider_combo.itemData(idx) or "")
                if pid in IMAP_UNAVAILABLE_PROVIDERS:
                    item = model.item(idx)
                    if item is not None:
                        item.setEnabled(False)
        pidx = self.imap_provider_combo.findData(cur_prov)
        if pidx >= 0:
            self.imap_provider_combo.setCurrentIndex(pidx)
        self.imap_provider_combo.currentIndexChanged.connect(self._on_imap_provider_changed)
        gm.add_row(
            "Proveedor de correo",
            self.imap_provider_combo,
            "Conexión persistente IMAP IDLE (< 10s, sin cliente abierto, sin marcar como leído).",
        )

        self._imap_server_row_widget = QWidget()
        srw = QHBoxLayout(self._imap_server_row_widget)
        srw.setContentsMargins(4, 8, 4, 8)
        srw.setSpacing(8)
        s_lbl = QLabel("Servidor:")
        s_lbl.setObjectName("MacRowTitle")
        self.imap_host_in = QLineEdit()
        self.imap_host_in.setPlaceholderText("imap.tu-dominio.com")
        preset_host = IMAP_PRESETS.get(cur_prov, ("", ""))[1]
        self.imap_host_in.setText(str(imap_cfg.get("host") or preset_host))
        p_lbl = QLabel("Puerto:")
        p_lbl.setObjectName("MacRowTitle")
        self.imap_port_in = QLineEdit()
        self.imap_port_in.setFixedWidth(64)
        self.imap_port_in.setPlaceholderText("993")
        self.imap_port_in.setText(str(imap_cfg.get("port") or 993))
        srw.addWidget(s_lbl)
        srw.addWidget(self.imap_host_in, 1)
        srw.addWidget(p_lbl)
        srw.addWidget(self.imap_port_in)
        gm.add_custom_row(self._imap_server_row_widget)

        email_wrap = QWidget()
        ew = QHBoxLayout(email_wrap)
        ew.setContentsMargins(4, 8, 4, 8)
        ew.setSpacing(8)
        e_lbl = QLabel("Correo:")
        e_lbl.setObjectName("MacRowTitle")
        self.imap_email_in = QLineEdit()
        self.imap_email_in.setPlaceholderText("tu_correo@gmail.com")
        self.imap_email_in.setText(str(imap_cfg.get("email") or ""))
        ew.addWidget(e_lbl)
        ew.addWidget(self.imap_email_in, 1)
        gm.add_custom_row(email_wrap)

        pass_wrap = QWidget()
        pw = QHBoxLayout(pass_wrap)
        pw.setContentsMargins(4, 8, 4, 8)
        pw.setSpacing(8)
        pass_lbl = QLabel("Contraseña app:")
        pass_lbl.setObjectName("MacRowTitle")
        self.imap_pass_in = QLineEdit()
        self.imap_pass_in.setEchoMode(QLineEdit.EchoMode.Password)
        self._imap_has_saved_password = bool(imap_cfg.get("has_password", False))
        self.imap_pass_in.setPlaceholderText(
            "Guardada con DPAPI (escribe para cambiarla)"
            if self._imap_has_saved_password
            else "Contraseña de aplicación de 16 caracteres"
        )
        self.btn_eye_imap = QPushButton()
        self.btn_eye_imap.setObjectName("GhostBtn")
        self.btn_eye_imap.setFixedSize(28, 28)
        self.btn_eye_imap.setToolTip("Mostrar / ocultar contraseña")
        self.btn_eye_imap.clicked.connect(lambda: self._toggle_echo(self.imap_pass_in))
        pw.addWidget(pass_lbl)
        pw.addWidget(self.imap_pass_in, 1)
        pw.addWidget(self.btn_eye_imap)
        gm.add_custom_row(pass_wrap)

        help_wrap = QWidget()
        hw = QVBoxLayout(help_wrap)
        hw.setContentsMargins(4, 8, 4, 8)
        hw.setSpacing(4)
        self.imap_help_lbl = QLabel(
            f'Gmail requiere <b>Verificación en 2 pasos</b> activa y una '
            f'<a href="{GMAIL_APP_PASSWORD_URL}">Contraseña de aplicación de Gmail</a>. '
            "Las cuentas de trabajo o escuela (Google Workspace) pueden bloquear esta opción. "
            "Se cifra localmente con Windows DPAPI y nunca se guarda en logs."
        )
        self.imap_help_lbl.setObjectName("MacRowSub")
        self.imap_help_lbl.setWordWrap(True)
        self.imap_help_lbl.setOpenExternalLinks(True)
        self.imap_help_lbl.setTextFormat(Qt.TextFormat.RichText)
        hw.addWidget(self.imap_help_lbl)
        gm.add_custom_row(help_wrap)

        act_wrap = QWidget()
        aw = QHBoxLayout(act_wrap)
        aw.setContentsMargins(4, 8, 4, 8)
        aw.setSpacing(8)
        status_init = str(imap_cfg.get("status_text") or "Sin cuenta configurada")
        self.otp_imap_status_lbl = QLabel(status_init)
        self.otp_imap_status_lbl.setObjectName("MacRowSub")
        self.otp_imap_status_lbl.setWordWrap(True)

        self.btn_imap_test = QPushButton("Probar conexión")
        self.btn_imap_test.setObjectName("ChipBtn")
        self.btn_imap_test.clicked.connect(self._test_imap_connection_ui)

        self.btn_imap_save = QPushButton("Guardar")
        self.btn_imap_save.setObjectName("AccentBtn")
        self.btn_imap_save.clicked.connect(self._save_imap_config)

        self.btn_imap_clear = QPushButton("Borrar cuenta")
        self.btn_imap_clear.setObjectName("ChipBtn")
        self.btn_imap_clear.clicked.connect(self._clear_imap_config)

        aw.addWidget(self.otp_imap_status_lbl, 1)
        aw.addWidget(self.btn_imap_test)
        aw.addWidget(self.btn_imap_save)
        aw.addWidget(self.btn_imap_clear)
        gm.add_custom_row(act_wrap)

        self._on_imap_provider_changed()
        vl.addWidget(gm)

    def _build_otp_diagnostic_group(self, vl: QVBoxLayout) -> None:
        vl.addWidget(self._section_label("Diagnóstico OTP (Enlace Móvil / Web — sin contenido)"))
        gd = MacSettingsGroup()
        self.diag_perm_lbl = QLabel("—")
        self.diag_perm_lbl.setObjectName("Badge")
        gd.add_row(
            "Permiso de notificaciones Windows",
            self.diag_perm_lbl,
            "Se activa en Configuración de Windows → Privacidad → Notificaciones.",
        )
        self.diag_app_lbl = QLabel("—")
        self.diag_app_lbl.setObjectName("MacRowSub")
        gd.add_row("Última app de origen", self.diag_app_lbl)
        self.diag_allow_lbl = QLabel("—")
        self.diag_allow_lbl.setObjectName("Badge")
        gd.add_row("Pasó lista permitida", self.diag_allow_lbl)
        self.diag_outcome_lbl = QLabel("Sin eventos aún")
        self.diag_outcome_lbl.setObjectName("MacRowSub")
        self.diag_outcome_lbl.setWordWrap(True)
        gd.add_row(
            "Resultado del análisis",
            self.diag_outcome_lbl,
            "Solo muestra estado técnico; nunca guarda asuntos, mensajes ni códigos.",
        )
        diag_btn_wrap = QWidget()
        dbw = QHBoxLayout(diag_btn_wrap)
        dbw.setContentsMargins(4, 8, 4, 8)
        dbw.setSpacing(8)
        self.btn_recheck_notif = QPushButton("Reverificar permiso Windows")
        self.btn_recheck_notif.setObjectName("ChipBtn")
        self.btn_recheck_notif.clicked.connect(
            lambda: self._on_recheck_notif_permission() if self._on_recheck_notif_permission else None
        )
        self.btn_test_otp_demo = QPushButton("Probar código OTP")
        self.btn_test_otp_demo.setObjectName("ChipBtn")
        self.btn_test_otp_demo.clicked.connect(
            lambda: self._on_test_otp_demo() if self._on_test_otp_demo else None
        )
        dbw.addWidget(self.btn_recheck_notif)
        dbw.addWidget(self.btn_test_otp_demo)
        dbw.addStretch()
        gd.add_custom_row(diag_btn_wrap)
        vl.addWidget(gd)
        self.update_otp_diagnostic(self._otp_diagnostic)

    # ── Página 5: Sistema ────────────────────────────────────────────────────
    def _build_system_page(self) -> None:
        inner = QWidget()
        vl = QVBoxLayout(inner)
        vl.setContentsMargins(0, 2, 6, 8)
        vl.setSpacing(10)

        vl.addWidget(self._section_label("Atajos de teclado"))
        gs = MacSettingsGroup()
        for action_txt, key_txt in (
            ("Consulta rápida Gemini / Conversor", "Ctrl + Alt + Espacio"),
            ("Alternar interfaz Completa / Minimalista", "Ctrl + Alt + V"),
            ("Modo Bolita (vinilo compacto)", "Ctrl + Alt + S"),
            ("Overlay de rendimiento (anti-Adrenalin)", "Ctrl + Alt + O"),
            ("Capturar región de pantalla", "Alt + Shift + S"),
            ("Perfiles de pantalla guardados (1..5)", "Ctrl + Alt + Shift + 1..5"),
            ("Alternar HDR en monitores activos", "Ctrl + Alt + Shift + H"),
            ("Cambiar pestaña / Mover barra", "Rueda / Alt + Arrastrar"),
        ):
            cap = QLabel(key_txt)
            cap.setObjectName("MacKeycap")
            gs.add_row(action_txt, cap)
        self.sys_otp_hotkey_cap = QLabel(self._otp_paste_hotkey)
        self.sys_otp_hotkey_cap.setObjectName("MacKeycap")
        gs.add_row("Pegar código OTP activo", self.sys_otp_hotkey_cap)
        vl.addWidget(gs)

        vl.addWidget(self._section_label("Consumo del proceso"))
        gp = MacSettingsGroup()
        self.proc_detail_lbl = QLabel("Midiendo telemetría...")
        self.proc_detail_lbl.setObjectName("MacRowSub")
        self.proc_detail_lbl.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)

        btns_box = QWidget()
        bl = QHBoxLayout(btns_box)
        bl.setContentsMargins(0, 0, 0, 0)
        bl.setSpacing(6)
        btn_ps = QPushButton("Copiar cmd")
        btn_ps.setObjectName("ChipBtn")
        btn_ps.clicked.connect(self._copy_ps_cmd)
        btn_tm = QPushButton("TaskMgr")
        btn_tm.setObjectName("ChipBtn")
        btn_tm.clicked.connect(self._open_taskmgr)
        bl.addWidget(btn_ps)
        bl.addWidget(btn_tm)

        gp.add_row("Proceso activo", btns_box)
        p_info_wrap = QWidget()
        pil = QHBoxLayout(p_info_wrap)
        pil.setContentsMargins(4, 8, 4, 8)
        pil.addWidget(self.proc_detail_lbl, 1)
        gp.add_custom_row(p_info_wrap)
        vl.addWidget(gp)

        vl.addWidget(self._section_label("Actualizaciones (GitHub)"))
        gu = MacSettingsGroup()
        self.upd_status_lbl = QLabel(f"Versión actual: Ailand v{APP_VERSION}")
        self.upd_status_lbl.setObjectName("MacRowSub")
        self.upd_status_lbl.setWordWrap(True)

        upd_btns = QWidget()
        ubl = QHBoxLayout(upd_btns)
        ubl.setContentsMargins(0, 0, 0, 0)
        ubl.setSpacing(6)
        self.btn_upd_check = QPushButton("Buscar actualizaciones")
        self.btn_upd_check.setObjectName("ChipBtn")
        self.btn_upd_check.clicked.connect(lambda: self._on_check_updates() if self._on_check_updates else None)
        self.btn_upd_install = QPushButton("Descargar e instalar")
        self.btn_upd_install.setObjectName("AccentBtn")
        self.btn_upd_install.setEnabled(False)
        self.btn_upd_install.setVisible(False)
        self.btn_upd_install.clicked.connect(lambda: self._on_install_update() if self._on_install_update else None)
        ubl.addWidget(self.btn_upd_check)
        ubl.addWidget(self.btn_upd_install)
        gu.add_row(f"Ailand v{APP_VERSION}", upd_btns)

        u_info_wrap = QWidget()
        uil = QVBoxLayout(u_info_wrap)
        uil.setContentsMargins(4, 8, 4, 8)
        uil.setSpacing(6)
        uil.addWidget(self.upd_status_lbl)
        self.upd_progress = QProgressBar()
        self.upd_progress.setRange(0, 100)
        self.upd_progress.setValue(0)
        self.upd_progress.setFixedHeight(6)
        self.upd_progress.setTextVisible(False)
        self.upd_progress.setVisible(False)
        uil.addWidget(self.upd_progress)
        gu.add_custom_row(u_info_wrap)
        vl.addWidget(gu)

        vl.addStretch()
        self._section_indices["system"] = self.stack.addWidget(self._wrap_scroll(inner))

    # ── Navegación e interacciones ───────────────────────────────────────────
    def select_section(self, section_id: str) -> None:
        if section_id not in self._section_indices:
            return
        self._current_section = section_id
        self.stack.setCurrentIndex(self._section_indices[section_id])
        titles = {sid: lbl for sid, lbl, _ico in self._SECTIONS}
        self.section_title_lbl.setText(titles.get(section_id, "Configuración"))
        for sid, btn in self._nav_btns.items():
            btn.setProperty("active", sid == section_id)
            btn.style().unpolish(btn)
            btn.style().polish(btn)
        self.nav_capsule.set_active_button(self._nav_btns.get(section_id), animate=True)
        self._refresh_sidebar_icons()

    def open_integrations(self) -> None:
        self.select_section("integrations")

    def open_displays(self) -> None:
        self.refresh_display_profiles()
        self.select_section("displays")

    def _toggle_module(self, module_id: str, enabled: bool) -> None:
        self._modules_state[module_id] = bool(enabled)
        if module_id == "gemini":
            self.gemini_disabled_banner.setVisible(not enabled)
        if self._on_module_toggled is not None:
            self._on_module_toggled(module_id, bool(enabled))
        names = {"gemini": "Gemini API", "pomodoro": "Pomodoro", "shelf": "Estante", "weather": "Clima"}
        self._on_toast(
            f"Módulo {names.get(module_id, module_id)}",
            "Activado" if enabled else "Desactivado",
        )

    def _set_module_from_banner(self, module_id: str, enabled: bool) -> None:
        sw = self._module_switches.get(module_id)
        if sw is not None:
            sw.setChecked(enabled)
        else:
            self._toggle_module(module_id, enabled)

    @staticmethod
    def _swatch_css(spec: ThemeSpec) -> str:
        if spec.id == "oled_dynamic":
            return "background: #000000; border: 1px solid rgba(255, 255, 255, 58); border-radius: 7px;"
        if spec.is_album_aura:
            bg_css = "qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #14080D, stop:0.55 #8F1730, stop:1 #E0526D)"
        elif spec.is_translucent:
            bg_css = "#17223B"
        else:
            bg_css = spec.window_bg
        return f"background: {bg_css}; border: 1px solid rgba(255, 255, 255, 36); border-radius: 7px;"

    @staticmethod
    def _toggle_echo(field: QLineEdit) -> None:
        is_pw = field.echoMode() == QLineEdit.EchoMode.Password
        field.setEchoMode(QLineEdit.EchoMode.Normal if is_pw else QLineEdit.EchoMode.Password)

    def _save_gemini_key(self) -> None:
        self.gemini.set_api_key(self.key_in.text())
        if self._modules_state.get("gemini", True):
            self.gemini.refresh_available_models(force=True)
        self._update_integrations_summary()
        self._on_toast("Gemini API", "Clave guardada localmente.")

    def _handle_home_diagnostics_toggle(self, enabled: bool) -> None:
        self._show_home_diagnostics = bool(enabled)
        if self._on_show_home_diagnostics is not None:
            self._on_show_home_diagnostics(self._show_home_diagnostics)

    def _handle_notif_listener_toggle(self, enabled: bool) -> None:
        self._notif_listener_enabled = bool(enabled)
        if self._on_notif_listener_enabled is not None:
            self._on_notif_listener_enabled(self._notif_listener_enabled)

    def _handle_otp_reader_toggle(self, enabled: bool) -> None:
        self._otp_reader_enabled = bool(enabled)
        self.otp_win_badge.setText("Activo" if self._otp_reader_enabled else "Desactivado")
        if self._on_otp_reader_enabled is not None:
            self._on_otp_reader_enabled(self._otp_reader_enabled)

    def _handle_otp_allow_any_app_toggle(self, enabled: bool) -> None:
        self._otp_allow_any_app = bool(enabled)
        if self._on_otp_allow_any_app is not None:
            self._on_otp_allow_any_app(self._otp_allow_any_app)

    def sync_privacy_switches(self, notif_enabled: bool, otp_enabled: bool) -> None:
        self._notif_listener_enabled = bool(notif_enabled)
        self._otp_reader_enabled = bool(otp_enabled)
        if hasattr(self, "_notif_listener_sw"):
            self._notif_listener_sw.set_checked_silent(self._notif_listener_enabled)
        if hasattr(self, "_otp_reader_sw"):
            self._otp_reader_sw.set_checked_silent(self._otp_reader_enabled)
        if hasattr(self, "otp_win_badge"):
            self.otp_win_badge.setText("Activo" if self._otp_reader_enabled else "Desactivado")

    def _save_otp_paste_hotkey(self) -> None:
        raw = self.otp_hotkey_combo.currentText().strip()
        if self._on_otp_paste_hotkey_changed is not None:
            ok, msg = self._on_otp_paste_hotkey_changed(raw)
            if ok:
                parsed = parse_hotkey_spec(raw)
                canonical = parsed[2] if parsed is not None else "Desactivado"
                self._otp_paste_hotkey = canonical
                self.otp_hotkey_combo.setCurrentText(canonical)
                if hasattr(self, "sys_otp_hotkey_cap"):
                    self.sys_otp_hotkey_cap.setText(canonical)
            else:
                self.otp_hotkey_combo.setCurrentText(self._otp_paste_hotkey)
            self._on_toast("Atajo OTP", msg)

    def _current_imap_provider_and_host(self) -> tuple[str, str, int]:
        prov = str(self.imap_provider_combo.currentData() or "gmail").strip().lower()
        preset_host = IMAP_PRESETS.get(prov, ("", ""))[1]
        host = self.imap_host_in.text().strip() if prov == "custom" else preset_host
        try:
            port = max(1, min(65535, int(self.imap_port_in.text().strip() or "993")))
        except ValueError:
            port = 993
        return prov, host, port

    def _on_imap_provider_changed(self) -> None:
        if not hasattr(self, "imap_provider_combo"):
            return
        prov = str(self.imap_provider_combo.currentData() or "gmail").strip().lower()
        is_custom = prov == "custom"
        self._imap_server_row_widget.setVisible(is_custom)
        if not is_custom:
            preset_host = IMAP_PRESETS.get(prov, ("", ""))[1]
            self.imap_host_in.setText(preset_host)
            self.imap_port_in.setText("993")

    def set_imap_status(self, text: str, _connected: bool = False) -> None:
        if hasattr(self, "otp_imap_status_lbl"):
            self.otp_imap_status_lbl.setText(str(text or "").strip())

    def update_otp_diagnostic(self, diag: dict) -> None:
        self._otp_diagnostic = dict(diag or {})
        if not hasattr(self, "diag_perm_lbl"):
            return
        perm = str(self._otp_diagnostic.get("permission") or "Desactivado")
        app_src = str(self._otp_diagnostic.get("source_app") or "—")
        allowed = self._otp_diagnostic.get("allowed_source")
        if allowed is True:
            allow_txt = "Sí"
        elif allowed is False:
            allow_txt = "No"
        else:
            allow_txt = "—"
        outcome = str(self._otp_diagnostic.get("outcome") or "Sin eventos aún")
        ts = str(self._otp_diagnostic.get("timestamp") or "")
        self.diag_perm_lbl.setText(perm)
        self.diag_app_lbl.setText(f"{app_src} ({ts})" if ts and app_src != "—" else app_src)
        self.diag_allow_lbl.setText(allow_txt)
        self.diag_outcome_lbl.setText(outcome)

    def _test_imap_connection_ui(self) -> None:
        if self._imap_testing:
            return
        prov, host, port = self._current_imap_provider_and_host()
        ok_prov, prov_err = is_imap_provider_available(prov, host)
        if not ok_prov:
            self.set_imap_status(prov_err, False)
            return
        email_addr = self.imap_email_in.text().strip()
        pwd = self.imap_pass_in.text().strip()
        if not host or not email_addr or (not pwd and not self._imap_has_saved_password):
            self.set_imap_status("Completa correo y contraseña de aplicación para probar.", False)
            return
        self._imap_testing = True
        self.btn_imap_test.setEnabled(False)
        self.set_imap_status("Probando conexión IMAP...", False)

        def _worker() -> None:
            try:
                if self._on_otp_imap_test is not None:
                    ok, msg = self._on_otp_imap_test(prov, host, port, email_addr, pwd)
                else:
                    ok, msg = test_imap_connection(host, email_addr, pwd, port=port, provider=prov)
            except Exception as exc:
                ok, msg = False, f"Error probando conexión IMAP: {exc}"
            try:
                self._imap_test_done.emit(bool(ok), str(msg))
            except RuntimeError:
                pass

        threading.Thread(target=_worker, daemon=True).start()

    def _on_imap_test_finished(self, ok: bool, msg: str) -> None:
        self._imap_testing = False
        if hasattr(self, "btn_imap_test"):
            self.btn_imap_test.setEnabled(True)
        self.set_imap_status(msg, ok)

    def _save_imap_config(self) -> None:
        prov, host, port = self._current_imap_provider_and_host()
        ok_prov, prov_err = is_imap_provider_available(prov, host)
        if not ok_prov:
            self.set_imap_status(prov_err, False)
            self._on_toast("Correo OTP", prov_err)
            return
        email_addr = self.imap_email_in.text().strip()
        pwd = self.imap_pass_in.text().strip()
        if not host or not email_addr or (not pwd and not self._imap_has_saved_password):
            self.set_imap_status("Completa correo y contraseña de aplicación.", False)
            return
        keep_existing = bool(not pwd and self._imap_has_saved_password)
        payload = {
            "enabled": True,
            "provider": prov,
            "host": host,
            "port": port,
            "email": email_addr,
            "password": pwd,
            "keep_existing_password": keep_existing,
        }
        self._imap_has_saved_password = True
        self.imap_pass_in.clear()
        self.imap_pass_in.setPlaceholderText("Guardada con DPAPI (escribe para cambiarla)")
        if self._on_otp_imap_changed is not None:
            self._on_otp_imap_changed(payload)
        self._on_toast("Correo OTP (IMAP)", "Cuenta guardada cifrada con DPAPI.")

    def _clear_imap_config(self) -> None:
        self._imap_has_saved_password = False
        self.imap_email_in.clear()
        self.imap_pass_in.clear()
        self.imap_pass_in.setPlaceholderText("Contraseña de aplicación de 16 caracteres")
        self.set_imap_status("Sin cuenta configurada", False)
        if self._on_otp_imap_cleared is not None:
            self._on_otp_imap_cleared()
        elif self._on_otp_imap_changed is not None:
            self._on_otp_imap_changed({"enabled": False, "provider": "gmail", "host": "", "port": 993, "email": "", "password": ""})
        self._on_toast("Correo OTP (IMAP)", "Cuenta eliminada.")

    def _on_currency_changed(self, code: str) -> None:
        clean = (code or "").strip().upper()
        if not clean:
            return
        self._default_currency = clean
        if self._on_default_currency is not None:
            self._on_default_currency(clean)

    def _update_integrations_summary(self) -> None:
        has_key = bool(self.gemini.get_api_key())
        self.int_status_badge.setText("Configurada" if has_key else "Pendiente")

    def _set_clip_max_texts(self, max_texts: int) -> None:
        self._clip_limits = (int(max_texts), self._clip_limits[1])
        self._on_clipboard_limits(self._clip_limits[0], self._clip_limits[1])

    def _set_clip_max_images(self, max_images: int) -> None:
        self._clip_limits = (self._clip_limits[0], int(max_images))
        self._on_clipboard_limits(self._clip_limits[0], self._clip_limits[1])

    def _on_toggle_startup(self, enabled: bool) -> None:
        ok = set_startup_enabled(bool(enabled))
        if ok:
            self._on_toast("Inicio con Windows", "Activado" if enabled else "Desactivado")
        else:
            self._startup_sw.set_checked_silent(is_startup_enabled())
            self._on_toast("Inicio con Windows", "No se pudo modificar el registro de usuario.")

    def update_process_metrics(
        self, pid: int, name: str, ram_mb: float, cpu_pct: float, private_mb: float = 0.0
    ) -> None:
        self.proc_detail_lbl.setText(
            f"{name} (PID {pid})  •  Privada: {private_mb:.1f} MB  •  Working Set: {ram_mb:.1f} MB  •  CPU: {cpu_pct:.1f}%"
        )

    def set_update_status(
        self,
        text: str,
        has_update: bool = False,
        downloading: bool = False,
        progress: int = 0,
    ) -> None:
        self.upd_status_lbl.setText(text)
        self.btn_upd_check.setEnabled(not downloading)
        self.btn_upd_install.setVisible(bool(has_update or downloading))
        self.btn_upd_install.setEnabled(bool(has_update and not downloading))
        self.upd_progress.setVisible(bool(downloading))
        if downloading:
            self.upd_progress.setValue(max(0, min(100, int(progress))))

    def _copy_ps_cmd(self) -> None:
        cb = QGuiApplication.clipboard()
        if cb is not None:
            cb.setText(ProcessTelemetry.powershell_measure_command())
            self._on_toast("PowerShell copiado", "Comando de medición listo en portapapeles")

    @staticmethod
    def _open_taskmgr() -> None:
        try:
            subprocess.Popen(["taskmgr.exe"])
        except Exception:
            pass

    def _choose_theme(self, theme_id: str) -> None:
        canon = normalize_theme_id(theme_id)
        self._current_theme_id = canon
        for tid, btn in self._theme_cards.items():
            btn.setProperty("active", tid == canon)
            btn.style().unpolish(btn)
            btn.style().polish(btn)
        self._on_theme_selected(canon)

    def set_show_lyrics_state(self, show_lyrics: bool) -> None:
        self._lyrics_sw.set_checked_silent(bool(show_lyrics))

    def set_ui_mode_state(self, ui_mode: str) -> None:
        self._ui_seg.set_active(ui_mode)

    def _refresh_sidebar_icons(self) -> None:
        t = self._theme
        fg = "#D4D8E0" if (not t or t.is_dark) else "#3E4656"
        if getattr(self, "btn_mac_min", None) is not None:
            self.btn_mac_min.setIcon(get_icon("minimize", 13, fg))
        if getattr(self, "btn_mac_close", None) is not None:
            self.btn_mac_close.setIcon(get_icon("close", 13, fg))

    def apply_theme(self, theme: ThemeSpec, active_theme_id: Optional[str] = None) -> None:
        self._theme = theme
        target_id = normalize_theme_id(active_theme_id or self._current_theme_id)
        self._current_theme_id = target_id

        ico_path = resource_path("assets/ailand_256.png")
        if ico_path.exists():
            self.brand_ico.setPixmap(
                QPixmap(str(ico_path)).scaled(
                    22, 22, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation
                )
            )
        else:
            self.brand_ico.setPixmap(get_icon("gemini", 15, theme.accent).pixmap(15, 15))
        self.btn_eye_key.setIcon(get_icon("eye", 14, theme.text_secondary))
        if hasattr(self, "btn_eye_imap"):
            self.btn_eye_imap.setIcon(get_icon("eye", 14, theme.text_secondary))
        self._refresh_sidebar_icons()

        for sw in self._switches:
            sw.apply_theme(theme.accent, theme.is_dark)
        for seg in self._seg_controls:
            seg.refresh_styles()
        ico_col = "#E5E7EE" if theme.is_dark else "#141821"
        for ico_lbl, ico_name in self._module_icons.values():
            ico_lbl.setPixmap(get_icon(ico_name, 15, ico_col).pixmap(15, 15))
        self.nav_capsule.set_indicator_style("pill" if theme.is_translucent else "dot")
        self.nav_capsule.set_colors(
            theme.accent,
            is_dark=theme.is_dark,
            radius=12.0,
            dot_color="#FFFFFF" if theme.is_dark else "#141821",
        )
        pad = "2px 11px 3px 11px" if theme.is_translucent else "2px 4px 8px 4px"
        for btn in self._nav_btns.values():
            btn.setStyleSheet(f"padding: {pad};")
        self.nav_capsule.set_active_button(self._nav_btns.get(self._current_section), animate=False)
        for tid, btn in self._theme_cards.items():
            btn.setProperty("active", tid == target_id)
            btn.style().unpolish(btn)
            btn.style().polish(btn)
