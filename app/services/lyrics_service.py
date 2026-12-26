"""Servicio de letras sincronizadas: parser LRC, LRCLIB API, archivos locales .lrc y offset."""

from __future__ import annotations

import logging
import re
import threading
import time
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


def _norm_text(s: str) -> str:
    """Normaliza título/artista para puntuación de coincidencias en LRCLIB."""
    cleaned = _CLEAN_NOISE_RE.sub(" ", s or "").lower()
    cleaned = re.sub(r"[^\w\s]", " ", cleaned)
    return re.sub(r"\s+", " ", cleaned).strip()


def _text_similarity_score(
    query: str,
    candidate: str,
    exact_pts: float,
    contains_pts: float,
    overlap_pts: float,
    mismatch_penalty: float,
) -> float:
    nq = _norm_text(query)
    nc = _norm_text(candidate)
    if not nq:
        return 0.0
    if not nc:
        return -mismatch_penalty * 0.5
    if nq == nc:
        return exact_pts
    if nq in nc or nc in nq:
        return contains_pts
    q_toks = set(nq.split())
    c_toks = set(nc.split())
    inter = q_toks & c_toks
    if not inter:
        return -mismatch_penalty
    ratio = len(inter) / float(max(len(q_toks), len(c_toks)))
    return overlap_pts * ratio


def _score_lrclib_candidate(cand: dict, title: str, artist: str, duration_sec: int) -> float:
    has_synced = bool((cand.get("syncedLyrics") or "").strip())
    has_plain = bool((cand.get("plainLyrics") or "").strip())
    if not has_synced and not has_plain:
        return -999.0

    score = 30.0 if has_synced else 8.0
    cand_title = str(cand.get("trackName") or cand.get("name") or "")
    cand_artist = str(cand.get("artistName") or "")

    title_score = _text_similarity_score(title, cand_title, 45.0, 25.0, 25.0, 40.0)
    if _norm_text(title) and title_score < 0.0:
        return -999.0
    score += title_score
    if _norm_text(artist):
        score += _text_similarity_score(artist, cand_artist, 30.0, 18.0, 15.0, 18.0)

    if duration_sec and duration_sec > 5:
        try:
            cand_dur = float(cand.get("duration") or 0.0)
        except (TypeError, ValueError):
            cand_dur = 0.0
        if cand_dur > 0.0:
            diff = abs(cand_dur - float(duration_sec))
            if diff <= 3.0:
                score += 40.0
            elif diff <= 6.0:
                score += 25.0
            elif diff <= 12.0:
                score += 10.0
            elif diff <= 20.0:
                score -= 5.0
            else:
                score -= 35.0
    return score


def select_best_lrclib_result(
    results: list[dict],
    title: str,
    artist: str,
    duration_sec: int = 0,
) -> Optional[dict]:
    """Elige el mejor candidato de LRCLIB priorizando letra sincronizada, título, artista y duración."""
    best_item: Optional[dict] = None
    best_score = 0.0
    for cand in results:
        if not isinstance(cand, dict):
            continue
        sc = _score_lrclib_candidate(cand, title, artist, duration_sec)
        if sc > best_score:
            best_score = sc
            best_item = cand
    return best_item


class LyricsService(QObject):
    """Obtiene letras sincronizadas desde .lrc local, SQLite o LRCLIB sin bloquear la UI."""

    lyrics_ready = Signal(str, list, str, int, str)
    # args: cache_key, list[LyricLine], plain_lyrics, offset_ms, source_label

    _MISS_TTL_SEC = 600.0
    _MISS_MAX_ENTRIES = 64
    _MAX_LRC_FILE_BYTES = 512 * 1024

    def __init__(self, storage: StorageManager, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self.storage = storage
        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._active_request_id = 0
        self._miss_cache: dict[str, float] = {}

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
        cached = self.storage.get_lyrics_cache(cache_key) if not self.storage.is_closed else None
        preserved_offset = int(cached["offset_ms"] or 0) if cached else 0

        if force_refresh:
            with self._lock:
                self._miss_cache.pop(cache_key, None)

        # 1) Archivo .lrc junto a la canción local
        if local_audio_path:
            lrc_path = Path(local_audio_path).with_suffix(".lrc")
            if lrc_path.exists():
                try:
                    raw = lrc_path.read_text(encoding="utf-8", errors="replace")
                    parsed = parse_lrc(raw)
                    with self._lock:
                        self._miss_cache.pop(cache_key, None)
                    if not self.storage.is_closed:
                        self.storage.set_lyrics_cache(cache_key, raw, "", preserved_offset)
                    self.lyrics_ready.emit(cache_key, parsed, "", preserved_offset, f"LRC local ({lrc_path.name})")
                    return
                except OSError as exc:
                    log.warning("No se pudo leer LRC local %s: %s", lrc_path, exc)

        # 2) Caché SQLite o caché negativa temporal
        if not force_refresh:
            if cached and (cached["synced_lrc"] or cached["plain_lyrics"]):
                parsed = parse_lrc(cached["synced_lrc"])
                self.lyrics_ready.emit(
                    cache_key,
                    parsed,
                    cached["plain_lyrics"] or "",
                    preserved_offset,
                    "Caché local",
                )
                return
            with self._lock:
                miss_ts = self._miss_cache.get(cache_key)
                if miss_ts is not None:
                    if (time.monotonic() - miss_ts) < self._MISS_TTL_SEC:
                        self.lyrics_ready.emit(
                            cache_key, [], "", preserved_offset, "Sin letra disponible (caché)"
                        )
                        return
                    self._miss_cache.pop(cache_key, None)

        # 3) Consulta en segundo plano a LRCLIB
        t = threading.Thread(
            target=self._fetch_worker,
            args=(req_id, cache_key, clean_title, clean_artist, duration_sec, preserved_offset),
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
        preserved_offset_ms: int = 0,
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
                    best = select_best_lrclib_result(results, title, artist, duration_sec)
                    if best is not None:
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
            if synced_lrc or plain_lyrics:
                self._miss_cache.pop(cache_key, None)
            elif source == "Sin letra disponible":
                if len(self._miss_cache) >= self._MISS_MAX_ENTRIES:
                    oldest_key = min(self._miss_cache, key=self._miss_cache.get)  # type: ignore[arg-type]
                    self._miss_cache.pop(oldest_key, None)
                self._miss_cache[cache_key] = time.monotonic()

        if (synced_lrc or plain_lyrics) and not self.storage.is_closed:
            try:
                self.storage.set_lyrics_cache(cache_key, synced_lrc, plain_lyrics, preserved_offset_ms)
            except Exception as exc:
                log.debug("No se pudo guardar caché de letras: %s", exc)

        parsed = parse_lrc(synced_lrc)
        if self._stop_event.is_set():
            return
        try:
            self.lyrics_ready.emit(cache_key, parsed, plain_lyrics, preserved_offset_ms, source)
        except RuntimeError:
            pass

    def import_lrc_file(self, cache_key: str, file_path: str) -> tuple[list[LyricLine], str]:
        p = Path(file_path)
        try:
            if not p.exists() or p.stat().st_size > self._MAX_LRC_FILE_BYTES:
                return [], ""
            raw = p.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            log.warning("No se pudo importar LRC %s: %s", file_path, exc)
            return [], ""
        parsed = parse_lrc(raw)
        if parsed:
            cached = self.storage.get_lyrics_cache(cache_key) if not self.storage.is_closed else None
            offset_ms = int(cached["offset_ms"] or 0) if cached else 0
            with self._lock:
                self._miss_cache.pop(cache_key, None)
            if not self.storage.is_closed:
                self.storage.set_lyrics_cache(cache_key, raw, "", offset_ms)
            self.lyrics_ready.emit(cache_key, parsed, "", offset_ms, f"Importada ({p.name})")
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
