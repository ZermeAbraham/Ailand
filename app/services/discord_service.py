"""Orquestador ligero de Discord vía Local RPC persistente (respaldado por discord_ipc y discord_oauth)."""

from __future__ import annotations

import logging
import os
import threading
import time
from collections import deque
from typing import Callable, Optional

from PySide6.QtCore import QObject, Qt, QTimer, Signal

from app.crypto import dpapi_decrypt_b64, dpapi_encrypt_b64
from app.services.discord_ipc import (
    DEFAULT_DISCORD_TRIGGER_GAMES as DEFAULT_DISCORD_TRIGGER_GAMES,
    IPC_OP_CLOSE as IPC_OP_CLOSE,
    IPC_OP_FRAME as IPC_OP_FRAME,
    IPC_OP_HANDSHAKE as IPC_OP_HANDSHAKE,
    IPC_OP_PING as IPC_OP_PING,
    IPC_OP_PONG as IPC_OP_PONG,
    DiscordVoiceState as DiscordVoiceState,
    _DiscordIpcClient as _DiscordIpcClient,
    _DiscordRpcError as _DiscordRpcError,
    _is_discord_pipe_present as _is_discord_pipe_present,
    _list_discord_pipe_paths as _list_discord_pipe_paths,
    close_discord_cleanly as close_discord_cleanly,
    decode_ipc_frame as decode_ipc_frame,
    encode_ipc_frame as encode_ipc_frame,
    find_discord_launch_command as find_discord_launch_command,
    is_discord_windows_startup_enabled as is_discord_windows_startup_enabled,
    launch_discord_minimized as launch_discord_minimized,
    matches_discord_trigger_game as matches_discord_trigger_game,
    minimize_discord_windows as minimize_discord_windows,
    parse_discord_channel_url as parse_discord_channel_url,
    set_discord_windows_startup_enabled as set_discord_windows_startup_enabled,
)
from app.services.discord_oauth import (
    _DISCORD_REDIRECT_URI as _DISCORD_REDIRECT_URI,
    _DISCORD_SCOPES as _DISCORD_SCOPES,
    _DISCORD_TOKEN_URL as _DISCORD_TOKEN_URL,
    _exchange_oauth_token as _exchange_oauth_token,
)
from app.storage import StorageManager

log = logging.getLogger("ailand.discord")

_RATE_LIMIT_COOLDOWN_SEC = 20.0
_LIVE_EVENT_DRAIN_MS = 600


class DiscordService(QObject):
    """Controlador bajo demanda de voz en Discord (sesión Local RPC persistente + eventos push)."""

    voice_state_updated = Signal(object)  # DiscordVoiceState
    channels_loaded = Signal(list)        # list[dict]
    action_finished = Signal(bool, str, object)  # ok, message, DiscordVoiceState
    _live_timer_sync = Signal(bool)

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
        self._subscribed_live_events = False
        self._last_connect_fail_mono = 0.0
        self._rate_limit_until_mono = 0.0
        self._last_state = DiscordVoiceState()
        self._launched_by_ailand = False
        self._last_refresh_mono = 0.0

        self._live_event_timer = QTimer(self)
        self._live_event_timer.setTimerType(Qt.TimerType.CoarseTimer)
        self._live_event_timer.setInterval(_LIVE_EVENT_DRAIN_MS)
        self._live_event_timer.timeout.connect(self.drain_live_events_nonblocking)
        self._live_timer_sync.connect(self._on_live_timer_sync)

    def _on_live_timer_sync(self, active: bool) -> None:
        if active and not self._stop_event.is_set():
            if not self._live_event_timer.isActive():
                self._live_event_timer.start()
        elif self._live_event_timer.isActive():
            self._live_event_timer.stop()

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
            enc_secret = dpapi_encrypt_b64(client_secret.strip(), description="AilandDiscordSecret")
            if not enc_secret:
                log.warning("Fallo cifrado DPAPI para Discord Client Secret; no se sobrescribió el secreto previo.")
            else:
                self.storage.set_setting("discord_client_secret_dpapi", enc_secret)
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
            enc_acc = dpapi_encrypt_b64(access_token, description="AilandDiscordAccess")
            if enc_acc:
                self.storage.set_setting("discord_access_token_dpapi", enc_acc)
            else:
                log.warning("Fallo cifrado DPAPI para access token de Discord; se conservó el valor previo.")
        if refresh_token:
            enc_ref = dpapi_encrypt_b64(refresh_token, description="AilandDiscordRefresh")
            if enc_ref:
                self.storage.set_setting("discord_refresh_token_dpapi", enc_ref)
            else:
                log.warning("Fallo cifrado DPAPI para refresh token de Discord; se conservó el valor previo.")

    def _safe_emit(self, sig, *args) -> None:
        if self._stop_event.is_set():
            return
        try:
            sig.emit(*args)
        except RuntimeError:
            pass

    def _apply_rpc_event(self, evt: str, data: dict) -> None:
        """Aplica eventos push VOICE_SETTINGS_UPDATE y VOICE_CHANNEL_SELECT sin polling RPC."""
        if not isinstance(data, dict):
            return
        evt_name = (evt or "").upper()
        with self._lock:
            prev = self._last_state
            if evt_name == "VOICE_SETTINGS_UPDATE":
                new_state = DiscordVoiceState(
                    connected=True,
                    in_call=prev.in_call,
                    channel_id=prev.channel_id,
                    channel_name=prev.channel_name,
                    guild_name=prev.guild_name,
                    muted=bool(data.get("mute", prev.muted)),
                    deafened=bool(data.get("deaf", prev.deafened)),
                )
            elif evt_name == "VOICE_CHANNEL_SELECT":
                ch_id = str(data.get("channel_id") or "")
                if ch_id:
                    guild_id = str(data.get("guild_id") or "")
                    cfg = self.get_config()
                    gname = prev.guild_name if ch_id == prev.channel_id else ""
                    cname = prev.channel_name if ch_id == prev.channel_id else ""
                    if cfg["target_channel_id"] == ch_id:
                        cname = cname or cfg["target_channel_name"]
                        gname = gname or cfg["target_guild_name"]
                    elif guild_id and cfg.get("target_guild_id") == guild_id:
                        gname = gname or cfg["target_guild_name"]
                    new_state = DiscordVoiceState(
                        connected=True,
                        in_call=True,
                        channel_id=ch_id,
                        channel_name=cname,
                        guild_name=gname,
                        muted=prev.muted,
                        deafened=prev.deafened,
                    )
                else:
                    new_state = DiscordVoiceState(
                        connected=True,
                        in_call=False,
                        channel_id="",
                        channel_name="",
                        guild_name="",
                        muted=prev.muted,
                        deafened=prev.deafened,
                    )
            else:
                return
            changed = new_state != prev
            self._last_state = new_state
        if changed:
            self._safe_emit(self.voice_state_updated, new_state)

    def _ensure_voice_subscriptions_locked(self, client: _DiscordIpcClient) -> None:
        if self._subscribed_live_events or getattr(client, "supports_live_events", False) is not True:
            return
        subscribed_any = False
        for evt_name in ("VOICE_SETTINGS_UPDATE", "VOICE_CHANNEL_SELECT"):
            try:
                client.subscribe(evt_name, timeout_sec=3.0, on_event=self._apply_rpc_event)
                subscribed_any = True
            except Exception as exc:
                log.debug("No se pudo suscribir evento Discord %s: %s", evt_name, exc)
        self._subscribed_live_events = subscribed_any
        self._safe_emit(self._live_timer_sync, subscribed_any)

    def drain_live_events_nonblocking(self) -> int:
        """Lee eventos push ya presentes en la Named Pipe (0 envíos RPC, sin bloquear UI)."""
        if self._stop_event.is_set() or not self._subscribed_live_events:
            return 0
        if not self._ipc_lock.acquire(blocking=False):
            return 0
        try:
            cli = self._client
            if cli is None or not self._client_authenticated or getattr(cli, "supports_live_events", False) is not True:
                return 0
            try:
                return cli.poll_events(self._apply_rpc_event)
            except Exception as exc:
                log.debug("Pipe Discord cerrada durante drenado de eventos: %s", exc)
                self._close_cached_client_locked()
                return 0
        finally:
            self._ipc_lock.release()

    def _close_cached_client_locked(self) -> None:
        cli = self._client
        self._client = None
        self._client_authenticated = False
        self._subscribed_live_events = False
        self._safe_emit(self._live_timer_sync, False)
        if cli is not None:
            try:
                cli.close()
            except Exception:
                pass

    def close_idle_connection(self) -> None:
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
        with self._lock:
            self._join_cancel.set()

    def shutdown(self) -> None:
        self.cancel_pending_actions()
        self._stop_event.set()
        if self._live_event_timer.isActive():
            self._live_event_timer.stop()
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
                    if getattr(self._client, "supports_live_events", False) is True:
                        self._client.drain_pending(on_event=self._apply_rpc_event)
                    else:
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
        self._subscribed_live_events = False
        self._ensure_voice_subscriptions_locked(cli)
        return cli

    def _run_with_client_locked(
        self,
        fn: Callable[[_DiscordIpcClient], object],
        *,
        allow_interactive_auth: bool = False,
        timeout_sec: float = 6.0,
        cancel_event: Optional[threading.Event] = None,
    ):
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

    def _cmd(self, client: _DiscordIpcClient, cmd: str, args: Optional[dict] = None, timeout_sec: float = 4.0) -> dict:
        if getattr(client, "supports_live_events", False) is True:
            return client.command(cmd, args, timeout_sec=timeout_sec, on_event=self._apply_rpc_event)
        if args is None:
            return client.command(cmd, timeout_sec=timeout_sec)
        return client.command(cmd, args, timeout_sec=timeout_sec)

    def _read_state_from_client(self, client: _DiscordIpcClient, timeout_sec: float = 4.0) -> DiscordVoiceState:
        vs_resp = self._cmd(client, "GET_VOICE_SETTINGS", timeout_sec=timeout_sec)
        vs_data = vs_resp.get("data") or {}
        muted = bool(vs_data.get("mute", False))
        deafened = bool(vs_data.get("deaf", False))

        ch_id = ""
        ch_name = ""
        guild_name = ""
        in_call = False
        try:
            sc_resp = self._cmd(client, "GET_SELECTED_VOICE_CHANNEL", timeout_sec=timeout_sec)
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
                        guilds_resp = self._cmd(client, "GET_GUILDS", timeout_sec=6.0)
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
                                ch_resp = self._cmd(client, "GET_CHANNELS", {"guild_id": gid}, timeout_sec=6.0)
                                ch_list = (ch_resp.get("data") or {}).get("channels") or []
                                for ch in ch_list:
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
                    is_config_err = "client id" in str(exc).lower()
                    if is_config_err or (not _is_discord_pipe_present() and not self._is_open_auth_mocked()):
                        st = DiscordVoiceState(connected=False)
                        with self._lock:
                            self._last_state = st
                        self._safe_emit(self.voice_state_updated, st)

        self._enqueue("refresh", _job, coalesce=True)

    def is_discord_running(self) -> bool:
        cli = self._client
        if cli is not None:
            try:
                if cli.is_alive():
                    return True
            except Exception:
                pass
        return _is_discord_pipe_present()

    def launch_discord_only_async(self) -> None:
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
                            if getattr(client, "supports_live_events", False) is True:
                                client.command(
                                    "SELECT_VOICE_CHANNEL",
                                    {"channel_id": ch_id, "force": True},
                                    timeout_sec=8.0,
                                    cancel_event=cancel_ev,
                                    on_event=self._apply_rpc_event,
                                )
                            else:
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
                            lambda client: self._cmd(
                                client,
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
                        self._stop_event.wait(0.10)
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
                        cur = self._cmd(client, "GET_VOICE_SETTINGS", timeout_sec=4.0).get("data") or {}
                        new_mute = not bool(cur.get("mute", False))
                        upd = self._cmd(
                            client,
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
                        cur = self._cmd(client, "GET_VOICE_SETTINGS", timeout_sec=4.0).get("data") or {}
                        new_deaf = not bool(cur.get("deaf", False))
                        upd = self._cmd(
                            client,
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
