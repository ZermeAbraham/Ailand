"""Servicio ligero de integración con Discord vía Local RPC (Named Pipe) y respaldo Deep-Link.

Solo abre la tubería local bajo demanda (0% CPU y 0 hilos persistentes en reposo o juego).
Todas las credenciales y tokens OAuth se guardan cifrados localmente con Windows DPAPI.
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
import urllib.parse
import urllib.request
import uuid
from ctypes import wintypes
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

from PySide6.QtCore import QObject, Signal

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
_INVALID_HANDLE_VALUE = wintypes.HANDLE(-1).value
_MAX_IPC_PAYLOAD_BYTES = 4 * 1024 * 1024
_DISCORD_TOKEN_URL = "https://discord.com/api/oauth2/token"
_DISCORD_REDIRECT_URI = "http://127.0.0.1"
_DISCORD_SCOPES = ["rpc", "rpc.voice.read", "rpc.voice.write"]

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
    """Cliente mínimo de Named Pipe de Discord en Windows usando ctypes puro."""

    def __init__(self) -> None:
        self._handle: Optional[int] = None
        self._k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self._k32.CreateFileW.argtypes = [
            wintypes.LPCWSTR,
            wintypes.DWORD,
            wintypes.DWORD,
            ctypes.c_void_p,
            wintypes.DWORD,
            wintypes.DWORD,
            wintypes.HANDLE,
        ]
        self._k32.CreateFileW.restype = wintypes.HANDLE
        self._k32.ReadFile.argtypes = [
            wintypes.HANDLE,
            ctypes.c_void_p,
            wintypes.DWORD,
            ctypes.POINTER(wintypes.DWORD),
            ctypes.c_void_p,
        ]
        self._k32.ReadFile.restype = wintypes.BOOL
        self._k32.WriteFile.argtypes = [
            wintypes.HANDLE,
            ctypes.c_void_p,
            wintypes.DWORD,
            ctypes.POINTER(wintypes.DWORD),
            ctypes.c_void_p,
        ]
        self._k32.WriteFile.restype = wintypes.BOOL
        self._k32.PeekNamedPipe.argtypes = [
            wintypes.HANDLE,
            ctypes.c_void_p,
            wintypes.DWORD,
            ctypes.POINTER(wintypes.DWORD),
            ctypes.POINTER(wintypes.DWORD),
            ctypes.POINTER(wintypes.DWORD),
        ]
        self._k32.PeekNamedPipe.restype = wintypes.BOOL
        self._k32.CloseHandle.argtypes = [wintypes.HANDLE]
        self._k32.CloseHandle.restype = wintypes.BOOL

    def connect(self) -> bool:
        for idx in range(10):
            pipe_path = rf"\\.\pipe\discord-ipc-{idx}"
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
        return False

    def close(self) -> None:
        if self._handle is not None:
            try:
                self._k32.CloseHandle(wintypes.HANDLE(self._handle))
            except Exception:
                pass
            self._handle = None

    def _read_exact(self, count: int) -> bytes:
        if self._handle is None:
            raise OSError("Pipe de Discord cerrada.")
        buf = bytearray()
        h = wintypes.HANDLE(self._handle)
        while len(buf) < count:
            need = count - len(buf)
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

    def read_frame(self) -> tuple[int, dict]:
        header = self._read_exact(8)
        opcode, length = struct.unpack("<II", header)
        if length > _MAX_IPC_PAYLOAD_BYTES:
            raise ValueError("Respuesta IPC demasiado grande.")
        body = self._read_exact(length) if length > 0 else b"{}"
        return decode_ipc_frame(header + body)

    def handshake(self, client_id: str) -> dict:
        self.send_frame(IPC_OP_HANDSHAKE, {"v": 1, "client_id": client_id})
        for _ in range(4):
            op, data = self.read_frame()
            if op == IPC_OP_PING:
                self.send_frame(IPC_OP_PONG, data)
                continue
            if op == IPC_OP_FRAME:
                return data
        raise OSError("Discord no respondió al handshake.")

    def command(self, cmd: str, args: Optional[dict] = None) -> dict:
        nonce = uuid.uuid4().hex
        msg: dict = {"cmd": cmd, "nonce": nonce}
        if args is not None:
            msg["args"] = args
        self.send_frame(IPC_OP_FRAME, msg)
        for _ in range(12):
            op, data = self.read_frame()
            if op == IPC_OP_PING:
                self.send_frame(IPC_OP_PONG, data)
                continue
            if op == IPC_OP_CLOSE:
                raise OSError("Discord cerró la conexión IPC.")
            if op == IPC_OP_FRAME and data.get("nonce") == nonce:
                if data.get("evt") == "ERROR":
                    err_obj = data.get("data") or {}
                    err_msg = err_obj.get("message") if isinstance(err_obj, dict) else str(err_obj)
                    raise RuntimeError(err_msg or f"Error Discord en {cmd}")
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
        headers={"Content-Type": "application/x-www-form-urlencoded", "User-Agent": "Ailand/4.5"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=12.0) as resp:
        raw = resp.read(65536).decode("utf-8", errors="replace")
        obj = json.loads(raw)
        if not isinstance(obj, dict) or not obj.get("access_token"):
            raise RuntimeError("Respuesta OAuth de Discord inválida.")
        return obj


class DiscordService(QObject):
    """Controlador bajo demanda de voz en Discord (Local RPC + respaldo Deep-Link)."""

    voice_state_updated = Signal(object)  # DiscordVoiceState
    channels_loaded = Signal(list)        # list[dict]
    action_finished = Signal(bool, str, object)  # ok, message, DiscordVoiceState

    def __init__(self, storage: StorageManager, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self.storage = storage
        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._threads: list[threading.Thread] = []
        self._last_state = DiscordVoiceState()

    @property
    def is_enabled(self) -> bool:
        return bool(self.storage.get_setting("discord_enabled", False)) if not self.storage.is_closed else False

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
                "target_guild_name": "",
                "target_channel_id": "",
                "target_channel_name": "",
                "channel_url": "",
                "trigger_games": list(DEFAULT_DISCORD_TRIGGER_GAMES),
                "ask_on_game_start": True,
                "ask_on_game_exit": True,
            }
        raw_games = self.storage.get_setting("discord_trigger_games", list(DEFAULT_DISCORD_TRIGGER_GAMES))
        games = [str(g).strip() for g in raw_games if str(g).strip()] if isinstance(raw_games, list) else list(DEFAULT_DISCORD_TRIGGER_GAMES)
        return {
            "enabled": bool(self.storage.get_setting("discord_enabled", False)),
            "client_id": str(self.storage.get_setting("discord_client_id", "") or "").strip(),
            "has_secret": bool(self.storage.get_setting("discord_client_secret_dpapi", "")),
            "target_guild_name": str(self.storage.get_setting("discord_target_guild_name", "") or "").strip(),
            "target_channel_id": str(self.storage.get_setting("discord_target_channel_id", "") or "").strip(),
            "target_channel_name": str(self.storage.get_setting("discord_target_channel_name", "") or "").strip(),
            "channel_url": str(self.storage.get_setting("discord_channel_url", "") or "").strip(),
            "trigger_games": games,
            "ask_on_game_start": bool(self.storage.get_setting("discord_ask_on_game_start", True)),
            "ask_on_game_exit": bool(self.storage.get_setting("discord_ask_on_game_exit", True)),
        }

    def save_config(
        self,
        *,
        enabled: Optional[bool] = None,
        client_id: Optional[str] = None,
        client_secret: Optional[str] = None,
        target_guild_name: Optional[str] = None,
        target_channel_id: Optional[str] = None,
        target_channel_name: Optional[str] = None,
        channel_url: Optional[str] = None,
        trigger_games: Optional[list[str]] = None,
        ask_on_game_start: Optional[bool] = None,
        ask_on_game_exit: Optional[bool] = None,
    ) -> None:
        if self.storage.is_closed:
            return
        if enabled is not None:
            self.storage.set_setting("discord_enabled", bool(enabled))
        if client_id is not None:
            self.storage.set_setting("discord_client_id", client_id.strip())
        if client_secret is not None and client_secret.strip():
            self.storage.set_setting("discord_client_secret_dpapi", dpapi_encrypt_b64(client_secret.strip()))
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
        g_id = ""
        if cfg["channel_url"]:
            ug, uc = parse_discord_channel_url(cfg["channel_url"])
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

    def _spawn(self, name: str, fn: Callable[[], None]) -> None:
        if self._stop_event.is_set():
            return

        def _wrap() -> None:
            try:
                fn()
            finally:
                with self._lock:
                    self._threads = [t for t in self._threads if t.is_alive() and t is not threading.current_thread()]

        t = threading.Thread(target=_wrap, name=name, daemon=True)
        with self._lock:
            self._threads.append(t)
        t.start()

    def shutdown(self) -> None:
        self._stop_event.set()
        with self._lock:
            pending = list(self._threads)
            self._threads.clear()
        for t in pending:
            if t.is_alive() and t is not threading.current_thread():
                t.join(timeout=1.5)

    def _open_authenticated_client(self, *, allow_interactive_auth: bool = False) -> _DiscordIpcClient:
        cfg = self.get_config()
        client_id = cfg["client_id"]
        client_secret = self._get_secret("discord_client_secret_dpapi")
        if not client_id:
            raise RuntimeError("Falta Client ID de Discord en Configuración → Integraciones.")

        client = _DiscordIpcClient()
        if not client.connect():
            raise RuntimeError("Discord no está abierto en este equipo.")

        try:
            client.handshake(client_id)
            access_token = self._get_secret("discord_access_token_dpapi")
            if access_token:
                try:
                    client.command("AUTHENTICATE", {"access_token": access_token})
                    return client
                except Exception:
                    pass

            refresh_token = self._get_secret("discord_refresh_token_dpapi")
            if refresh_token and client_secret:
                try:
                    tok = _exchange_oauth_token(client_id, client_secret, refresh_token=refresh_token)
                    access_token = str(tok.get("access_token") or "")
                    self._save_tokens(access_token, str(tok.get("refresh_token") or refresh_token))
                    client.command("AUTHENTICATE", {"access_token": access_token})
                    return client
                except Exception:
                    pass

            if not allow_interactive_auth:
                raise RuntimeError("Autoriza Ailand en Configuración → Integraciones → Discord.")
            if not client_secret:
                raise RuntimeError("Falta Client Secret para autorizar Discord Local RPC.")

            auth_resp = client.command(
                "AUTHORIZE",
                {"client_id": client_id, "scopes": _DISCORD_SCOPES},
            )
            auth_data = auth_resp.get("data") or {}
            code = str(auth_data.get("code") or "")
            if not code:
                raise RuntimeError("Autorización cancelada en Discord.")
            tok = _exchange_oauth_token(client_id, client_secret, code=code)
            access_token = str(tok.get("access_token") or "")
            self._save_tokens(access_token, str(tok.get("refresh_token") or ""))
            client.command("AUTHENTICATE", {"access_token": access_token})
            return client
        except Exception:
            client.close()
            raise

    def _read_state_from_client(self, client: _DiscordIpcClient) -> DiscordVoiceState:
        vs_resp = client.command("GET_VOICE_SETTINGS")
        vs_data = vs_resp.get("data") or {}
        muted = bool(vs_data.get("mute", False))
        deafened = bool(vs_data.get("deaf", False))

        ch_id = ""
        ch_name = ""
        guild_name = ""
        in_call = False
        try:
            sc_resp = client.command("GET_SELECTED_VOICE_CHANNEL")
            sc_data = sc_resp.get("data")
            if isinstance(sc_data, dict) and sc_data.get("id"):
                in_call = True
                ch_id = str(sc_data.get("id") or "")
                ch_name = str(sc_data.get("name") or "")
                guild_id = str(sc_data.get("guild_id") or "")
                if guild_id:
                    cfg = self.get_config()
                    if cfg["target_channel_id"] == ch_id:
                        guild_name = cfg["target_guild_name"]
        except Exception:
            pass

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
            client: Optional[_DiscordIpcClient] = None
            try:
                client = self._open_authenticated_client(allow_interactive_auth=True)
                guilds_resp = client.command("GET_GUILDS")
                guilds = (guilds_resp.get("data") or {}).get("guilds") or []
                channels: list[dict] = []
                for g in guilds:
                    if self._stop_event.is_set():
                        return
                    gid = str(g.get("id") or "")
                    gname = str(g.get("name") or gid)
                    if not gid:
                        continue
                    try:
                        ch_resp = client.command("GET_CHANNELS", {"guild_id": gid})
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
                    except Exception:
                        continue
                state = self._read_state_from_client(client)
                self._safe_emit(self.channels_loaded, channels)
                self._safe_emit(self.voice_state_updated, state)
                self._safe_emit(self.action_finished, True, f"{len(channels)} canales de voz cargados", state)
            except Exception as exc:
                self._safe_emit(self.action_finished, False, str(exc)[:140], self.last_voice_state)
            finally:
                if client is not None:
                    client.close()

        self._spawn("ailand-discord-auth", _job)

    def refresh_voice_state_async(self) -> None:
        def _job() -> None:
            client: Optional[_DiscordIpcClient] = None
            try:
                client = self._open_authenticated_client(allow_interactive_auth=False)
                state = self._read_state_from_client(client)
                self._safe_emit(self.voice_state_updated, state)
            except Exception:
                st = DiscordVoiceState(connected=False)
                with self._lock:
                    self._last_state = st
                self._safe_emit(self.voice_state_updated, st)
            finally:
                if client is not None:
                    client.close()

        self._spawn("ailand-discord-state", _job)

    def is_discord_running(self) -> bool:
        """Comprobación rápida y no bloqueante de si la Named Pipe local de Discord está activa."""
        client = _DiscordIpcClient()
        try:
            return client.connect()
        finally:
            client.close()

    def join_target_channel_async(self, auto_launch: bool = True) -> None:
        def _job() -> None:
            g_id, ch_id = self._effective_channel_ids()
            if not ch_id:
                self._safe_emit(self.action_finished, False, "Configura un canal de voz de Discord.", self.last_voice_state)
                return

            client: Optional[_DiscordIpcClient] = None
            launched = False
            try:
                if not self.is_discord_running():
                    if not auto_launch:
                        raise RuntimeError("Discord no está abierto en este equipo.")
                    self._safe_emit(self.action_finished, True, "Abriendo Discord para unirte...", self.last_voice_state)
                    if not launch_discord_minimized():
                        raise RuntimeError("No se pudo iniciar Discord automáticamente.")
                    launched = True
                    deadline = time.monotonic() + 30.0
                    last_err: Optional[Exception] = None
                    while time.monotonic() < deadline:
                        if self._stop_event.is_set():
                            return
                        try:
                            client = self._open_authenticated_client(allow_interactive_auth=False)
                            break
                        except Exception as exc:
                            last_err = exc
                            msg_low = str(exc).lower()
                            if "autoriza" in msg_low or "client id" in msg_low:
                                raise
                            if self._stop_event.wait(0.8):
                                return
                    if client is None:
                        raise last_err or RuntimeError("Discord tardó demasiado en iniciar.")
                else:
                    client = self._open_authenticated_client(allow_interactive_auth=False)

                last_join_err: Optional[Exception] = None
                max_tries = 3 if launched else 1
                for attempt in range(max_tries):
                    if self._stop_event.is_set():
                        return
                    try:
                        client.command("SELECT_VOICE_CHANNEL", {"channel_id": ch_id, "force": True})
                        last_join_err = None
                        break
                    except Exception as exc:
                        last_join_err = exc
                        if attempt + 1 < max_tries and self._stop_event.wait(1.5):
                            return
                if last_join_err is not None:
                    raise last_join_err

                state = self._read_state_from_client(client)
                self._safe_emit(self.voice_state_updated, state)
                self._safe_emit(self.action_finished, True, f"Conectado a {self.target_display_name()}", state)
            except Exception as exc:
                # Respaldo deep-link si el usuario pegó un enlace de canal pero no autorizó RPC
                if g_id and ch_id:
                    try:
                        os.startfile(f"discord://-/channels/{g_id}/{ch_id}")
                        self._safe_emit(self.action_finished, True, f"Abriendo {self.target_display_name()} en Discord", self.last_voice_state)
                        return
                    except OSError:
                        pass
                self._safe_emit(self.action_finished, False, str(exc)[:140], self.last_voice_state)
            finally:
                if client is not None:
                    client.close()

        self._spawn("ailand-discord-join", _job)

    def leave_voice_async(self) -> None:
        def _job() -> None:
            client: Optional[_DiscordIpcClient] = None
            try:
                client = self._open_authenticated_client(allow_interactive_auth=False)
                client.command("SELECT_VOICE_CHANNEL", {"channel_id": None})
                state = self._read_state_from_client(client)
                self._safe_emit(self.voice_state_updated, state)
                self._safe_emit(self.action_finished, True, "Saliste de la llamada", state)
            except Exception as exc:
                self._safe_emit(self.action_finished, False, str(exc)[:140], self.last_voice_state)
            finally:
                if client is not None:
                    client.close()

        self._spawn("ailand-discord-leave", _job)

    def toggle_mute_async(self) -> None:
        def _job() -> None:
            client: Optional[_DiscordIpcClient] = None
            try:
                client = self._open_authenticated_client(allow_interactive_auth=False)
                cur = client.command("GET_VOICE_SETTINGS").get("data") or {}
                new_mute = not bool(cur.get("mute", False))
                client.command("SET_VOICE_SETTINGS", {"mute": new_mute})
                state = self._read_state_from_client(client)
                self._safe_emit(self.voice_state_updated, state)
                msg = "Micrófono silenciado" if new_mute else "Micrófono activo"
                self._safe_emit(self.action_finished, True, msg, state)
            except Exception as exc:
                self._safe_emit(self.action_finished, False, str(exc)[:140], self.last_voice_state)
            finally:
                if client is not None:
                    client.close()

        self._spawn("ailand-discord-mute", _job)

    def toggle_deafen_async(self) -> None:
        def _job() -> None:
            client: Optional[_DiscordIpcClient] = None
            try:
                client = self._open_authenticated_client(allow_interactive_auth=False)
                cur = client.command("GET_VOICE_SETTINGS").get("data") or {}
                new_deaf = not bool(cur.get("deaf", False))
                client.command("SET_VOICE_SETTINGS", {"deaf": new_deaf})
                state = self._read_state_from_client(client)
                self._safe_emit(self.voice_state_updated, state)
                msg = "Audio ensordecido" if new_deaf else "Audio activo"
                self._safe_emit(self.action_finished, True, msg, state)
            except Exception as exc:
                self._safe_emit(self.action_finished, False, str(exc)[:140], self.last_voice_state)
            finally:
                if client is not None:
                    client.close()

        self._spawn("ailand-discord-deaf", _job)
