"""Utilidades Win32 en ctypes puro (64-bit safe) para enfocar apps por AUMID, cerrar procesos y lanzar Playnite."""

from __future__ import annotations

import ctypes
import logging
import os
import re
import subprocess
from ctypes import wintypes
from pathlib import Path
from typing import Optional

log = logging.getLogger("ailand.win32_windows")

_PROCESS_TERMINATE = 0x0001
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_TH32CS_SNAPPROCESS = 0x00000002
_INVALID_HANDLE_VALUE = wintypes.HANDLE(-1).value
_GW_OWNER = 4
_GWL_EXSTYLE = -20
_WS_EX_TOOLWINDOW = 0x00000080
_SW_SHOW = 5
_SW_RESTORE = 9
_WM_CLOSE = 0x0010
_DWMWA_CLOAKED = 14

_CRITICAL_PROCESS_NAMES: frozenset[str] = frozenset(
    {
        "system",
        "registry",
        "smss.exe",
        "csrss.exe",
        "wininit.exe",
        "services.exe",
        "lsass.exe",
        "winlogon.exe",
        "fontdrvhost.exe",
        "dwm.exe",
        "svchost.exe",
        "explorer.exe",
        "sihost.exe",
        "taskhostw.exe",
        "ctfmon.exe",
        "searchhost.exe",
        "startmenuexperiencehost.exe",
        "shellexperiencehost.exe",
        "runtimebroker.exe",
        "audiodg.exe",
        "nvcontainer.exe",
        "amdrsserv.exe",
        "radeonsoftware.exe",
        "ailand.exe",
    }
)

_ALIAS_TO_EXES: dict[str, tuple[str, ...]] = {
    "spotify": ("spotify.exe",),
    "spotifymusic": ("spotify.exe",),
    "msedge": ("msedge.exe",),
    "edge": ("msedge.exe",),
    "chrome": ("chrome.exe",),
    "firefox": ("firefox.exe",),
    "brave": ("brave.exe",),
    "opera": ("opera.exe", "opera_gx.exe"),
    "vlc": ("vlc.exe",),
    "applemusic": ("applemusic.exe",),
    "itunes": ("itunes.exe", "applemusic.exe"),
    "tidal": ("tidal.exe",),
    "zunemusic": ("microsoft.media.player.exe", "music.ui.exe"),
    "mediaplayer": ("microsoft.media.player.exe", "music.ui.exe"),
    "foobar2000": ("foobar2000.exe",),
    "musicbee": ("musicbee.exe",),
    "aimp": ("aimp.exe",),
    "winamp": ("winamp.exe",),
    "playnite": ("playnite.desktopapp.exe", "playnite.fullscreenapp.exe"),
}

_user32 = ctypes.WinDLL("user32", use_last_error=True)
_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
try:
    _dwmapi = ctypes.WinDLL("dwmapi", use_last_error=True)
except OSError:
    _dwmapi = None

_WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

_user32.EnumWindows.argtypes = [_WNDENUMPROC, wintypes.LPARAM]
_user32.EnumWindows.restype = wintypes.BOOL
_user32.EnumChildWindows.argtypes = [wintypes.HWND, _WNDENUMPROC, wintypes.LPARAM]
_user32.EnumChildWindows.restype = wintypes.BOOL
_user32.IsWindowVisible.argtypes = [wintypes.HWND]
_user32.IsWindowVisible.restype = wintypes.BOOL
_user32.IsWindow.argtypes = [wintypes.HWND]
_user32.IsWindow.restype = wintypes.BOOL
_user32.IsZoomed.argtypes = [wintypes.HWND]
_user32.IsZoomed.restype = wintypes.BOOL
_user32.GetWindow.argtypes = [wintypes.HWND, wintypes.UINT]
_user32.GetWindow.restype = wintypes.HWND
_user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
_user32.GetWindowLongW.restype = ctypes.c_long
_user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
_user32.GetWindowThreadProcessId.restype = wintypes.DWORD
_user32.GetForegroundWindow.argtypes = []
_user32.GetForegroundWindow.restype = wintypes.HWND
_user32.AttachThreadInput.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.BOOL]
_user32.AttachThreadInput.restype = wintypes.BOOL
_user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
_user32.ShowWindow.restype = wintypes.BOOL
_user32.BringWindowToTop.argtypes = [wintypes.HWND]
_user32.BringWindowToTop.restype = wintypes.BOOL
_user32.SetForegroundWindow.argtypes = [wintypes.HWND]
_user32.SetForegroundWindow.restype = wintypes.BOOL
_user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
_user32.PostMessageW.restype = wintypes.BOOL

_kernel32.GetCurrentThreadId.argtypes = []
_kernel32.GetCurrentThreadId.restype = wintypes.DWORD
_kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
_kernel32.OpenProcess.restype = wintypes.HANDLE
_kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
_kernel32.CloseHandle.restype = wintypes.BOOL
_kernel32.QueryFullProcessImageNameW.argtypes = [
    wintypes.HANDLE,
    wintypes.DWORD,
    wintypes.LPWSTR,
    ctypes.POINTER(wintypes.DWORD),
]
_kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
_kernel32.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
_kernel32.TerminateProcess.restype = wintypes.BOOL
_kernel32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
_kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE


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


_kernel32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_PROCESSENTRY32W)]
_kernel32.Process32FirstW.restype = wintypes.BOOL
_kernel32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_PROCESSENTRY32W)]
_kernel32.Process32NextW.restype = wintypes.BOOL

if _dwmapi is not None:
    _dwmapi.DwmGetWindowAttribute.argtypes = [
        wintypes.HWND,
        wintypes.DWORD,
        ctypes.c_void_p,
        wintypes.DWORD,
    ]
    _dwmapi.DwmGetWindowAttribute.restype = ctypes.c_long


def _query_process_image_path(pid: int) -> str:
    if pid <= 0:
        return ""
    h_proc = _kernel32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
    if not h_proc:
        return ""
    try:
        size = wintypes.DWORD(512)
        buf = ctypes.create_unicode_buffer(512)
        if _kernel32.QueryFullProcessImageNameW(h_proc, 0, buf, ctypes.byref(size)):
            return buf.value
        return ""
    finally:
        _kernel32.CloseHandle(h_proc)


def _is_window_cloaked(hwnd: int) -> bool:
    if _dwmapi is None:
        return False
    cloaked = wintypes.DWORD(0)
    res = _dwmapi.DwmGetWindowAttribute(
        hwnd,
        _DWMWA_CLOAKED,
        ctypes.byref(cloaked),
        ctypes.sizeof(cloaked),
    )
    return res == 0 and int(cloaked.value) != 0


def _resolve_match_tokens(source_aumid: str, fallback_app_name: str = "") -> tuple[set[str], set[str]]:
    """Extrae ejecutables exactos y subcadenas de coincidencia a partir de un AUMID cacheado."""
    exes: set[str] = set()
    tokens: set[str] = set()

    raw = (source_aumid or "").strip()
    if raw:
        low_raw = raw.lower()
        base = low_raw.split("!", 1)[0].strip()
        if base.endswith(".exe"):
            exes.add(Path(base).name.lower())
            base_stem = Path(base).stem.lower()
            if len(base_stem) >= 3:
                tokens.add(base_stem)
        else:
            no_hash = re.sub(r"_[a-z0-9]{8,}$", "", base, flags=re.IGNORECASE)
            if len(no_hash) >= 3:
                tokens.add(no_hash)
            for seg in no_hash.split("."):
                clean = re.sub(r"[^a-z0-9]", "", seg.lower())
                if len(clean) >= 3:
                    tokens.add(clean)
                for alias, mapped_exes in _ALIAS_TO_EXES.items():
                    if alias in clean:
                        exes.update(mapped_exes)
                        tokens.add(alias)
        if "!" in low_raw:
            app_tail = re.sub(r"[^a-z0-9]", "", low_raw.split("!", 1)[1])
            if len(app_tail) >= 3 and app_tail != "app":
                tokens.add(app_tail)
                for alias, mapped_exes in _ALIAS_TO_EXES.items():
                    if alias in app_tail:
                        exes.update(mapped_exes)

    fb = (fallback_app_name or "").strip().lower()
    if fb:
        fb_clean = re.sub(r"[^a-z0-9]", "", fb)
        if len(fb_clean) >= 3:
            tokens.add(fb_clean)
        for alias, mapped_exes in _ALIAS_TO_EXES.items():
            if alias in fb_clean:
                exes.update(mapped_exes)
                tokens.add(alias)

    return exes, tokens


def _path_matches_target(img_path: str, exes: set[str], tokens: set[str]) -> int:
    if not img_path:
        return 0
    low_path = img_path.lower()
    exe_name = Path(low_path).name
    if exe_name in exes:
        return 100
    stem = Path(exe_name).stem
    for tok in tokens:
        if tok == stem:
            return 85
        if tok in exe_name or tok in low_path:
            return 60
    return 0


def _find_uwp_child_match(parent_hwnd: int, own_pid: int, exes: set[str], tokens: set[str]) -> int:
    best_score = 0

    @_WNDENUMPROC
    def _child_cb(child_hwnd, _lparam):
        nonlocal best_score
        pid_dw = wintypes.DWORD(0)
        _user32.GetWindowThreadProcessId(child_hwnd, ctypes.byref(pid_dw))
        cpid = int(pid_dw.value)
        if cpid <= 4 or cpid == own_pid:
            return True
        img = _query_process_image_path(cpid)
        score = _path_matches_target(img, exes, tokens)
        if score > best_score:
            best_score = score
            if best_score >= 100:
                return False
        return True

    _user32.EnumChildWindows(parent_hwnd, _child_cb, 0)
    return best_score


def _bring_hwnd_to_front(target_hwnd: int) -> bool:
    if not target_hwnd or not _user32.IsWindow(target_hwnd):
        return False

    cur_tid = int(_kernel32.GetCurrentThreadId())
    target_tid = int(_user32.GetWindowThreadProcessId(target_hwnd, None))
    fg_hwnd = int(_user32.GetForegroundWindow() or 0)
    fg_tid = int(_user32.GetWindowThreadProcessId(fg_hwnd, None)) if fg_hwnd else 0

    attached_fg = False
    attached_target = False
    try:
        if fg_tid and fg_tid != cur_tid:
            attached_fg = bool(_user32.AttachThreadInput(cur_tid, fg_tid, True))
        if target_tid and target_tid != cur_tid and target_tid != fg_tid:
            attached_target = bool(_user32.AttachThreadInput(cur_tid, target_tid, True))

        show_cmd = _SW_SHOW if _user32.IsZoomed(target_hwnd) else _SW_RESTORE
        _user32.ShowWindow(target_hwnd, show_cmd)
        _user32.BringWindowToTop(target_hwnd)
        ok = bool(_user32.SetForegroundWindow(target_hwnd))
        return ok or int(_user32.GetForegroundWindow() or 0) == target_hwnd
    finally:
        if attached_target:
            _user32.AttachThreadInput(cur_tid, target_tid, False)
        if attached_fg:
            _user32.AttachThreadInput(cur_tid, fg_tid, False)


def focus_app_by_aumid(source_aumid: str, fallback_app_name: str = "") -> bool:
    """Localiza la ventana visible de la app SMTC cacheada vía ctypes y la trae al frente."""
    exes, tokens = _resolve_match_tokens(source_aumid, fallback_app_name)
    if not exes and not tokens:
        return False

    own_pid = os.getpid()
    candidates: list[tuple[int, int]] = []

    @_WNDENUMPROC
    def _enum_cb(hwnd, _lparam):
        if not _user32.IsWindowVisible(hwnd) or _is_window_cloaked(hwnd):
            return True
        pid_dw = wintypes.DWORD(0)
        _user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid_dw))
        pid = int(pid_dw.value)
        if pid <= 4 or pid == own_pid:
            return True

        img_path = _query_process_image_path(pid)
        if not img_path:
            return True
        exe_name = Path(img_path).name.lower()
        score = _path_matches_target(img_path, exes, tokens)
        if score == 0 and exe_name == "applicationframehost.exe":
            score = _find_uwp_child_match(hwnd, own_pid, exes, tokens)
        if score <= 0:
            return True

        owner = int(_user32.GetWindow(hwnd, _GW_OWNER) or 0)
        ex_style = int(_user32.GetWindowLongW(hwnd, _GWL_EXSTYLE))
        is_tool = bool(ex_style & _WS_EX_TOOLWINDOW)
        if owner == 0:
            score += 20
        if not is_tool:
            score += 10
        candidates.append((score, int(hwnd)))
        return True

    _user32.EnumWindows(_enum_cb, 0)
    if not candidates:
        return False

    candidates.sort(key=lambda item: item[0], reverse=True)
    return _bring_hwnd_to_front(candidates[0][1])


def close_process_cleanly(pid: int, expected_exe_name: str = "") -> tuple[bool, str]:
    """Cierra limpiamente un proceso de fondo (WM_CLOSE en ventanas o TerminateProcess si es headless)."""
    if pid <= 4 or pid == os.getpid():
        return False, "Proceso protegido del sistema."

    img_path = _query_process_image_path(pid)
    if not img_path:
        return False, "El proceso ya finalizó o no es accesible."

    actual_exe = Path(img_path).name.lower()
    if actual_exe in _CRITICAL_PROCESS_NAMES:
        return False, f"Proceso crítico protegido ({actual_exe})."

    if expected_exe_name and actual_exe != expected_exe_name.strip().lower():
        return False, f"El PID {pid} ahora pertenece a {actual_exe}."

    hwnds: list[int] = []

    @_WNDENUMPROC
    def _enum_cb(hwnd, _lparam):
        pid_dw = wintypes.DWORD(0)
        _user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid_dw))
        if int(pid_dw.value) == pid and _user32.IsWindow(hwnd):
            hwnds.append(int(hwnd))
        return True

    _user32.EnumWindows(_enum_cb, 0)
    closed_any = False
    for hwnd in hwnds:
        if _user32.PostMessageW(hwnd, _WM_CLOSE, 0, 0):
            closed_any = True

    if closed_any:
        return True, f"Solicitud de cierre enviada a {actual_exe}."

    h_proc = _kernel32.OpenProcess(_PROCESS_TERMINATE, False, int(pid))
    if not h_proc:
        return False, f"Sin permisos para cerrar {actual_exe}."
    try:
        if _kernel32.TerminateProcess(h_proc, 0):
            return True, f"{actual_exe} cerrado correctamente."
        return False, f"No se pudo terminar {actual_exe}."
    finally:
        _kernel32.CloseHandle(h_proc)


def find_playnite_executable(hint_path: str = "") -> Optional[Path]:
    """Localiza el ejecutable instalado de Playnite sin usar librerías externas."""
    candidates: list[Path] = []
    if hint_path:
        candidates.append(Path(hint_path))
    local_app = Path(os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData" / "Local")))
    prog_files = Path(os.environ.get("PROGRAMFILES", r"C:\Program Files"))
    prog_x86 = Path(os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)"))
    for base in (local_app / "Playnite", prog_files / "Playnite", prog_x86 / "Playnite"):
        candidates.append(base / "Playnite.DesktopApp.exe")
        candidates.append(base / "Playnite.FullscreenApp.exe")

    for cand in candidates:
        try:
            if cand.exists() and cand.is_file():
                return cand
        except OSError:
            continue
    return None


def launch_or_focus_playnite(hint_path: str = "") -> tuple[bool, str]:
    """Trae Playnite al frente si ya está abierto o lo inicia si está instalado."""
    if focus_app_by_aumid("Playnite", "Playnite"):
        return True, "Playnite enfocado."

    exe = find_playnite_executable(hint_path)
    if exe is None:
        return False, "No se encontró Playnite instalado."

    try:
        subprocess.Popen(
            [str(exe)],
            cwd=str(exe.parent),
            close_fds=True,
            creationflags=subprocess.CREATE_NEW_PROCESS_GROUP,
        )
        return True, "Abriendo Playnite..."
    except Exception as exc:
        log.warning("No se pudo iniciar Playnite (%s): %s", exe, exc)
        return False, "Error al iniciar Playnite."


def _find_pids_for_exe(exe_name: str) -> list[int]:
    target = (exe_name or "").strip().lower()
    if not target or target in _CRITICAL_PROCESS_NAMES:
        return []
    snap = _kernel32.CreateToolhelp32Snapshot(_TH32CS_SNAPPROCESS, 0)
    if not snap or snap == _INVALID_HANDLE_VALUE:
        return []
    pids: list[int] = []
    try:
        entry = _PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(_PROCESSENTRY32W)
        if not _kernel32.Process32FirstW(snap, ctypes.byref(entry)):
            return pids
        while True:
            if entry.szExeFile.lower() == target and entry.th32ProcessID > 4:
                pids.append(int(entry.th32ProcessID))
            if not _kernel32.Process32NextW(snap, ctypes.byref(entry)):
                break
    finally:
        _kernel32.CloseHandle(snap)
    return pids


def close_windows_for_exe(exe_name: str) -> int:
    """Cierra ventanas visibles de un ejecutable con WM_CLOSE sin matar el proceso base."""
    target = (exe_name or "").strip().lower()
    if not target:
        return 0
    pids = set(_find_pids_for_exe(target))
    if not pids:
        return 0

    closed = 0

    @_WNDENUMPROC
    def _enum_cb(hwnd, _lparam):
        nonlocal closed
        if not _user32.IsWindowVisible(hwnd):
            return True
        pid_dw = wintypes.DWORD(0)
        _user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid_dw))
        if int(pid_dw.value) in pids and _user32.PostMessageW(hwnd, _WM_CLOSE, 0, 0):
            closed += 1
        return True

    _user32.EnumWindows(_enum_cb, 0)
    return closed


def terminate_exe_cleanly(exe_name: str) -> int:
    """Cierra ventanas y finaliza procesos no críticos por nombre de ejecutable."""
    target = (exe_name or "").strip().lower()
    if not target or target in _CRITICAL_PROCESS_NAMES:
        return 0
    pids = _find_pids_for_exe(target)
    if not pids:
        return 0

    pid_set = set(pids)

    @_WNDENUMPROC
    def _enum_cb(hwnd, _lparam):
        pid_dw = wintypes.DWORD(0)
        _user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid_dw))
        if int(pid_dw.value) in pid_set and _user32.IsWindow(hwnd):
            _user32.PostMessageW(hwnd, _WM_CLOSE, 0, 0)
        return True

    _user32.EnumWindows(_enum_cb, 0)
    closed = 0
    for pid in pids:
        if pid == os.getpid():
            continue
        h_proc = _kernel32.OpenProcess(_PROCESS_TERMINATE, False, int(pid))
        if not h_proc:
            continue
        try:
            if _kernel32.TerminateProcess(h_proc, 0):
                closed += 1
        finally:
            _kernel32.CloseHandle(h_proc)
    return closed


def close_launchers_for_game(game_exe: str, game_path: str = "") -> list[str]:
    """Cierra ventanas de Steam (sin matar DRM) y finaliza Epic/Playnite al abrir un juego."""
    low_exe = (game_exe or "").strip().lower()
    low_path = (game_path or "").strip().lower()
    if low_exe in {
        "steam.exe",
        "steamwebhelper.exe",
        "epicgameslauncher.exe",
        "epicwebhelper.exe",
        "playnite.desktopapp.exe",
    }:
        return []

    closed: list[str] = []
    # Steam: cerrar solo ventanas visibles (steam.exe / steamwebhelper.exe) para no romper DRM/Steam Input.
    steam_wins = close_windows_for_exe("steam.exe") + close_windows_for_exe("steamwebhelper.exe")
    if steam_wins > 0:
        closed.append("Steam UI")

    # Epic Games Launcher: cerrar launcher y webhelper salvo que el propio launcher esté en foco.
    epic_closed = terminate_exe_cleanly("epicwebhelper.exe") + terminate_exe_cleanly("epicgameslauncher.exe")
    if epic_closed > 0 or ("epic games" in low_path and epic_closed > 0):
        closed.append("Epic Games")

    # Playnite Desktop (si quedó abierto detrás del juego)
    if close_windows_for_exe("playnite.desktopapp.exe") > 0:
        closed.append("Playnite")

    return closed
