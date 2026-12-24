"""Monitor ligero de pantalla completa, juegos pesados e inicio con Windows (puro ctypes + winreg)."""

from __future__ import annotations

import ctypes
import logging
import os
import sys
import winreg
from ctypes import byref, wintypes
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QObject, QTimer, Signal

log = logging.getLogger("ailand.sysmon")

_RUN_REG_PATH = r"Software\Microsoft\Windows\CurrentVersion\Run"
_RUN_VAL_NAME = "Ailand"

# Catálogo ligero de ejecutables de juegos pesados y patrones Unreal/Unity
KNOWN_HEAVY_GAMES: set[str] = {
    "valorant-win64-shipping.exe",
    "valorant.exe",
    "cs2.exe",
    "csgo.exe",
    "league of legends.exe",
    "gta5.exe",
    "gtav.exe",
    "playgtav.exe",
    "rdr2.exe",
    "cyberpunk2077.exe",
    "eldenring.exe",
    "fortniteclient-win64-shipping.exe",
    "overwatch.exe",
    "apex_legends.exe",
    "r5apex.exe",
    "cod.exe",
    "warzone.exe",
    "helldivers2.exe",
    "bg3.exe",
    "bg3_dx11.exe",
    "starfield.exe",
    "witcher3.exe",
    "dota2.exe",
    "pubg.exe",
    "tslgame.exe",
    "rocketleague.exe",
    "minecraft.windows.exe",
    "javaw.exe",
    "genshinimpact.exe",
    "honkaistarrail.exe",
    "zenlesszonezero.exe",
    "palworld-win64-shipping.exe",
    "marvel-win64-shipping.exe",
    "forzahorizon5.exe",
    "f1_24.exe",
    "fc24.exe",
    "fc25.exe",
    "halo.exe",
    "destiny2.exe",
    "rainbowsix.exe",
    "doom.exe",
    "doometernalx64vk.exe",
    "ryujinx.exe",
    "yuzu.exe",
    "suyu.exe",
    "dolphin.exe",
    "rpcs3.exe",
    "pcsx2-qt.exe",
    "cemu.exe",
    "retroarch.exe",
    "ppssppwindows64.exe",
    "playnite.fullscreenapp.exe",
    "warframe.x64.exe",
    "pathofexile.exe",
    "diablo iv.exe",
}

_NON_GAME_FULLSCREEN_EXES: set[str] = {
    "explorer.exe",
    "shellexperiencehost.exe",
    "searchhost.exe",
    "startmenuexperiencehost.exe",
    "lockapp.exe",
    "applicationframehost.exe",
    "mstsc.exe",
    "chrome.exe",
    "msedge.exe",
    "firefox.exe",
    "brave.exe",
    "opera.exe",
    "vivaldi.exe",
    "vlc.exe",
    "mpv.exe",
    "potplayermini64.exe",
    "code.exe",
    "devenv.exe",
    "windowsterminal.exe",
    "cmd.exe",
    "powershell.exe",
    "pwsh.exe",
    "discord.exe",
    "spotify.exe",
    "obs64.exe",
    "ailand.exe",
    "python.exe",
    "pythonw.exe",
    "steam.exe",
    "steamwebhelper.exe",
    "epicgameslauncher.exe",
    "epicwebhelper.exe",
    "playnite.desktopapp.exe",
}

_GAME_PATH_MARKERS: tuple[str, ...] = (
    "steamapps",
    "epic games",
    "riot games",
    "xboxgames",
    "gog galaxy",
    "ubisoft",
    "ea games",
    "battle.net",
    "program files\\games",
    "program files (x86)\\games",
    "playnite",
    "ryujinx",
    "yuzu",
    "suyu",
    "dolphin",
    "rpcs3",
    "pcsx2",
    "cemu",
    "retroarch",
    "ppsspp",
)

_GAME_WINDOW_CLASSES: tuple[str, ...] = (
    "unrealwindow",
    "unitywndclass",
    "sdl_app",
    "glfw",
    "cryengine",
    "grcwindow",
    "rage",
    "rgsc",
)

_SHELL_IGNORE_CLASSES = {"Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd"}
_GWL_STYLE = -16
_WS_CAPTION = 0x00C00000
_EVENT_SYSTEM_FOREGROUND = 0x0003
_WINEVENT_OUTOFCONTEXT = 0x0000


class _MONITORINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("rcMonitor", wintypes.RECT),
        ("rcWork", wintypes.RECT),
        ("dwFlags", wintypes.DWORD),
    ]


def _project_root() -> Path:
    return Path(__file__).resolve().parent.parent.parent


def startup_command() -> str:
    if getattr(sys, "frozen", False):
        return f'"{Path(sys.executable).resolve()}"'
    root = _project_root()
    vbs = root / "Iniciar_Sin_Consola.vbs"
    if vbs.exists():
        return f'wscript.exe "{vbs}"'
    pythonw = Path(sys.executable).with_name("pythonw.exe")
    exe = str(pythonw if pythonw.exists() else sys.executable)
    return f'"{exe}" "{root / "main.py"}"'


def is_startup_enabled() -> bool:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN_REG_PATH, 0, winreg.KEY_READ) as key:
            val, _ = winreg.QueryValueEx(key, _RUN_VAL_NAME)
            return bool(str(val).strip())
    except FileNotFoundError:
        return False
    except Exception:
        return False


def set_startup_enabled(enabled: bool) -> bool:
    try:
        with winreg.CreateKeyEx(
            winreg.HKEY_CURRENT_USER, _RUN_REG_PATH, 0, winreg.KEY_SET_VALUE
        ) as key:
            if enabled:
                winreg.SetValueEx(key, _RUN_VAL_NAME, 0, winreg.REG_SZ, startup_command())
            else:
                try:
                    winreg.DeleteValue(key, _RUN_VAL_NAME)
                except FileNotFoundError:
                    pass
        return True
    except Exception as exc:
        log.warning("No se pudo actualizar inicio con Windows: %s", exc)
        return False


def is_heavy_game_exe(exe_name: str, custom_exes: Optional[set[str]] = None) -> bool:
    low = (exe_name or "").strip().lower()
    if not low or low in _NON_GAME_FULLSCREEN_EXES:
        return False
    if low in KNOWN_HEAVY_GAMES:
        return True
    if custom_exes and low in custom_exes:
        return True
    if low.endswith("-win64-shipping.exe") or low.endswith("-win64-test.exe"):
        return True
    return False


_GAME_LIBRARY_MARKERS: tuple[str, ...] = (
    "\\steamapps\\common\\",
    "\\epic games\\",
    "\\riot games\\",
    "\\xboxgames\\",
    "\\gog galaxy\\games\\",
    "\\ubisoft game launcher\\games\\",
    "\\ea games\\",
)

_NON_GAME_EXE_SUBSTRINGS: tuple[str, ...] = (
    "crash",
    "launcher",
    "updater",
    "redist",
    "vcredist",
    "dxsetup",
    "setup",
    "uninstall",
    "easyanticheat",
    "battleye",
    "vanguard",
    "webhelper",
    "overlay",
    "cef",
)

_PRETTY_GAME_NAMES: dict[str, str] = {
    "cs2.exe": "Counter-Strike 2",
    "csgo.exe": "CS:GO",
    "valorant-win64-shipping.exe": "Valorant",
    "valorant.exe": "Valorant",
    "eldenring.exe": "Elden Ring",
    "cyberpunk2077.exe": "Cyberpunk 2077",
    "gta5.exe": "GTA V",
    "gtav.exe": "GTA V",
    "playgtav.exe": "GTA V",
    "rdr2.exe": "Red Dead Redemption 2",
    "league of legends.exe": "League of Legends",
    "fortniteclient-win64-shipping.exe": "Fortnite",
    "bg3.exe": "Baldur's Gate 3",
    "bg3_dx11.exe": "Baldur's Gate 3",
    "helldivers2.exe": "Helldivers 2",
    "rocketleague.exe": "Rocket League",
    "dota2.exe": "Dota 2",
    "overwatch.exe": "Overwatch 2",
    "genshinimpact.exe": "Genshin Impact",
    "honkaistarrail.exe": "Honkai: Star Rail",
    "zenlesszonezero.exe": "Zenless Zone Zero",
    "minecraft.windows.exe": "Minecraft",
    "forzahorizon5.exe": "Forza Horizon 5",
    "witcher3.exe": "The Witcher 3",
    "starfield.exe": "Starfield",
    "doometernalx64vk.exe": "DOOM Eternal",
    "palworld-win64-shipping.exe": "Palworld",
    "ryujinx.exe": "Ryujinx",
    "yuzu.exe": "Yuzu",
    "dolphin.exe": "Dolphin",
    "rpcs3.exe": "RPCS3",
    "pcsx2-qt.exe": "PCSX2",
}


def is_known_game_path(exe_name: str, exe_path: str) -> bool:
    """Detecta juegos instalados dentro de bibliotecas conocidas (Steam/Epic/Riot/Xbox/GOG)."""
    low_exe = (exe_name or "").strip().lower()
    low_path = (exe_path or "").strip().lower().replace("/", "\\")
    if not low_exe or not low_path or low_exe in _NON_GAME_FULLSCREEN_EXES:
        return False
    if any(bad in low_exe for bad in _NON_GAME_EXE_SUBSTRINGS):
        return False
    return any(marker in low_path for marker in _GAME_LIBRARY_MARKERS)


def prettify_game_name(exe_name: str, exe_path: str = "") -> str:
    """Convierte el nombre de ejecutable o ruta Steam en un título legible."""
    low_exe = (exe_name or "").strip().lower()
    if low_exe in _PRETTY_GAME_NAMES:
        return _PRETTY_GAME_NAMES[low_exe]

    norm_path = (exe_path or "").replace("/", "\\")
    low_path = norm_path.lower()
    marker = "\\steamapps\\common\\"
    idx = low_path.find(marker)
    if idx >= 0:
        rest = norm_path[idx + len(marker) :]
        folder = rest.split("\\", 1)[0].strip()
        if folder:
            return folder

    stem = Path(exe_name or "Juego").stem
    for suffix in ("-Win64-Shipping", "-win64-shipping", "-Win64-Test", "-win64-test"):
        if stem.endswith(suffix):
            stem = stem[: -len(suffix)]
            break
    clean = stem.replace("_", " ").replace("-", " ").strip()
    return clean.title() if clean else "Juego"


def is_borderless_game(
    exe_name: str,
    exe_path: str,
    cls_name: str,
    is_fs: bool,
    has_caption: bool,
    d3d_fs: bool,
    custom_exes: Optional[set[str]] = None,
) -> bool:
    """Determina si la ventana en primer plano es un juego exclusivo, biblioteca o pantalla sin bordes."""
    low_exe = (exe_name or "").strip().lower()
    if low_exe in _NON_GAME_FULLSCREEN_EXES:
        return False
    if is_heavy_game_exe(low_exe, custom_exes):
        return True
    if is_known_game_path(low_exe, exe_path):
        return True
    if d3d_fs:
        return True
    if not is_fs or has_caption:
        return False
    low_path = (exe_path or "").strip().lower()
    low_cls = (cls_name or "").strip().lower()
    if any(marker in low_path for marker in _GAME_PATH_MARKERS):
        return True
    if any(marker in low_cls for marker in _GAME_WINDOW_CLASSES):
        return True
    return False


def is_process_alive(pid: int) -> bool:
    """Devuelve True si el proceso con ese PID sigue ejecutándose (STILL_ACTIVE=259)."""
    if not pid or int(pid) <= 0:
        return False
    k32 = ctypes.windll.kernel32
    h_proc = k32.OpenProcess(0x1000, False, int(pid))
    if not h_proc:
        return False
    try:
        code = wintypes.DWORD(0)
        if k32.GetExitCodeProcess(h_proc, byref(code)):
            return int(code.value) == 259
        return False
    finally:
        k32.CloseHandle(h_proc)


@dataclass(frozen=True)
class ForegroundSnapshot:
    """Instantánea unificada de la ventana activa compartida entre SystemMonitor y ContextService."""

    hwnd: int = 0
    exe_name: str = ""
    exe_path: str = ""
    window_title: str = ""
    cls_lower: str = ""
    is_fs: bool = False
    has_caption: bool = True
    d3d_fs: bool = False
    pid: int = 0
    is_own: bool = False


def _read_window_title(u32, hwnd: int) -> str:
    try:
        title_len = int(u32.GetWindowTextLengthW(hwnd) or 0)
        if 0 < title_len < 512:
            t_buf = ctypes.create_unicode_buffer(title_len + 1)
            u32.GetWindowTextW(hwnd, t_buf, title_len + 1)
            return t_buf.value or ""
    except Exception:
        pass
    return ""


def sample_foreground_snapshot(own_hwnd: int, *, include_title: bool = True) -> ForegroundSnapshot:
    """Consulta única de ventana activa (exe, ruta, título opcional, clase, PID, fullscreen y D3D)."""
    u32 = ctypes.windll.user32
    d3d_fs = False
    try:
        notif_state = wintypes.DWORD(0)
        if ctypes.windll.shell32.SHQueryUserNotificationState(byref(notif_state)) == 0:
            d3d_fs = int(notif_state.value) == 3
    except Exception:
        pass

    hwnd = int(u32.GetForegroundWindow() or 0)
    if not hwnd or hwnd == own_hwnd:
        return ForegroundSnapshot(
            hwnd=hwnd,
            d3d_fs=d3d_fs,
            is_own=(hwnd == own_hwnd and hwnd != 0),
        )

    pid = wintypes.DWORD(0)
    u32.GetWindowThreadProcessId(hwnd, byref(pid))
    pid_val = int(pid.value or 0)
    if pid_val and pid_val == os.getpid():
        return ForegroundSnapshot(hwnd=hwnd, d3d_fs=d3d_fs, pid=pid_val, is_own=True)

    cls_buf = ctypes.create_unicode_buffer(128)
    u32.GetClassNameW(hwnd, cls_buf, 128)
    cls_val = cls_buf.value or ""
    if cls_val in _SHELL_IGNORE_CLASSES:
        return ForegroundSnapshot(
            hwnd=hwnd,
            cls_lower=cls_val.lower(),
            d3d_fs=d3d_fs,
            pid=pid_val,
        )

    exe_name = ""
    exe_path = ""
    if pid_val:
        h_proc = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid_val)
        if h_proc:
            try:
                sz = wintypes.DWORD(512)
                buf = ctypes.create_unicode_buffer(512)
                if ctypes.windll.kernel32.QueryFullProcessImageNameW(h_proc, 0, buf, byref(sz)):
                    exe_path = buf.value.lower()
                    exe_name = Path(buf.value).name.lower()
            finally:
                ctypes.windll.kernel32.CloseHandle(h_proc)

    window_title = _read_window_title(u32, hwnd) if include_title else ""

    has_caption = True
    try:
        style = int(u32.GetWindowLongW(hwnd, _GWL_STYLE))
        has_caption = bool(style & _WS_CAPTION)
    except Exception:
        pass

    is_fs = False
    try:
        if not u32.IsIconic(hwnd):
            w_rect = wintypes.RECT()
            if u32.GetWindowRect(hwnd, byref(w_rect)):
                mon = u32.MonitorFromWindow(hwnd, 2)  # MONITOR_DEFAULTTONEAREST
                if mon:
                    mi = _MONITORINFO()
                    mi.cbSize = ctypes.sizeof(_MONITORINFO)
                    if u32.GetMonitorInfoW(mon, byref(mi)):
                        mw = max(1, mi.rcMonitor.right - mi.rcMonitor.left)
                        mh = max(1, mi.rcMonitor.bottom - mi.rcMonitor.top)
                        ww = w_rect.right - w_rect.left
                        wh = w_rect.bottom - w_rect.top
                        if (
                            w_rect.left <= mi.rcMonitor.left + 4
                            and w_rect.top <= mi.rcMonitor.top + 4
                            and ww >= mw - 6
                            and wh >= mh - 6
                        ):
                            is_fs = True
    except Exception:
        pass

    return ForegroundSnapshot(
        hwnd=hwnd,
        exe_name=exe_name,
        exe_path=exe_path,
        window_title=window_title,
        cls_lower=cls_val.lower(),
        is_fs=is_fs,
        has_caption=has_caption,
        d3d_fs=d3d_fs,
        pid=pid_val,
        is_own=False,
    )


def _foreground_info(own_hwnd: int) -> tuple[str, str, str, bool, bool, bool, int, bool]:
    """Devuelve (exe_name, exe_path, cls_lower, is_fs, has_caption, d3d_fs, pid, is_own)."""
    snap = sample_foreground_snapshot(own_hwnd, include_title=False)
    return (
        snap.exe_name,
        snap.exe_path,
        snap.cls_lower,
        snap.is_fs,
        snap.has_caption,
        snap.d3d_fs,
        snap.pid,
        snap.is_own,
    )


def _foreground_exe_and_fullscreen(own_hwnd: int) -> tuple[str, str, str, bool, bool, bool]:
    """Wrapper retrocompatible de 6 elementos: (exe, path, cls_lower, is_fs, has_caption, d3d_fs)."""
    exe, exe_path, cls_low, is_fs, has_caption, d3d_fs, _pid, _is_own = _foreground_info(own_hwnd)
    return exe, exe_path, cls_low, is_fs, has_caption, d3d_fs


class SystemMonitorService(QObject):
    """Detecta aplicaciones en pantalla completa, juegos D3D y juegos sin bordes con impacto ~0."""

    fullscreen_changed = Signal(bool)
    heavy_game_changed = Signal(bool, str)
    game_process_exited = Signal(str, int)
    foreground_changed = Signal(object)  # ForegroundSnapshot

    def __init__(self, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self._own_hwnd: int = 0
        self._watch_fullscreen: bool = True
        self._watch_games: bool = True
        self._emit_foreground_snapshots: bool = False
        self._last_fg_snapshot: Optional[ForegroundSnapshot] = None
        self._last_emitted_fg_key: tuple[int, str, str] = (0, "", "")
        self._custom_games: set[str] = set()
        self._is_fullscreen: bool = False
        self._active_game: str = ""
        self._active_game_path: str = ""
        self._active_game_pid: int = 0
        self._tracked_game_exe: str = ""
        self._tracked_game_pid: int = 0
        self._win_event_hook: int = 0
        self._win_event_cb = None
        self._stopped: bool = False

        self._timer = QTimer(self)
        self._timer.setInterval(1000)
        self._timer.timeout.connect(self._poll)

    @property
    def last_foreground_snapshot(self) -> Optional[ForegroundSnapshot]:
        return self._last_fg_snapshot

    def set_foreground_consumer_active(self, active: bool) -> None:
        """Activa/desactiva emisión de ForegroundSnapshot compartidos para ContextService."""
        want = bool(active)
        if want == self._emit_foreground_snapshots:
            return
        self._emit_foreground_snapshots = want
        if want:
            if not self._stopped:
                self._install_foreground_hook()
        else:
            self._last_emitted_fg_key = (0, "", "")
            if not (self._watch_fullscreen or self._watch_games):
                self._timer.stop()
                self._uninstall_foreground_hook()

    def sample_foreground_now(self, include_title: bool = True) -> ForegroundSnapshot:
        """Lee un ForegroundSnapshot fresco y actualiza la última instantánea compartida."""
        snap = sample_foreground_snapshot(self._own_hwnd, include_title=include_title)
        self._last_fg_snapshot = snap
        return snap

    @property
    def active_game_path(self) -> str:
        return self._active_game_path

    @property
    def active_game_pid(self) -> int:
        return self._active_game_pid

    def is_active_game_process_alive(self, pid: int = 0) -> bool:
        target = int(pid or self._active_game_pid or self._tracked_game_pid or 0)
        return is_process_alive(target) if target > 0 else False

    def _install_foreground_hook(self) -> None:
        if self._win_event_hook:
            return
        try:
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

            def _on_fg(_hook, _ev, _hwnd, _id_obj, _id_child, _tid, _ms) -> None:
                if self._stopped or not self._win_event_hook:
                    return
                try:
                    QTimer.singleShot(0, self, self._poll)
                except RuntimeError:
                    pass

            self._win_event_cb = cb_type(_on_fg)
            hook = ctypes.windll.user32.SetWinEventHook(
                _EVENT_SYSTEM_FOREGROUND,
                _EVENT_SYSTEM_FOREGROUND,
                0,
                self._win_event_cb,
                0,
                0,
                _WINEVENT_OUTOFCONTEXT,
            )
            self._win_event_hook = int(hook or 0)
        except Exception as exc:
            log.debug("SetWinEventHook no disponible: %s", exc)
            self._win_event_hook = 0
            self._win_event_cb = None

    def _uninstall_foreground_hook(self) -> None:
        if self._win_event_hook:
            try:
                ctypes.windll.user32.UnhookWinEvent(wintypes.HANDLE(self._win_event_hook))
            except Exception:
                pass
            self._win_event_hook = 0
            self._win_event_cb = None

    def configure(
        self,
        own_hwnd: int,
        watch_fullscreen: bool,
        watch_games: bool,
        custom_games: Optional[list[str]] = None,
    ) -> None:
        self._own_hwnd = int(own_hwnd)
        self._watch_fullscreen = bool(watch_fullscreen)
        self._watch_games = bool(watch_games)
        if custom_games is not None:
            self._custom_games = {g.strip().lower() for g in custom_games if g.strip()}
        if self._watch_fullscreen or self._watch_games:
            self._stopped = False
            self._install_foreground_hook()
            if not self._timer.isActive():
                self._timer.start()
        else:
            self._timer.stop()
            if not self._emit_foreground_snapshots:
                self._uninstall_foreground_hook()
            if self._is_fullscreen:
                self._is_fullscreen = False
                self.fullscreen_changed.emit(False)
            if self._active_game:
                self._active_game = ""
                self._active_game_path = ""
                self._active_game_pid = 0
                self._tracked_game_exe = ""
                self._tracked_game_pid = 0
                self.heavy_game_changed.emit(False, "")

    def stop(self) -> None:
        self._stopped = True
        self._timer.stop()
        self._uninstall_foreground_hook()

    def _check_tracked_game_exit(self) -> None:
        if self._tracked_game_pid > 0 and not is_process_alive(self._tracked_game_pid):
            dead_exe = self._tracked_game_exe
            dead_pid = self._tracked_game_pid
            self._tracked_game_exe = ""
            self._tracked_game_pid = 0
            if self._active_game_pid == dead_pid:
                self._active_game_pid = 0
            self.game_process_exited.emit(dead_exe, dead_pid)

    def _poll(self) -> None:
        if self._stopped or not (
            self._watch_fullscreen or self._watch_games or self._emit_foreground_snapshots
        ):
            return

        # Primero verificar si un juego previamente rastreado cerró realmente
        if self._watch_games and self._tracked_game_pid > 0:
            self._check_tracked_game_exit()

        snap = sample_foreground_snapshot(
            self._own_hwnd,
            include_title=self._emit_foreground_snapshots,
        )
        self._last_fg_snapshot = snap
        exe = snap.exe_name
        exe_path = snap.exe_path
        cls_low = snap.cls_lower
        is_fs = snap.is_fs
        has_caption = snap.has_caption
        d3d_fs = snap.d3d_fs
        pid_val = snap.pid
        is_own = snap.is_own
        # No emitir falso heavy_game_changed(False) ni perder fullscreen al hacer clic en nuestra propia isla
        if is_own:
            return

        if self._emit_foreground_snapshots and exe:
            fg_key = (snap.hwnd, exe, snap.window_title)
            if fg_key != self._last_emitted_fg_key:
                self._last_emitted_fg_key = fg_key
                self.foreground_changed.emit(snap)

        if self._watch_games:
            is_game = is_borderless_game(
                exe_name=exe,
                exe_path=exe_path,
                cls_name=cls_low,
                is_fs=is_fs,
                has_caption=has_caption,
                d3d_fs=d3d_fs,
                custom_exes=self._custom_games,
            )
            new_game = (exe or "Juego Fullscreen") if is_game else ""
            if bool(new_game) != bool(self._active_game):
                self._active_game = new_game
                self._active_game_path = exe_path if new_game else ""
                self._active_game_pid = pid_val if new_game else 0
                if new_game and pid_val > 0:
                    self._tracked_game_exe = new_game.lower()
                    self._tracked_game_pid = pid_val
                self.heavy_game_changed.emit(bool(new_game), new_game)
            elif new_game:
                if exe_path:
                    self._active_game_path = exe_path
                if pid_val > 0:
                    self._active_game_pid = pid_val
                    self._tracked_game_exe = new_game.lower()
                    self._tracked_game_pid = pid_val
        else:
            is_game = False

        if self._watch_fullscreen and not is_game:
            if is_fs != self._is_fullscreen:
                self._is_fullscreen = is_fs
                self.fullscreen_changed.emit(is_fs)
        elif self._is_fullscreen and (is_game or not is_fs):
            self._is_fullscreen = False
            self.fullscreen_changed.emit(False)
