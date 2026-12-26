"""Servicio de música unificado vía Windows SMTC (Spotify, YouTube, Edge, Chrome) y volumen del sistema."""

from __future__ import annotations

import asyncio
import ctypes
import hashlib
import logging
import re
import threading
import time
from dataclasses import dataclass
from typing import Optional

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QObject, QRectF, QTimer, Qt, Signal
from PySide6.QtGui import QColor, QImage, QImageReader, QLinearGradient, QPainter, QPen, QRadialGradient

log = logging.getLogger("ailand.media")

_VK_VOLUME_MUTE = 0xAD
_VK_VOLUME_DOWN = 0xAE
_VK_VOLUME_UP = 0xAF

_MEDIA_APP_ALIASES: dict[str, str] = {
    "spotify": "Spotify",
    "spotifymusic": "Spotify",
    "msedge": "Edge",
    "edge": "Edge",
    "chrome": "Chrome",
    "firefox": "Firefox",
    "brave": "Brave",
    "opera": "Opera",
    "youtubemusic": "YouTube Music",
    "youtube": "YouTube",
    "applemusic": "Apple Music",
    "itunes": "Apple Music",
    "tidal": "TIDAL",
    "vlc": "VLC",
    "zunemusic": "Media Player",
    "mediaplayer": "Media Player",
    "foobar2000": "foobar2000",
    "winamp": "Winamp",
    "musicbee": "MusicBee",
    "aimp": "AIMP",
}


def normalize_media_app_name(app_id: str) -> str:
    """Limpia AUMIDs/hashes UWP (ej. 'SpotifyAB.SpotifyMusic_zpdnekdrzrea0!Spotify' -> 'Spotify')."""
    raw = (app_id or "").strip()
    if not raw:
        return "Música"
    base = raw.split("!")[0].strip()
    if base.lower().endswith(".exe"):
        base = base[:-4]
    # Quitar hash de paquete UWP (_zpdnekdrzrea0, _8wekyb3d8bbwe, etc.)
    base = re.sub(r"_[a-z0-9]{8,}$", "", base, flags=re.IGNORECASE)
    # Tomar segmento más específico después del último '.' si viene con publisher (SpotifyAB.SpotifyMusic)
    candidates = [seg for seg in base.split(".") if seg]
    for seg in reversed(candidates):
        cleaned = re.sub(r"[^a-z0-9]", "", seg.lower())
        if cleaned in _MEDIA_APP_ALIASES:
            return _MEDIA_APP_ALIASES[cleaned]
        for key, friendly in _MEDIA_APP_ALIASES.items():
            if key in cleaned:
                return friendly
    tail = candidates[-1] if candidates else base
    tail = re.sub(r"_[a-z0-9]+$", "", tail, flags=re.IGNORECASE).strip()
    return tail or "Música"


def _thumb_bytes_hash(raw: Optional[bytes]) -> str:
    """Devuelve un hash compacto de los bytes de la carátula para invalidar caché SMTC."""
    return hashlib.blake2b(raw, digest_size=12).hexdigest() if raw else ""


def _generate_demo_artwork() -> QImage:
    """Genera una carátula artística 256x256 aurora + vinilo para vista previa y pruebas."""
    img = QImage(256, 256, QImage.Format.Format_RGBA8888)
    img.fill(QColor("#111022"))
    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)

    grad = QLinearGradient(0, 0, 256, 256)
    grad.setColorAt(0.0, QColor("#6D28D9"))
    grad.setColorAt(0.5, QColor("#EC4899"))
    grad.setColorAt(1.0, QColor("#06B6D4"))
    p.fillRect(0, 0, 256, 256, grad)

    glow = QRadialGradient(180, 76, 130)
    glow.setColorAt(0.0, QColor(255, 220, 140, 120))
    glow.setColorAt(1.0, QColor(0, 0, 0, 0))
    p.fillRect(0, 0, 256, 256, glow)

    p.setBrush(Qt.BrushStyle.NoBrush)
    for r in (44, 66, 88):
        p.setPen(QPen(QColor(255, 255, 255, 58), 1.6))
        p.drawEllipse(QRectF(128 - r, 128 - r, r * 2, r * 2))
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(15, 16, 28, 190))
    p.drawEllipse(QRectF(108, 108, 40, 40))
    p.setBrush(QColor("#FFFFFF"))
    p.drawEllipse(QRectF(123, 123, 10, 10))
    p.end()
    return img


@dataclass
class MediaSnapshot:
    source: str = "none"  # "smtc" | "none"
    app_name: str = ""
    source_aumid: str = ""
    title: str = "Sin reproducción"
    artist: str = "Abre Spotify, YouTube o tu navegador"
    album: str = ""
    is_playing: bool = False
    position_ms: int = 0
    duration_ms: int = 0
    local_path: str = ""
    has_art: bool = False


class MediaService(QObject):
    """Gestiona control global de medios en Windows (SMTC WinRT) y volumen del sistema."""

    state_changed = Signal(object)  # MediaSnapshot
    artwork_changed = Signal(object)  # QImage o None
    position_tick = Signal(int, int)  # position_ms, duration_ms
    track_changed = Signal(str, str, int, str)  # title, artist, duration_sec, local_path
    sessions_changed = Signal(list)  # list[dict]: {aumid, app_name, is_playing, is_current}
    _smtc_updated = Signal()
    _smtc_sessions_updated = Signal()

    def __init__(self, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self._snapshot = MediaSnapshot()
        self._artwork: Optional[QImage] = None
        self._preview_active = False
        self._game_suspended = False

        # Estado SMTC (actualizado desde hilo daemon winrt orientado a eventos)
        self._smtc_lock = threading.Lock()
        self._smtc_data: dict = {"available": False}
        self._cached_source_aumid: str = ""
        self._preferred_aumid: str = ""
        self._available_sessions: list[dict] = []
        self._smtc_command_queue: Optional[asyncio.Queue] = None
        self._smtc_loop: Optional[asyncio.AbstractEventLoop] = None
        self._smtc_wake_event: Optional[asyncio.Event] = None
        self._stop_flag = False
        self._last_track_sig = ""
        self._last_thumb_cache: tuple[str, Optional[QImage]] = ("", None)

        self._smtc_updated.connect(self._on_smtc_updated)
        self._smtc_sessions_updated.connect(self._on_smtc_sessions_updated)

        # Timer de tick en hilo UI solo cuando hay reproducción activa (0% CPU en reposo)
        self._ui_tick = QTimer(self)
        self._ui_tick.setInterval(160)
        self._ui_tick.timeout.connect(self._on_ui_tick)

        self._smtc_thread = threading.Thread(target=self._run_smtc_loop, daemon=True)
        self._smtc_thread.start()

    def shutdown(self) -> None:
        self._stop_flag = True
        self._ui_tick.stop()
        self._wake_smtc_loop()
        th = self._smtc_thread
        if th is not None and th.is_alive() and th is not threading.current_thread():
            th.join(timeout=0.8)

    def _safe_emit_smtc_updated(self) -> None:
        if self._stop_flag:
            return
        try:
            self._smtc_updated.emit()
        except RuntimeError:
            pass

    def set_game_suspended(self, suspended: bool) -> None:
        self._game_suspended = bool(suspended)
        self._sync_ui_tick_state()
        if not self._game_suspended and not self._preview_active:
            self._refresh_active_snapshot(force_emit=False)
            self._wake_smtc_loop()

    def _sync_ui_tick_state(self) -> None:
        should_run = bool(not self._stop_flag and not self._game_suspended and self._snapshot.is_playing)
        if should_run:
            if not self._ui_tick.isActive():
                self._ui_tick.start()
        else:
            if self._ui_tick.isActive():
                self._ui_tick.stop()

    def _wake_smtc_loop(self) -> None:
        loop = self._smtc_loop
        ev = self._smtc_wake_event
        if loop is not None and ev is not None:
            try:
                loop.call_soon_threadsafe(ev.set)
            except RuntimeError:
                pass

    @property
    def snapshot(self) -> MediaSnapshot:
        return self._snapshot

    @property
    def artwork(self) -> Optional[QImage]:
        return self._artwork

    @property
    def cached_source_aumid(self) -> str:
        """Devuelve el source_app_user_model_id cacheado sin consultar WinRT."""
        with self._smtc_lock:
            return self._cached_source_aumid

    @property
    def available_sessions(self) -> list[dict]:
        """Devuelve una copia de las sesiones SMTC activas."""
        with self._smtc_lock:
            return [dict(s) for s in self._available_sessions]

    def select_session(self, aumid: str = "") -> None:
        """Fija la sesión SMTC preferida (o '' para modo automático de Windows)."""
        clean = (aumid or "").strip()
        with self._smtc_lock:
            self._preferred_aumid = clean
        if self._smtc_loop and self._smtc_command_queue:
            self._send_smtc_command(("select_session", clean))

    def _safe_emit_sessions_updated(self) -> None:
        if self._stop_flag:
            return
        try:
            self._smtc_sessions_updated.emit()
        except RuntimeError:
            pass

    def _on_smtc_sessions_updated(self) -> None:
        if self._stop_flag:
            return
        try:
            self.sessions_changed.emit(self.available_sessions)
        except RuntimeError:
            pass

    @staticmethod
    def system_volume(action: str) -> None:
        """Envía eventos de volumen del sistema (up, down, mute) vía keybd_event."""
        vk_map = {
            "down": _VK_VOLUME_DOWN,
            "up": _VK_VOLUME_UP,
            "mute": _VK_VOLUME_MUTE,
        }
        vk = vk_map.get(action)
        if vk is None:
            return
        repeats = 1 if action == "mute" else 2
        try:
            u32 = ctypes.windll.user32
            for _ in range(repeats):
                u32.keybd_event(vk, 0, 0, 0)
                u32.keybd_event(vk, 0, 2, 0)
        except Exception as exc:
            log.debug("No se pudo ajustar el volumen del sistema (%s): %s", action, exc)

    def inject_preview(self, snap: MediaSnapshot, artwork: Optional[QImage]) -> None:
        """Inyecta una pista de vista previa (para pruebas automatizadas y snapshots)."""
        self._preview_active = True
        sig = f"{snap.source}::{snap.title}::{snap.artist}::"
        track_changed = sig != self._last_track_sig
        self._snapshot = snap
        self._artwork = artwork
        with self._smtc_lock:
            self._cached_source_aumid = snap.source_aumid
        self._last_track_sig = sig
        self.artwork_changed.emit(artwork)
        self.state_changed.emit(snap)
        if track_changed:
            self.track_changed.emit(snap.title, snap.artist, snap.duration_ms // 1000, "")
        self.position_tick.emit(snap.position_ms, snap.duration_ms)
        self._sync_ui_tick_state()

    # ── Controles SMTC ───────────────────────────────────────────────────────
    def toggle_play_pause(self) -> None:
        if self._preview_active:
            self._snapshot.is_playing = not self._snapshot.is_playing
            self._sync_ui_tick_state()
            self.state_changed.emit(self._snapshot)
            return
        self._send_smtc_command("toggle")

    def next_track(self) -> None:
        if self._smtc_is_ready():
            self._send_smtc_command("next")

    def prev_track(self) -> None:
        if self._smtc_is_ready():
            self._send_smtc_command("prev")

    def seek_ms(self, pos_ms: int) -> None:
        pos_ms = max(0, int(pos_ms))
        if self._preview_active:
            self._snapshot.position_ms = pos_ms
            self.position_tick.emit(pos_ms, self._snapshot.duration_ms)
            return
        if self._smtc_is_ready():
            self._send_smtc_command(("seek", pos_ms))

    def _smtc_is_ready(self) -> bool:
        with self._smtc_lock:
            return bool(self._smtc_data.get("available"))

    def _send_smtc_command(self, cmd) -> None:
        if self._smtc_loop and self._smtc_command_queue:
            try:
                def _enqueue() -> None:
                    if self._smtc_command_queue is not None:
                        self._smtc_command_queue.put_nowait(cmd)
                    if self._smtc_wake_event is not None:
                        self._smtc_wake_event.set()

                self._smtc_loop.call_soon_threadsafe(_enqueue)
            except Exception as exc:
                log.debug("No se pudo enviar comando SMTC: %s", exc)

    # ── Loop Windows SMTC (WinRT orientado a eventos) en hilo separado ───────
    def _run_smtc_loop(self) -> None:
        loop = asyncio.new_event_loop()
        try:
            asyncio.set_event_loop(loop)
            self._smtc_loop = loop
            self._smtc_command_queue = asyncio.Queue()
            self._smtc_wake_event = asyncio.Event()
            loop.run_until_complete(self._smtc_async_worker())
        except Exception as exc:
            log.info("SMTC WinRT no disponible o detenido: %s", exc)
        finally:
            self._smtc_loop = None
            self._smtc_wake_event = None
            self._smtc_command_queue = None
            try:
                loop.close()
            except Exception:
                pass

    async def _smtc_async_worker(self) -> None:
        try:
            from winrt.windows.media.control import (
                GlobalSystemMediaTransportControlsSessionManager as SessionManager,
                GlobalSystemMediaTransportControlsSessionPlaybackStatus as PlaybackStatus,
            )
            from winrt.windows.storage.streams import DataReader
        except Exception as exc:
            log.info("Módulos winrt.windows.media.control no cargados: %s", exc)
            return

        loop = asyncio.get_running_loop()
        wake_event = self._smtc_wake_event or asyncio.Event()
        self._smtc_wake_event = wake_event

        def _signal_wake(*_args) -> None:
            try:
                loop.call_soon_threadsafe(wake_event.set)
            except RuntimeError:
                pass

        media_props_dirty = True

        def _mark_media_and_wake() -> None:
            nonlocal media_props_dirty
            media_props_dirty = True
            wake_event.set()

        def _signal_media_wake(*_args) -> None:
            try:
                loop.call_soon_threadsafe(_mark_media_and_wake)
            except RuntimeError:
                pass

        async def _read_thumbnail_bytes(thumbnail) -> Optional[bytes]:
            stream = None
            reader = None
            try:
                stream = await thumbnail.open_read_async()
                size = int(getattr(stream, "size", 0) or 0)
                reader = DataReader(stream.get_input_stream_at(0))
                if 0 < size < 4_000_000:
                    loaded = int(await reader.load_async(size))
                    if loaded <= 0:
                        return None
                    buf = bytearray(loaded)
                    reader.read_bytes(buf)
                    return bytes(buf)
                if size == 0:
                    chunks = bytearray()
                    while len(chunks) < 4_000_000:
                        loaded = int(await reader.load_async(65536))
                        if loaded <= 0:
                            break
                        part = bytearray(loaded)
                        reader.read_bytes(part)
                        chunks.extend(part)
                    return bytes(chunks) if chunks else None
            except Exception as exc:
                log.debug("No se pudo leer miniatura SMTC: %s", exc)
                return None
            finally:
                if reader is not None:
                    try:
                        reader.close()
                    except Exception:
                        pass
                if stream is not None:
                    try:
                        stream.close()
                    except Exception:
                        pass
            return None

        manager = None
        mgr_token = None
        sessions_token = None
        bound_session = None
        bound_session_aumid = ""
        session_tokens: list[tuple[str, object]] = []
        last_sessions_emitted: list[dict] = []

        def _unbind_session() -> None:
            nonlocal bound_session, bound_session_aumid, session_tokens
            if bound_session is not None:
                for method_name, tok in session_tokens:
                    try:
                        getattr(bound_session, method_name)(tok)
                    except Exception:
                        pass
            bound_session = None
            bound_session_aumid = ""
            session_tokens = []
            with self._smtc_lock:
                self._cached_source_aumid = ""

        def _bind_session(session) -> bool:
            """Suscribe eventos nativos de la sesión activa. Devuelve True si usa eventos."""
            nonlocal bound_session, bound_session_aumid, session_tokens
            if session is None:
                _unbind_session()
                return mgr_token is not None
            if bound_session is not None and bound_session == session:
                return len(session_tokens) > 0
            _unbind_session()
            bound_session = session
            try:
                bound_session_aumid = (session.source_app_user_model_id or "").strip()
            except Exception:
                bound_session_aumid = ""
            with self._smtc_lock:
                self._cached_source_aumid = bound_session_aumid
            for add_m, rem_m, cb in (
                ("add_media_properties_changed", "remove_media_properties_changed", _signal_media_wake),
                ("add_playback_info_changed", "remove_playback_info_changed", _signal_wake),
                ("add_timeline_properties_changed", "remove_timeline_properties_changed", _signal_wake),
            ):
                try:
                    tok = getattr(session, add_m)(cb)
                    session_tokens.append((rem_m, tok))
                except Exception:
                    pass
            return len(session_tokens) > 0

        last_track_key = ""
        prev_artist = ""
        prev_album = ""
        prev_track_thumb_hash = ""
        cached_thumb_bytes: Optional[bytes] = None
        cached_thumb_hash = ""
        thumb_pending_until = 0.0
        track_changed_mono = 0.0
        same_release = False
        last_emitted_sig: tuple = ()

        try:
            while not self._stop_flag:
                wake_event.clear()
                read_media_props = media_props_dirty
                media_props_dirty = False
                events_active = False
                try:
                    if manager is None:
                        manager = await SessionManager.request_async()
                        try:
                            mgr_token = manager.add_current_session_changed(_signal_media_wake)
                        except Exception:
                            mgr_token = None
                        try:
                            sessions_token = manager.add_sessions_changed(_signal_media_wake)
                        except Exception:
                            sessions_token = None

                    raw_sessions = []
                    try:
                        raw_sessions = list(manager.get_sessions() or [])
                    except Exception:
                        raw_sessions = []

                    # Procesar selección explícita de sesión antes de resolverla
                    pending_cmds: list = []
                    while self._smtc_command_queue and not self._smtc_command_queue.empty():
                        cmd = self._smtc_command_queue.get_nowait()
                        if isinstance(cmd, tuple) and cmd[0] == "select_session":
                            with self._smtc_lock:
                                self._preferred_aumid = (cmd[1] or "").strip()
                            media_props_dirty = True
                            read_media_props = True
                        else:
                            pending_cmds.append(cmd)

                    with self._smtc_lock:
                        pref_aumid = self._preferred_aumid

                    session = None
                    if pref_aumid and raw_sessions:
                        for cand in raw_sessions:
                            try:
                                cand_aumid = (cand.source_app_user_model_id or "").strip()
                            except Exception:
                                cand_aumid = ""
                            if cand_aumid == pref_aumid:
                                session = cand
                                break
                        if session is None:
                            with self._smtc_lock:
                                self._preferred_aumid = ""
                            session = manager.get_current_session()
                    else:
                        session = manager.get_current_session()

                    events_active = _bind_session(session)

                    active_aumid = bound_session_aumid
                    seen_aumids: set[str] = set()
                    session_list: list[dict] = []
                    for s_item in raw_sessions:
                        try:
                            sa = (s_item.source_app_user_model_id or "").strip()
                            if not sa or sa in seen_aumids:
                                continue
                            seen_aumids.add(sa)
                            pi = s_item.get_playback_info()
                            s_playing = bool(pi and pi.playback_status == PlaybackStatus.PLAYING)
                            session_list.append(
                                {
                                    "aumid": sa,
                                    "app_name": normalize_media_app_name(sa),
                                    "is_playing": s_playing,
                                    "is_current": sa == active_aumid,
                                }
                            )
                        except Exception:
                            continue
                    if session_list != last_sessions_emitted:
                        last_sessions_emitted = [dict(x) for x in session_list]
                        with self._smtc_lock:
                            self._available_sessions = [dict(x) for x in session_list]
                        self._safe_emit_sessions_updated()

                    for cmd in pending_cmds:
                        if session is not None:
                            if cmd == "toggle":
                                await session.try_toggle_play_pause_async()
                            elif cmd == "next":
                                await session.try_skip_next_async()
                            elif cmd == "prev":
                                await session.try_skip_previous_async()
                            elif isinstance(cmd, tuple) and cmd[0] == "seek":
                                await session.try_change_playback_position_async(int(cmd[1]) * 10000)

                    if session is None:
                        last_track_key = ""
                        prev_artist = ""
                        prev_album = ""
                        prev_track_thumb_hash = ""
                        cached_thumb_bytes = None
                        cached_thumb_hash = ""
                        thumb_pending_until = 0.0
                        track_changed_mono = 0.0
                        media_props_dirty = True
                        sig = (False,)
                        if sig != last_emitted_sig:
                            last_emitted_sig = sig
                            with self._smtc_lock:
                                self._smtc_data = {"available": False}
                            self._safe_emit_smtc_updated()
                    else:
                        media_props = await session.try_get_media_properties_async()
                        playback_info = session.get_playback_info()
                        timeline = session.get_timeline_properties()

                        title = (media_props.title or "").strip() if media_props else ""
                        if not title:
                            last_track_key = ""
                            prev_artist = ""
                            prev_album = ""
                            prev_track_thumb_hash = ""
                            cached_thumb_bytes = None
                            cached_thumb_hash = ""
                            thumb_pending_until = 0.0
                            track_changed_mono = 0.0
                            media_props_dirty = True
                            sig = (False,)
                            if sig != last_emitted_sig:
                                last_emitted_sig = sig
                                with self._smtc_lock:
                                    self._smtc_data = {"available": False}
                                self._safe_emit_smtc_updated()
                        else:
                            artist = (media_props.artist or "").strip() if media_props else ""
                            album = (media_props.album_title or "").strip() if media_props else ""
                            app_id = bound_session_aumid or "Sistema"
                            app_name = normalize_media_app_name(app_id)

                            is_playing = bool(
                                playback_info and playback_info.playback_status == PlaybackStatus.PLAYING
                            )

                            pos_ms = 0
                            dur_ms = 0
                            last_updated_mono = time.monotonic()
                            if timeline:
                                pos_ms = int(timeline.position.total_seconds() * 1000)
                                dur_ms = int(timeline.end_time.total_seconds() * 1000)
                                try:
                                    lut = timeline.last_updated_time
                                    if lut and lut.year >= 2020:
                                        delta_s = time.time() - lut.timestamp()
                                        if 0.0 <= delta_s <= 600.0 and is_playing:
                                            pos_ms += int(delta_s * 1000)
                                except Exception:
                                    pass

                            track_key = f"{title}::{artist}::{album}"
                            if track_key != last_track_key:
                                same_release = bool(
                                    artist
                                    and prev_artist
                                    and artist.lower() == prev_artist.lower()
                                    and album
                                    and prev_album
                                    and album.lower() == prev_album.lower()
                                )
                                prev_track_thumb_hash = cached_thumb_hash
                                prev_artist, prev_album = artist, album
                                last_track_key = track_key
                                cached_thumb_bytes = None
                                cached_thumb_hash = ""
                                track_changed_mono = time.monotonic()
                                thumb_pending_until = track_changed_mono + 5.0
                                read_media_props = True

                            need_thumb = bool(
                                read_media_props
                                or thumb_pending_until > 0.0
                                or (
                                    cached_thumb_bytes is None
                                    and media_props is not None
                                    and media_props.thumbnail is not None
                                )
                            )
                            if need_thumb and media_props and media_props.thumbnail:
                                raw_bytes = await _read_thumbnail_bytes(media_props.thumbnail)
                                if raw_bytes:
                                    new_hash = _thumb_bytes_hash(raw_bytes)
                                    now_m = time.monotonic()
                                    if (
                                        prev_track_thumb_hash
                                        and new_hash == prev_track_thumb_hash
                                        and not same_release
                                        and thumb_pending_until > 0.0
                                        and (now_m - track_changed_mono) < 2.2
                                    ):
                                        pass
                                    else:
                                        if new_hash != cached_thumb_hash:
                                            cached_thumb_bytes = raw_bytes
                                            cached_thumb_hash = new_hash
                                        thumb_pending_until = 0.0

                            if thumb_pending_until > 0.0 and time.monotonic() >= thumb_pending_until:
                                thumb_pending_until = 0.0

                            new_data = {
                                "available": True,
                                "app_name": app_name,
                                "source_aumid": bound_session_aumid,
                                "title": title or "Sin título",
                                "artist": artist or app_name,
                                "album": album,
                                "is_playing": is_playing,
                                "base_pos_ms": max(0, pos_ms),
                                "duration_ms": max(0, dur_ms),
                                "sampled_at": last_updated_mono,
                                "thumb_bytes": cached_thumb_bytes,
                                "thumb_sig": f"{track_key}::{cached_thumb_hash}",
                            }
                            sig = (
                                True,
                                app_name,
                                title,
                                artist,
                                is_playing,
                                max(0, pos_ms),
                                max(0, dur_ms),
                                cached_thumb_hash,
                            )
                            with self._smtc_lock:
                                self._smtc_data = new_data
                            if sig != last_emitted_sig:
                                last_emitted_sig = sig
                                self._safe_emit_smtc_updated()
                except Exception as exc:
                    log.debug("Iteración SMTC: %s", exc)
                    _unbind_session()
                    if manager is not None and mgr_token is not None:
                        try:
                            manager.remove_current_session_changed(mgr_token)
                        except Exception:
                            pass
                    if manager is not None and sessions_token is not None:
                        try:
                            manager.remove_sessions_changed(sessions_token)
                        except Exception:
                            pass
                    manager = None
                    mgr_token = None
                    sessions_token = None
                    thumb_pending_until = 0.0
                    media_props_dirty = True

                if self._stop_flag:
                    break

                timeout: Optional[float]
                if thumb_pending_until > 0.0:
                    elapsed = time.monotonic() - track_changed_mono
                    timeout = 0.15 if elapsed < 1.5 else 0.35
                elif events_active:
                    timeout = None
                else:
                    timeout = 1.5

                try:
                    if timeout is None:
                        await wake_event.wait()
                    else:
                        await asyncio.wait_for(wake_event.wait(), timeout=timeout)
                except asyncio.TimeoutError:
                    pass
        finally:
            _unbind_session()
            if manager is not None and mgr_token is not None:
                try:
                    manager.remove_current_session_changed(mgr_token)
                except Exception:
                    pass
            if manager is not None and sessions_token is not None:
                try:
                    manager.remove_sessions_changed(sessions_token)
                except Exception:
                    pass

    def _on_smtc_updated(self) -> None:
        if self._preview_active or self._game_suspended:
            return
        self._refresh_active_snapshot(force_emit=False)

    def _on_ui_tick(self) -> None:
        if self._game_suspended:
            self._ui_tick.stop()
            return
        if self._preview_active:
            self.position_tick.emit(self._snapshot.position_ms, self._snapshot.duration_ms)
            return
        self._refresh_active_snapshot(force_emit=False)

    def _refresh_active_snapshot(self, force_emit: bool = False) -> None:
        with self._smtc_lock:
            data = dict(self._smtc_data)
        if data.get("available"):
            pos_ms = int(data.get("base_pos_ms", 0))
            if data.get("is_playing"):
                elapsed = int((time.monotonic() - data.get("sampled_at", time.monotonic())) * 1000)
                pos_ms += max(0, elapsed)
            dur_ms = int(data.get("duration_ms", 0))
            if dur_ms > 0:
                pos_ms = min(pos_ms, dur_ms)
            snap = MediaSnapshot(
                source="smtc",
                app_name=data.get("app_name", "Sistema"),
                source_aumid=data.get("source_aumid", ""),
                title=data.get("title", "Sin título"),
                artist=data.get("artist", ""),
                album=data.get("album", ""),
                is_playing=bool(data.get("is_playing")),
                position_ms=pos_ms,
                duration_ms=dur_ms,
                local_path="",
                has_art=data.get("thumb_bytes") is not None,
            )
            new_art = self._decode_thumb_if_needed(data.get("thumb_sig", ""), data.get("thumb_bytes"))
        else:
            snap = MediaSnapshot()
            new_art = None

        track_sig = f"{snap.source}::{snap.title}::{snap.artist}::"
        changed = (
            force_emit
            or snap.source != self._snapshot.source
            or snap.title != self._snapshot.title
            or snap.artist != self._snapshot.artist
            or snap.is_playing != self._snapshot.is_playing
            or snap.duration_ms != self._snapshot.duration_ms
            or snap.has_art != self._snapshot.has_art
        )

        self._snapshot = snap
        self._sync_ui_tick_state()
        self.position_tick.emit(snap.position_ms, snap.duration_ms)

        if new_art is not self._artwork:
            self._artwork = new_art
            self.artwork_changed.emit(new_art)

        if changed:
            self.state_changed.emit(snap)

        if track_sig != self._last_track_sig:
            self._last_track_sig = track_sig
            if snap.source != "none":
                self.track_changed.emit(snap.title, snap.artist, snap.duration_ms // 1000, "")
            else:
                self.track_changed.emit("", "", 0, "")

    def _decode_thumb_if_needed(self, sig: str, raw: Optional[bytes]) -> Optional[QImage]:
        if not raw:
            self._last_thumb_cache = ("", None)
            return None
        if self._last_thumb_cache[0] == sig:
            return self._last_thumb_cache[1]
        try:
            ba = QByteArray(raw)
            buf = QBuffer(ba)
            buf.open(QIODevice.OpenModeFlag.ReadOnly)
            reader = QImageReader(buf)
            reader.setAutoTransform(True)
            orig = reader.size()
            if orig.isValid() and (orig.width() > 320 or orig.height() > 320):
                reader.setScaledSize(orig.scaled(320, 320, Qt.AspectRatioMode.KeepAspectRatio))
            img = reader.read()
            buf.close()
            if img.isNull():
                img = QImage.fromData(raw)
            if img.isNull():
                self._last_thumb_cache = (sig, None)
                return None
            if img.width() > 320 or img.height() > 320:
                img = img.scaled(
                    320,
                    320,
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
            img = img.convertToFormat(QImage.Format.Format_RGBA8888)
            self._last_thumb_cache = (sig, img)
            return img
        except Exception as exc:
            log.debug("Error decodificando carátula SMTC: %s", exc)
            self._last_thumb_cache = (sig, None)
            return None
