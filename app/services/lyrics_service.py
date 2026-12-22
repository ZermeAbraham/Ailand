"""Servicio de letras sincronizadas: parser LRC, LRCLIB API, archivos locales .lrc y offset."""

from __future__ import annotations

import logging
import re
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QObject, Signal

from app.config import USER_AGENT
from app.http_client import HttpClientError, http_get_json
from app.storage import StorageManager

log = logging.getLogger("ailand.lyrics")

_LRC_TIME_RE = re.compile(r"\[(\d{1,3}):(\d{2})(?:[.:](\d{1,3}))?\]")
_CLEAN_NOISE_RE = re.compile(
    r"\s*[\(\[](?:official\s*(?:music\s*)?video|audio|lyric(?:s)?|letra|remaster(?:ed)?(?:\s*\d{4})?|hd|4k|live|feat\.?[^)\]]*)[\)\]]",
    re.IGNORECASE,
)


@dataclass
class LyricLine:
    time_ms: int
    text: str


def parse_lrc(lrc_text: str) -> list[LyricLine]:
    """Convierte texto en formato LRC estándar a una lista ordenada de LyricLine."""
    if not lrc_text:
        return []
    lines: list[LyricLine] = []
    for raw_line in lrc_text.splitlines():
        matches = list(_LRC_TIME_RE.finditer(raw_line))
        if not matches:
            continue
        lyric_body = _LRC_TIME_RE.sub("", raw_line).strip()
        for m in matches:
            mins = int(m.group(1))
            secs = int(m.group(2))
            frac = m.group(3) or "0"
            if len(frac) == 1:
                ms = int(frac) * 100
            elif len(frac) == 2:
                ms = int(frac) * 10
            else:
                ms = int(frac[:3])
            total_ms = (mins * 60 + secs) * 1000 + ms
            lines.append(LyricLine(time_ms=total_ms, text=lyric_body or "♪"))
    lines.sort(key=lambda item: item.time_ms)
    return lines


def clean_track_query(title: str, artist: str) -> tuple[str, str]:
    c_title = _CLEAN_NOISE_RE.sub("", title or "").strip(" -–|")
    c_artist = (artist or "").split(",")[0].strip()
    if " - " in c_title and not c_artist:
        parts = c_title.split(" - ", 1)
        c_artist, c_title = parts[0].strip(), parts[1].strip()
    return c_title or title.strip(), c_artist


def make_cache_key(title: str, artist: str) -> str:
    t, a = clean_track_query(title, artist)
    return f"{a.lower()}::{t.lower()}"


class LyricsService(QObject):
    """Obtiene letras sincronizadas desde .lrc local, SQLite o LRCLIB sin bloquear la UI."""

    lyrics_ready = Signal(str, list, str, int, str)
    # args: cache_key, list[LyricLine], plain_lyrics, offset_ms, source_label

    def __init__(self, storage: StorageManager, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self.storage = storage
        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._active_request_id = 0

    def shutdown(self) -> None:
        self._stop_event.set()
        with self._lock:
            self._active_request_id += 1

    def fetch_lyrics(
        self,
        title: str,
        artist: str,
        duration_sec: int = 0,
        local_audio_path: str = "",
        force_refresh: bool = False,
    ) -> None:
        if self._stop_event.is_set():
            return
        clean_title, clean_artist = clean_track_query(title, artist)
        with self._lock:
            self._active_request_id += 1
            req_id = self._active_request_id

        if not clean_title:
            self.lyrics_ready.emit("", [], "", 0, "Sin pista")
            return

        cache_key = make_cache_key(clean_title, clean_artist)

        # 1) Archivo .lrc junto a la canción local
        if local_audio_path:
            lrc_path = Path(local_audio_path).with_suffix(".lrc")
            if lrc_path.exists():
                try:
                    raw = lrc_path.read_text(encoding="utf-8", errors="replace")
                    parsed = parse_lrc(raw)
                    cached = self.storage.get_lyrics_cache(cache_key)
                    offset = int(cached["offset_ms"]) if cached else 0
                    self.storage.set_lyrics_cache(cache_key, raw, "", offset)
                    self.lyrics_ready.emit(cache_key, parsed, "", offset, f"LRC local ({lrc_path.name})")
                    return
                except OSError as exc:
                    log.warning("No se pudo leer LRC local %s: %s", lrc_path, exc)

        # 2) Caché SQLite
        if not force_refresh:
            cached = self.storage.get_lyrics_cache(cache_key)
            if cached and (cached["synced_lrc"] or cached["plain_lyrics"]):
                parsed = parse_lrc(cached["synced_lrc"])
                self.lyrics_ready.emit(
                    cache_key,
                    parsed,
                    cached["plain_lyrics"] or "",
                    int(cached["offset_ms"] or 0),
                    "Caché local",
                )
                return

        # 3) Consulta en segundo plano a LRCLIB
        t = threading.Thread(
            target=self._fetch_worker,
            args=(req_id, cache_key, clean_title, clean_artist, duration_sec),
            daemon=True,
        )
        t.start()

    def _fetch_worker(
        self,
        req_id: int,
        cache_key: str,
        title: str,
        artist: str,
        duration_sec: int,
    ) -> None:
        headers = {"User-Agent": USER_AGENT, "Lrclib-Client": USER_AGENT}
        synced_lrc = ""
        plain_lyrics = ""
        source = "Sin letra disponible"

        try:
            params: dict[str, str | int] = {"track_name": title}
            if artist:
                params["artist_name"] = artist
            if duration_sec and duration_sec > 5:
                params["duration"] = int(duration_sec)

            if artist:
                try:
                    status, data = http_get_json(
                        "https://lrclib.net/api/get",
                        params=params,
                        headers=headers,
                        timeout=7.0,
                    )
                    if status == 200 and isinstance(data, dict):
                        synced_lrc = data.get("syncedLyrics") or ""
                        plain_lyrics = data.get("plainLyrics") or ""
                        if synced_lrc or plain_lyrics:
                            source = "LRCLIB (Exacta)"
                except HttpClientError as exc:
                    if exc.status_code != 404:
                        log.debug("LRCLIB /api/get status %s: %s", exc.status_code, exc.message)

            if not synced_lrc and not plain_lyrics:
                q = f"{artist} {title}".strip()
                status, results = http_get_json(
                    "https://lrclib.net/api/search",
                    params={"q": q},
                    headers=headers,
                    timeout=7.0,
                )
                if status == 200 and isinstance(results, list) and results:
                    best = next((r for r in results if r.get("syncedLyrics")), results[0])
                    synced_lrc = best.get("syncedLyrics") or ""
                    plain_lyrics = best.get("plainLyrics") or ""
                    if synced_lrc:
                        source = "LRCLIB (Sincronizada)"
                    elif plain_lyrics:
                        source = "LRCLIB (Texto plano)"
        except HttpClientError as exc:
            log.info("Consulta LRCLIB falló (posible modo sin conexión): %s", exc)
            source = "Sin conexión a LRCLIB"
        except Exception as exc:
            log.warning("Error inesperado buscando letras: %s", exc)

        with self._lock:
            if self._stop_event.is_set() or req_id != self._active_request_id:
                return

        if (synced_lrc or plain_lyrics) and not self.storage.is_closed:
            try:
                self.storage.set_lyrics_cache(cache_key, synced_lrc, plain_lyrics, 0)
            except Exception as exc:
                log.debug("No se pudo guardar caché de letras: %s", exc)

        parsed = parse_lrc(synced_lrc)
        if self._stop_event.is_set():
            return
        try:
            self.lyrics_ready.emit(cache_key, parsed, plain_lyrics, 0, source)
        except RuntimeError:
            pass

    def import_lrc_file(self, cache_key: str, file_path: str) -> tuple[list[LyricLine], str]:
        raw = Path(file_path).read_text(encoding="utf-8", errors="replace")
        parsed = parse_lrc(raw)
        if parsed:
            self.storage.set_lyrics_cache(cache_key, raw, "", 0)
            self.lyrics_ready.emit(cache_key, parsed, "", 0, f"Importada ({Path(file_path).name})")
        return parsed, raw

    def set_offset_ms(self, cache_key: str, offset_ms: int) -> None:
        if cache_key:
            self.storage.update_lyrics_offset(cache_key, offset_ms)

    @staticmethod
    def active_line_index(lines: list[LyricLine], position_ms: int, offset_ms: int = 0) -> int:
        if not lines:
            return -1
        target = position_ms + offset_ms
        idx = -1
        for i, line in enumerate(lines):
            if line.time_ms <= target:
                idx = i
            else:
                break
        return idx
