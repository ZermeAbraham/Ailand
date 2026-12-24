"""Orquestador ligero del panel de Configuración respaldado por app/ui/settings/."""

from __future__ import annotations

import inspect
from typing import Callable, Optional

from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QStackedWidget, QVBoxLayout, QWidget

from app.config import APP_VERSION, DEFAULT_OTP_PASTE_HOTKEY, resource_path
from app.icons import get_icon
from app.services.gemini_service import GeminiService
from app.themes import ThemeSpec, normalize_theme_id
from app.ui.motion import SlidingNavCapsule
from app.ui.settings import (
    AppearancePage, DisplaysPage, GeneralPage, IntegrationsPage,
    MacSegmentedControl as MacSegmentedControl, MacSettingsGroup as MacSettingsGroup,
    MacToggleSwitch as MacToggleSwitch, ModulesPage, SystemPage, wrap_scroll,
)
from modules.display_audio import DisplayAudioManager


def _pick_kwargs(cls: type, source: dict) -> dict:
    params = inspect.signature(cls.__init__).parameters
    return {k: source[k] for k in params if k in source and k != "self"}


def _make_sep() -> QFrame:
    sep = QFrame()
    sep.setObjectName("MacRowSep")
    sep.setFixedHeight(1)
    return sep


class SettingsTab(QWidget):
    """Panel de configuración sobrio tipo macOS System Settings (con navegación modular)."""

    _SECTIONS = (
        ("general", "General", "gear"),
        ("appearance", "Apariencia", "palette"),
        ("displays", "Pantallas", "monitor"),
        ("modules", "Módulos", "todos"),
        ("integrations", "Integraciones", "gemini"),
        ("system", "Sistema", "orb"),
    )

    def __init__(
        self, gemini: GeminiService, current_theme_id: str, ui_mode: str, font_scale_key: str,
        is_notch_mode: bool, hover_to_open: bool, auto_close_on_leave: bool, glass_opacity: int,
        show_lyrics: bool, audio_reactive_waves: bool, fullscreen_behavior: str, game_mode_action: str,
        clipboard_limits: tuple[int, int], on_theme_selected: Callable[[str], None],
        on_ui_mode: Callable[[str], None], on_font_scale: Callable[[str], None],
        on_notch_mode: Callable[[bool], None], on_hover_mode: Callable[[bool], None],
        on_leave_close_mode: Callable[[bool], None], on_glass_opacity: Callable[[int], None],
        on_show_lyrics: Callable[[bool], None], on_audio_waves: Callable[[bool], None],
        on_fullscreen_behavior: Callable[[str], None], on_game_mode_action: Callable[[str], None],
        on_clipboard_limits: Callable[[int, int], None], on_dialog_state: Callable[[bool], None],
        on_toast: Callable[[str, str], None], modules_state: Optional[dict[str, bool]] = None,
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
        otp_diagnostic: Optional[dict] = None, mascot_animations_enabled: bool = True,
        on_mascot_animations_enabled: Optional[Callable[[bool], None]] = None,
        gamepad_haptics: bool = True, on_gamepad_haptics: Optional[Callable[[bool], None]] = None,
        auto_close_launchers: bool = False, on_auto_close_launchers: Optional[Callable[[bool], None]] = None,
        robot_name: str = "Ailo", on_robot_name: Optional[Callable[[str], None]] = None,
        music_aura_intensity: int = 35, on_music_aura_intensity: Optional[Callable[[int], None]] = None,
        display_audio: Optional[DisplayAudioManager] = None,
        on_apply_display_profile: Optional[Callable[[str], None]] = None,
        default_currency: Optional[str] = None, on_default_currency: Optional[Callable[[str], None]] = None,
        notif_listener_enabled: bool = False, on_notif_listener_enabled: Optional[Callable[[bool], None]] = None,
        otp_reader_enabled: bool = False, on_otp_reader_enabled: Optional[Callable[[bool], None]] = None,
        otp_allow_any_app: bool = False, on_otp_allow_any_app: Optional[Callable[[bool], None]] = None,
        on_recheck_notif_permission: Optional[Callable[[], None]] = None,
        on_test_otp_demo: Optional[Callable[[], None]] = None, show_home_diagnostics: bool = True,
        on_show_home_diagnostics: Optional[Callable[[bool], None]] = None,
        contextual_mode: bool = True, on_contextual_mode: Optional[Callable[[bool], None]] = None,
        contextual_suggestions: bool = True, on_contextual_suggestions: Optional[Callable[[bool], None]] = None,
        app_launch_animations: bool = True, on_app_launch_animations: Optional[Callable[[bool], None]] = None,
        app_launch_return_style: str = "crt", on_app_launch_return_style: Optional[Callable[[str], None]] = None,
        on_preview_app_launch: Optional[Callable[[str], None]] = None,
        discord_service=None, parent: Optional[QWidget] = None,
    ) -> None:
        args = dict(locals())
        args.pop("parent", None)
        super().__init__(parent)
        self.gemini = gemini
        self._current_theme_id = normalize_theme_id(current_theme_id)
        self._modules_state: dict[str, bool] = dict(
            modules_state or {"gemini": True, "pomodoro": True, "shelf": True, "weather": True, "gaming_hub": True, "monitors": True}
        )
        args["modules_state"] = self._modules_state
        self._theme: Optional[ThemeSpec] = None
        self._current_section = "general"

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        self.content_pane = QFrame()
        self.content_pane.setObjectName("SettingsRootPane")
        cp = QVBoxLayout(self.content_pane)
        cp.setContentsMargins(24, 16, 20, 14)
        cp.setSpacing(10)

        cp.addLayout(self._build_header(on_minimize_window, on_close_window))

        self.nav_capsule = SlidingNavCapsule()
        self.nav_capsule.setFixedHeight(30)
        tab_lay = QHBoxLayout(self.nav_capsule)
        tab_lay.setContentsMargins(0, 0, 0, 0)
        tab_lay.setSpacing(14)
        self._nav_btns: dict[str, QPushButton] = {}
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
        cp.addWidget(_make_sep())
        self.section_title_lbl = QLabel("General")
        self.section_title_lbl.setVisible(False)

        self.stack = QStackedWidget()
        self.general_page = GeneralPage(**_pick_kwargs(GeneralPage, args))
        self.appearance_page = AppearancePage(**_pick_kwargs(AppearancePage, args))
        self.displays_page = DisplaysPage(**_pick_kwargs(DisplaysPage, args))
        self.modules_page = ModulesPage(
            on_gemini_toggled=lambda en: self.integrations_page.set_gemini_module_enabled(en),
            **_pick_kwargs(ModulesPage, args),
        )
        self.system_page = SystemPage(**_pick_kwargs(SystemPage, args))
        self.integrations_page = IntegrationsPage(
            on_enable_module=lambda mid: self.modules_page.set_module_checked(mid, True),
            on_otp_hotkey_updated=self.system_page.set_otp_hotkey_label,
            **_pick_kwargs(IntegrationsPage, args),
        )
        self._pages = {
            "general": self.general_page, "appearance": self.appearance_page, "displays": self.displays_page,
            "modules": self.modules_page, "integrations": self.integrations_page, "system": self.system_page,
        }
        self._section_indices = {sid: self.stack.addWidget(wrap_scroll(page)) for sid, page in self._pages.items()}

        cp.addWidget(self.stack, 1)
        cp.addWidget(_make_sep())
        foot_hint = QLabel("Configuración local")
        foot_hint.setObjectName("MacSidebarSub")
        cp.addWidget(foot_hint)
        root.addWidget(self.content_pane, 1)
        self.select_section("general")

    def _build_header(self, on_minimize, on_close) -> QHBoxLayout:
        top = QHBoxLayout(); top.setContentsMargins(0, 0, 0, 0); top.setSpacing(10)
        self.brand_ico = QLabel(); self.brand_ico.setFixedSize(26, 26)
        self.brand_ico.setObjectName("MacBrandBadge"); self.brand_ico.setAlignment(Qt.AlignmentFlag.AlignCenter)
        b_txt = QVBoxLayout(); b_txt.setSpacing(0)
        for txt, obj in (("Ailand", "MacSidebarTitle"), (f"v{APP_VERSION} • Configuración", "MacSidebarSub")):
            lbl = QLabel(txt); lbl.setObjectName(obj); b_txt.addWidget(lbl)
        top.addWidget(self.brand_ico); top.addLayout(b_txt); top.addStretch()
        self.btn_mac_min = self.btn_mac_close = None
        for attr, tip, obj, cb in (("btn_mac_min", "Minimizar", "WinCtrlBtn", on_minimize), ("btn_mac_close", "Cerrar Configuración", "WinCtrlCloseBtn", on_close)):
            if cb is not None:
                btn = QPushButton(); btn.setObjectName(obj); btn.setFixedSize(28, 28); btn.setToolTip(tip)
                btn.setCursor(Qt.CursorShape.PointingHandCursor); btn.clicked.connect(cb)
                top.addWidget(btn); setattr(self, attr, btn)
        return top

    def __getattr__(self, name: str):
        if name.startswith("__") and name.endswith("__"):
            raise AttributeError(name)
        for page in (self.__dict__.get("_pages") or {}).values():
            if hasattr(page, name):
                return getattr(page, name)
        raise AttributeError(f"{type(self).__name__!r} object has no attribute {name!r}")

    def select_section(self, section_id: str) -> None:
        if section_id not in self._section_indices:
            return
        if section_id == "displays":
            self.displays_page.ensure_loaded()
        self._current_section = section_id
        self.stack.setCurrentIndex(self._section_indices[section_id])
        self.section_title_lbl.setText({sid: lbl for sid, lbl, _ in self._SECTIONS}.get(section_id, "Configuración"))
        for sid, btn in self._nav_btns.items():
            btn.setProperty("active", sid == section_id)
            btn.style().unpolish(btn)
            btn.style().polish(btn)
        self.nav_capsule.set_active_button(self._nav_btns.get(section_id), animate=True)
        self._refresh_sidebar_icons()

    def open_integrations(self) -> None: self.select_section("integrations")
    def open_displays(self) -> None:
        self.displays_page.refresh_display_profiles()
        self.select_section("displays")
    def refresh_display_profiles(self) -> None: self.displays_page.refresh_display_profiles()
    def sync_privacy_switches(self, notif_enabled: bool, otp_enabled: bool) -> None: self.integrations_page.sync_privacy_switches(notif_enabled, otp_enabled)
    def set_imap_status(self, text: str, connected: bool = False) -> None: self.integrations_page.set_imap_status(text, connected)
    def update_otp_diagnostic(self, diag: dict) -> None: self.integrations_page.update_otp_diagnostic(diag)
    def update_process_metrics(self, pid: int, name: str, ram_mb: float, cpu_pct: float, private_mb: float = 0.0) -> None: self.system_page.update_process_metrics(pid, name, ram_mb, cpu_pct, private_mb)
    def set_update_status(self, text: str, has_update: bool = False, downloading: bool = False, progress: int = 0) -> None: self.system_page.set_update_status(text, has_update=has_update, downloading=downloading, progress=progress)
    def set_show_lyrics_state(self, show_lyrics: bool) -> None: self.appearance_page.set_show_lyrics_state(show_lyrics)
    def set_ui_mode_state(self, ui_mode: str) -> None: self.appearance_page.set_ui_mode_state(ui_mode)
    def cleanup(self) -> None: self.integrations_page.cleanup()

    def _refresh_sidebar_icons(self) -> None:
        fg = "#D4D8E0" if (not self._theme or self._theme.is_dark) else "#3E4656"
        if self.btn_mac_min is not None: self.btn_mac_min.setIcon(get_icon("minimize", 13, fg))
        if self.btn_mac_close is not None: self.btn_mac_close.setIcon(get_icon("close", 13, fg))

    def apply_theme(self, theme: ThemeSpec, active_theme_id: Optional[str] = None) -> None:
        self._theme = theme
        target_id = normalize_theme_id(active_theme_id or self._current_theme_id)
        self._current_theme_id = target_id
        ico_path = resource_path("assets/ailand_256.png")
        pm = QPixmap(str(ico_path)).scaled(22, 22, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation) if ico_path.exists() else get_icon("gemini", 15, theme.accent).pixmap(15, 15)
        self.brand_ico.setPixmap(pm)
        self._refresh_sidebar_icons()
        for page in (self.general_page, self.displays_page, self.system_page): page.apply_theme_controls(theme)
        self.appearance_page.apply_theme(theme, target_id)
        self.modules_page.apply_theme(theme)
        self.integrations_page.apply_theme(theme)
        self.nav_capsule.set_indicator_style("pill" if theme.is_translucent else "dot")
        self.nav_capsule.set_colors(theme.accent, is_dark=theme.is_dark, radius=12.0, dot_color="#FFFFFF" if theme.is_dark else "#141821")
        pad = "2px 11px 3px 11px" if theme.is_translucent else "2px 4px 8px 4px"
        for btn in self._nav_btns.values(): btn.setStyleSheet(f"padding: {pad};")
        self.nav_capsule.set_active_button(self._nav_btns.get(self._current_section), animate=False)
