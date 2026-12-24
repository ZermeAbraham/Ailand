"""Paquete modular de topología de monitores, HDR, audio COM y perfiles."""

from modules.display.audio_endpoint import (
    get_default_audio_device,
    list_audio_devices,
    set_default_audio_device,
)
from modules.display.display_config import (
    capture_active_displays,
    list_displays,
    list_monitors_hdr,
    match_monitors_to_targets,
    set_monitor_hdr,
    toggle_monitor_hdr,
)
from modules.display.oled_detect import detect_screen_is_oled, is_oled_monitor_name
from modules.display.profiles_store import (
    EDID_SETTLE_DELAY_MS,
    TRANSIENT_RETRY_DELAY_MS,
    DisplayAudioManager,
    default_profiles_path,
)

__all__ = [
    "EDID_SETTLE_DELAY_MS",
    "TRANSIENT_RETRY_DELAY_MS",
    "DisplayAudioManager",
    "capture_active_displays",
    "default_profiles_path",
    "detect_screen_is_oled",
    "get_default_audio_device",
    "is_oled_monitor_name",
    "list_audio_devices",
    "list_displays",
    "list_monitors_hdr",
    "match_monitors_to_targets",
    "set_default_audio_device",
    "set_monitor_hdr",
    "toggle_monitor_hdr",
]
