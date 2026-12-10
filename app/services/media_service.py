"""Servicio de música unificado vía Windows SMTC (Spotify, YouTube, Edge, Chrome) y volumen del sistema."""

from __future__ import annotations

import asyncio
import ctypes
import hashlib
import io
import logging
import re
import threading
import time
from dataclasses import dataclass
from typing import Optional

from PIL import Image
from PySide6.QtCore import QObject, QRectF, QTimer, Qt, Signal
from PySide6.QtGui import QColor, QImage, QLinearGradient, QPainter, QPen, QRadialGradient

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

    def __init__(self, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self._snapshot = MediaSnapshot()
        self._artwork: Optional[QImage] = None
        self._preview_active = False

        # Estado SMTC (actualizado desde hilo daemon winrt)
        self._smtc_lock = threading.Lock()
        self._smtc_data: dict = {"available": False}
        self._smtc_command_queue: Optional[asyncio.Queue] = None
        self._smtc_loop: Optional[asyncio.AbstractEventLoop] = None
        self._stop_flag = False
        self._last_track_sig = ""
        self._last_thumb_cache: tuple[str, Optional[QImage]] = ("", None)

        # Timer de tick en hilo UI para interpolación suave de letras (120ms)
        self._ui_tick = QTimer(self)
        self._ui_tick.setInterval(120)
        self._ui_tick.timeout.connect(self._on_ui_tick)
        self._ui_tick.start()

        self._smtc_thread = threading.Thread(target=self._run_smtc_loop, daemon=True)
        self._smtc_thread.start()

    def shutdown(self) -> None:
        self._stop_flag = True
        self._ui_tick.stop()

    @property
    def snapshot(self) -> MediaSnapshot:
        return self._snapshot

    @property
    def artwork(self) -> Optional[QImage]:
        return self._artwork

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
        self._last_track_sig = sig
        self.artwork_changed.emit(artwork)
        self.state_changed.emit(snap)
        if track_changed:
            self.track_changed.emit(snap.title, snap.artist, snap.duration_ms // 1000, "")
        self.position_tick.emit(snap.position_ms, snap.duration_ms)

    # ── Controles SMTC ───────────────────────────────────────────────────────
    def toggle_play_pause(self) -> None:
        if self._preview_active:
            self._snapshot.is_playing = not self._snapshot.is_playing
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
                self._smtc_loop.call_soon_threadsafe(self._smtc_command_queue.put_nowait, cmd)
            except Exception as exc:
                log.debug("No se pudo enviar comando SMTC: %s", exc)

    # ── Loop Windows SMTC (WinRT) en hilo separado ───────────────────────────
    def _run_smtc_loop(self) -> None:
        try:
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            self._smtc_loop = loop
            self._smtc_command_queue = asyncio.Queue()
            loop.run_until_complete(self._smtc_async_worker())
        except Exception as exc:
            log.info("SMTC WinRT no disponible o detenido: %s", exc)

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

        manager = None
        last_track_key = ""
        prev_artist = ""
        prev_album = ""
        prev_track_thumb_hash = ""
        cached_thumb_bytes: Optional[bytes] = None
        cached_thumb_hash = ""
        recheck_polls = 0
        same_release = False
        empty_polls = 0

        while not self._stop_flag:
            try:
                if manager is None:
                    manager = await SessionManager.request_async()

                session = manager.get_current_session()
                while self._smtc_command_queue and not self._smtc_command_queue.empty():
                    cmd = self._smtc_command_queue.get_nowait()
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
                    empty_polls += 1
                    if empty_polls >= 4:
                        last_track_key = ""
                        prev_artist = ""
                        prev_album = ""
                        prev_track_thumb_hash = ""
                        cached_thumb_bytes = None
                        cached_thumb_hash = ""
                        recheck_polls = 0
                        with self._smtc_lock:
                            self._smtc_data = {"available": False}
                    await asyncio.sleep(0.45)
                    continue

                media_props = await session.try_get_media_properties_async()
                playback_info = session.get_playback_info()
                timeline = session.get_timeline_properties()

                title = (media_props.title or "").strip() if media_props else ""
                if not title:
                    empty_polls += 1
                    if empty_polls >= 4:
                        last_track_key = ""
                        prev_artist = ""
                        prev_album = ""
                        prev_track_thumb_hash = ""
                        cached_thumb_bytes = None
                        cached_thumb_hash = ""
                        recheck_polls = 0
                        with self._smtc_lock:
                            self._smtc_data = {"available": False}
                    await asyncio.sleep(0.45)
                    continue

                empty_polls = 0
                artist = (media_props.artist or "").strip() if media_props else ""
                album = (media_props.album_title or "").strip() if media_props else ""
                app_id = session.source_app_user_model_id or "Sistema"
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
                    recheck_polls = 10

                if recheck_polls > 0:
                    recheck_polls -= 1
                    raw_bytes: Optional[bytes] = None
                    if media_props and media_props.thumbnail:
                        try:
                            stream = await media_props.thumbnail.open_read_async()
                            size = int(stream.size)
                            if 0 < size < 4_000_000:
                                reader = DataReader(stream.get_input_stream_at(0))
                                await reader.load_async(size)
                                buf = bytearray(size)
                                reader.read_bytes(buf)
                                raw_bytes = bytes(buf)
                        except Exception:
                            raw_bytes = None
                    if raw_bytes:
                        new_hash = _thumb_bytes_hash(raw_bytes)
                        if (
                            prev_track_thumb_hash
                            and new_hash == prev_track_thumb_hash
                            and not same_release
                            and recheck_polls > 4
                        ):
                            pass
                        elif new_hash != cached_thumb_hash:
                            cached_thumb_bytes = raw_bytes
                            cached_thumb_hash = new_hash
                            if new_hash != prev_track_thumb_hash:
                                recheck_polls = min(recheck_polls, 2)

                with self._smtc_lock:
                    self._smtc_data = {
                        "available": bool(title),
                        "app_name": app_name,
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
            except Exception as exc:
                log.debug("Iteración SMTC: %s", exc)
                manager = None

            await asyncio.sleep(0.45)

    def _on_ui_tick(self) -> None:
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
            pil = Image.open(io.BytesIO(raw)).convert("RGBA")
            pil.thumbnail((320, 320), Image.Resampling.LANCZOS)
            data = pil.tobytes("raw", "RGBA")
            img = QImage(data, pil.width, pil.height, pil.width * 4, QImage.Format.Format_RGBA8888).copy()
            self._last_thumb_cache = (sig, img)
            return img
        except Exception:
            self._last_thumb_cache = (sig, None)
            return None
