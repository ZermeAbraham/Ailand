"""ConfiguraciÃ³n global, rutas locales (fuera de OneDrive) y constantes de Ailand v2.0."""

from __future__ import annotations

import os
import sys
from pathlib import Path

APP_NAME = "Ailand"
APP_VERSION = "3.1.0"
USER_AGENT = f"Ailand-DynamicIsland/{APP_VERSION} (https://localhost)"

# Rutas dinÃ¡micas fuera de OneDrive para evitar bloqueos y sincronizaciÃ³n innecesaria
_LOCAL_APPDATA = Path(os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData" / "Local")))
DATA_DIR = _LOCAL_APPDATA / APP_NAME
DB_PATH = DATA_DIR / "ailand.db"
CLIPBOARD_IMAGES_DIR = DATA_DIR / "clipboard_images"
SHELF_DIR = DATA_DIR / "shelf_files"
DEMO_DIR = DATA_DIR / "demo"
LOGS_DIR = DATA_DIR / "logs"
LOG_FILE = LOGS_DIR / "ailand.log"
QA_SNAPSHOTS_DIR = DATA_DIR / "qa_snapshots"
LOCK_FILE = DATA_DIR / "ailand.lock"

# Carpeta de capturas en ImÃ¡genes del usuario (con fallback a LOCALAPPDATA)
_PICTURES_DIR = Path.home() / "Pictures"
if _PICTURES_DIR.exists():
    SCREENSHOTS_DIR = _PICTURES_DIR / "Ailand_Capturas"
else:
    SCREENSHOTS_DIR = DATA_DIR / "screenshots"

# Dimensiones del Dynamic Island (píxeles lógicos)
COMPACT_HWND_W = 172
COMPACT_HWND_H = 58
COMPACT_IDLE_W = 148
COMPACT_IDLE_H = 34
COMPACT_PILL_W = 328
COMPACT_PILL_H = 38
COMPACT_PILL_MINI_W = 236
COMPACT_PILL_MIN_W = 200
COMPACT_PILL_MAX_W = 620
COMPACT_PILL_LYRIC_H = 40

ORB_HWND_SIZE = 62
ORB_DIAMETER = 38

FULLSCREEN_MICRO_W = 64
FULLSCREEN_MICRO_H = 6

QUICK_ASK_W = 560
QUICK_ASK_COMPACT_H = 66
QUICK_ASK_EXPANDED_H = 246

TOAST_HWND_W = 452
TOAST_HWND_H = 74
TOAST_PILL_W = 428
TOAST_PILL_H = 52

EXPANDED_HWND_W = 900
EXPANDED_HWND_H = 504
EXPANDED_HUB_W = 876
EXPANDED_HUB_H = 480

MINIMAL_HWND_W = 452
MINIMAL_HWND_H = 186
MINIMAL_HUB_W = 428
MINIMAL_HUB_H = 162

WINDOW_SHADOW_MARGIN = 12
FLOAT_TOP_MARGIN = 8
NOTCH_TOP_MARGIN = 0

# Tiempos de animación (ms) y TTL
ANIM_EXPAND_MS = 270
ANIM_COLLAPSE_MS = 220
ANIM_PILL_GLIDE_MS = 340
ANIM_OLED_MIX_MS = 360
ANIM_TAB_FADE_MS = 140
ANIM_AURA_MIX_MS = 280
ANIM_ORB_ENTER_MS = 340
ANIM_ORB_EXIT_MS = 300
ANIM_MICRO_ENTER_MS = 280
ANIM_MICRO_EXIT_MS = 300
ANIM_MODE_SWITCH_MS = 270
ANIM_DROP_BURST_MS = 480
ANIM_CLIP_PULSE_MS = 420
RECENT_CLIP_HOME_TTL_SEC = 300

# Límites de historial del portapapeles
MAX_CLIPBOARD_TEXTS = 30
MAX_CLIPBOARD_IMAGES = 10
MAX_CLIPBOARD_TEXT_CHARS = 20000
MAX_CLIPBOARD_IMAGE_DIM = 1920

# Hotkeys globales por defecto
HOTKEY_ID_SCREENSHOT = 1001    # Alt + Shift + S
HOTKEY_ID_GEMINI_QUICK = 1003  # Ctrl + Alt + Espacio
HOTKEY_ID_UI_MODE = 1004       # Ctrl + Alt + V (Completa <-> Minimalista)
HOTKEY_ID_ORB_MODE = 1005      # Ctrl + Alt + B (Modo Bolita / Orb)


def ensure_directories() -> None:
    """Crea todos los directorios necesarios en LOCALAPPDATA y Capturas."""
    for folder in (
        DATA_DIR,
        CLIPBOARD_IMAGES_DIR,
        SHELF_DIR,
        DEMO_DIR,
        LOGS_DIR,
        QA_SNAPSHOTS_DIR,
    ):
        folder.mkdir(parents=True, exist_ok=True)
    try:
        SCREENSHOTS_DIR.mkdir(parents=True, exist_ok=True)
    except OSError:
        fallback = DATA_DIR / "screenshots"
        fallback.mkdir(parents=True, exist_ok=True)


def resource_path(relative: str) -> Path:
    """Resuelve rutas de recursos tanto en desarrollo como empaquetado con PyInstaller."""
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        base = Path(getattr(sys, "_MEIPASS"))
    else:
        base = Path(__file__).resolve().parent.parent
    return base / relative


def get_screenshots_dir() -> Path:
    """Devuelve la carpeta activa para guardar capturas de pantalla."""
    try:
        SCREENSHOTS_DIR.mkdir(parents=True, exist_ok=True)
        return SCREENSHOTS_DIR
    except OSError:
        fallback = DATA_DIR / "screenshots"
        fallback.mkdir(parents=True, exist_ok=True)
        return fallback
