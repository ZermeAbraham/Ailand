"""Paquete modular de la ventana de Configuración."""

from app.ui.settings.appearance_page import AppearancePage
from app.ui.settings.displays_page import DisplaysPage
from app.ui.settings.general_page import GeneralPage
from app.ui.settings.integrations_page import IntegrationsPage
from app.ui.settings.modules_page import ModulesPage
from app.ui.settings.system_page import SystemPage
from app.ui.settings.widgets import (
    MacSegmentedControl,
    MacSettingsGroup,
    MacToggleSwitch,
    SettingsPageBase,
    section_label,
    swatch_css,
    toggle_echo,
    wrap_scroll,
)

__all__ = [
    "AppearancePage",
    "DisplaysPage",
    "GeneralPage",
    "IntegrationsPage",
    "MacSegmentedControl",
    "MacSettingsGroup",
    "MacToggleSwitch",
    "ModulesPage",
    "SettingsPageBase",
    "SystemPage",
    "section_label",
    "swatch_css",
    "toggle_echo",
    "wrap_scroll",
]
