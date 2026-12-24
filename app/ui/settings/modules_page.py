"""Página Módulos opcionales de Configuración."""

from __future__ import annotations

from typing import Callable, Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLabel, QVBoxLayout, QWidget

from app.icons import get_icon
from app.themes import ThemeSpec
from app.ui.settings.widgets import (
    MacSettingsGroup,
    MacToggleSwitch,
    SettingsPageBase,
    section_label,
)


class ModulesPage(SettingsPageBase):
    """Toggles de módulos opcionales (Gemini, Pomodoro, Shelf, Clima, Gamer, Monitores)."""

    def __init__(
        self,
        modules_state: dict[str, bool],
        on_toast: Callable[[str, str], None],
        on_module_toggled: Optional[Callable[[str, bool], None]] = None,
        on_gemini_toggled: Optional[Callable[[bool], None]] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._modules_state = modules_state
        self._on_toast = on_toast
        self._on_module_toggled = on_module_toggled
        self._on_gemini_toggled = on_gemini_toggled

        vl = QVBoxLayout(self)
        vl.setContentsMargins(0, 2, 6, 8)
        vl.setSpacing(10)

        intro = QLabel(
            "Activa o desactiva módulos completos para aligerar la barra de pestañas, evitar consultas de red y despejar la vista Inicio."
        )
        intro.setObjectName("MacRowSub")
        intro.setWordWrap(True)
        vl.addWidget(intro)

        vl.addWidget(section_label("Módulos opcionales"))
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

    def _toggle_module(self, module_id: str, enabled: bool) -> None:
        self._modules_state[module_id] = bool(enabled)
        if module_id == "gemini" and self._on_gemini_toggled is not None:
            self._on_gemini_toggled(bool(enabled))
        if self._on_module_toggled is not None:
            self._on_module_toggled(module_id, bool(enabled))
        names = {"gemini": "Gemini API", "pomodoro": "Pomodoro", "shelf": "Estante", "weather": "Clima"}
        self._on_toast(
            f"Módulo {names.get(module_id, module_id)}",
            "Activado" if enabled else "Desactivado",
        )

    def set_module_checked(self, module_id: str, enabled: bool) -> None:
        sw = self._module_switches.get(module_id)
        if sw is not None:
            sw.setChecked(enabled)
        else:
            self._toggle_module(module_id, enabled)

    def apply_theme(self, theme: ThemeSpec) -> None:
        self.apply_theme_controls(theme)
        ico_col = "#E5E7EE" if theme.is_dark else "#141821"
        for ico_lbl, ico_name in self._module_icons.values():
            ico_lbl.setPixmap(get_icon(ico_name, 15, ico_col).pixmap(15, 15))
