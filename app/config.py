"""Configuración global, rutas locales (fuera de OneDrive) y constantes de Ailand."""

from __future__ import annotations

import os
import sys
from pathlib import Path

from app.version import APP_VERSION

APP_NAME = "Ailand"
GITHUB_REPO = "ZermeAbraham/Ailand"
GITHUB_RELEASES_API = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"
USER_AGENT = f"Ailand-DynamicIsland/{APP_VERSION} (https://github.com/{GITHUB_REPO})"

# Rutas dinámicas fuera de OneDrive para evitar bloqueos y sincronización innecesaria
_LOCAL_APPDATA = Path(os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData" / "Local")))
DATA_DIR = _LOCAL_APPDATA / APP_NAME
DB_PATH = DATA_DIR / "ailand.db"
CLIPBOARD_IMAGES_DIR = DATA_DIR / "clipboard_images"
SHELF_DIR = DATA_DIR / "shelf_files"
DEMO_DIR = DATA_DIR / "demo"
LOGS_DIR = DATA_DIR / "logs"
LOG_FILE = LOGS_DIR / "ailand.log"
QA_SNAPSHOTS_DIR = DATA_DIR / "qa_snapshots"
UPDATES_DIR = DATA_DIR / "updates"
LOCK_FILE = DATA_DIR / "ailand.lock"

# Carpeta de capturas en Imágenes del usuario (con fallback a LOCALAPPDATA)
_PICTURES_DIR = Path.home() / "Pictures"
if _PICTURES_DIR.exists():
    SCREENSHOTS_DIR = _PICTURES_DIR / "Ailand_Capturas"
else:
    SCREENSHOTS_DIR = DATA_DIR / "screenshots"

# Dimensiones del Dynamic Island (píxeles lógicos)
COMPACT_HWND_W = 172
COMPACT_HWND_H = 58
COMPACT_IDLE_W = 124
COMPACT_IDLE_H = 34
COMPACT_PILL_W = 328
COMPACT_PILL_H = 38
COMPACT_PILL_MINI_W = 236
COMPACT_PILL_MIN_W = 180
COMPACT_PILL_MAX_W = 620
COMPACT_PILL_LYRIC_H = 40

ORB_HWND_SIZE = 62
ORB_DIAMETER = 38

FULLSCREEN_MICRO_W = 64
FULLSCREEN_MICRO_H = 6

QUICK_ASK_W = 560
QUICK_ASK_COMPACT_H = 66
QUICK_ASK_EXPANDED_H = 246

TOAST_HWND_W = 470
TOAST_HWND_H = 78
TOAST_PILL_W = 446
TOAST_PILL_H = 56

EXPANDED_HWND_W = 900
EXPANDED_HWND_H = 504
EXPANDED_HUB_W = 876
EXPANDED_HUB_H = 480

MINIMAL_HWND_W = 548
MINIMAL_HWND_H = 212
MINIMAL_HUB_W = 524
MINIMAL_HUB_H = 188

GAME_BAR_W = 740
GAME_BAR_H = 348
VRAM_ALERT_W = 504
VRAM_ALERT_H = 110
VRAM_ALERT_DURATION_MS = 6000

WINDOW_SHADOW_MARGIN = 12
FLOAT_TOP_MARGIN = 8
NOTCH_TOP_MARGIN = 0

# Tiempos de animación (ms) y TTL
ANIM_EXPAND_MS = 260
ANIM_COLLAPSE_MS = 220
ANIM_CLICK_PULSE_MS = 120
HOVER_OPEN_DELAY_MS = 16
EYES_FPS_INTERVAL_MS = 40
OLED_PIXEL_SHIFT_MS = 180_000
OLED_GAMING_OPACITY = 0.30
ANIM_PILL_GLIDE_MS = 220
ANIM_OLED_MIX_MS = 360
ANIM_TAB_FADE_MS = 140
ANIM_AURA_MIX_MS = 280
ANIM_ORB_ENTER_MS = 340
ANIM_ORB_EXIT_MS = 300
ANIM_MICRO_ENTER_MS = 280
ANIM_MICRO_EXIT_MS = 300
ANIM_MODE_SWITCH_MS = 250
ANIM_DROP_BURST_MS = 480
ANIM_CLIP_PULSE_MS = 420
ANIM_APP_LAUNCH_FULL_MS = 2850
ANIM_APP_LAUNCH_PULSE_MS = 1250
ANIM_CRT_HIDE_MS = 340
APP_LAUNCH_BADGE_SIZE = 46
APP_LAUNCH_PILL_H = 44
APP_LAUNCH_PILL_MIN_W = 248
APP_LAUNCH_PILL_MAX_W = 336
APP_LAUNCH_PULSE_H = 38
APP_LAUNCH_PULSE_MIN_W = 168
APP_LAUNCH_PULSE_MAX_W = 248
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
HOTKEY_ID_ORB_MODE = 1005      # Ctrl + Alt + S (Modo Bolita / Orb)
HOTKEY_ID_DISP_1 = 1011        # Ctrl + Alt + Shift + 1 (Perfil de pantalla 1)
HOTKEY_ID_DISP_2 = 1012        # Ctrl + Alt + Shift + 2 (Perfil de pantalla 2)
HOTKEY_ID_DISP_3 = 1013        # Ctrl + Alt + Shift + 3 (Perfil de pantalla 3)
HOTKEY_ID_DISP_4 = 1014        # Ctrl + Alt + Shift + 4 (Perfil de pantalla 4)
HOTKEY_ID_DISP_5 = 1015        # Ctrl + Alt + Shift + 5 (Perfil de pantalla 5)
HOTKEY_ID_PERF_OVERLAY = 1016  # Ctrl + Alt + O (Overlay Rendimiento Adrenalin-lite)
HOTKEY_ID_HDR_TOGGLE = 1017    # Ctrl + Alt + Shift + H (Alternar HDR Monitores)
HOTKEY_ID_OTP_PASTE = 1018     # Configurable (por defecto Ctrl + Alt + Shift + V)
HOTKEY_ID_DISCORD_HUD = 1019   # Ctrl + Alt + D (Controles de voz Discord)
DEFAULT_OTP_PASTE_HOTKEY = "Ctrl+Alt+Shift+V"
# Combinaciones reservadas del navegador (Chrome marcadores/incógnito) y Windows HDR nativo (Win+Alt+B)
RESERVED_EXTERNAL_HOTKEYS: frozenset[tuple[int, int]] = frozenset(
    {
        (0x4006, 0x42),  # Ctrl+Shift+B (Chrome barra de marcadores)
        (0x4006, 0x4E),  # Ctrl+Shift+N (Chrome ventana incógnito)
        (0x4003, 0x42),  # Ctrl+Alt+B (histórico legado)
        (0x4009, 0x42),  # Win+Alt+B (HDR nativo Windows 11)
    }
)
OTP_PASTE_HOTKEY_PRESETS: tuple[str, ...] = (
    "Ctrl+Alt+Shift+V",
    "Ctrl+Alt+Shift+P",
    "Ctrl+Alt+Shift+C",
    "Ctrl+Shift+Insert",
    "Desactivado",
)


def parse_hotkey_spec(spec: str) -> tuple[int, int, str] | None:
    """Convierte 'Ctrl+Alt+Shift+V' a (mods_win32, vk_code, display). Devuelve (0,0,'Desactivado') o None si inválido."""
    raw = (spec or "").strip()
    if not raw or raw.lower() in ("desactivado", "ninguno", "off", "none"):
        return 0, 0, "Desactivado"

    parts = [p.strip() for p in raw.replace("-", "+").split("+") if p.strip()]
    if len(parts) < 2:
        return None

    mods = 0x4000  # MOD_NOREPEAT
    mod_names: list[str] = []
    seen_mods: set[str] = set()
    key_tok = ""
    for tok in parts:
        tl = tok.lower()
        if tl in ("ctrl", "control"):
            if "ctrl" not in seen_mods:
                mods |= 0x0002
                seen_mods.add("ctrl")
                mod_names.append("Ctrl")
        elif tl == "alt":
            if "alt" not in seen_mods:
                mods |= 0x0001
                seen_mods.add("alt")
                mod_names.append("Alt")
        elif tl == "shift":
            if "shift" not in seen_mods:
                mods |= 0x0004
                seen_mods.add("shift")
                mod_names.append("Shift")
        elif tl in ("win", "super"):
            if "win" not in seen_mods:
                mods |= 0x0008
                seen_mods.add("win")
                mod_names.append("Win")
        elif key_tok:
            return None
        else:
            key_tok = tok

    if not seen_mods or not key_tok:
        return None

    ku = key_tok.upper()
    vk = 0
    key_disp = ku
    if len(ku) == 1 and ("A" <= ku <= "Z" or "0" <= ku <= "9"):
        vk = ord(ku)
    elif ku in ("SPACE", "ESPACIO"):
        vk = 0x20
        key_disp = "Espacio"
    elif ku in ("INSERT", "INS"):
        vk = 0x2D
        key_disp = "Insert"
    elif ku.startswith("F") and ku[1:].isascii() and ku[1:].isdigit():
        fn = int(ku[1:])
        if 1 <= fn <= 12:
            vk = 0x70 + fn - 1
            key_disp = f"F{fn}"
    if not vk:
        return None

    if (mods, vk) in RESERVED_EXTERNAL_HOTKEYS:
        return None

    ordered = [m for m in ("Ctrl", "Alt", "Shift", "Win") if m in mod_names]
    return mods, vk, "+".join(ordered + [key_disp])


def ensure_directories() -> None:
    """Crea todos los directorios necesarios en LOCALAPPDATA y Capturas."""
    for folder in (
        DATA_DIR,
        CLIPBOARD_IMAGES_DIR,
        SHELF_DIR,
        DEMO_DIR,
        LOGS_DIR,
        QA_SNAPSHOTS_DIR,
        UPDATES_DIR,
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
        base = Path(sys._MEIPASS)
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
