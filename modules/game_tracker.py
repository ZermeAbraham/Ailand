"""Módulo 1 de Ailand: rastreador pasivo de juegos/emuladores y sesiones SQLite.

Detecta la entrada y salida de primer plano de juegos o emuladores mediante
hooks nativos de Win32 (``SetWinEventHook`` con ``EVENT_SYSTEM_FOREGROUND``),
observa el cierre del proceso sin polling activo (``WaitForMultipleObjects``),
gestiona el cierre limpio y relanzamiento de ``Playnite.DesktopApp.exe`` y
registra cada sesión en SQLite usando exclusivamente la librería estándar,
``PySide6.QtCore`` y ``ctypes``.
"""

from __future__ import annotations

import contextlib
import ctypes
import logging
import os
import signal
import sqlite3
import subprocess
import sys
import threading
import time
from collections.abc import Iterable, Mapping
from ctypes import wintypes
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Callable, Optional

from PySide6.QtCore import QCoreApplication, QObject, Qt, QTimer, Signal, Slot

log = logging.getLogger("ailand.game_tracker")

# ---------------------------------------------------------------------------
# Configuración por defecto
# ---------------------------------------------------------------------------

DEFAULT_PLAYNITE_EXECUTABLE = "Playnite.DesktopApp.exe"

DEFAULT_TRACKED_EXECUTABLES: dict[str, str] = {
    "pcsx2-qt.exe": "PCSX2",
    "rpcs3.exe": "RPCS3",
    "shadps4.exe": "shadPS4",
    "dolphin.exe": "Dolphin",
    "cemu.exe": "Cemu",
    "ryujinx.exe": "Ryujinx",
    "yuzu.exe": "Yuzu",
    "retroarch.exe": "RetroArch",
    "duckstation-qt-x64-releaseltcg.exe": "DuckStation",
    "ppssppwindows64.exe": "PPSSPP",
    "xenia.exe": "Xenia",
    "xenia_canary.exe": "Xenia Canary",
    "vita3k.exe": "Vita3K",
}


def default_sessions_db_path() -> Path:
    """Devuelve la ruta local por defecto para la base de datos de sesiones."""
    local_appdata = Path(os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData" / "Local")))
    return local_appdata / "Ailand" / "game_sessions.db"


# ---------------------------------------------------------------------------
# Capa Win32 API aislada (64-bit safe, sin fugas de handles)
# ---------------------------------------------------------------------------

_EVENT_SYSTEM_FOREGROUND = 0x0003
_WINEVENT_OUTOFCONTEXT = 0x0000
_WINEVENT_SKIPOWNPROCESS = 0x0002

_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_SYNCHRONIZE = 0x00100000
_TH32CS_SNAPPROCESS = 0x00000002

_WM_CLOSE = 0x0010
_GW_OWNER = 4

_WAIT_OBJECT_0 = 0x00000000
_INFINITE = 0xFFFFFFFF
_STILL_ACTIVE = 259
_ERROR_INSUFFICIENT_BUFFER = 122
_INVALID_HANDLE_VALUE = wintypes.HANDLE(-1).value


class _PROCESSENTRY32W(ctypes.Structure):
    """Estructura Win32 PROCESSENTRY32W con alineación segura para 64 bits."""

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


_WINEVENTPROC = ctypes.WINFUNCTYPE(
    None,
    wintypes.HANDLE,
    wintypes.DWORD,
    wintypes.HWND,
    wintypes.LONG,
    wintypes.LONG,
    wintypes.DWORD,
    wintypes.DWORD,
)

_WNDENUMPROC = ctypes.WINFUNCTYPE(
    wintypes.BOOL,
    wintypes.HWND,
    wintypes.LPARAM,
)

_user32 = ctypes.WinDLL("user32", use_last_error=True)
_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

_user32.SetWinEventHook.argtypes = [
    wintypes.DWORD,
    wintypes.DWORD,
    wintypes.HMODULE,
    _WINEVENTPROC,
    wintypes.DWORD,
    wintypes.DWORD,
    wintypes.DWORD,
]
_user32.SetWinEventHook.restype = wintypes.HANDLE

_user32.UnhookWinEvent.argtypes = [wintypes.HANDLE]
_user32.UnhookWinEvent.restype = wintypes.BOOL

_user32.GetForegroundWindow.argtypes = []
_user32.GetForegroundWindow.restype = wintypes.HWND

_user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
_user32.GetWindowThreadProcessId.restype = wintypes.DWORD

_user32.EnumWindows.argtypes = [_WNDENUMPROC, wintypes.LPARAM]
_user32.EnumWindows.restype = wintypes.BOOL

_user32.IsWindow.argtypes = [wintypes.HWND]
_user32.IsWindow.restype = wintypes.BOOL

_user32.IsWindowVisible.argtypes = [wintypes.HWND]
_user32.IsWindowVisible.restype = wintypes.BOOL

_user32.GetWindow.argtypes = [wintypes.HWND, wintypes.UINT]
_user32.GetWindow.restype = wintypes.HWND

_user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
_user32.GetWindowTextLengthW.restype = ctypes.c_int

_user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
_user32.PostMessageW.restype = wintypes.BOOL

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

_kernel32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
_kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE

_kernel32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_PROCESSENTRY32W)]
_kernel32.Process32FirstW.restype = wintypes.BOOL

_kernel32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_PROCESSENTRY32W)]
_kernel32.Process32NextW.restype = wintypes.BOOL

_kernel32.CreateEventW.argtypes = [
    ctypes.c_void_p,
    wintypes.BOOL,
    wintypes.BOOL,
    wintypes.LPCWSTR,
]
_kernel32.CreateEventW.restype = wintypes.HANDLE

_kernel32.SetEvent.argtypes = [wintypes.HANDLE]
_kernel32.SetEvent.restype = wintypes.BOOL

_kernel32.WaitForMultipleObjects.argtypes = [
    wintypes.DWORD,
    ctypes.POINTER(wintypes.HANDLE),
    wintypes.BOOL,
    wintypes.DWORD,
]
_kernel32.WaitForMultipleObjects.restype = wintypes.DWORD

_kernel32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
_kernel32.GetExitCodeProcess.restype = wintypes.BOOL


def _is_valid_handle(handle: Optional[int]) -> bool:
    return bool(handle) and handle != _INVALID_HANDLE_VALUE


def _get_window_pid(hwnd: int) -> int:
    """Obtiene el PID propietario de una ventana Win32."""
    if not hwnd or not _user32.IsWindow(hwnd):
        return 0
    pid = wintypes.DWORD(0)
    _user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return int(pid.value)


def _get_process_image_path(pid: int) -> Optional[str]:
    """Resuelve la ruta completa del ejecutable de un PID sin filtrar handles."""
    if pid <= 0:
        return None
    h_proc = _kernel32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not _is_valid_handle(h_proc):
        return None
    try:
        buf_size = 512
        while buf_size <= 32768:
            buf = ctypes.create_unicode_buffer(buf_size)
            size_var = wintypes.DWORD(buf_size)
            ctypes.set_last_error(0)
            if _kernel32.QueryFullProcessImageNameW(h_proc, 0, buf, ctypes.byref(size_var)):
                return buf.value
            if ctypes.get_last_error() != _ERROR_INSUFFICIENT_BUFFER:
                return None
            buf_size *= 2
        return None
    finally:
        _kernel32.CloseHandle(h_proc)


def _find_pids_by_exe_name(exe_name_lower: str) -> list[int]:
    """Busca PIDs coincidentes mediante un snapshot puntual (nunca en bucle)."""
    target = exe_name_lower.strip().lower()
    if not target:
        return []

    snap = _kernel32.CreateToolhelp32Snapshot(_TH32CS_SNAPPROCESS, 0)
    if not _is_valid_handle(snap):
        return []

    pids: list[int] = []
    try:
        entry = _PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(_PROCESSENTRY32W)
        if not _kernel32.Process32FirstW(snap, ctypes.byref(entry)):
            return pids
        while True:
            if entry.szExeFile.lower() == target and entry.th32ProcessID > 0:
                pids.append(int(entry.th32ProcessID))
            if not _kernel32.Process32NextW(snap, ctypes.byref(entry)):
                break
    finally:
        _kernel32.CloseHandle(snap)
    return pids


def _find_top_level_windows_for_pids(pids: set[int]) -> list[int]:
    """Encuentra ventanas principales de los PIDs dados, priorizando las visibles con título."""
    if not pids:
        return []

    visible_titled: list[int] = []
    visible_untitled: list[int] = []
    hidden_titled: list[int] = []
    hidden_untitled: list[int] = []

    def _enum_cb(hwnd: int, _lparam: int) -> bool:
        pid = wintypes.DWORD(0)
        _user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if int(pid.value) not in pids:
            return True
        if _user32.GetWindow(hwnd, _GW_OWNER):
            return True

        is_visible = bool(_user32.IsWindowVisible(hwnd))
        has_title = _user32.GetWindowTextLengthW(hwnd) > 0
        h_int = int(hwnd)
        if is_visible and has_title:
            visible_titled.append(h_int)
        elif is_visible:
            visible_untitled.append(h_int)
        elif has_title:
            hidden_titled.append(h_int)
        else:
            hidden_untitled.append(h_int)
        return True

    enum_proc = _WNDENUMPROC(_enum_cb)
    _user32.EnumWindows(enum_proc, 0)

    for bucket in (visible_titled, visible_untitled, hidden_titled, hidden_untitled):
        if bucket:
            return bucket
    return []


def _pid_has_visible_window(pid: int) -> bool:
    """Comprueba si un PID posee al menos una ventana de nivel superior visible."""
    if pid <= 0:
        return False
    found = False

    def _enum_cb(hwnd: int, _lparam: int) -> bool:
        nonlocal found
        win_pid = wintypes.DWORD(0)
        _user32.GetWindowThreadProcessId(hwnd, ctypes.byref(win_pid))
        if int(win_pid.value) != pid:
            return True
        if _user32.GetWindow(hwnd, _GW_OWNER):
            return True
        if _user32.IsWindowVisible(hwnd):
            found = True
            return False
        return True

    enum_proc = _WNDENUMPROC(_enum_cb)
    _user32.EnumWindows(enum_proc, 0)
    return found


def _is_packaged_windows_app(exe_path: str) -> bool:
    """Indica si el ejecutable pertenece a una app empaquetada de Windows (UWP/WinUI)."""
    return "\\windowsapps\\" in exe_path.lower()


def _is_process_alive(pid: int) -> bool:
    """Verifica puntualmente si el proceso sigue activo cerrando el handle de inmediato."""
    if pid <= 0:
        return False
    h_proc = _kernel32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not _is_valid_handle(h_proc):
        return False
    try:
        exit_code = wintypes.DWORD(0)
        if not _kernel32.GetExitCodeProcess(h_proc, ctypes.byref(exit_code)):
            return False
        return int(exit_code.value) == _STILL_ACTIVE
    finally:
        _kernel32.CloseHandle(h_proc)


# ---------------------------------------------------------------------------
# Observador de salida de proceso con 0% CPU (WaitForMultipleObjects)
# ---------------------------------------------------------------------------


class _ProcessExitWatcher:
    """Espera el cierre de un PID mediante eventos del kernel sin consumir CPU."""

    def __init__(self, pid: int, on_exit: Callable[[int], None]) -> None:
        self._pid = pid
        self._on_exit = on_exit
        self._lock = threading.Lock()
        self._h_proc: Optional[int] = None
        self._h_cancel: Optional[int] = None
        self._canceled = False
        self._thread: Optional[threading.Thread] = None

    def start(self) -> bool:
        """Abre los handles del proceso y evento de cancelación y lanza el hilo de espera."""
        h_proc = _kernel32.OpenProcess(
            _SYNCHRONIZE | _PROCESS_QUERY_LIMITED_INFORMATION,
            False,
            self._pid,
        )
        if not _is_valid_handle(h_proc):
            return False

        h_cancel = _kernel32.CreateEventW(None, True, False, None)
        if not _is_valid_handle(h_cancel):
            _kernel32.CloseHandle(h_proc)
            return False

        self._h_proc = h_proc
        self._h_cancel = h_cancel
        self._canceled = False
        self._thread = threading.Thread(
            target=self._wait_loop,
            name=f"ailand-proc-wait-{self._pid}",
            daemon=True,
        )
        try:
            self._thread.start()
        except Exception:
            with self._lock:
                self._close_handles_locked()
            return False
        return True

    def cancel(self) -> None:
        """Señala el evento de cancelación y espera a que el hilo cierre sus handles."""
        with self._lock:
            self._canceled = True
            if self._h_cancel is not None:
                _kernel32.SetEvent(self._h_cancel)
        thread = self._thread
        if thread is not None and thread.is_alive() and threading.current_thread() is not thread:
            thread.join(timeout=2.0)
        self._thread = None

    def _close_handles_locked(self) -> None:
        if self._h_proc is not None:
            _kernel32.CloseHandle(self._h_proc)
            self._h_proc = None
        if self._h_cancel is not None:
            _kernel32.CloseHandle(self._h_cancel)
            self._h_cancel = None

    def _wait_loop(self) -> None:
        h_proc = self._h_proc
        h_cancel = self._h_cancel
        wait_res = _INFINITE
        canceled = True
        try:
            if h_proc is not None and h_cancel is not None:
                handles = (wintypes.HANDLE * 2)(h_proc, h_cancel)
                wait_res = int(_kernel32.WaitForMultipleObjects(2, handles, False, _INFINITE))
        finally:
            with self._lock:
                canceled = self._canceled
                self._close_handles_locked()

        if not canceled and wait_res == _WAIT_OBJECT_0:
            self._on_exit(self._pid)


# ---------------------------------------------------------------------------
# Persistencia SQLite local
# ---------------------------------------------------------------------------


class _SessionStore:
    """Almacén SQLite ligero para el historial de sesiones de juego."""

    def __init__(self, db_path: Path) -> None:
        self._db_path = Path(db_path)
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    @property
    def db_path(self) -> Path:
        return self._db_path

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self._db_path), timeout=5.0)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> None:
        with contextlib.closing(self._connect()) as conn:
            with conn:
                conn.execute("PRAGMA journal_mode=WAL;")
                conn.execute("PRAGMA synchronous=NORMAL;")
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS game_sessions (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        juego TEXT NOT NULL,
                        fecha_inicio TEXT NOT NULL,
                        duracion_segundos REAL NOT NULL
                    );
                    """
                )
                conn.execute(
                    """
                    CREATE INDEX IF NOT EXISTS idx_game_sessions_fecha
                        ON game_sessions (fecha_inicio DESC);
                    """
                )

    def record_session(self, juego: str, fecha_inicio: str, duracion_segundos: float) -> int:
        """Inserta una sesión finalizada y devuelve su ID de fila."""
        with contextlib.closing(self._connect()) as conn:
            with conn:
                cur = conn.execute(
                    """
                    INSERT INTO game_sessions (juego, fecha_inicio, duracion_segundos)
                    VALUES (?, ?, ?)
                    """,
                    (juego, fecha_inicio, float(duracion_segundos)),
                )
                return int(cur.lastrowid or 0)

    def get_recent_sessions(self, limit: int = 20) -> list[dict[str, object]]:
        """Recupera las sesiones más recientes ordenadas de nueva a antigua."""
        safe_limit = max(1, int(limit))
        with contextlib.closing(self._connect()) as conn:
            rows = conn.execute(
                """
                SELECT id, juego, fecha_inicio, duracion_segundos
                FROM game_sessions
                ORDER BY id DESC
                LIMIT ?
                """,
                (safe_limit,),
            ).fetchall()
            return [
                {
                    "id": int(row["id"]),
                    "juego": str(row["juego"]),
                    "fecha_inicio": str(row["fecha_inicio"]),
                    "duracion_segundos": float(row["duracion_segundos"]),
                }
                for row in rows
            ]


# ---------------------------------------------------------------------------
# Estado de sesión activa y GameTracker
# ---------------------------------------------------------------------------


@dataclass
class _ActiveSession:
    pid: int
    hwnd: int
    exe_name: str
    exe_path: str
    game_name: str
    started_at: str
    started_monotonic: float
    is_packaged: bool


def _normalize_executables(
    executables: Optional[Mapping[str, str] | Iterable[str]],
) -> dict[str, str]:
    if executables is None:
        return dict(DEFAULT_TRACKED_EXECUTABLES)
    normalized: dict[str, str] = {}
    if isinstance(executables, Mapping):
        for exe, label in executables.items():
            key = str(exe).strip().lower()
            if key:
                normalized[key] = str(label).strip() or Path(key).stem
    else:
        for exe in executables:
            key = str(exe).strip().lower()
            if key:
                normalized[key] = Path(key).stem
    return normalized


class GameTracker(QObject):
    """Rastreador basado en eventos Win32 para juegos, emuladores y Playnite."""

    gaming_mode_changed = Signal(bool, str)
    foreground_game_changed = Signal(bool, str)
    session_recorded = Signal(str, str, float)
    playnite_state_changed = Signal(str, str)
    _process_exited_signal = Signal(int)

    def __init__(
        self,
        tracked_executables: Optional[Mapping[str, str] | Iterable[str]] = None,
        db_path: Optional[Path | str] = None,
        playnite_executable: str = DEFAULT_PLAYNITE_EXECUTABLE,
        manage_playnite: bool = True,
        parent: Optional[QObject] = None,
    ) -> None:
        super().__init__(parent)
        self._tracked_executables: dict[str, str] = _normalize_executables(tracked_executables)
        self._store = _SessionStore(Path(db_path) if db_path else default_sessions_db_path())
        self._playnite_exe_lower = playnite_executable.strip().lower()
        self._manage_playnite = bool(manage_playnite)

        self._hook_handle: Optional[int] = None
        self._win_event_proc: Optional[_WINEVENTPROC] = None
        self._watcher: Optional[_ProcessExitWatcher] = None
        self._active_session: Optional[_ActiveSession] = None
        self._game_in_foreground = False
        self._playnite_relaunch_path: Optional[str] = None

        self._fallback_alive_timer = QTimer(self)
        self._fallback_alive_timer.setInterval(2000)
        self._fallback_alive_timer.timeout.connect(self._poll_fallback_process_alive)

        self._packaged_window_timer = QTimer(self)
        self._packaged_window_timer.setInterval(1500)
        self._packaged_window_timer.timeout.connect(self._check_packaged_app_closed)

        self._process_exited_signal.connect(
            self._on_tracked_process_exited,
            Qt.ConnectionType.QueuedConnection,
        )

    @property
    def is_running(self) -> bool:
        return self._hook_handle is not None

    @property
    def db_path(self) -> Path:
        return self._store.db_path

    @property
    def tracked_executables(self) -> dict[str, str]:
        return dict(self._tracked_executables)

    @property
    def active_game(self) -> Optional[str]:
        return self._active_session.game_name if self._active_session else None

    def set_tracked_executables(self, executables: Mapping[str, str] | Iterable[str]) -> None:
        """Reemplaza la lista configurable de ejecutables rastreados."""
        self._tracked_executables = _normalize_executables(executables)

    def add_tracked_executable(self, exe_name: str, display_name: Optional[str] = None) -> None:
        """Añade o actualiza un ejecutable rastreado en tiempo de ejecución."""
        key = exe_name.strip().lower()
        if key:
            self._tracked_executables[key] = (display_name or "").strip() or Path(key).stem

    def remove_tracked_executable(self, exe_name: str) -> None:
        """Elimina un ejecutable de la lista de rastreo."""
        self._tracked_executables.pop(exe_name.strip().lower(), None)

    def get_recent_sessions(self, limit: int = 20) -> list[dict[str, object]]:
        """Devuelve las últimas sesiones registradas en SQLite."""
        return self._store.get_recent_sessions(limit=limit)

    @Slot()
    def start(self) -> bool:
        """Instala el hook nativo EVENT_SYSTEM_FOREGROUND sin escaneo periódico."""
        if self._hook_handle is not None:
            return True

        self._win_event_proc = _WINEVENTPROC(self._win_event_callback)
        hook = _user32.SetWinEventHook(
            _EVENT_SYSTEM_FOREGROUND,
            _EVENT_SYSTEM_FOREGROUND,
            0,
            self._win_event_proc,
            0,
            0,
            _WINEVENT_OUTOFCONTEXT | _WINEVENT_SKIPOWNPROCESS,
        )
        if not _is_valid_handle(hook):
            err = ctypes.get_last_error()
            log.error("SetWinEventHook falló (error=%s)", err)
            self._win_event_proc = None
            return False

        self._hook_handle = int(hook)
        QTimer.singleShot(0, self._check_initial_foreground)
        return True

    @Slot()
    def stop(self) -> None:
        """Desinstala hooks, detiene timers y cierra handles de forma limpia."""
        self._fallback_alive_timer.stop()
        self._packaged_window_timer.stop()

        if self._watcher is not None:
            self._watcher.cancel()
            self._watcher = None

        if self._active_session is not None:
            self._finalize_session(relaunch_playnite=True)

        if self._hook_handle is not None:
            _user32.UnhookWinEvent(self._hook_handle)
            self._hook_handle = None
        self._win_event_proc = None

    # ------------------------------------------------------------------
    # Callbacks de eventos Win32
    # ------------------------------------------------------------------

    def _win_event_callback(
        self,
        _hook: int,
        event: int,
        hwnd: int,
        _id_object: int,
        _id_child: int,
        _event_thread: int,
        _event_time: int,
    ) -> None:
        if event != _EVENT_SYSTEM_FOREGROUND or not hwnd:
            return
        hwnd_int = int(hwnd)
        try:
            QTimer.singleShot(0, self, lambda h=hwnd_int: self._handle_foreground_window(h))
        except Exception:
            pass

    @Slot()
    def _check_initial_foreground(self) -> None:
        if self._hook_handle is None:
            return
        hwnd = _user32.GetForegroundWindow()
        if hwnd:
            self._handle_foreground_window(int(hwnd))

    def _handle_foreground_window(self, hwnd: int) -> None:
        if self._hook_handle is None or not hwnd:
            return

        pid = _get_window_pid(hwnd)
        if pid <= 0:
            return

        exe_path = _get_process_image_path(pid)
        if not exe_path:
            return

        exe_name = Path(exe_path).name.lower()
        game_name = self._tracked_executables.get(exe_name)

        if game_name is not None:
            self._on_tracked_window_focused(pid, hwnd, exe_name, exe_path, game_name)
        else:
            self._on_untracked_window_focused()

    def _on_tracked_window_focused(
        self,
        pid: int,
        hwnd: int,
        exe_name: str,
        exe_path: str,
        game_name: str,
    ) -> None:
        self._packaged_window_timer.stop()

        if self._active_session is None:
            self._start_session(pid, hwnd, exe_name, exe_path, game_name)
            return

        session = self._active_session
        if session.pid == pid:
            if not self._game_in_foreground:
                self._game_in_foreground = True
                self.foreground_game_changed.emit(True, session.game_name)
            return

        if session.exe_name == exe_name:
            session.hwnd = hwnd
            if not _is_process_alive(session.pid):
                session.pid = pid
                self._attach_process_watcher(pid)
            if not self._game_in_foreground:
                self._game_in_foreground = True
                self.foreground_game_changed.emit(True, session.game_name)
            return

        # Cambio directo a otro juego rastreado: guarda el anterior sin relanzar Playnite aún.
        self._finalize_session(relaunch_playnite=False)
        self._start_session(pid, hwnd, exe_name, exe_path, game_name)

    def _on_untracked_window_focused(self) -> None:
        session = self._active_session
        if session is None:
            return

        if self._game_in_foreground:
            self._game_in_foreground = False
            self.foreground_game_changed.emit(False, "")

        # Aplicaciones empaquetadas de Windows 11 (p. ej. Notepad moderno) pueden
        # suspenderse en segundo plano con 0 ventanas visibles al cerrar su ventana.
        if session.is_packaged:
            QTimer.singleShot(350, self, self._check_packaged_app_closed)

    # ------------------------------------------------------------------
    # Ciclo de vida de sesión y observador de proceso
    # ------------------------------------------------------------------

    def _start_session(
        self,
        pid: int,
        hwnd: int,
        exe_name: str,
        exe_path: str,
        game_name: str,
    ) -> None:
        self._close_playnite_if_running()

        now_iso = datetime.now().astimezone().isoformat(timespec="seconds")
        self._active_session = _ActiveSession(
            pid=pid,
            hwnd=hwnd,
            exe_name=exe_name,
            exe_path=exe_path,
            game_name=game_name,
            started_at=now_iso,
            started_monotonic=time.monotonic(),
            is_packaged=_is_packaged_windows_app(exe_path),
        )
        self._game_in_foreground = True
        self._attach_process_watcher(pid)

        self.foreground_game_changed.emit(True, game_name)
        self.gaming_mode_changed.emit(True, game_name)

    def _attach_process_watcher(self, pid: int) -> None:
        self._fallback_alive_timer.stop()
        if self._watcher is not None:
            self._watcher.cancel()
            self._watcher = None

        watcher = _ProcessExitWatcher(pid, self._emit_process_exited_from_thread)
        if watcher.start():
            self._watcher = watcher
        else:
            log.debug("No se pudo abrir SYNCHRONIZE para PID %s; usando verificación mínima", pid)
            self._fallback_alive_timer.start()

    def _emit_process_exited_from_thread(self, pid: int) -> None:
        try:
            self._process_exited_signal.emit(pid)
        except RuntimeError:
            pass

    @Slot(int)
    def _on_tracked_process_exited(self, pid: int) -> None:
        if self._active_session is None or self._active_session.pid != pid:
            return
        self._finalize_session(relaunch_playnite=True)

    @Slot()
    def _poll_fallback_process_alive(self) -> None:
        session = self._active_session
        if session is None:
            self._fallback_alive_timer.stop()
            return
        if not _is_process_alive(session.pid):
            self._fallback_alive_timer.stop()
            self._finalize_session(relaunch_playnite=True)

    @Slot()
    def _check_packaged_app_closed(self) -> None:
        session = self._active_session
        if session is None or not session.is_packaged or self._game_in_foreground:
            self._packaged_window_timer.stop()
            return

        if not _is_process_alive(session.pid) or not _pid_has_visible_window(session.pid):
            self._packaged_window_timer.stop()
            self._finalize_session(relaunch_playnite=True)
            return

        if not self._packaged_window_timer.isActive():
            self._packaged_window_timer.start()

    def _finalize_session(self, *, relaunch_playnite: bool) -> None:
        session = self._active_session
        if session is None:
            return

        self._fallback_alive_timer.stop()
        self._packaged_window_timer.stop()

        if self._watcher is not None:
            self._watcher.cancel()
            self._watcher = None

        duracion = round(max(0.0, time.monotonic() - session.started_monotonic), 2)
        self._active_session = None
        was_in_foreground = self._game_in_foreground
        self._game_in_foreground = False

        if was_in_foreground:
            self.foreground_game_changed.emit(False, "")

        try:
            self._store.record_session(session.game_name, session.started_at, duracion)
            self.session_recorded.emit(session.game_name, session.started_at, duracion)
        except Exception as exc:
            log.error("No se pudo guardar la sesión en SQLite: %s", exc)

        if relaunch_playnite:
            self._relaunch_playnite_if_needed()
            self.gaming_mode_changed.emit(False, "")

    # ------------------------------------------------------------------
    # Gestión de Playnite (cierre limpio WM_CLOSE y relanzamiento)
    # ------------------------------------------------------------------

    def _close_playnite_if_running(self) -> None:
        if not self._manage_playnite or not self._playnite_exe_lower:
            return

        pids = _find_pids_by_exe_name(self._playnite_exe_lower)
        if not pids:
            return

        if not self._playnite_relaunch_path:
            for pid in pids:
                exe_path = _get_process_image_path(pid)
                if exe_path:
                    self._playnite_relaunch_path = exe_path
                    break

        hwnds = _find_top_level_windows_for_pids(set(pids))
        closed_any = False
        for hwnd in hwnds:
            if _user32.IsWindow(hwnd) and _user32.PostMessageW(hwnd, _WM_CLOSE, 0, 0):
                closed_any = True

        if closed_any and self._playnite_relaunch_path:
            self.playnite_state_changed.emit("closed", self._playnite_relaunch_path)

    def _relaunch_playnite_if_needed(self) -> None:
        if not self._manage_playnite or not self._playnite_relaunch_path:
            return

        relaunch_path = Path(self._playnite_relaunch_path)
        self._playnite_relaunch_path = None

        if not relaunch_path.exists():
            log.warning("No se encontró el ejecutable de Playnite para relanzar: %s", relaunch_path)
            return

        if _find_pids_by_exe_name(self._playnite_exe_lower):
            return

        try:
            subprocess.Popen(
                [str(relaunch_path)],
                cwd=str(relaunch_path.parent),
                close_fds=True,
                creationflags=subprocess.CREATE_NEW_PROCESS_GROUP,
            )
            self.playnite_state_changed.emit("relaunched", str(relaunch_path))
        except Exception as exc:
            log.error("Error al relanzar Playnite (%s): %s", relaunch_path, exc)


# ---------------------------------------------------------------------------
# Banco de pruebas en consola (__main__) usando notepad.exe
# ---------------------------------------------------------------------------


def _parse_cli_args(argv: list[str]) -> tuple[Path, str]:
    db_path = default_sessions_db_path().with_name("game_sessions_test.db")
    playnite_exe = DEFAULT_PLAYNITE_EXECUTABLE
    idx = 1
    while idx < len(argv):
        arg = argv[idx]
        if arg == "--db" and idx + 1 < len(argv):
            db_path = Path(argv[idx + 1])
            idx += 2
        elif arg == "--playnite-exe" and idx + 1 < len(argv):
            playnite_exe = argv[idx + 1]
            idx += 2
        else:
            idx += 1
    return db_path, playnite_exe


if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )

    test_db_path, test_playnite_exe = _parse_cli_args(sys.argv)
    app = QCoreApplication(sys.argv)

    tracker = GameTracker(
        tracked_executables={"notepad.exe": "Notepad"},
        db_path=test_db_path,
        playnite_executable=test_playnite_exe,
        manage_playnite=True,
    )

    def _on_gaming_mode(active: bool, game: str) -> None:
        if active:
            print(f"[SIGNAL gaming_mode_changed] True -> juego='{game}' (modo OLED ON)")
        else:
            print("[SIGNAL gaming_mode_changed] False -> '' (modo OLED OFF)")

    def _on_foreground_changed(in_fg: bool, game: str) -> None:
        print(f"[SIGNAL foreground_game_changed] in_foreground={in_fg}, juego='{game}'")

    def _on_playnite_state(action: str, path: str) -> None:
        print(f"[SIGNAL playnite_state_changed] action='{action}', path='{path}'")

    def _on_session_recorded(juego: str, fecha_inicio: str, duracion: float) -> None:
        print(
            f"[SIGNAL session_recorded] juego='{juego}', inicio='{fecha_inicio}', "
            f"duracion={duracion:.2f}s"
        )
        rows = tracker.get_recent_sessions(limit=5)
        print(f"[SQLite {tracker.db_path}] Últimas sesiones ({len(rows)}):")
        for row in rows:
            print(
                f"  - #{row['id']}: {row['juego']} | {row['fecha_inicio']} | "
                f"{row['duracion_segundos']:.2f}s"
            )

    tracker.gaming_mode_changed.connect(_on_gaming_mode)
    tracker.foreground_game_changed.connect(_on_foreground_changed)
    tracker.playnite_state_changed.connect(_on_playnite_state)
    tracker.session_recorded.connect(_on_session_recorded)
    app.aboutToQuit.connect(tracker.stop)

    signal.signal(signal.SIGINT, lambda *_: app.quit())
    sig_pump = QTimer()
    sig_pump.setInterval(250)
    sig_pump.timeout.connect(lambda: None)
    sig_pump.start()

    if not tracker.start():
        print("ERROR: No se pudo registrar SetWinEventHook.")
        sys.exit(1)

    print("=== Ailand GameTracker (Módulo 1) iniciado ===")
    print("Ejecutables vigilados: notepad.exe -> 'Notepad'")
    print(f"Gestor Playnite: {test_playnite_exe}")
    print(f"SQLite destino: {tracker.db_path}")
    print("Abre o pon en primer plano 'notepad.exe' y luego ciérralo para probar.")
    print("Pulsa Ctrl+C para salir limpiamente.")

    sys.exit(app.exec())
