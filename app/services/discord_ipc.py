"""Transporte IPC Named Pipe de Discord, utilidades de proceso y framing binario."""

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
import uuid
import winreg
from ctypes import wintypes
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

from app.services.win32_common import (
    INVALID_HANDLE_VALUE as _INVALID_HANDLE_VALUE,
    PROCESSENTRY32W as _PROCESSENTRY32W,
)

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
_MAX_IPC_PAYLOAD_BYTES = 4 * 1024 * 1024
_RUN_REG_PATH = r"Software\Microsoft\Windows\CurrentVersion\Run"
_DISCORD_RUN_VALUE_NAMES: tuple[str, ...] = ("Discord", "com.squirrel.Discord.Discord")
_DISCORD_EXE_NAMES: frozenset[str] = frozenset({"discord.exe", "discordptb.exe", "discordcanary.exe"})
_SW_MINIMIZE = 6
_WM_CLOSE = 0x0010
_AUTH_ERROR_CODES: frozenset[int] = frozenset({4003, 4006, 4009})
_AUTH_ERROR_MARKERS: tuple[str, ...] = (
    "invalid token",
    "token revoked",
    "unauthorized",
    "not authenticated",
    "invalid access token",
)
_TRANSIENT_STARTUP_CODES: frozenset[int] = frozenset({1000, 4005, 5001, 5002})
_LIVE_VOICE_EVENTS: frozenset[str] = frozenset({"VOICE_SETTINGS_UPDATE", "VOICE_CHANNEL_SELECT"})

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
_user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
_user32.PostMessageW.restype = wintypes.BOOL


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
    """Enumera pipes discord-ipc-* sin abrirlas."""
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
    body = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return struct.pack("<II", int(opcode), len(body)) + body


def decode_ipc_frame(data: bytes) -> tuple[int, dict]:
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
    m = _CHANNEL_URL_RE.search((url or "").strip())
    if not m:
        return "", ""
    return m.group(1), m.group(2)


def find_discord_launch_command() -> Optional[list[str]]:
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


def close_discord_cleanly(
    *,
    allow_force_kill: bool = False,
    graceful_timeout_sec: float = 1.5,
) -> bool:
    """Envía WM_CLOSE a ventanas Discord y solo usa TerminateProcess con autorización explícita."""
    pids = _find_discord_pids()
    if not pids:
        return False
    target_pids = set(pids)
    try:
        def _enum_close(hwnd, _lparam):
            pid_dw = wintypes.DWORD(0)
            _user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid_dw))
            if int(pid_dw.value) in target_pids:
                _user32.PostMessageW(hwnd, _WM_CLOSE, 0, 0)
            return True

        _user32.EnumWindows(_WNDENUMPROC(_enum_close), 0)
    except Exception:
        pass

    deadline = time.monotonic() + max(0.05, float(graceful_timeout_sec))
    leftover: list[int] = []
    while True:
        leftover = _find_discord_pids()
        if not leftover:
            return True
        if time.monotonic() >= deadline:
            break
        time.sleep(0.05)

    if not allow_force_kill:
        log.info(
            "Discord no cerró tras WM_CLOSE (%.2fs); se omite TerminateProcess sin autorización explícita.",
            graceful_timeout_sec,
        )
        return False

    for pid in leftover:
        h_proc = _kernel32.OpenProcess(0x0001, False, int(pid))  # PROCESS_TERMINATE
        if h_proc:
            try:
                _kernel32.TerminateProcess(h_proc, 0)
            except Exception:
                pass
            finally:
                _kernel32.CloseHandle(h_proc)
    return True


def matches_discord_trigger_game(
    exe_name: str,
    pretty_name: str,
    configured_games: list[str] | tuple[str, ...],
) -> bool:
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
    """Cliente robusto de Named Pipe de Discord en Windows con soporte de eventos push."""

    supports_live_events = True

    def __init__(self) -> None:
        self._handle: Optional[int] = None
        self._k32 = _kernel32

    @property
    def is_connected(self) -> bool:
        return self._handle is not None

    def is_alive(self) -> bool:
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

    @staticmethod
    def _maybe_dispatch_event(data: dict, on_event: Optional[Callable[[str, dict], None]]) -> None:
        if on_event is None or not isinstance(data, dict):
            return
        evt = str(data.get("evt") or "")
        if data.get("cmd") == "DISPATCH" or evt in _LIVE_VOICE_EVENTS:
            payload = data.get("data")
            try:
                on_event(evt, payload if isinstance(payload, dict) else {})
            except Exception as exc:
                log.debug("Error manejando evento Discord '%s': %s", evt, exc)

    def drain_pending(
        self,
        max_frames: int = 32,
        on_event: Optional[Callable[[str, dict], None]] = None,
    ) -> None:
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
            if op == IPC_OP_FRAME:
                self._maybe_dispatch_event(data, on_event)

    def poll_events(self, on_event: Callable[[str, dict], None], max_frames: int = 16) -> int:
        """Lee de forma no bloqueante los frames push disponibles en la pipe."""
        count = 0
        for _ in range(max_frames):
            if self._available_bytes() == 0:
                break
            op, data = self.read_frame(timeout_sec=0.5)
            if op == IPC_OP_PING:
                self.send_frame(IPC_OP_PONG, data)
                continue
            if op == IPC_OP_CLOSE:
                code, msg = _extract_rpc_error(data, "Discord cerró la conexión IPC.")
                if code:
                    raise _DiscordRpcError(code, msg)
                raise OSError(msg)
            if op == IPC_OP_FRAME:
                self._maybe_dispatch_event(data, on_event)
                count += 1
        return count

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
        on_event: Optional[Callable[[str, dict], None]] = None,
    ) -> dict:
        self.drain_pending(on_event=on_event)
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
            if op == IPC_OP_FRAME:
                if data.get("nonce") == nonce:
                    if data.get("evt") == "ERROR":
                        code, err_msg = _extract_rpc_error(data, f"Error Discord en {cmd}")
                        raise _DiscordRpcError(code, err_msg)
                    return data
                self._maybe_dispatch_event(data, on_event)
        raise TimeoutError(f"Sin respuesta de Discord para {cmd}.")

    def subscribe(
        self,
        event_name: str,
        args: Optional[dict] = None,
        timeout_sec: float = 4.0,
        cancel_event: Optional[threading.Event] = None,
        on_event: Optional[Callable[[str, dict], None]] = None,
    ) -> dict:
        self.drain_pending(on_event=on_event)
        nonce = uuid.uuid4().hex
        msg: dict = {"cmd": "SUBSCRIBE", "evt": event_name, "nonce": nonce}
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
            if op == IPC_OP_FRAME:
                if data.get("nonce") == nonce:
                    if data.get("evt") == "ERROR":
                        code, err_msg = _extract_rpc_error(data, f"Error suscribiendo {event_name}")
                        raise _DiscordRpcError(code, err_msg)
                    return data
                self._maybe_dispatch_event(data, on_event)
        raise TimeoutError(f"Sin respuesta de Discord al suscribir {event_name}.")
