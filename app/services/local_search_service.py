"""Búsqueda local ligera de archivos y carpetas con os.scandir perezoso, TTL y tope de entradas."""

from __future__ import annotations

import logging
import os
import subprocess
import threading
import time
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QObject, Signal

log = logging.getLogger("ailand.local_search")

_IGNORED_DIRS: frozenset[str] = frozenset(
    {
        ".git",
        ".venv",
        "venv",
        "node_modules",
        "__pycache__",
        ".ruff_cache",
        ".mypy_cache",
        ".pytest_cache",
        "appdata",
        "$recycle.bin",
        "system volume information",
        "dist",
        "build",
        "target",
    }
)


@dataclass(frozen=True)
class LocalFileMatch:
    name: str
    path: str
    parent_label: str
    is_dir: bool
    ext: str
    mtime: float


def default_search_roots() -> list[Path]:
    """Devuelve carpetas de usuario existentes y deduplicadas (Desktop, Documents, Downloads, etc.)."""
    home = Path.home()
    candidates: list[Path] = []
    for sub in ("Desktop", "Documents", "Downloads", "Pictures", "Music", "Videos"):
        candidates.append(home / sub)
    onedrive = os.environ.get("OneDrive") or os.environ.get("OneDriveConsumer") or ""
    if onedrive:
        od_root = Path(onedrive)
        for sub in ("Desktop", "Escritorio", "Documents", "Documentos", "Pictures", "Imágenes"):
            candidates.append(od_root / sub)

    roots: list[Path] = []
    seen: set[str] = set()
    for p in candidates:
        try:
            if not p.exists() or not p.is_dir():
                continue
            key = str(p.resolve()).lower()
        except OSError:
            continue
        if key not in seen:
            seen.add(key)
            roots.append(p)
    return roots


def scan_roots_lazy(
    roots: list[Path],
    *,
    max_entries: int = 4000,
    max_depth: int = 4,
    stop_event: Optional[threading.Event] = None,
) -> list[LocalFileMatch]:
    """Recorre carpetas en BFS usando os.scandir sin seguir symlinks, respetando tope y profundidad."""
    limit = max(1, int(max_entries))
    depth_cap = max(0, int(max_depth))
    results: list[LocalFileMatch] = []
    queue: deque[tuple[Path, str, int]] = deque()

    for root in roots:
        if root.is_dir():
            queue.append((root, root.name or str(root), 0))

    while queue and len(results) < limit:
        if stop_event is not None and stop_event.is_set():
            break
        cur_dir, root_label, depth = queue.popleft()
        try:
            with os.scandir(cur_dir) as it:
                for entry in it:
                    if stop_event is not None and stop_event.is_set():
                        return results
                    name = entry.name
                    if not name or name.startswith(".") or name.startswith("~$"):
                        continue
                    low = name.lower()
                    try:
                        is_dir = entry.is_dir(follow_symlinks=False)
                        if is_dir and low in _IGNORED_DIRS:
                            continue
                        st = entry.stat(follow_symlinks=False)
                    except OSError:
                        continue

                    parent_name = cur_dir.name or root_label
                    parent_label = root_label if depth == 0 else f"{root_label} / {parent_name}"
                    ext = "folder" if is_dir else (Path(name).suffix.lstrip(".").lower() or "file")
                    results.append(
                        LocalFileMatch(
                            name=name,
                            path=entry.path,
                            parent_label=parent_label,
                            is_dir=is_dir,
                            ext=ext,
                            mtime=float(st.st_mtime),
                        )
                    )
                    if len(results) >= limit:
                        return results
                    if is_dir and depth < depth_cap:
                        queue.append((Path(entry.path), root_label, depth + 1))
        except OSError:
            continue

    return results


def filter_local_matches(
    entries: list[LocalFileMatch],
    query: str,
    limit: int = 5,
) -> list[LocalFileMatch]:
    """Filtra y ordena coincidencias por exactitud en nombre, prefijo, subcadena y recencia."""
    raw = (query or "").strip()
    if raw.lower().startswith("f "):
        raw = raw[2:].strip()
    elif raw.startswith("/"):
        raw = raw[1:].strip()
    tokens = [t for t in raw.lower().split() if t]
    if not tokens:
        return []
    full_q = " ".join(tokens)

    scored: list[tuple[tuple[int, float, int], LocalFileMatch]] = []
    for item in entries:
        name_low = item.name.lower()
        stem_low = Path(item.name).stem.lower() if not item.is_dir else name_low
        hay = f"{name_low} {item.parent_label.lower()}"
        if not all(tok in hay for tok in tokens):
            continue
        if stem_low == full_q or name_low == full_q:
            tier = 0
        elif name_low.startswith(full_q):
            tier = 1
        elif all(tok in name_low for tok in tokens):
            tier = 2
        else:
            tier = 3
        scored.append(((tier, -item.mtime, len(item.name)), item))

    scored.sort(key=lambda pair: pair[0])
    return [pair[1] for pair in scored[: max(1, int(limit))]]


def open_local_path(path: str) -> bool:
    """Abre un archivo o carpeta con la aplicación predeterminada de Windows."""
    clean = (path or "").strip()
    if not clean or not Path(clean).exists():
        return False
    try:
        os.startfile(clean)  # type: ignore[attr-defined]
        return True
    except OSError as exc:
        log.debug("No se pudo abrir ruta local %s: %s", clean, exc)
        return False


def reveal_local_path(path: str) -> bool:
    """Muestra y selecciona un archivo o carpeta en el Explorador de Windows."""
    clean = (path or "").strip()
    if not clean or not Path(clean).exists():
        return False
    try:
        subprocess.Popen(["explorer.exe", f"/select,{clean}"])
        return True
    except OSError as exc:
        log.debug("No se pudo revelar ruta local %s: %s", clean, exc)
        return False


class LocalFileSearchService(QObject):
    """Índice perezoso en RAM con TTL (0% CPU en reposo: no escanea hasta que el usuario busca)."""

    results_ready = Signal(str, list)  # query, list[LocalFileMatch]

    MAX_ENTRIES = 4000
    INDEX_TTL_SEC = 300.0
    MAX_DEPTH = 4
    MAX_RESULTS = 5

    def __init__(
        self,
        roots: Optional[list[Path]] = None,
        ttl_sec: float = INDEX_TTL_SEC,
        max_entries: int = MAX_ENTRIES,
        max_depth: int = MAX_DEPTH,
        parent: Optional[QObject] = None,
    ) -> None:
        super().__init__(parent)
        self._explicit_roots = [Path(r) for r in roots] if roots is not None else None
        self._ttl_sec = max(1.0, float(ttl_sec))
        self._max_entries = max(1, int(max_entries))
        self._max_depth = max(0, int(max_depth))
        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._search_gen = 0
        self._index: list[LocalFileMatch] = []
        self._indexed_at: float = 0.0

    def _roots(self) -> list[Path]:
        return list(self._explicit_roots) if self._explicit_roots is not None else default_search_roots()

    def invalidate_cache(self) -> None:
        with self._lock:
            self._index = []
            self._indexed_at = 0.0

    def shutdown(self) -> None:
        self._stop_event.set()
        with self._lock:
            self._search_gen += 1
            self._index = []
            self._indexed_at = 0.0

    def _safe_emit(self, query: str, matches: list[LocalFileMatch]) -> None:
        if self._stop_event.is_set():
            return
        try:
            self.results_ready.emit(query, matches)
        except RuntimeError:
            pass

    def search(self, query: str, limit: int = MAX_RESULTS) -> None:
        clean = (query or "").strip()
        if len(clean) < 2 or self._stop_event.is_set():
            self._safe_emit(clean, [])
            return

        now = time.monotonic()
        with self._lock:
            self._search_gen += 1
            req_gen = self._search_gen
            cache_valid = self._indexed_at > 0.0 and (now - self._indexed_at) < self._ttl_sec
            cached_entries = list(self._index) if cache_valid else None

        if cached_entries is not None:
            matches = filter_local_matches(cached_entries, clean, limit=limit)
            self._safe_emit(clean, matches)
            return

        threading.Thread(
            target=self._scan_and_emit_worker,
            args=(req_gen, clean, limit),
            name="ailand-local-search",
            daemon=True,
        ).start()

    def _scan_and_emit_worker(self, req_gen: int, query: str, limit: int) -> None:
        if self._stop_event.is_set():
            return
        entries = scan_roots_lazy(
            self._roots(),
            max_entries=self._max_entries,
            max_depth=self._max_depth,
            stop_event=self._stop_event,
        )
        with self._lock:
            if self._stop_event.is_set():
                return
            self._index = entries
            self._indexed_at = time.monotonic()
            if req_gen != self._search_gen:
                return
        matches = filter_local_matches(entries, query, limit=limit)
        self._safe_emit(query, matches)
