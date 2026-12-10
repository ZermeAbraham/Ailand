"""Monitor ligero de pantalla completa, juegos pesados e inicio con Windows (puro ctypes + winreg)."""

from __future__ import annotations

import ctypes
import logging
import sys
import winreg
from ctypes import byref, wintypes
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
}

_SHELL_IGNORE_CLASSES = {"Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd"}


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
    if not low:
        return False
    if low in KNOWN_HEAVY_GAMES:
        return True
    if custom_exes and low in custom_exes:
        return True
    if low.endswith("-win64-shipping.exe") or low.endswith("-win64-test.exe"):
        return True
    return False


def _foreground_exe_and_fullscreen(own_hwnd: int) -> tuple[str, bool, bool]:
    """Devuelve (exe_name_lower, is_fullscreen_window, is_d3d_exclusive)."""
    u32 = ctypes.windll.user32
    d3d_fs = False
    try:
        notif_state = wintypes.DWORD(0)
        if ctypes.windll.shell32.SHQueryUserNotificationState(byref(notif_state)) == 0:
            # 3 = QUNS_RUNNING_D3D_FULL_SCREEN
            d3d_fs = int(notif_state.value) == 3
    except Exception:
        pass

    hwnd = int(u32.GetForegroundWindow() or 0)
    if not hwnd or hwnd == own_hwnd:
        return "", False, d3d_fs

    cls_buf = ctypes.create_unicode_buffer(128)
    u32.GetClassNameW(hwnd, cls_buf, 128)
    if cls_buf.value in _SHELL_IGNORE_CLASSES:
        return "", False, d3d_fs

    exe_name = ""
    pid = wintypes.DWORD(0)
    u32.GetWindowThreadProcessId(hwnd, byref(pid))
    if pid.value:
        h_proc = ctypes.windll.kernel32.OpenProcess(0x1000, False, int(pid.value))
        if h_proc:
            try:
                sz = wintypes.DWORD(512)
                buf = ctypes.create_unicode_buffer(512)
                if ctypes.windll.kernel32.QueryFullProcessImageNameW(h_proc, 0, buf, byref(sz)):
                    exe_name = Path(buf.value).name.lower()
            finally:
                ctypes.windll.kernel32.CloseHandle(h_proc)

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
                            w_rect.left <= mi.rcMonitor.left + 2
                            and w_rect.top <= mi.rcMonitor.top + 2
                            and ww >= mw - 4
                            and wh >= mh - 4
                        ):
                            is_fs = True
    except Exception:
        pass

    return exe_name, is_fs, d3d_fs


class SystemMonitorService(QObject):
    """Detecta aplicaciones en pantalla completa y juegos pesados con impacto ~0."""

    fullscreen_changed = Signal(bool)
    heavy_game_changed = Signal(bool, str)

    def __init__(self, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self._own_hwnd: int = 0
        self._watch_fullscreen: bool = True
        self._watch_games: bool = True
        self._custom_games: set[str] = set()
        self._is_fullscreen: bool = False
        self._active_game: str = ""

        self._timer = QTimer(self)
        self._timer.setInterval(2500)
        self._timer.timeout.connect(self._poll)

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
            if not self._timer.isActive():
                self._timer.start()
        else:
            self._timer.stop()
            if self._is_fullscreen:
                self._is_fullscreen = False
                self.fullscreen_changed.emit(False)
            if self._active_game:
                self._active_game = ""
                self.heavy_game_changed.emit(False, "")

    def stop(self) -> None:
        self._timer.stop()

    def _poll(self) -> None:
        exe, is_fs, d3d_fs = _foreground_exe_and_fullscreen(self._own_hwnd)

        if self._watch_games:
            is_game = bool(d3d_fs or (exe and is_heavy_game_exe(exe, self._custom_games)))
            new_game = (exe or "Juego D3D") if is_game else ""
            if bool(new_game) != bool(self._active_game):
                self._active_game = new_game
                self.heavy_game_changed.emit(bool(new_game), new_game)
        else:
            is_game = False

        if self._watch_fullscreen and not is_game:
            if is_fs != self._is_fullscreen:
                self._is_fullscreen = is_fs
                self.fullscreen_changed.emit(is_fs)
        elif self._is_fullscreen and not is_fs:
            self._is_fullscreen = False
            self.fullscreen_changed.emit(False)
