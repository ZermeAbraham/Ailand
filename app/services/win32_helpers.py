"""Helpers Win32 ligeros para ventanas, Explorador y clasificación de notificaciones de captura."""

from __future__ import annotations

import ctypes
import logging
import os
import subprocess
from ctypes import wintypes
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.services.notification_service import NotificationItem

log = logging.getLogger("ailand.win32_helpers")

_user32 = ctypes.WinDLL("user32", use_last_error=True)
_user32.SetWindowPos.argtypes = [
    wintypes.HWND,
    wintypes.HWND,
    ctypes.c_int,
    ctypes.c_int,
    ctypes.c_int,
    ctypes.c_int,
    wintypes.UINT,
]
_user32.SetWindowPos.restype = wintypes.BOOL

SCREENSHOT_NOTIF_MARKERS: tuple[str, ...] = (
    "snipping",
    "recortes",
    "screenclipping",
    "screen sketch",
    "captura guardada",
    "screenshot saved",
    "recorte copiado",
    "copied to clipboard",
)


def raise_topmost_noactivate(hwnd: int) -> None:
    """Re-eleva la isla sobre overlays de Windows sin robar foco (HWND_TOPMOST | SWP_NOACTIVATE)."""
    if not hwnd:
        return
    try:
        _user32.SetWindowPos(
            wintypes.HWND(int(hwnd)),
            wintypes.HWND(-1),
            0,
            0,
            0,
            0,
            0x0001 | 0x0002 | 0x0010,
        )
    except Exception:
        pass


def is_screenshot_system_notification(item: NotificationItem) -> bool:
    blob = f"{item.source_app} {item.title} {item.body}".lower()
    return any(marker in blob for marker in SCREENSHOT_NOTIF_MARKERS)


def reveal_in_explorer(file_path: str) -> None:
    try:
        norm = os.path.normpath(str(file_path))
        if os.path.isdir(norm):
            subprocess.Popen(["explorer.exe", norm])
        else:
            subprocess.Popen(["explorer.exe", f"/select,{norm}"])
    except Exception as exc:
        log.debug("No se pudo revelar en Explorador (%s): %s", file_path, exc)
