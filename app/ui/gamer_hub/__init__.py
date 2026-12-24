"""Paquete modular Gamer Hub (6 páginas OLED + ResourceAlertWidget + helpers)."""

from app.ui.gamer_hub.devices_page import DevicesPage
from app.ui.gamer_hub.discord_page import DiscordPage
from app.ui.gamer_hub.display_page import DisplayPage
from app.ui.gamer_hub.games_page import GamesPage
from app.ui.gamer_hub.media_page import MediaPage
from app.ui.gamer_hub.perf_page import PerfPage
from app.ui.gamer_hub.resource_alert import ResourceAlertWidget
from app.ui.gamer_hub.widgets import (
    _FLAT_SECTION_QSS,
    _THERMAL_CARD_QSS,
    _apply_cached_icon,
    _apply_cached_style,
    _clear_layout_widgets,
    _fmt_ms,
    _fmt_opt,
    _round_cover,
    _round_cover_rect,
)

__all__ = [
    "DevicesPage",
    "DiscordPage",
    "DisplayPage",
    "GamesPage",
    "MediaPage",
    "PerfPage",
    "ResourceAlertWidget",
    "_FLAT_SECTION_QSS",
    "_THERMAL_CARD_QSS",
    "_apply_cached_icon",
    "_apply_cached_style",
    "_clear_layout_widgets",
    "_fmt_ms",
    "_fmt_opt",
    "_round_cover",
    "_round_cover_rect",
]
