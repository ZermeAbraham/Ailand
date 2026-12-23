"""Detector ligero orientado a eventos Win32 para animaciones al abrir aplicaciones y juegos."""

from __future__ import annotations

import ctypes
import logging
import os
import time
from ctypes import wintypes
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

from PySide6.QtCore import QObject, QTimer, Signal

from app.services.system_monitor import (
    _NON_GAME_EXE_SUBSTRINGS,
    is_heavy_game_exe,
    is_known_game_path,
    prettify_game_name,
)
from app.services.win32_windows import (
    _CRITICAL_PROCESS_NAMES,
    _is_window_cloaked,
    _query_process_image_path,
)

log = logging.getLogger("ailand.app_launch")

_EVENT_SYSTEM_FOREGROUND = 0x0003
_EVENT_OBJECT_SHOW = 0x8002
_OBJID_WINDOW = 0
_CHILDID_SELF = 0
_WINEVENT_OUTOFCONTEXT = 0x0000
_WINEVENT_SKIPOWNPROCESS = 0x0002

_GW_OWNER = 4
_GWL_EXSTYLE = -20
_WS_EX_TOOLWINDOW = 0x00000080
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_TH32CS_SNAPPROCESS = 0x00000002
_INVALID_HANDLE_VALUE = wintypes.HANDLE(-1).value

_FULL_APP_COOLDOWN_SEC = 18.0
_PULSE_APP_COOLDOWN_SEC = 10.0
_MAX_FULL_PROC_AGE_SEC = 45.0
_MAX_PULSE_PROC_AGE_SEC = 20.0
_MAX_TRACKED_IDS = 512

_IGNORED_LAUNCH_EXES: frozenset[str] = _CRITICAL_PROCESS_NAMES | frozenset(
    {
        "applicationframehost.exe",
        "lockapp.exe",
        "textinputhost.exe",
        "widgets.exe",
        "widgetservice.exe",
        "snippingtool.exe",
        "screenclippinghost.exe",
        "searchapp.exe",
        "shellhost.exe",
        "pickerhost.exe",
        "dllhost.exe",
        "conhost.exe",
        "consent.exe",
        "msiexec.exe",
        "python.exe",
        "pythonw.exe",
        "crashpad_handler.exe",
        "steamerrorreporter.exe",
        "gameoverlayui.exe",
        "steamservice.exe",
        "epicwebhelper.exe",
        "eosoverlayrenderer-win64-shipping.exe",
        "eosoverlayrenderer-win32-shipping.exe",
        "backgroundtaskhost.exe",
        "smartscreen.exe",
        "werfault.exe",
        "prevhost.exe",
    }
)

# Aplicaciones que tardan en abrir o muestran splash screen -> animación completa (giro + píldora + CRT)
# (app_id, display_name, subtitle, accent_hex, accent_secondary, icon_name)
_FULL_APP_SPECS: dict[str, tuple[str, str, str, str, str, str]] = {
    "discord.exe": ("discord", "Discord", "Iniciando...", "#5865F2", "#7C89FF", "discord"),
    "discordptb.exe": ("discord", "Discord PTB", "Iniciando...", "#5865F2", "#7C89FF", "discord"),
    "discordcanary.exe": ("discord", "Discord Canary", "Iniciando...", "#5865F2", "#7C89FF", "discord"),
    "steam.exe": ("steam", "Steam", "Cargando biblioteca...", "#1B9CFC", "#66C0F4", "steam"),
    "steamwebhelper.exe": ("steam", "Steam", "Cargando biblioteca...", "#1B9CFC", "#66C0F4", "steam"),
    "playnite.desktopapp.exe": ("playnite", "Playnite", "Iniciando launcher...", "#F97316", "#FB923C", "playnite"),
    "playnite.fullscreenapp.exe": ("playnite", "Playnite", "Modo pantalla completa...", "#F97316", "#FB923C", "playnite"),
    "epicgameslauncher.exe": ("epic", "Epic Games", "Iniciando launcher...", "#E2E8F0", "#94A3B8", "epic"),
    "code.exe": ("vscode", "VS Code", "Cargando espacio...", "#3B82F6", "#60A5FA", "code"),
    "cursor.exe": ("cursor", "Cursor", "Cargando entorno...", "#6BA4C8", "#93C5FD", "code"),
    "devenv.exe": ("visualstudio", "Visual Studio", "Cargando IDE...", "#A855F7", "#C084FC", "code"),
    "pycharm64.exe": ("pycharm", "PyCharm", "Cargando IDE...", "#22C55E", "#4ADE80", "code"),
    "idea64.exe": ("intellij", "IntelliJ IDEA", "Cargando IDE...", "#F97316", "#FB7185", "code"),
    "blender.exe": ("blender", "Blender", "Iniciando motor 3D...", "#F97316", "#FBBF24", "palette"),
    "photoshop.exe": ("photoshop", "Photoshop", "Cargando lienzo...", "#38BDF8", "#60A5FA", "palette"),
    "resolve.exe": ("resolve", "DaVinci Resolve", "Iniciando estudio...", "#38BDF8", "#818CF8", "palette"),
    "obs64.exe": ("obs", "OBS Studio", "Iniciando estudio...", "#38BDF8", "#818CF8", "obs"),
}

_SINGLE_INSTANCE_WAKE_IDS: frozenset[str] = frozenset(
    {"discord", "steam", "playnite", "epic", "youtube"}
)

_BROWSER_PWA_HOSTS: frozenset[str] = frozenset(
    {"chrome.exe", "msedge.exe", "brave.exe", "chrome_proxy.exe", "msedge_proxy.exe"}
)

_BROWSER_TITLE_SUFFIXES: tuple[str, ...] = (
    " - google chrome",
    " - microsoft edge",
    " - brave",
    " - opera",
    " - vivaldi",
)

# Nombres legibles y tintes discretos para pulso rápido en apps cotidianas
_PULSE_APP_META: dict[str, tuple[str, str]] = {
    "chrome.exe": ("Chrome", "#38BDF8"),
    "msedge.exe": ("Edge", "#38BDF8"),
    "firefox.exe": ("Firefox", "#F97316"),
    "brave.exe": ("Brave", "#F97316"),
    "opera.exe": ("Opera", "#EF4444"),
    "opera_gx.exe": ("Opera GX", "#EF4444"),
    "vivaldi.exe": ("Vivaldi", "#EF4444"),
    "spotify.exe": ("Spotify", "#22C55E"),
    "aeri.exe": ("Aeri", "#E0526D"),
    "ytm-rs.exe": ("Aeri", "#E0526D"),
    "vlc.exe": ("VLC", "#F97316"),
    "windowsterminal.exe": ("Terminal", "#94A3B8"),
    "wt.exe": ("Terminal", "#94A3B8"),
    "notepad.exe": ("Bloc de notas", "#6BA4C8"),
    "notepad++.exe": ("Notepad++", "#6FCF97"),
    "winword.exe": ("Word", "#3B82F6"),
    "excel.exe": ("Excel", "#22C55E"),
    "powerpnt.exe": ("PowerPoint", "#F97316"),
    "obsidian.exe": ("Obsidian", "#A855F7"),
    "notion.exe": ("Notion", "#E2E8F0"),
    "whatsapp.exe": ("WhatsApp", "#22C55E"),
    "telegram.exe": ("Telegram", "#38BDF8"),
    "calculatorapp.exe": ("Calculadora", "#94A3B8"),
    "mspaint.exe": ("Paint", "#38BDF8"),
    "taskmgr.exe": ("Tareas", "#6FCF97"),
    "stremio.exe": ("Stremio", "#A855F7"),
}

_STORE_PATH_MARKERS: tuple[tuple[str, str], ...] = (
    ("\\steamapps\\common\\", "steam"),
    ("\\epic games\\", "epic"),
    ("\\riot games\\", "riot"),
    ("\\xboxgames\\", "xbox"),
    ("\\gog galaxy\\games\\", "gog"),
    ("\\ubisoft game launcher\\games\\", "ubisoft"),
    ("\\ea games\\", "ea"),
)

_STORE_STYLE: dict[str, tuple[str, str, str]] = {
    "steam": ("#38BDF8", "#22C55E", "Iniciando desde Steam..."),
    "epic": ("#A855F7", "#38BDF8", "Iniciando desde Epic..."),
    "riot": ("#EF4444", "#FB7185", "Iniciando juego..."),
    "xbox": ("#22C55E", "#4ADE80", "Iniciando desde Xbox..."),
    "gog": ("#A855F7", "#C084FC", "Iniciando desde GOG..."),
    "ubisoft": ("#38BDF8", "#818CF8", "Iniciando juego..."),
    "ea": ("#F97316", "#FB923C", "Iniciando juego..."),
    "game": ("#38BDF8", "#22C55E", "Iniciando juego..."),
}


@dataclass(frozen=True)
class AppLaunchEvent:
    """Metadatos de una aplicación o juego detectado al abrirse."""

    app_id: str
    display_name: str
    subtitle: str
    mode: str  # "full" | "pulse"
    accent_hex: str
    accent_secondary: str
    icon_name: str
    exe_path: str = ""
    is_game: bool = False


class _FILETIME(ctypes.Structure):
    _fields_ = [
        ("dwLowDateTime", wintypes.DWORD),
        ("dwHighDateTime", wintypes.DWORD),
    ]


class _PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [
        ("dwSize", wintypes.DWORD),
        ("cntUsage", wintypes.DWORD),
        ("th32ProcessID", wintypes.DWORD),
        ("th32DefaultHeapID", ctypes.c_size_t),
        ("th32ModuleID", wintypes.DWORD),
        ("cntThreads", wintypes.DWORD),
        ("th32ParentProcessID", wintypes.DWORD),
        ("pcPriClassBase", wintypes.LONG),
        ("dwFlags", wintypes.DWORD),
        ("szExeFile", wintypes.WCHAR * 260),
    ]


def is_steam_or_epic_game(exe_name: str, exe_path: str) -> tuple[bool, str]:
    """Devuelve (es_juego, tienda) si el ejecutable pertenece a una biblioteca Steam o Epic Games."""
    low_exe = (exe_name or "").strip().lower()
    low_path = (exe_path or "").strip().lower().replace("/", "\\")
    if not low_exe or not low_path:
        return False, ""
    if low_exe in _IGNORED_LAUNCH_EXES or low_exe in _FULL_APP_SPECS:
        return False, ""
    if any(bad in low_exe for bad in _NON_GAME_EXE_SUBSTRINGS):
        return False, ""
    if "\\steamapps\\common\\" in low_path:
        return True, "steam"
    if "\\epic games\\" in low_path:
        return True, "epic"
    return False, ""


def detect_game_store(exe_name: str, exe_path: str) -> tuple[bool, str]:
    """Detecta juegos reutilizando los catálogos y rutas de system_monitor."""
    low_exe = (exe_name or "").strip().lower()
    low_path = (exe_path or "").strip().lower().replace("/", "\\")
    if not low_exe:
        return False, ""
    if low_exe in _IGNORED_LAUNCH_EXES or low_exe in _FULL_APP_SPECS:
        return False, ""
    if any(bad in low_exe for bad in _NON_GAME_EXE_SUBSTRINGS):
        return False, ""
    for marker, store in _STORE_PATH_MARKERS:
        if marker in low_path:
            return True, store
    if is_heavy_game_exe(low_exe) or is_known_game_path(low_exe, low_path):
        return True, "game"
    return False, ""


def _game_event_from_info(
    exe_name: str,
    exe_path: str,
    store: str,
    pretty_name: str = "",
) -> AppLaunchEvent:
    title = (pretty_name or "").strip() or prettify_game_name(exe_name, exe_path)
    slug = "".join(ch for ch in title.lower() if ch.isalnum())[:28] or Path(exe_name or "game").stem.lower()
    acc1, acc2, sub = _STORE_STYLE.get(store, _STORE_STYLE["game"])
    return AppLaunchEvent(
        app_id=f"game:{slug}",
        display_name=title,
        subtitle=sub,
        mode="full",
        accent_hex=acc1,
        accent_secondary=acc2,
        icon_name="gamepad",
        exe_path=exe_path,
        is_game=True,
    )


def build_game_launch_event(
    exe_name: str,
    exe_path: str = "",
    pretty_name: str = "",
) -> AppLaunchEvent:
    """Construye un AppLaunchEvent completo para un juego detectado por SystemMonitor o AppLaunch."""
    _is_g, store = detect_game_store(exe_name, exe_path)
    return _game_event_from_info(exe_name, exe_path, store or "game", pretty_name=pretty_name)


def build_fullscreen_launch_event(
    exe_name: str,
    exe_path: str = "",
    window_title: str = "",
) -> Optional[AppLaunchEvent]:
    """Construye un evento de animación completa para una app que entra en pantalla completa."""
    low_exe = (exe_name or "").strip().lower()
    if not low_exe and exe_path:
        low_exe = Path(exe_path).name.lower()
    if not low_exe or low_exe in _IGNORED_LAUNCH_EXES:
        return None
    base = classify_app_launch(low_exe, exe_path=exe_path, window_title=window_title)
    if base is None:
        return None
    if base.mode == "full":
        return base
    return AppLaunchEvent(
        app_id=f"fs:{low_exe}",
        display_name=base.display_name,
        subtitle="Pantalla completa...",
        mode="full",
        accent_hex=base.accent_hex,
        accent_secondary=base.accent_secondary,
        icon_name=base.icon_name,
        exe_path=exe_path,
        is_game=False,
    )


def _is_youtube_pwa(exe_name: str, exe_path: str, window_title: str) -> bool:
    low_exe = (exe_name or "").strip().lower()
    if low_exe not in _BROWSER_PWA_HOSTS:
        return False
    low_title = (window_title or "").strip().lower()
    low_path = (exe_path or "").strip().lower()
    if "youtube" not in low_title and "youtube" not in low_path:
        return False
    if low_exe in ("chrome_proxy.exe", "msedge_proxy.exe"):
        return True
    return not any(low_title.endswith(sfx) for sfx in _BROWSER_TITLE_SUFFIXES)


def classify_app_launch(
    exe_name: str,
    exe_path: str = "",
    window_title: str = "",
) -> Optional[AppLaunchEvent]:
    """Clasifica de forma pura un lanzamiento en animación completa ('full'), pulso ('pulse') o None."""
    low_exe = (exe_name or "").strip().lower()
    if not low_exe and exe_path:
        low_exe = Path(exe_path).name.lower()
    if not low_exe or low_exe in _IGNORED_LAUNCH_EXES:
        return None

    low_path = (exe_path or "").strip().lower().replace("/", "\\")

    # 1) Splash de Discord (Update.exe dentro de carpeta Discord)
    if low_exe == "update.exe":
        if "\\discord" in low_path:
            return AppLaunchEvent(
                app_id="discord",
                display_name="Discord",
                subtitle="Iniciando...",
                mode="full",
                accent_hex="#5865F2",
                accent_secondary="#7C89FF",
                icon_name="discord",
                exe_path=exe_path,
                is_game=False,
            )
        return None

    # 2) Apps lentas con animación completa
    spec = _FULL_APP_SPECS.get(low_exe)
    if spec is not None:
        app_id, disp, sub, acc1, acc2, ico = spec
        return AppLaunchEvent(
            app_id=app_id,
            display_name=disp,
            subtitle=sub,
            mode="full",
            accent_hex=acc1,
            accent_secondary=acc2,
            icon_name=ico,
            exe_path=exe_path,
            is_game=False,
        )

    # 3) YouTube instalado como PWA (ventana dedicada)
    if _is_youtube_pwa(low_exe, exe_path, window_title):
        return AppLaunchEvent(
            app_id="youtube",
            display_name="YouTube",
            subtitle="Abriendo...",
            mode="full",
            accent_hex="#FF0033",
            accent_secondary="#FF4D6D",
            icon_name="youtube",
            exe_path=exe_path,
            is_game=False,
        )

    # 4) Juegos (Steam, Epic, Riot, Xbox, GOG, Ubisoft, EA, catálogo pesado) -> animación completa
    is_game, store = detect_game_store(low_exe, exe_path)
    if is_game:
        return _game_event_from_info(low_exe, exe_path, store)

    # 5) Resto de aplicaciones de escritorio -> pulso breve con ícono
    if any(bad in low_exe for bad in ("updater", "helper", "broker", "crash", "installer", "uninstall")):
        return None

    meta = _PULSE_APP_META.get(low_exe)
    if meta is not None:
        disp, acc1 = meta
    else:
        stem = Path(low_exe).stem.replace("_", " ").replace("-", " ").strip()
        if not stem or len(stem) <= 1:
            return None
        disp = stem.title() if stem.islower() else stem
        acc1 = "#E0526D"

    return AppLaunchEvent(
        app_id=f"pulse:{low_exe}",
        display_name=disp[:26],
        subtitle="Abriendo",
        mode="pulse",
        accent_hex=acc1,
        accent_secondary=acc1,
        icon_name="",
        exe_path=exe_path,
        is_game=False,
    )


def _filetime_to_int(ft: _FILETIME) -> int:
    return (int(ft.dwHighDateTime) << 32) | int(ft.dwLowDateTime)


def _get_process_age_seconds(pid: int) -> Optional[float]:
    """Devuelve segundos transcurridos desde la creación del proceso (o None si inaccesible)."""
    if pid <= 4:
        return None
    try:
        k32 = ctypes.windll.kernel32
        h_proc = k32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
        if not h_proc:
            return None
        try:
            c_ft, e_ft, k_ft, u_ft, now_ft = (
                _FILETIME(),
                _FILETIME(),
                _FILETIME(),
                _FILETIME(),
                _FILETIME(),
            )
            if not k32.GetProcessTimes(
                wintypes.HANDLE(h_proc),
                ctypes.byref(c_ft),
                ctypes.byref(e_ft),
                ctypes.byref(k_ft),
                ctypes.byref(u_ft),
            ):
                return None
            k32.GetSystemTimeAsFileTime(ctypes.byref(now_ft))
            diff_ticks = _filetime_to_int(now_ft) - _filetime_to_int(c_ft)
            return max(0.0, diff_ticks / 10_000_000.0)
        finally:
            k32.CloseHandle(wintypes.HANDLE(h_proc))
    except Exception:
        return None


def _snapshot_running_pids() -> set[int]:
    """Snapshot puntual al arranque para no animar apps que ya estaban abiertas."""
    pids: set[int] = set()
    try:
        k32 = ctypes.windll.kernel32
        snap = k32.CreateToolhelp32Snapshot(_TH32CS_SNAPPROCESS, 0)
        if not snap or snap == _INVALID_HANDLE_VALUE:
            return pids
        try:
            entry = _PROCESSENTRY32W()
            entry.dwSize = ctypes.sizeof(_PROCESSENTRY32W)
            if k32.Process32FirstW(wintypes.HANDLE(snap), ctypes.byref(entry)):
                while True:
                    if entry.th32ProcessID > 4:
                        pids.add(int(entry.th32ProcessID))
                    if not k32.Process32NextW(wintypes.HANDLE(snap), ctypes.byref(entry)):
                        break
        finally:
            k32.CloseHandle(wintypes.HANDLE(snap))
    except Exception:
        pass
    return pids


def _snapshot_visible_top_hwnds() -> set[int]:
    """Snapshot puntual de ventanas top-level visibles al arranque."""
    hwnds: set[int] = set()
    try:
        u32 = ctypes.windll.user32
        cb_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

        def _enum_cb(hwnd, _lparam):
            if u32.IsWindowVisible(hwnd) and not u32.GetWindow(hwnd, _GW_OWNER):
                hwnds.add(int(hwnd))
            return True

        u32.EnumWindows(cb_type(_enum_cb), 0)
    except Exception:
        pass
    return hwnds


def _read_window_title(hwnd: int) -> str:
    try:
        u32 = ctypes.windll.user32
        t_len = int(u32.GetWindowTextLengthW(hwnd) or 0)
        if 0 < t_len < 256:
            buf = ctypes.create_unicode_buffer(t_len + 1)
            u32.GetWindowTextW(hwnd, buf, t_len + 1)
            return buf.value or ""
    except Exception:
        pass
    return ""


def read_foreground_app_info(own_hwnd: int = 0) -> tuple[str, str, str]:
    """Lee (exe_name, exe_path, window_title) de la ventana en primer plano."""
    try:
        u32 = ctypes.windll.user32
        hwnd = int(u32.GetForegroundWindow() or 0)
        if not hwnd or hwnd == own_hwnd:
            return "", "", ""
        pid_dw = wintypes.DWORD(0)
        u32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid_dw))
        pid = int(pid_dw.value)
        if pid <= 4 or pid == os.getpid():
            return "", "", ""
        exe_path = _query_process_image_path(pid)
        if not exe_path:
            return "", "", ""
        return Path(exe_path).name.lower(), exe_path, _read_window_title(hwnd)
    except Exception:
        return "", "", ""


class AppLaunchService(QObject):
    """Observador ligero (0% CPU en reposo) que emite AppLaunchEvent al abrir apps o juegos."""

    app_launched = Signal(object)  # AppLaunchEvent

    def __init__(
        self,
        own_hwnd_provider: Optional[Callable[[], int]] = None,
        parent: Optional[QObject] = None,
    ) -> None:
        super().__init__(parent)
        self._own_hwnd_provider = own_hwnd_provider
        self._enabled = True
        self._suspended = False
        self._stopped = False

        self._hook_show: int = 0
        self._hook_fg: int = 0
        self._win_event_cb = None

        self._seen_pids: set[int] = set()
        self._seen_hwnds: set[int] = set()
        self._cooldown_until: dict[str, float] = {}
        self._seeded = False

    @property
    def is_enabled(self) -> bool:
        return self._enabled

    @property
    def is_suspended(self) -> bool:
        return self._suspended

    def set_enabled(self, enabled: bool) -> None:
        self._enabled = bool(enabled)
        self._sync_hooks()

    def set_suspended(self, suspended: bool) -> None:
        self._suspended = bool(suspended)
        self._sync_hooks()

    def suppress_app(self, app_id: str, duration_sec: float = 25.0) -> None:
        """Silencia temporalmente un app_id (ej. Discord abierto en segundo plano por Ailand)."""
        key = (app_id or "").strip().lower()
        if not key:
            return
        until = time.monotonic() + max(0.0, float(duration_sec))
        self._cooldown_until[key] = max(self._cooldown_until.get(key, -1e9), until)

    def mark_app_launched(self, app_id: str, cooldown_sec: float = _FULL_APP_COOLDOWN_SEC) -> None:
        """Marca un app_id como ya animado para evitar duplicados entre servicios."""
        self.suppress_app(app_id, duration_sec=cooldown_sec)

    def start(self) -> None:
        self._stopped = False
        if not self._seeded:
            self._seeded = True
            self._seen_pids = _snapshot_running_pids()
            self._seen_hwnds = _snapshot_visible_top_hwnds()
        self._sync_hooks()

    def stop(self) -> None:
        self._stopped = True
        self._uninstall_hooks()

    def _sync_hooks(self) -> None:
        want = self._enabled and not self._suspended and not self._stopped
        if want:
            self._install_hooks()
        else:
            self._uninstall_hooks()

    def _get_own_hwnd(self) -> int:
        if self._own_hwnd_provider is None:
            return 0
        try:
            return int(self._own_hwnd_provider() or 0)
        except Exception:
            return 0

    def _install_hooks(self) -> None:
        if self._hook_show or self._hook_fg:
            return
        try:
            u32 = ctypes.windll.user32
            cb_type = ctypes.WINFUNCTYPE(
                None,
                wintypes.HANDLE,
                wintypes.DWORD,
                wintypes.HWND,
                wintypes.LONG,
                wintypes.LONG,
                wintypes.DWORD,
                wintypes.DWORD,
            )

            def _on_event(_hook, ev, hwnd, id_obj, id_child, _tid, _ms) -> None:
                if self._stopped or self._suspended or not self._enabled:
                    return
                if not hwnd or int(id_obj) != _OBJID_WINDOW or int(id_child) != _CHILDID_SELF:
                    return
                hwnd_i = int(hwnd)
                ev_i = int(ev)
                try:
                    QTimer.singleShot(0, self, lambda h=hwnd_i, e=ev_i: self._inspect_hwnd(h, e))
                except RuntimeError:
                    pass

            self._win_event_cb = cb_type(_on_event)
            flags = _WINEVENT_OUTOFCONTEXT | _WINEVENT_SKIPOWNPROCESS
            self._hook_show = int(
                u32.SetWinEventHook(
                    _EVENT_OBJECT_SHOW,
                    _EVENT_OBJECT_SHOW,
                    0,
                    self._win_event_cb,
                    0,
                    0,
                    flags,
                )
                or 0
            )
            self._hook_fg = int(
                u32.SetWinEventHook(
                    _EVENT_SYSTEM_FOREGROUND,
                    _EVENT_SYSTEM_FOREGROUND,
                    0,
                    self._win_event_cb,
                    0,
                    0,
                    flags,
                )
                or 0
            )
        except Exception as exc:
            log.debug("AppLaunchService hooks no disponibles: %s", exc)
            self._uninstall_hooks()

    def _uninstall_hooks(self) -> None:
        for attr in ("_hook_show", "_hook_fg"):
            handle = getattr(self, attr, 0)
            if handle:
                try:
                    ctypes.windll.user32.UnhookWinEvent(wintypes.HANDLE(handle))
                except Exception:
                    pass
                setattr(self, attr, 0)
        self._win_event_cb = None

    def _inspect_hwnd(self, hwnd: int, event_code: int) -> None:
        if self._stopped or self._suspended or not self._enabled or not hwnd:
            return
        if hwnd == self._get_own_hwnd():
            return
        try:
            u32 = ctypes.windll.user32
            if not u32.IsWindow(hwnd) or not u32.IsWindowVisible(hwnd):
                return
            if _is_window_cloaked(hwnd):
                return
            if u32.GetWindow(hwnd, _GW_OWNER):
                return
            ex_style = int(u32.GetWindowLongW(hwnd, _GWL_EXSTYLE))
            if ex_style & _WS_EX_TOOLWINDOW:
                return

            pid_dw = wintypes.DWORD(0)
            u32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid_dw))
            pid = int(pid_dw.value)
            if pid <= 4 or pid == os.getpid():
                return

            exe_path = _query_process_image_path(pid)
            if not exe_path:
                return
            exe_name = Path(exe_path).name.lower()
            title = _read_window_title(hwnd)
            proc_age = _get_process_age_seconds(pid)
            self.process_launch_candidate(
                exe_name=exe_name,
                exe_path=exe_path,
                window_title=title,
                pid=pid,
                hwnd=hwnd,
                is_show_event=(event_code == _EVENT_OBJECT_SHOW),
                proc_age_sec=proc_age,
            )
        except Exception as exc:
            log.debug("AppLaunchService inspect falló: %s", exc)

    def _remember_ids(self, pid: int, hwnd: int) -> None:
        if len(self._seen_pids) > _MAX_TRACKED_IDS:
            self._seen_pids.clear()
        if len(self._seen_hwnds) > _MAX_TRACKED_IDS:
            self._seen_hwnds.clear()
        if pid > 0:
            self._seen_pids.add(pid)
        if hwnd > 0:
            self._seen_hwnds.add(hwnd)

    def process_launch_candidate(
        self,
        exe_name: str,
        exe_path: str = "",
        window_title: str = "",
        pid: int = 0,
        hwnd: int = 0,
        is_show_event: bool = True,
        proc_age_sec: Optional[float] = None,
        now_mono: Optional[float] = None,
    ) -> Optional[AppLaunchEvent]:
        """Evalúa si un candidato corresponde a una apertura real (sin spam de Alt+Tab) y emite señal."""
        if not self._enabled or self._suspended or self._stopped:
            return None

        now = time.monotonic() if now_mono is None else float(now_mono)
        ev = classify_app_launch(exe_name, exe_path=exe_path, window_title=window_title)
        if ev is None:
            self._remember_ids(pid, hwnd)
            return None

        pid_unseen = pid > 0 and pid not in self._seen_pids
        hwnd_unseen = hwnd > 0 and hwnd not in self._seen_hwnds

        if ev.mode == "full":
            fresh_proc = pid_unseen and (proc_age_sec is None or proc_age_sec <= _MAX_FULL_PROC_AGE_SEC)
            single_inst_wake = (
                is_show_event
                and hwnd_unseen
                and ev.app_id in _SINGLE_INSTANCE_WAKE_IDS
            )
            should_fire = fresh_proc or single_inst_wake
            cooldown = _FULL_APP_COOLDOWN_SEC
        else:
            should_fire = pid_unseen and (proc_age_sec is None or proc_age_sec <= _MAX_PULSE_PROC_AGE_SEC)
            cooldown = _PULSE_APP_COOLDOWN_SEC

        self._remember_ids(pid, hwnd)

        if not should_fire:
            return None

        if now < self._cooldown_until.get(ev.app_id, -1e9):
            return None

        self._cooldown_until[ev.app_id] = now + cooldown
        if len(self._cooldown_until) > 128:
            self._cooldown_until = {k: v for k, v in self._cooldown_until.items() if v > now}

        self.app_launched.emit(ev)
        return ev
