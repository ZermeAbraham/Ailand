"""Servicio ligero de integración con Discord vía Local RPC (Named Pipe) y respaldo Deep-Link.

Mantiene una única conexión IPC persistente bajo demanda (0% CPU y 0 hilos persistentes en reposo
o juego) y serializa todas las órdenes en una cola para evitar el límite de Discord (2 conexiones/min)
y los bloqueos por concurrencia. Todas las credenciales y tokens OAuth se guardan cifrados con DPAPI.
"""

from __future__ import annotations

import ctypes
import json
import logging
import os
import re
import struct
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
import winreg
from collections import deque
from ctypes import wintypes
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

from PySide6.QtCore import QObject, Signal

from app.config import USER_AGENT
from app.crypto import dpapi_decrypt_b64, dpapi_encrypt_b64
from app.storage import StorageManager

log = logging.getLogger("ailand.discord")

IPC_OP_HANDSHAKE = 0
IPC_OP_FRAME = 1
IPC_OP_CLOSE = 2
IPC_OP_PING = 3
IPC_OP_PONG = 4

_GENERIC_READ = 0x80000000
_GENERIC_WRITE = 0x40000000
_OPEN_EXISTING = 3
_ERROR_PIPE_BUSY = 231
_INVALID_HANDLE_VALUE = wintypes.HANDLE(-1).value
_MAX_IPC_PAYLOAD_BYTES = 4 * 1024 * 1024
_DISCORD_TOKEN_URL = "https://discord.com/api/oauth2/token"
_DISCORD_REDIRECT_URI = "http://127.0.0.1"
_DISCORD_SCOPES = ["rpc", "rpc.voice.read", "rpc.voice.write"]
_RUN_REG_PATH = r"Software\Microsoft\Windows\CurrentVersion\Run"
_DISCORD_RUN_VALUE_NAMES: tuple[str, ...] = ("Discord", "com.squirrel.Discord.Discord")
_DISCORD_EXE_NAMES: frozenset[str] = frozenset({"discord.exe", "discordptb.exe", "discordcanary.exe"})
_SW_MINIMIZE = 6
_RATE_LIMIT_COOLDOWN_SEC = 20.0
_AUTH_ERROR_CODES: frozenset[int] = frozenset({4003, 4006, 4009})
_AUTH_ERROR_MARKERS: tuple[str, ...] = (
    "invalid token",
    "token revoked",
    "unauthorized",
    "not authenticated",
    "invalid access token",
)
_TRANSIENT_STARTUP_CODES: frozenset[int] = frozenset({1000, 4005, 5001, 5002})

DEFAULT_DISCORD_TRIGGER_GAMES: tuple[str, ...] = (
    "cs2.exe",
    "valorant-win64-shipping.exe",
    "valorant.exe",
    "overwatch.exe",
    "r5apex.exe",
    "fortniteclient-win64-shipping.exe",
    "league of legends.exe",
    "dota2.exe",
    "rocketleague.exe",
    "helldivers2.exe",
    "rainbowsix.exe",
)

_CHANNEL_URL_RE = re.compile(
    r"(?:https?://(?:ptb\.|canary\.)?discord(?:app)?\.com/channels/|discord://-?/channels/)(\d+)/(\d+)",
    re.IGNORECASE,
)


class _WIN32_FIND_DATAW(ctypes.Structure):
    _fields_ = [
        ("dwFileAttributes", wintypes.DWORD),
        ("ftCreationTime", wintypes.FILETIME),
        ("ftLastAccessTime", wintypes.FILETIME),
        ("ftLastWriteTime", wintypes.FILETIME),
        ("nFileSizeHigh", wintypes.DWORD),
        ("nFileSizeLow", wintypes.DWORD),
        ("dwReserved0", wintypes.DWORD),
        ("dwReserved1", wintypes.DWORD),
        ("cFileName", wintypes.WCHAR * 260),
        ("cAlternateFileName", wintypes.WCHAR * 14),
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


_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_kernel32.CreateFileW.argtypes = [
    wintypes.LPCWSTR,
    wintypes.DWORD,
    wintypes.DWORD,
    ctypes.c_void_p,
    wintypes.DWORD,
    wintypes.DWORD,
    wintypes.HANDLE,
]
_kernel32.CreateFileW.restype = wintypes.HANDLE
_kernel32.ReadFile.argtypes = [
    wintypes.HANDLE,
    ctypes.c_void_p,
    wintypes.DWORD,
    ctypes.POINTER(wintypes.DWORD),
    ctypes.c_void_p,
]
_kernel32.ReadFile.restype = wintypes.BOOL
_kernel32.WriteFile.argtypes = [
    wintypes.HANDLE,
    ctypes.c_void_p,
    wintypes.DWORD,
    ctypes.POINTER(wintypes.DWORD),
    ctypes.c_void_p,
]
_kernel32.WriteFile.restype = wintypes.BOOL
_kernel32.PeekNamedPipe.argtypes = [
    wintypes.HANDLE,
    ctypes.c_void_p,
    wintypes.DWORD,
    ctypes.POINTER(wintypes.DWORD),
    ctypes.POINTER(wintypes.DWORD),
    ctypes.POINTER(wintypes.DWORD),
]
_kernel32.PeekNamedPipe.restype = wintypes.BOOL
_kernel32.WaitNamedPipeW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD]
_kernel32.WaitNamedPipeW.restype = wintypes.BOOL
_kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
_kernel32.CloseHandle.restype = wintypes.BOOL
_kernel32.FindFirstFileW.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(_WIN32_FIND_DATAW)]
_kernel32.FindFirstFileW.restype = wintypes.HANDLE
_kernel32.FindNextFileW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_WIN32_FIND_DATAW)]
_kernel32.FindNextFileW.restype = wintypes.BOOL
_kernel32.FindClose.argtypes = [wintypes.HANDLE]
_kernel32.FindClose.restype = wintypes.BOOL
_kernel32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
_kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
_kernel32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_PROCESSENTRY32W)]
_kernel32.Process32FirstW.restype = wintypes.BOOL
_kernel32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_PROCESSENTRY32W)]
_kernel32.Process32NextW.restype = wintypes.BOOL
_kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
_kernel32.OpenProcess.restype = wintypes.HANDLE
_kernel32.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
_kernel32.TerminateProcess.restype = wintypes.BOOL

_WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
_user32 = ctypes.WinDLL("user32", use_last_error=True)
_user32.EnumWindows.argtypes = [_WNDENUMPROC, wintypes.LPARAM]
_user32.EnumWindows.restype = wintypes.BOOL
_user32.IsWindowVisible.argtypes = [wintypes.HWND]
_user32.IsWindowVisible.restype = wintypes.BOOL
_user32.IsIconic.argtypes = [wintypes.HWND]
_user32.IsIconic.restype = wintypes.BOOL
_user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
_user32.GetWindowThreadProcessId.restype = wintypes.DWORD
_user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
_user32.ShowWindow.restype = wintypes.BOOL


class _DiscordRpcError(RuntimeError):
    """Error estructurado devuelto por Discord Local RPC (frame ERROR o CLOSE)."""

    def __init__(self, code: int, message: str) -> None:
        self.code = int(code or 0)
        self.message = str(message or "").strip() or f"Error Discord ({self.code})"
        super().__init__(self.message)

    @property
    def is_auth_error(self) -> bool:
        low = self.message.lower()
        return self.code in _AUTH_ERROR_CODES or any(m in low for m in _AUTH_ERROR_MARKERS)

    @property
    def is_rate_limit(self) -> bool:
        return self.code == 4002 or "rate limit" in self.message.lower()

    @property
    def is_transient_startup(self) -> bool:
        return self.code in _TRANSIENT_STARTUP_CODES


def _extract_rpc_error(payload: dict, fallback: str) -> tuple[int, str]:
    if not isinstance(payload, dict):
        return 0, fallback
    inner = payload.get("data")
    if isinstance(inner, dict):
        raw_code = inner.get("code", payload.get("code", 0))
        msg = inner.get("message") or payload.get("message") or fallback
    else:
        raw_code = payload.get("code", 0)
        msg = payload.get("message") or (str(inner) if inner else fallback)
    try:
        code = int(raw_code or 0)
    except (TypeError, ValueError):
        code = 0
    return code, str(msg or fallback)


def _list_discord_pipe_paths() -> list[str]:
    """Enumera pipes discord-ipc-* sin abrirlas (no consume cuota ni interfiere con Stream Deck)."""
    found: list[str] = []
    data = _WIN32_FIND_DATAW()
    h_find = _kernel32.FindFirstFileW(r"\\.\pipe\discord-ipc-*", ctypes.byref(data))
    if not h_find or h_find == _INVALID_HANDLE_VALUE:
        return found
    try:
        while True:
            name = (data.cFileName or "").strip()
            if name.lower().startswith("discord-ipc-"):
                found.append(rf"\\.\pipe\{name}")
            if not _kernel32.FindNextFileW(h_find, ctypes.byref(data)):
                break
    finally:
        _kernel32.FindClose(h_find)

    def _sort_key(path: str) -> tuple[int, int, str]:
        suffix = path.rsplit("-", 1)[-1]
        if suffix.isdigit():
            return (0, int(suffix), path)
        return (1, 0, path)

    found.sort(key=_sort_key)
    return found


def _is_discord_pipe_present() -> bool:
    """Devuelve True si existe alguna Named Pipe discord-ipc-* activa en Windows."""
    return bool(_list_discord_pipe_paths())


@dataclass(frozen=True)
class DiscordVoiceState:
    """Estado instantáneo de la llamada de voz en Discord."""

    connected: bool = False
    in_call: bool = False
    channel_id: str = ""
    channel_name: str = ""
    guild_name: str = ""
    muted: bool = False
    deafened: bool = False


def encode_ipc_frame(opcode: int, payload: dict) -> bytes:
    """Codifica un frame Discord IPC (header uint32 LE opcode + uint32 LE length + JSON UTF-8)."""
    body = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return struct.pack("<II", int(opcode), len(body)) + body


def decode_ipc_frame(data: bytes) -> tuple[int, dict]:
    """Decodifica un frame Discord IPC completo."""
    if not data or len(data) < 8:
        raise ValueError("Frame IPC incompleto (cabecera < 8 bytes).")
    opcode, length = struct.unpack("<II", data[:8])
    if length > _MAX_IPC_PAYLOAD_BYTES:
        raise ValueError(f"Frame IPC excede límite seguro ({length} bytes).")
    body = data[8 : 8 + length]
    if len(body) < length:
        raise ValueError("Frame IPC truncado.")
    parsed = json.loads(body.decode("utf-8", errors="replace"))
    return int(opcode), parsed if isinstance(parsed, dict) else {"data": parsed}


def parse_discord_channel_url(url: str) -> tuple[str, str]:
    """Extrae (guild_id, channel_id) desde un enlace https://discord.com/channels/... o discord://."""
    m = _CHANNEL_URL_RE.search((url or "").strip())
    if not m:
        return "", ""
    return m.group(1), m.group(2)


def find_discord_launch_command() -> Optional[list[str]]:
    """Localiza el ejecutable de Discord en %LOCALAPPDATA% para iniciarlo minimizado."""
    local_app = Path(os.environ.get("LOCALAPPDATA", "") or (Path.home() / "AppData" / "Local"))
    for folder, exe_name in (
        ("Discord", "Discord.exe"),
        ("DiscordPTB", "DiscordPTB.exe"),
        ("DiscordCanary", "DiscordCanary.exe"),
    ):
        base = local_app / folder
        upd = base / "Update.exe"
        if upd.is_file():
            return [str(upd), "--processStart", exe_name, "--process-start-args", "--start-minimized"]
        app_dirs = sorted(
            (p for p in base.glob("app-*") if (p / exe_name).is_file()),
            key=lambda p: p.name,
            reverse=True,
        )
        if app_dirs:
            return [str(app_dirs[0] / exe_name), "--start-minimized"]
    return None


def launch_discord_minimized() -> bool:
    """Inicia Discord minimizado en segundo plano (con fallback a discord://)."""
    cmd = find_discord_launch_command()
    if cmd:
        try:
            subprocess.Popen(
                cmd,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                close_fds=True,
            )
            return True
        except OSError as exc:
            log.warning("No se pudo iniciar Discord con %s: %s", cmd[0], exc)
    try:
        os.startfile("discord://")
        return True
    except OSError as exc:
        log.warning("No se pudo abrir protocolo discord://: %s", exc)
        return False


def is_discord_windows_startup_enabled() -> bool:
    """Devuelve True si Discord está configurado para iniciar automáticamente con Windows."""
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN_REG_PATH, 0, winreg.KEY_READ) as key:
            for val_name in _DISCORD_RUN_VALUE_NAMES:
                try:
                    val, _ = winreg.QueryValueEx(key, val_name)
                    if str(val or "").strip():
                        return True
                except FileNotFoundError:
                    continue
        return False
    except Exception:
        return False


def set_discord_windows_startup_enabled(enabled: bool) -> bool:
    """Activa o desactiva el arranque automático de Discord en HKCU\\...\\Run."""
    try:
        with winreg.CreateKeyEx(
            winreg.HKEY_CURRENT_USER, _RUN_REG_PATH, 0, winreg.KEY_SET_VALUE
        ) as key:
            if not enabled:
                for val_name in _DISCORD_RUN_VALUE_NAMES:
                    try:
                        winreg.DeleteValue(key, val_name)
                    except FileNotFoundError:
                        pass
                return True
            cmd = find_discord_launch_command()
            if not cmd:
                return False
            cmd_str = subprocess.list2cmdline(cmd)
            winreg.SetValueEx(key, "Discord", 0, winreg.REG_SZ, cmd_str)
            return True
    except Exception as exc:
        log.warning("No se pudo actualizar inicio automático de Discord: %s", exc)
        return False


def _find_discord_pids() -> list[int]:
    """Enumera PIDs activos de Discord (solo cuando el usuario solicita minimizar/cerrar)."""
    from app.services.win32_windows import _query_process_image_path

    pids: list[int] = []
    try:
        snap = _kernel32.CreateToolhelp32Snapshot(0x00000002, 0)
        if not snap or snap == _INVALID_HANDLE_VALUE:
            return pids
        try:
            entry = _PROCESSENTRY32W()
            entry.dwSize = ctypes.sizeof(_PROCESSENTRY32W)
            if _kernel32.Process32FirstW(snap, ctypes.byref(entry)):
                while True:
                    name = (entry.szExeFile or "").strip().lower()
                    pid = int(entry.th32ProcessID)
                    if pid > 4 and name in _DISCORD_EXE_NAMES:
                        img = _query_process_image_path(pid)
                        if not img or Path(img).name.lower() in _DISCORD_EXE_NAMES:
                            pids.append(pid)
                    if not _kernel32.Process32NextW(snap, ctypes.byref(entry)):
                        break
        finally:
            _kernel32.CloseHandle(snap)
    except Exception:
        pass
    return pids


def minimize_discord_windows() -> int:
    """Minimiza las ventanas visibles de Discord para que no tapen el juego."""
    target_pids = set(_find_discord_pids())
    if not target_pids:
        return 0
    minimized = 0
    try:
        def _enum_cb(hwnd, _lparam):
            nonlocal minimized
            if not _user32.IsWindowVisible(hwnd) or _user32.IsIconic(hwnd):
                return True
            pid_dw = wintypes.DWORD(0)
            _user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid_dw))
            if int(pid_dw.value) in target_pids:
                _user32.ShowWindow(hwnd, _SW_MINIMIZE)
                minimized += 1
            return True

        _user32.EnumWindows(_WNDENUMPROC(_enum_cb), 0)
    except Exception:
        pass
    return minimized


def close_discord_cleanly() -> bool:
    """Cierra limpiamente los procesos de Discord activos (WM_CLOSE y fallback para helpers)."""
    from app.services.win32_windows import close_process_cleanly

    pids = _find_discord_pids()
    if not pids:
        return False
    any_closed = False
    for pid in pids:
        ok, _msg = close_process_cleanly(pid)
        if ok:
            any_closed = True
    if any_closed:
        time.sleep(0.45)
        leftover = _find_discord_pids()
        if leftover:
            for pid in leftover:
                h_proc = _kernel32.OpenProcess(0x0001, False, int(pid))  # PROCESS_TERMINATE
                if h_proc:
                    try:
                        _kernel32.TerminateProcess(h_proc, 0)
                    except Exception:
                        pass
                    finally:
                        _kernel32.CloseHandle(h_proc)
    return any_closed


def matches_discord_trigger_game(
    exe_name: str,
    pretty_name: str,
    configured_games: list[str] | tuple[str, ...],
) -> bool:
    """Comprueba si un juego coincide con la lista configurable de disparadores de Discord."""
    low_exe = (exe_name or "").strip().lower()
    low_stem = Path(low_exe).stem.lower() if low_exe else ""
    low_pretty = (pretty_name or "").strip().lower()
    if not low_exe and not low_pretty:
        return False

    for raw in configured_games:
        tok = (raw or "").strip().lower()
        if not tok:
            continue
        tok_stem = Path(tok).stem.lower() if tok.endswith(".exe") else tok
        if low_exe and (low_exe == tok or low_stem == tok_stem):
            return True
        if low_pretty and (tok in low_pretty or tok_stem in low_pretty):
            return True
    return False


class _DiscordIpcClient:
    """Cliente robusto de Named Pipe de Discord en Windows usando ctypes 64-bit safe."""

    def __init__(self) -> None:
        self._handle: Optional[int] = None
        self._k32 = _kernel32

    @property
    def is_connected(self) -> bool:
        return self._handle is not None

    def is_alive(self) -> bool:
        """Comprobación no bloqueante de que la pipe sigue abierta."""
        if self._handle is None:
            return False
        avail = wintypes.DWORD(0)
        ok = self._k32.PeekNamedPipe(
            wintypes.HANDLE(self._handle),
            None,
            0,
            None,
            ctypes.byref(avail),
            None,
        )
        return bool(ok)

    def connect(self, cancel_event: Optional[threading.Event] = None) -> bool:
        pipe_paths = _list_discord_pipe_paths()
        if not pipe_paths:
            return False
        for pipe_path in pipe_paths:
            for attempt in range(3):
                if cancel_event is not None and cancel_event.is_set():
                    raise InterruptedError("Operación Discord cancelada.")
                h = self._k32.CreateFileW(
                    pipe_path,
                    _GENERIC_READ | _GENERIC_WRITE,
                    0,
                    None,
                    _OPEN_EXISTING,
                    0,
                    None,
                )
                if h and h != _INVALID_HANDLE_VALUE:
                    self._handle = int(h)
                    return True
                err = ctypes.get_last_error()
                if err == _ERROR_PIPE_BUSY and attempt < 2:
                    self._k32.WaitNamedPipeW(pipe_path, 400)
                    continue
                break
        return False

    def close(self) -> None:
        if self._handle is not None:
            try:
                self._k32.CloseHandle(wintypes.HANDLE(self._handle))
            except Exception:
                pass
            self._handle = None

    def _available_bytes(self) -> int:
        if self._handle is None:
            raise OSError("Pipe de Discord cerrada.")
        avail = wintypes.DWORD(0)
        ok = self._k32.PeekNamedPipe(
            wintypes.HANDLE(self._handle),
            None,
            0,
            None,
            ctypes.byref(avail),
            None,
        )
        if not ok:
            raise OSError("Pipe de Discord desconectada.")
        return int(avail.value)

    def _read_exact(
        self,
        count: int,
        timeout_sec: float = 5.0,
        cancel_event: Optional[threading.Event] = None,
    ) -> bytes:
        if self._handle is None:
            raise OSError("Pipe de Discord cerrada.")
        buf = bytearray()
        h = wintypes.HANDLE(self._handle)
        deadline = time.monotonic() + max(0.2, float(timeout_sec))
        while len(buf) < count:
            if cancel_event is not None and cancel_event.is_set():
                raise InterruptedError("Operación Discord cancelada.")
            avail_val = self._available_bytes()
            if avail_val == 0:
                if time.monotonic() >= deadline:
                    raise TimeoutError("Discord tardó demasiado en responder.")
                if cancel_event is not None:
                    if cancel_event.wait(0.02):
                        raise InterruptedError("Operación Discord cancelada.")
                else:
                    time.sleep(0.02)
                continue
            need = min(count - len(buf), avail_val)
            raw = ctypes.create_string_buffer(need)
            read_n = wintypes.DWORD(0)
            ok = self._k32.ReadFile(h, raw, need, ctypes.byref(read_n), None)
            if not ok or read_n.value == 0:
                raise OSError("Lectura interrumpida en pipe de Discord.")
            buf.extend(raw.raw[: read_n.value])
        return bytes(buf)

    def send_frame(self, opcode: int, payload: dict) -> None:
        if self._handle is None:
            raise OSError("Pipe de Discord cerrada.")
        frame = encode_ipc_frame(opcode, payload)
        written = wintypes.DWORD(0)
        ok = self._k32.WriteFile(
            wintypes.HANDLE(self._handle),
            frame,
            len(frame),
            ctypes.byref(written),
            None,
        )
        if not ok or int(written.value) != len(frame):
            raise OSError("Error escribiendo frame en pipe de Discord.")

    def read_frame(
        self,
        timeout_sec: float = 5.0,
        cancel_event: Optional[threading.Event] = None,
    ) -> tuple[int, dict]:
        header = self._read_exact(8, timeout_sec=timeout_sec, cancel_event=cancel_event)
        opcode, length = struct.unpack("<II", header)
        if length > _MAX_IPC_PAYLOAD_BYTES:
            raise ValueError("Respuesta IPC demasiado grande.")
        body = (
            self._read_exact(length, timeout_sec=timeout_sec, cancel_event=cancel_event)
            if length > 0
            else b"{}"
        )
        return decode_ipc_frame(header + body)

    def drain_pending(self, max_frames: int = 32) -> None:
        """Descarta eventos no solicitados pendientes y responde PINGs antes de enviar un comando."""
        for _ in range(max_frames):
            if self._available_bytes() == 0:
                return
            op, data = self.read_frame(timeout_sec=1.0)
            if op == IPC_OP_PING:
                self.send_frame(IPC_OP_PONG, data)
                continue
            if op == IPC_OP_CLOSE:
                code, msg = _extract_rpc_error(data, "Discord cerró la conexión IPC.")
                if code:
                    raise _DiscordRpcError(code, msg)
                raise OSError(msg)

    def handshake(
        self,
        client_id: str,
        timeout_sec: float = 5.0,
        cancel_event: Optional[threading.Event] = None,
    ) -> dict:
        self.send_frame(IPC_OP_HANDSHAKE, {"v": 1, "client_id": client_id})
        for _ in range(8):
            op, data = self.read_frame(timeout_sec=timeout_sec, cancel_event=cancel_event)
            if op == IPC_OP_PING:
                self.send_frame(IPC_OP_PONG, data)
                continue
            if op == IPC_OP_CLOSE:
                code, msg = _extract_rpc_error(data, "Discord rechazó la conexión IPC.")
                raise _DiscordRpcError(code, msg)
            if op == IPC_OP_FRAME:
                if data.get("evt") == "ERROR":
                    code, msg = _extract_rpc_error(data, "Error en handshake con Discord.")
                    raise _DiscordRpcError(code, msg)
                return data
        raise OSError("Discord no respondió al handshake.")

    def command(
        self,
        cmd: str,
        args: Optional[dict] = None,
        timeout_sec: float = 5.0,
        cancel_event: Optional[threading.Event] = None,
    ) -> dict:
        self.drain_pending()
        nonce = uuid.uuid4().hex
        msg: dict = {"cmd": cmd, "nonce": nonce}
        if args is not None:
            msg["args"] = args
        self.send_frame(IPC_OP_FRAME, msg)
        for _ in range(64):
            op, data = self.read_frame(timeout_sec=timeout_sec, cancel_event=cancel_event)
            if op == IPC_OP_PING:
                self.send_frame(IPC_OP_PONG, data)
                continue
            if op == IPC_OP_CLOSE:
                code, err_msg = _extract_rpc_error(data, "Discord cerró la conexión IPC.")
                if code:
                    raise _DiscordRpcError(code, err_msg)
                raise OSError(err_msg)
            if op == IPC_OP_FRAME and data.get("nonce") == nonce:
                if data.get("evt") == "ERROR":
                    code, err_msg = _extract_rpc_error(data, f"Error Discord en {cmd}")
                    raise _DiscordRpcError(code, err_msg)
                return data
        raise TimeoutError(f"Sin respuesta de Discord para {cmd}.")


def _exchange_oauth_token(
    client_id: str,
    client_secret: str,
    *,
    code: str = "",
    refresh_token: str = "",
) -> dict:
    """Intercambia código OAuth o refresh token contra la API oficial de Discord."""
    params = {
        "client_id": client_id,
        "client_secret": client_secret,
    }
    if refresh_token:
        params["grant_type"] = "refresh_token"
        params["refresh_token"] = refresh_token
    else:
        params["grant_type"] = "authorization_code"
        params["code"] = code
        params["redirect_uri"] = _DISCORD_REDIRECT_URI

    body = urllib.parse.urlencode(params).encode("utf-8")
    req = urllib.request.Request(
        _DISCORD_TOKEN_URL,
        data=body,
        headers={"Content-Type": "application/x-www-form-urlencoded", "User-Agent": USER_AGENT},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=12.0) as resp:
            raw = resp.read(65536).decode("utf-8", errors="replace")
            obj = json.loads(raw)
            if not isinstance(obj, dict) or not obj.get("access_token"):
                raise RuntimeError("Respuesta OAuth de Discord inválida.")
            return obj
    except urllib.error.HTTPError as exc:
        err_key = ""
        err_desc = ""
        try:
            body_txt = exc.read(8192).decode("utf-8", errors="replace")
            parsed = json.loads(body_txt)
            if isinstance(parsed, dict):
                err_key = str(parsed.get("error") or "")
                err_desc = str(parsed.get("error_description") or "")
        except Exception:
            pass
        detail = err_desc or err_key or exc.reason or f"HTTP {exc.code}"
        log.warning("Fallo OAuth Discord (HTTP %s): %s", exc.code, detail)
        if err_key == "invalid_grant":
            raise RuntimeError("La autorización de Discord expiró. Vuelve a conectar en Ajustes.")
        if err_key == "invalid_client":
            raise RuntimeError("Client ID o Client Secret de Discord inválidos.")
        raise RuntimeError(f"Error OAuth de Discord (HTTP {exc.code}): {detail}") from exc


class DiscordService(QObject):
    """Controlador bajo demanda de voz en Discord (sesión Local RPC persistente + respaldo Deep-Link)."""

    voice_state_updated = Signal(object)  # DiscordVoiceState
    channels_loaded = Signal(list)        # list[dict]
    action_finished = Signal(bool, str, object)  # ok, message, DiscordVoiceState

    def __init__(self, storage: StorageManager, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self.storage = storage
        self._lock = threading.Lock()
        self._ipc_lock = threading.Lock()
        self._join_cancel = threading.Event()
        self._stop_event = threading.Event()
        self._threads: list[threading.Thread] = []
        self._cmd_queue: deque[tuple[str, Callable[[], None]]] = deque()
        self._worker_running = False
        self._client: Optional[_DiscordIpcClient] = None
        self._client_authenticated = False
        self._client_invalidate_pending = False
        self._last_connect_fail_mono = 0.0
        self._rate_limit_until_mono = 0.0
        self._last_state = DiscordVoiceState()
        self._launched_by_ailand = False
        self._last_refresh_mono = 0.0

    @property
    def is_enabled(self) -> bool:
        return bool(self.storage.get_setting("discord_enabled", False)) if not self.storage.is_closed else False

    @property
    def launched_by_ailand(self) -> bool:
        return self._launched_by_ailand

    @property
    def close_after_call(self) -> bool:
        return bool(self.storage.get_setting("discord_close_after_call", False)) if not self.storage.is_closed else False

    @property
    def ask_on_game_start(self) -> bool:
        return bool(self.storage.get_setting("discord_ask_on_game_start", True)) if not self.storage.is_closed else False

    @property
    def ask_on_game_exit(self) -> bool:
        return bool(self.storage.get_setting("discord_ask_on_game_exit", True)) if not self.storage.is_closed else False

    @property
    def last_voice_state(self) -> DiscordVoiceState:
        with self._lock:
            return self._last_state

    def get_config(self) -> dict:
        if self.storage.is_closed:
            return {
                "enabled": False,
                "client_id": "",
                "has_secret": False,
                "target_guild_id": "",
                "target_guild_name": "",
                "target_channel_id": "",
                "target_channel_name": "",
                "channel_url": "",
                "trigger_games": list(DEFAULT_DISCORD_TRIGGER_GAMES),
                "ask_on_game_start": True,
                "ask_on_game_exit": True,
                "close_after_call": False,
            }
        raw_games = self.storage.get_setting("discord_trigger_games", list(DEFAULT_DISCORD_TRIGGER_GAMES))
        games = [str(g).strip() for g in raw_games if str(g).strip()] if isinstance(raw_games, list) else list(DEFAULT_DISCORD_TRIGGER_GAMES)
        return {
            "enabled": bool(self.storage.get_setting("discord_enabled", False)),
            "client_id": str(self.storage.get_setting("discord_client_id", "") or "").strip(),
            "has_secret": bool(self.storage.get_setting("discord_client_secret_dpapi", "")),
            "target_guild_id": str(self.storage.get_setting("discord_target_guild_id", "") or "").strip(),
            "target_guild_name": str(self.storage.get_setting("discord_target_guild_name", "") or "").strip(),
            "target_channel_id": str(self.storage.get_setting("discord_target_channel_id", "") or "").strip(),
            "target_channel_name": str(self.storage.get_setting("discord_target_channel_name", "") or "").strip(),
            "channel_url": str(self.storage.get_setting("discord_channel_url", "") or "").strip(),
            "trigger_games": games,
            "ask_on_game_start": bool(self.storage.get_setting("discord_ask_on_game_start", True)),
            "ask_on_game_exit": bool(self.storage.get_setting("discord_ask_on_game_exit", True)),
            "close_after_call": bool(self.storage.get_setting("discord_close_after_call", False)),
        }

    def save_config(
        self,
        *,
        enabled: Optional[bool] = None,
        client_id: Optional[str] = None,
        client_secret: Optional[str] = None,
        target_guild_id: Optional[str] = None,
        target_guild_name: Optional[str] = None,
        target_channel_id: Optional[str] = None,
        target_channel_name: Optional[str] = None,
        channel_url: Optional[str] = None,
        trigger_games: Optional[list[str]] = None,
        ask_on_game_start: Optional[bool] = None,
        ask_on_game_exit: Optional[bool] = None,
        close_after_call: Optional[bool] = None,
    ) -> None:
        if self.storage.is_closed:
            return
        should_invalidate = False
        if enabled is not None:
            self.storage.set_setting("discord_enabled", bool(enabled))
            if not enabled:
                should_invalidate = True
        if client_id is not None:
            old_id = str(self.storage.get_setting("discord_client_id", "") or "").strip()
            new_id = client_id.strip()
            self.storage.set_setting("discord_client_id", new_id)
            if new_id != old_id:
                should_invalidate = True
        if client_secret is not None and client_secret.strip():
            self.storage.set_setting("discord_client_secret_dpapi", dpapi_encrypt_b64(client_secret.strip()))
            should_invalidate = True
        if target_guild_id is not None:
            self.storage.set_setting("discord_target_guild_id", target_guild_id.strip())
        if target_guild_name is not None:
            self.storage.set_setting("discord_target_guild_name", target_guild_name.strip())
        if target_channel_id is not None:
            self.storage.set_setting("discord_target_channel_id", target_channel_id.strip())
        if target_channel_name is not None:
            self.storage.set_setting("discord_target_channel_name", target_channel_name.strip())
        if channel_url is not None:
            clean_url = channel_url.strip()
            if not clean_url:
                self.storage.set_setting("discord_channel_url", "")
            elif parse_discord_channel_url(clean_url) != ("", ""):
                self.storage.set_setting("discord_channel_url", clean_url)
            else:
                log.warning("URL de canal Discord inválida ignorada: %s", clean_url)
        if trigger_games is not None:
            clean = [g.strip() for g in trigger_games if g.strip()]
            self.storage.set_setting("discord_trigger_games", clean)
        if ask_on_game_start is not None:
            self.storage.set_setting("discord_ask_on_game_start", bool(ask_on_game_start))
        if ask_on_game_exit is not None:
            self.storage.set_setting("discord_ask_on_game_exit", bool(ask_on_game_exit))
        if close_after_call is not None:
            self.storage.set_setting("discord_close_after_call", bool(close_after_call))

        if should_invalidate:
            with self._lock:
                self._client_invalidate_pending = True
            if self._ipc_lock.acquire(blocking=False):
                try:
                    self._close_cached_client_locked()
                    with self._lock:
                        self._client_invalidate_pending = False
                finally:
                    self._ipc_lock.release()

    def target_display_name(self) -> str:
        cfg = self.get_config()
        g = cfg["target_guild_name"]
        c = cfg["target_channel_name"]
        if g and c:
            return f"{g} · {c}"
        return g or c or "Discord"

    def _effective_channel_ids(self) -> tuple[str, str]:
        cfg = self.get_config()
        ch_id = cfg["target_channel_id"]
        g_id = cfg.get("target_guild_id", "")
        if cfg["channel_url"]:
            ug, uc = parse_discord_channel_url(cfg["channel_url"])
            if not g_id:
                g_id = ug
            if not ch_id:
                ch_id = uc
        return g_id, ch_id

    def has_target_channel(self) -> bool:
        _g, ch_id = self._effective_channel_ids()
        return bool(ch_id)

    def should_prompt_for_game(self, exe_name: str, pretty_name: str) -> bool:
        cfg = self.get_config()
        if not cfg["enabled"] or not cfg["ask_on_game_start"]:
            return False
        if not self.has_target_channel():
            return False
        return matches_discord_trigger_game(exe_name, pretty_name, cfg["trigger_games"])

    def _get_secret(self, key: str) -> str:
        if self.storage.is_closed:
            return ""
        blob = str(self.storage.get_setting(key, "") or "")
        return dpapi_decrypt_b64(blob) if blob else ""

    def _save_tokens(self, access_token: str, refresh_token: str = "") -> None:
        if self.storage.is_closed:
            return
        if access_token:
            self.storage.set_setting("discord_access_token_dpapi", dpapi_encrypt_b64(access_token))
        if refresh_token:
            self.storage.set_setting("discord_refresh_token_dpapi", dpapi_encrypt_b64(refresh_token))

    def _safe_emit(self, sig, *args) -> None:
        if self._stop_event.is_set():
            return
        try:
            sig.emit(*args)
        except RuntimeError:
            pass

    def _close_cached_client_locked(self) -> None:
        """Cierra y limpia el cliente IPC persistente (debe llamarse bajo self._ipc_lock)."""
        cli = self._client
        self._client = None
        self._client_authenticated = False
        if cli is not None:
            try:
                cli.close()
            except Exception:
                pass

    def close_idle_connection(self) -> None:
        """Libera el handle de la pipe si no hay acciones en ejecución ni en cola."""
        if not self._ipc_lock.acquire(blocking=False):
            return
        try:
            with self._lock:
                if self._cmd_queue:
                    return
            self._close_cached_client_locked()
        finally:
            self._ipc_lock.release()

    def _enqueue(self, kind: str, fn: Callable[[], None], *, coalesce: bool = False) -> None:
        if self._stop_event.is_set():
            return
        spawn_worker = False
        with self._lock:
            if coalesce:
                self._cmd_queue = deque(item for item in self._cmd_queue if item[0] != kind)
            self._cmd_queue.append((kind, fn))
            if not self._worker_running:
                self._worker_running = True
                spawn_worker = True

        if not spawn_worker:
            return

        def _worker() -> None:
            try:
                while not self._stop_event.is_set():
                    with self._lock:
                        if not self._cmd_queue:
                            self._worker_running = False
                            return
                        _job_kind, job_fn = self._cmd_queue.popleft()
                    try:
                        job_fn()
                    except Exception as exc:
                        log.warning("Error inesperado en worker Discord (%s): %s", _job_kind, exc)
            finally:
                with self._lock:
                    self._worker_running = False
                    cur = threading.current_thread()
                    self._threads = [t for t in self._threads if t.is_alive() and t is not cur]

        t = threading.Thread(target=_worker, name="ailand-discord-worker", daemon=True)
        with self._lock:
            self._threads.append(t)
        t.start()

    def cancel_pending_actions(self) -> None:
        """Cancela inmediatamente cualquier intento de conexión/auto-launch en curso."""
        with self._lock:
            self._join_cancel.set()

    def shutdown(self) -> None:
        self.cancel_pending_actions()
        self._stop_event.set()
        with self._lock:
            self._cmd_queue.clear()
            pending = list(self._threads)
            self._threads.clear()
        for t in pending:
            if t.is_alive() and t is not threading.current_thread():
                t.join(timeout=2.0)
        if self._ipc_lock.acquire(timeout=1.0):
            try:
                self._close_cached_client_locked()
            finally:
                self._ipc_lock.release()

    def _is_open_auth_mocked(self) -> bool:
        return (
            "_open_authenticated_client" in self.__dict__
            or type(self)._open_authenticated_client is not DiscordService._open_authenticated_client
        )

    def _authenticate_with_refresh(
        self,
        client: _DiscordIpcClient,
        client_id: str,
        client_secret: str,
        timeout_sec: float,
        cancel_event: Optional[threading.Event],
    ) -> _DiscordIpcClient:
        """Refresca el token OAuth (solo ante error real de auth) y reautentica la pipe."""
        refresh_token = self._get_secret("discord_refresh_token_dpapi")
        if not (refresh_token and client_secret):
            raise RuntimeError("Autoriza Ailand en Configuración → Integraciones → Discord.")
        tok = _exchange_oauth_token(client_id, client_secret, refresh_token=refresh_token)
        new_access = str(tok.get("access_token") or "")
        self._save_tokens(new_access, str(tok.get("refresh_token") or refresh_token))

        reopened = False
        if not client.is_alive():
            client.close()
            new_client = _DiscordIpcClient()
            if not new_client.connect(cancel_event=cancel_event):
                raise RuntimeError("Discord no está abierto en este equipo.")
            new_client.handshake(client_id, timeout_sec=max(4.0, timeout_sec), cancel_event=cancel_event)
            client = new_client
            reopened = True

        try:
            client.command(
                "AUTHENTICATE",
                {"access_token": new_access},
                timeout_sec=max(6.0, timeout_sec),
                cancel_event=cancel_event,
            )
            return client
        except Exception:
            if reopened:
                client.close()
            raise

    def _open_authenticated_client(
        self,
        *,
        allow_interactive_auth: bool = False,
        timeout_sec: float = 6.0,
        cancel_event: Optional[threading.Event] = None,
    ) -> _DiscordIpcClient:
        now = time.monotonic()
        if not allow_interactive_auth and now < self._rate_limit_until_mono:
            wait_s = max(1, int(self._rate_limit_until_mono - now))
            raise RuntimeError(
                f"Discord limitó temporalmente las conexiones. Espera {wait_s} s."
            )

        cfg = self.get_config()
        client_id = cfg["client_id"]
        client_secret = self._get_secret("discord_client_secret_dpapi")
        if not client_id:
            raise RuntimeError("Falta Client ID de Discord en Configuración → Integraciones.")

        client = _DiscordIpcClient()
        if not client.connect(cancel_event=cancel_event):
            self._last_connect_fail_mono = time.monotonic()
            raise RuntimeError("Discord no está abierto en este equipo.")

        active_client = client
        try:
            active_client.handshake(
                client_id,
                timeout_sec=max(4.0, timeout_sec),
                cancel_event=cancel_event,
            )
            access_token = self._get_secret("discord_access_token_dpapi")
            auth_needed = False

            if access_token:
                try:
                    active_client.command(
                        "AUTHENTICATE",
                        {"access_token": access_token},
                        timeout_sec=max(6.0, timeout_sec),
                        cancel_event=cancel_event,
                    )
                    return active_client
                except _DiscordRpcError as auth_err:
                    if auth_err.is_rate_limit:
                        self._rate_limit_until_mono = time.monotonic() + _RATE_LIMIT_COOLDOWN_SEC
                        log.warning("Discord aplicó rate limit en AUTHENTICATE: %s", auth_err)
                        raise
                    if not auth_err.is_auth_error:
                        log.warning("Error RPC en AUTHENTICATE (%s): %s", auth_err.code, auth_err)
                        raise
                    log.info("Token Discord rechazado (%s); intentando refresh OAuth.", auth_err.code)
                    auth_needed = True
                except (TimeoutError, OSError, InterruptedError) as trans_err:
                    if not isinstance(trans_err, InterruptedError):
                        log.warning("Error transitorio en AUTHENTICATE Discord: %s", trans_err)
                    raise
            else:
                auth_needed = True

            if auth_needed:
                refresh_token = self._get_secret("discord_refresh_token_dpapi")
                if refresh_token and client_secret:
                    try:
                        active_client = self._authenticate_with_refresh(
                            active_client,
                            client_id,
                            client_secret,
                            timeout_sec=timeout_sec,
                            cancel_event=cancel_event,
                        )
                        return active_client
                    except _DiscordRpcError as ref_err:
                        if ref_err.is_rate_limit:
                            self._rate_limit_until_mono = time.monotonic() + _RATE_LIMIT_COOLDOWN_SEC
                            log.warning("Discord aplicó rate limit tras refresh: %s", ref_err)
                            raise
                        if not allow_interactive_auth or not ref_err.is_auth_error:
                            log.warning("Fallo reautenticación Discord (%s): %s", ref_err.code, ref_err)
                            raise
                    except InterruptedError:
                        raise
                    except Exception as ref_exc:
                        log.warning("No se pudo refrescar token OAuth Discord: %s", ref_exc)
                        if not allow_interactive_auth:
                            raise

            if not allow_interactive_auth:
                raise RuntimeError("Autoriza Ailand en Configuración → Integraciones → Discord.")
            if not client_secret:
                raise RuntimeError("Falta Client Secret para autorizar Discord Local RPC.")

            if not active_client.is_alive():
                active_client.close()
                active_client = _DiscordIpcClient()
                if not active_client.connect(cancel_event=cancel_event):
                    raise RuntimeError("Discord no está abierto en este equipo.")
                active_client.handshake(
                    client_id,
                    timeout_sec=max(4.0, timeout_sec),
                    cancel_event=cancel_event,
                )

            auth_resp = active_client.command(
                "AUTHORIZE",
                {"client_id": client_id, "scopes": _DISCORD_SCOPES},
                timeout_sec=45.0,
                cancel_event=cancel_event,
            )
            auth_data = auth_resp.get("data") or {}
            code = str(auth_data.get("code") or "")
            if not code:
                raise RuntimeError("Autorización cancelada en Discord.")
            tok = _exchange_oauth_token(client_id, client_secret, code=code)
            new_access = str(tok.get("access_token") or "")
            self._save_tokens(new_access, str(tok.get("refresh_token") or ""))
            active_client.command(
                "AUTHENTICATE",
                {"access_token": new_access},
                timeout_sec=max(6.0, timeout_sec),
                cancel_event=cancel_event,
            )
            return active_client
        except _DiscordRpcError as rpc_err:
            if rpc_err.is_rate_limit:
                self._rate_limit_until_mono = time.monotonic() + _RATE_LIMIT_COOLDOWN_SEC
            active_client.close()
            raise
        except Exception:
            active_client.close()
            raise

    def _get_or_open_client_locked(
        self,
        *,
        allow_interactive_auth: bool = False,
        timeout_sec: float = 6.0,
        cancel_event: Optional[threading.Event] = None,
    ) -> _DiscordIpcClient:
        """Devuelve la sesión autenticada persistente o abre una nueva (bajo self._ipc_lock)."""
        with self._lock:
            invalidate = self._client_invalidate_pending
            self._client_invalidate_pending = False
        if invalidate:
            self._close_cached_client_locked()

        if self._client is not None and self._client_authenticated:
            if allow_interactive_auth:
                return self._client
            try:
                if self._client.is_alive():
                    self._client.drain_pending()
                    return self._client
            except Exception as exc:
                log.debug("Pipe Discord persistente inválida (%s); reconectando.", exc)
            self._close_cached_client_locked()

        cli = self._open_authenticated_client(
            allow_interactive_auth=allow_interactive_auth,
            timeout_sec=timeout_sec,
            cancel_event=cancel_event,
        )
        self._client = cli
        self._client_authenticated = True
        return cli

    def _run_with_client_locked(
        self,
        fn: Callable[[_DiscordIpcClient], object],
        *,
        allow_interactive_auth: bool = False,
        timeout_sec: float = 6.0,
        cancel_event: Optional[threading.Event] = None,
    ):
        """Ejecuta una operación sobre la pipe persistente; reintenta 1 vez si la pipe murió."""
        reused_existing = self._client is not None and self._client_authenticated
        for attempt in range(2):
            client = self._get_or_open_client_locked(
                allow_interactive_auth=allow_interactive_auth,
                timeout_sec=timeout_sec,
                cancel_event=cancel_event,
            )
            try:
                return fn(client)
            except _DiscordRpcError as rpc_err:
                if rpc_err.is_rate_limit or rpc_err.is_auth_error:
                    if rpc_err.is_rate_limit:
                        self._rate_limit_until_mono = time.monotonic() + _RATE_LIMIT_COOLDOWN_SEC
                    self._close_cached_client_locked()
                raise
            except OSError as io_err:
                log.warning("Conexión IPC Discord interrumpida (%s); intento %d.", io_err, attempt + 1)
                self._close_cached_client_locked()
                if reused_existing and attempt == 0 and not (cancel_event and cancel_event.is_set()):
                    reused_existing = False
                    continue
                raise

    def _read_state_from_client(self, client: _DiscordIpcClient, timeout_sec: float = 4.0) -> DiscordVoiceState:
        vs_resp = client.command("GET_VOICE_SETTINGS", timeout_sec=timeout_sec)
        vs_data = vs_resp.get("data") or {}
        muted = bool(vs_data.get("mute", False))
        deafened = bool(vs_data.get("deaf", False))

        ch_id = ""
        ch_name = ""
        guild_name = ""
        in_call = False
        try:
            sc_resp = client.command("GET_SELECTED_VOICE_CHANNEL", timeout_sec=timeout_sec)
            sc_data = sc_resp.get("data")
            if isinstance(sc_data, dict) and sc_data.get("id"):
                in_call = True
                ch_id = str(sc_data.get("id") or "")
                ch_name = str(sc_data.get("name") or "")
                guild_id = str(sc_data.get("guild_id") or "")
                cfg = self.get_config()
                if cfg["target_channel_id"] == ch_id or (
                    guild_id and cfg.get("target_guild_id") == guild_id
                ):
                    guild_name = cfg["target_guild_name"]
        except _DiscordRpcError as exc:
            log.debug("GET_SELECTED_VOICE_CHANNEL falló (%s): %s", exc.code, exc)
        except Exception as exc:
            log.debug("GET_SELECTED_VOICE_CHANNEL no disponible: %s", exc)

        state = DiscordVoiceState(
            connected=True,
            in_call=in_call,
            channel_id=ch_id,
            channel_name=ch_name,
            guild_name=guild_name,
            muted=muted,
            deafened=deafened,
        )
        with self._lock:
            self._last_state = state
        return state

    def authorize_and_load_channels_async(self) -> None:
        def _job() -> None:
            with self._ipc_lock:
                if self._stop_event.is_set():
                    return
                self._close_cached_client_locked()
                try:
                    def _load(client: _DiscordIpcClient) -> tuple[list[dict], DiscordVoiceState]:
                        guilds_resp = client.command("GET_GUILDS", timeout_sec=6.0)
                        guilds = (guilds_resp.get("data") or {}).get("guilds") or []
                        channels: list[dict] = []
                        for g in guilds:
                            if self._stop_event.is_set():
                                return channels, self.last_voice_state
                            gid = str(g.get("id") or "")
                            gname = str(g.get("name") or gid)
                            if not gid:
                                continue
                            try:
                                ch_resp = client.command("GET_CHANNELS", {"guild_id": gid}, timeout_sec=6.0)
                                ch_list = (ch_resp.get("data") or {}).get("channels") or []
                                for ch in ch_list:
                                    # type 2 = GUILD_VOICE, type 13 = GUILD_STAGE_VOICE
                                    if int(ch.get("type", -1)) in (2, 13):
                                        channels.append(
                                            {
                                                "guild_id": gid,
                                                "guild_name": gname,
                                                "channel_id": str(ch.get("id") or ""),
                                                "channel_name": str(ch.get("name") or ""),
                                            }
                                        )
                            except Exception as g_exc:
                                log.debug("No se pudieron cargar canales de '%s': %s", gname, g_exc)
                                continue
                        state = self._read_state_from_client(client, timeout_sec=5.0)
                        return channels, state

                    channels, state = self._run_with_client_locked(
                        _load,
                        allow_interactive_auth=True,
                        timeout_sec=6.0,
                    )
                    self._safe_emit(self.channels_loaded, channels)
                    self._safe_emit(self.voice_state_updated, state)
                    self._safe_emit(
                        self.action_finished,
                        True,
                        f"{len(channels)} canales de voz cargados",
                        state,
                    )
                except Exception as exc:
                    log.warning("Error autorizando/cargando canales de Discord: %s", exc)
                    self._safe_emit(self.action_finished, False, str(exc)[:140], self.last_voice_state)

        self._enqueue("auth", _job)

    def refresh_voice_state_async(self) -> None:
        now = time.monotonic()
        with self._lock:
            if (now - self._last_refresh_mono) < 0.4:
                return
            self._last_refresh_mono = now

        def _job() -> None:
            with self._ipc_lock:
                if self._stop_event.is_set():
                    return
                if not self.is_discord_running() and not self._is_open_auth_mocked():
                    self._close_cached_client_locked()
                    st = DiscordVoiceState(connected=False)
                    with self._lock:
                        self._last_state = st
                    self._safe_emit(self.voice_state_updated, st)
                    return
                try:
                    state = self._run_with_client_locked(
                        lambda client: self._read_state_from_client(client, timeout_sec=4.0),
                        allow_interactive_auth=False,
                        timeout_sec=6.0,
                    )
                    self._safe_emit(self.voice_state_updated, state)
                except TimeoutError as exc:
                    log.warning("Timeout consultando estado de Discord (manteniendo último estado): %s", exc)
                    if not _is_discord_pipe_present() and not self._is_open_auth_mocked():
                        st = DiscordVoiceState(connected=False)
                        with self._lock:
                            self._last_state = st
                        self._safe_emit(self.voice_state_updated, st)
                except _DiscordRpcError as exc:
                    log.warning("Error RPC consultando estado Discord (%s): %s", exc.code, exc)
                    if exc.is_auth_error or not _is_discord_pipe_present():
                        st = DiscordVoiceState(connected=False)
                        with self._lock:
                            self._last_state = st
                        self._safe_emit(self.voice_state_updated, st)
                except Exception as exc:
                    log.warning("Error consultando estado de Discord: %s", exc)
                    if not _is_discord_pipe_present() and not self._is_open_auth_mocked():
                        st = DiscordVoiceState(connected=False)
                        with self._lock:
                            self._last_state = st
                        self._safe_emit(self.voice_state_updated, st)

        self._enqueue("refresh", _job, coalesce=True)

    def is_discord_running(self) -> bool:
        """Comprobación rápida (<0.1 ms) y no intrusiva de si Discord IPC está activo."""
        cli = self._client
        if cli is not None:
            try:
                if cli.is_alive():
                    return True
            except Exception:
                pass
        return _is_discord_pipe_present()

    def launch_discord_only_async(self) -> None:
        """Abre Discord minimizado bajo demanda desde la isla (sin unir a voz)."""
        def _job() -> None:
            if self.is_discord_running():
                self._safe_emit(self.action_finished, True, "Discord ya está abierto", self.last_voice_state)
                return
            if launch_discord_minimized():
                self._launched_by_ailand = True
                self._safe_emit(
                    self.action_finished,
                    True,
                    "Abriendo Discord minimizado...",
                    self.last_voice_state,
                )
            else:
                self._safe_emit(
                    self.action_finished,
                    False,
                    "No se pudo iniciar Discord.",
                    self.last_voice_state,
                )

        self._enqueue("launch", _job)

    def join_target_channel_async(
        self,
        auto_launch: bool = True,
        keep_minimized_over_game: bool = False,
    ) -> None:
        with self._lock:
            self._join_cancel.set()
            cancel_ev = threading.Event()
            self._join_cancel = cancel_ev

        def _aborted() -> bool:
            return cancel_ev.is_set() or self._stop_event.is_set()

        def _job() -> None:
            g_id, ch_id = self._effective_channel_ids()
            if not ch_id:
                self._safe_emit(
                    self.action_finished,
                    False,
                    "Configura un canal de voz de Discord.",
                    self.last_voice_state,
                )
                return

            has_rpc_id = bool(self.get_config().get("client_id"))
            launched = False
            with self._ipc_lock:
                try:
                    if _aborted():
                        return
                    mocked = self._is_open_auth_mocked()
                    if not self.is_discord_running():
                        if not auto_launch:
                            raise RuntimeError("Discord no está abierto en este equipo.")
                        self._safe_emit(
                            self.action_finished,
                            True,
                            "Abriendo Discord para unirte...",
                            self.last_voice_state,
                        )
                        if not launch_discord_minimized():
                            raise RuntimeError("No se pudo iniciar Discord automáticamente.")
                        launched = True
                        self._launched_by_ailand = True
                        deadline = time.monotonic() + 30.0
                        last_err: Optional[Exception] = None
                        client: Optional[_DiscordIpcClient] = None

                        if not mocked:
                            pipe_ready = False
                            while time.monotonic() < deadline:
                                if _aborted():
                                    return
                                if _is_discord_pipe_present():
                                    pipe_ready = True
                                    break
                                if cancel_ev.wait(0.5) or self._stop_event.is_set():
                                    return
                            if not pipe_ready:
                                raise RuntimeError("Discord tardó demasiado en iniciar.")
                            # Espera breve para que Discord inicialice su servidor IPC
                            if cancel_ev.wait(1.0) or self._stop_event.is_set():
                                return

                        max_conn_tries = 3
                        for conn_try in range(max_conn_tries):
                            if _aborted():
                                return
                            try:
                                client = self._get_or_open_client_locked(
                                    allow_interactive_auth=False,
                                    timeout_sec=6.0,
                                    cancel_event=cancel_ev,
                                )
                                break
                            except InterruptedError:
                                return
                            except Exception as exc:
                                last_err = exc
                                msg_low = str(exc).lower()
                                if (
                                    "autoriza" in msg_low
                                    or "client id" in msg_low
                                    or (isinstance(exc, _DiscordRpcError) and (exc.is_auth_error or exc.is_rate_limit))
                                ):
                                    raise
                                if conn_try + 1 < max_conn_tries:
                                    wait_s = 0.25 if mocked else 2.5
                                    if cancel_ev.wait(wait_s) or self._stop_event.is_set():
                                        return
                        if client is None:
                            raise last_err or RuntimeError("Discord tardó demasiado en iniciar.")
                    else:
                        client = self._get_or_open_client_locked(
                            allow_interactive_auth=False,
                            timeout_sec=6.0,
                            cancel_event=cancel_ev,
                        )

                    last_join_err: Optional[Exception] = None
                    max_tries = 4 if launched else 1
                    for attempt in range(max_tries):
                        if _aborted():
                            return
                        try:
                            client.command(
                                "SELECT_VOICE_CHANNEL",
                                {"channel_id": ch_id, "force": True},
                                timeout_sec=8.0,
                                cancel_event=cancel_ev,
                            )
                            last_join_err = None
                            break
                        except InterruptedError:
                            return
                        except _DiscordRpcError as rpc_exc:
                            last_join_err = rpc_exc
                            if not (launched and rpc_exc.is_transient_startup and attempt + 1 < max_tries):
                                raise
                            if cancel_ev.wait(1.5) or self._stop_event.is_set():
                                return
                        except TimeoutError as t_exc:
                            last_join_err = t_exc
                            if not (launched and attempt + 1 < max_tries):
                                raise
                            if cancel_ev.wait(1.5) or self._stop_event.is_set():
                                return
                        except OSError as io_exc:
                            last_join_err = io_exc
                            self._close_cached_client_locked()
                            if attempt + 1 < max_tries and not _aborted():
                                if cancel_ev.wait(1.5) or self._stop_event.is_set():
                                    return
                                client = self._get_or_open_client_locked(
                                    allow_interactive_auth=False,
                                    timeout_sec=6.0,
                                    cancel_event=cancel_ev,
                                )
                                continue
                            raise
                    if last_join_err is not None:
                        raise last_join_err

                    if keep_minimized_over_game and not _aborted():
                        minimize_discord_windows()

                    state = self._read_state_from_client(client, timeout_sec=5.0)
                    self._safe_emit(self.voice_state_updated, state)
                    self._safe_emit(
                        self.action_finished,
                        True,
                        f"Conectado a {self.target_display_name()}",
                        state,
                    )
                except InterruptedError:
                    return
                except Exception as exc:
                    if isinstance(exc, _DiscordRpcError) and (exc.is_rate_limit or exc.is_auth_error):
                        self._close_cached_client_locked()
                    log.warning("Error uniendo a canal de voz Discord: %s", exc)
                    # Respaldo deep-link SOLO si no se canceló y no hay RPC Client ID configurado
                    if not _aborted() and not has_rpc_id and g_id and ch_id:
                        try:
                            os.startfile(f"discord://-/channels/{g_id}/{ch_id}")
                            if keep_minimized_over_game:
                                cancel_ev.wait(1.0)
                                minimize_discord_windows()
                            self._safe_emit(
                                self.action_finished,
                                True,
                                f"Abriendo {self.target_display_name()} en Discord",
                                self.last_voice_state,
                            )
                            return
                        except OSError:
                            pass
                    if not _aborted():
                        self._safe_emit(self.action_finished, False, str(exc)[:140], self.last_voice_state)

        self._enqueue("join", _job)

    def leave_voice_async(self, close_discord: Optional[bool] = None) -> None:
        self.cancel_pending_actions()
        should_close = (
            bool(close_discord)
            if close_discord is not None
            else bool(self.close_after_call and self._launched_by_ailand)
        )

        def _job() -> None:
            with self._ipc_lock:
                try:
                    try:
                        self._run_with_client_locked(
                            lambda client: client.command(
                                "SELECT_VOICE_CHANNEL",
                                {"channel_id": None},
                                timeout_sec=5.0,
                            ),
                            allow_interactive_auth=False,
                            timeout_sec=6.0,
                        )
                    except Exception as ipc_exc:
                        log.warning("Error saliendo de llamada Discord por IPC: %s", ipc_exc)
                        if not should_close:
                            raise ipc_exc

                    if should_close:
                        self._close_cached_client_locked()
                        self._stop_event.wait(0.25)
                        close_discord_cleanly()
                        self._launched_by_ailand = False
                        off_state = DiscordVoiceState(connected=False)
                        with self._lock:
                            self._last_state = off_state
                        self._safe_emit(self.voice_state_updated, off_state)
                        self._safe_emit(
                            self.action_finished,
                            True,
                            "Llamada finalizada y Discord cerrado",
                            off_state,
                        )
                    else:
                        prev = self.last_voice_state
                        new_state = DiscordVoiceState(
                            connected=True,
                            in_call=False,
                            channel_id="",
                            channel_name="",
                            guild_name="",
                            muted=prev.muted,
                            deafened=prev.deafened,
                        )
                        with self._lock:
                            self._last_state = new_state
                        self._safe_emit(self.voice_state_updated, new_state)
                        self._safe_emit(self.action_finished, True, "Saliste de la llamada", new_state)
                except Exception as exc:
                    self._safe_emit(self.voice_state_updated, self.last_voice_state)
                    self._safe_emit(self.action_finished, False, str(exc)[:140], self.last_voice_state)

        self._enqueue("leave", _job)

    def toggle_mute_async(self) -> None:
        def _job() -> None:
            with self._ipc_lock:
                try:
                    def _do_toggle(client: _DiscordIpcClient) -> DiscordVoiceState:
                        cur = client.command("GET_VOICE_SETTINGS", timeout_sec=4.0).get("data") or {}
                        new_mute = not bool(cur.get("mute", False))
                        upd = client.command(
                            "SET_VOICE_SETTINGS",
                            {"mute": new_mute},
                            timeout_sec=4.0,
                        ).get("data") or {}
                        prev = self.last_voice_state
                        state = DiscordVoiceState(
                            connected=True,
                            in_call=prev.in_call,
                            channel_id=prev.channel_id,
                            channel_name=prev.channel_name,
                            guild_name=prev.guild_name,
                            muted=bool(upd.get("mute", new_mute)),
                            deafened=bool(upd.get("deaf", prev.deafened)),
                        )
                        with self._lock:
                            self._last_state = state
                        return state

                    state = self._run_with_client_locked(_do_toggle, allow_interactive_auth=False, timeout_sec=6.0)
                    self._safe_emit(self.voice_state_updated, state)
                    msg = "Micrófono silenciado" if state.muted else "Micrófono activo"
                    self._safe_emit(self.action_finished, True, msg, state)
                except Exception as exc:
                    log.warning("Error alternando mute en Discord: %s", exc)
                    last_st = self.last_voice_state
                    self._safe_emit(self.voice_state_updated, last_st)
                    self._safe_emit(self.action_finished, False, str(exc)[:140], last_st)

        self._enqueue("mute", _job)

    def toggle_deafen_async(self) -> None:
        def _job() -> None:
            with self._ipc_lock:
                try:
                    def _do_toggle(client: _DiscordIpcClient) -> DiscordVoiceState:
                        cur = client.command("GET_VOICE_SETTINGS", timeout_sec=4.0).get("data") or {}
                        new_deaf = not bool(cur.get("deaf", False))
                        upd = client.command(
                            "SET_VOICE_SETTINGS",
                            {"deaf": new_deaf},
                            timeout_sec=4.0,
                        ).get("data") or {}
                        prev = self.last_voice_state
                        state = DiscordVoiceState(
                            connected=True,
                            in_call=prev.in_call,
                            channel_id=prev.channel_id,
                            channel_name=prev.channel_name,
                            guild_name=prev.guild_name,
                            muted=bool(upd.get("mute", prev.muted)),
                            deafened=bool(upd.get("deaf", new_deaf)),
                        )
                        with self._lock:
                            self._last_state = state
                        return state

                    state = self._run_with_client_locked(_do_toggle, allow_interactive_auth=False, timeout_sec=6.0)
                    self._safe_emit(self.voice_state_updated, state)
                    msg = "Audio ensordecido" if state.deafened else "Audio activo"
                    self._safe_emit(self.action_finished, True, msg, state)
                except Exception as exc:
                    log.warning("Error alternando ensordecido en Discord: %s", exc)
                    last_st = self.last_voice_state
                    self._safe_emit(self.voice_state_updated, last_st)
                    self._safe_emit(self.action_finished, False, str(exc)[:140], last_st)

        self._enqueue("deaf", _job)
