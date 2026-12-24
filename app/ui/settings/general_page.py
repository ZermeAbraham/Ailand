"""Página General de Configuración."""

from __future__ import annotations

from typing import Callable, Optional

from PySide6.QtWidgets import QComboBox, QVBoxLayout, QWidget

from app.services.converter_service import SUPPORTED_CURRENCIES, detect_system_currency
from app.services.system_monitor import is_startup_enabled, set_startup_enabled
from app.ui.settings.widgets import MacSettingsGroup, SettingsPageBase, section_label


class GeneralPage(SettingsPageBase):
    """Ajustes generales: comportamiento de isla, contexto, gaming y portapapeles."""

    def __init__(
        self,
        is_notch_mode: bool,
        hover_to_open: bool,
        auto_close_on_leave: bool,
        fullscreen_behavior: str,
        game_mode_action: str,
        gamepad_haptics: bool,
        auto_close_launchers: bool,
        clipboard_limits: tuple[int, int],
        on_notch_mode: Callable[[bool], None],
        on_hover_mode: Callable[[bool], None],
        on_leave_close_mode: Callable[[bool], None],
        on_fullscreen_behavior: Callable[[str], None],
        on_game_mode_action: Callable[[str], None],
        on_clipboard_limits: Callable[[int, int], None],
        on_toast: Callable[[str, str], None],
        on_gamepad_haptics: Optional[Callable[[bool], None]] = None,
        on_auto_close_launchers: Optional[Callable[[bool], None]] = None,
        default_currency: Optional[str] = None,
        on_default_currency: Optional[Callable[[str], None]] = None,
        contextual_mode: bool = True,
        on_contextual_mode: Optional[Callable[[bool], None]] = None,
        contextual_suggestions: bool = True,
        on_contextual_suggestions: Optional[Callable[[bool], None]] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._on_clipboard_limits = on_clipboard_limits
        self._clip_limits = (int(clipboard_limits[0]), int(clipboard_limits[1]))
        self._on_toast = on_toast
        self._on_gamepad_haptics = on_gamepad_haptics
        self._on_auto_close_launchers = on_auto_close_launchers
        self._default_currency = (default_currency or "").strip().upper() or detect_system_currency()
        self._on_default_currency = on_default_currency
        self._contextual_mode = bool(contextual_mode)
        self._on_contextual_mode = on_contextual_mode
        self._contextual_suggestions = bool(contextual_suggestions)
        self._on_contextual_suggestions = on_contextual_suggestions

        vl = QVBoxLayout(self)
        vl.setContentsMargins(0, 2, 6, 8)
        vl.setSpacing(10)

        vl.addWidget(section_label("Comportamiento de la Isla"))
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

        vl.addWidget(section_label("Inteligencia Contextual"))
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

        vl.addWidget(section_label("Gaming y Pantalla Completa"))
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

        vl.addWidget(section_label("Historial del Portapapeles"))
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

    def _on_currency_changed(self, code: str) -> None:
        clean = (code or "").strip().upper()
        if not clean:
            return
        self._default_currency = clean
        if self._on_default_currency is not None:
            self._on_default_currency(clean)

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
