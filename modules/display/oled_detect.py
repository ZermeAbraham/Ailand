"""Detección heurística de paneles OLED por nombre/EDID."""

from __future__ import annotations

import re

_OLED_EXACT_TOKENS = (
    "oled",
    "qd-oled",
    "woled",
    "ultragear+",
    "gsm5ce9",
    "27gr95",
    "27gs95",
    "32gs95",
    "34gs95",
    "45gr95",
    "aw3423",
    "aw3225",
    "aw2725",
    "fo27q3",
    "fo32u2",
    "pg27aqdm",
    "pg32ucdm",
    "271qrx",
    "321urx",
    "oled80",
    "s90c",
    "s90d",
    "s95c",
    "s95d",
)
_OLED_TV_WORD_RE = re.compile(r"\b(c2|c3|c4|g2|g3|g4)\b", re.IGNORECASE)


def is_oled_monitor_name(name: str, hw_id: str = "") -> bool:
    """Detecta si el nombre o hardware ID de pantalla corresponde a un panel OLED."""
    combined = f"{name or ''} {hw_id or ''}".strip().lower()
    if not combined:
        return False
    if any(tok in combined for tok in _OLED_EXACT_TOKENS):
        return True
    if "lg" in combined and _OLED_TV_WORD_RE.search(combined):
        return True
    return False


def detect_screen_is_oled(screen_name: str = "", screen_model: str = "") -> tuple[bool, str]:
    """Evalúa si la pantalla actual (QScreen + DisplayConfig activo) es OLED."""
    label = (screen_model or screen_name or "").strip()
    if is_oled_monitor_name(screen_model, screen_name):
        return True, label or "OLED Monitor"
    try:
        from modules.display.display_config import list_displays

        monitors = list_displays()
        for mon in monitors:
            if not mon.get("active"):
                continue
            fname = str(mon.get("name") or "")
            hwid = str(mon.get("hw_id") or "")
            if screen_name and screen_name.lower() in f"{fname} {hwid}".lower():
                return is_oled_monitor_name(fname, hwid), fname or screen_name
            if screen_model and screen_model.lower() in f"{fname} {hwid}".lower():
                return is_oled_monitor_name(fname, hwid), fname or screen_model
    except Exception:
        pass
    return False, label
