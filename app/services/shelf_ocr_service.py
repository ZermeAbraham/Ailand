"""Servicio de Estante Flotante (Drop Shelf) con limpieza de huérfanos, carpetas, ZIP async y consumir al arrastrar."""

from __future__ import annotations

import logging
import os
import threading
import uuid
import weakref
import zipfile
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QImage

from app.config import SHELF_DIR, ensure_directories

log = logging.getLogger("ailand.shelf")

_IMAGE_EXTS = frozenset({".png", ".jpg", ".jpeg", ".bmp", ".webp", ".gif"})
_LIVE_INSTANCES: weakref.WeakSet[ShelfOcrService] = weakref.WeakSet()


def _norm_path_key(path: Path | str) -> str:
    try:
        return os.path.normcase(str(Path(path).resolve()))
    except OSError:
        return os.path.normcase(str(Path(path)))


@dataclass
class ShelfItem:
    id: str
    kind: str  # "file" | "folder" | "image" | "text"
    name: str
    path: str
    preview_text: str = ""
    temporary: bool = False


class ShelfOcrService(QObject):
    """Gestiona archivos, carpetas, imágenes y notas temporales arrastradas a la isla."""

    shelf_changed = Signal()
    zip_created = Signal(str)
    zip_failed = Signal(str)

    def __init__(self, parent: Optional[QObject] = None, shelf_dir: Optional[Path] = None) -> None:
        super().__init__(parent)
        self._shelf_dir = Path(shelf_dir) if shelf_dir is not None else SHELF_DIR
        if shelf_dir is None:
            ensure_directories()
        else:
            self._shelf_dir.mkdir(parents=True, exist_ok=True)
        self.items: list[ShelfItem] = []
        self._consume_on_drag = False
        self._shutdown_event = threading.Event()
        self._zip_threads_lock = threading.Lock()
        self._zip_threads: list[threading.Thread] = []
        _LIVE_INSTANCES.add(self)
        self.cleanup_orphan_files()

    @property
    def shelf_dir(self) -> Path:
        return self._shelf_dir

    @property
    def consume_on_drag(self) -> bool:
        return self._consume_on_drag

    def set_consume_on_drag(self, enabled: bool) -> None:
        self._consume_on_drag = bool(enabled)

    def _is_managed_path(self, path: Path | str) -> bool:
        try:
            return _norm_path_key(Path(path).resolve().parent) == _norm_path_key(self._shelf_dir)
        except OSError:
            return False

    def cleanup_orphan_files(self) -> int:
        """Elimina archivos huérfanos en shelf_dir no referenciados por ninguna instancia viva."""
        removed = 0
        try:
            if not self._shelf_dir.exists():
                return 0
            referenced: set[str] = set()
            for inst in list(_LIVE_INSTANCES):
                for it in inst.items:
                    referenced.add(_norm_path_key(it.path))
            for entry in self._shelf_dir.iterdir():
                if not entry.is_file():
                    continue
                if _norm_path_key(entry) not in referenced:
                    try:
                        entry.unlink(missing_ok=True)
                        removed += 1
                    except OSError:
                        pass
        except OSError:
            pass
        return removed

    def shutdown(self) -> None:
        self._shutdown_event.set()
        with self._zip_threads_lock:
            threads = list(self._zip_threads)
            self._zip_threads.clear()
        for t in threads:
            if t.is_alive():
                t.join(timeout=1.5)
        self.clear_temporary()
        # Limpiar archivos administrados (notas/recortes/ZIP) al salir de la sesión
        for it in list(self.items):
            if self._is_managed_path(it.path):
                try:
                    Path(it.path).unlink(missing_ok=True)
                except OSError:
                    pass
        self.items.clear()

    def add_files(self, paths: list[str], temporary: bool = False) -> int:
        added = 0
        existing_keys = {_norm_path_key(it.path) for it in self.items}
        for p_str in paths:
            if not p_str:
                continue
            p = Path(p_str)
            if not p.exists():
                continue
            key = _norm_path_key(p)
            if key in existing_keys:
                continue
            if p.is_dir():
                kind = "folder"
            elif p.suffix.lower() in _IMAGE_EXTS:
                kind = "image"
            else:
                kind = "file"
            self.items.insert(
                0,
                ShelfItem(
                    id=uuid.uuid4().hex[:10],
                    kind=kind,
                    name=p.name or str(p),
                    path=str(p),
                    temporary=bool(temporary),
                ),
            )
            existing_keys.add(key)
            added += 1
        if added:
            self.shelf_changed.emit()
        return added

    def prune_missing(self, emit: bool = True) -> int:
        """Elimina referencias a archivos o carpetas que ya no existen en disco."""
        before = len(self.items)
        kept: list[ShelfItem] = []
        for it in self.items:
            if Path(it.path).exists():
                kept.append(it)
        removed = before - len(kept)
        if removed:
            self.items = kept
            if emit:
                self.shelf_changed.emit()
        return removed

    def existing_paths(self) -> list[str]:
        return [it.path for it in self.items if Path(it.path).exists()]

    def clear_temporary(self) -> int:
        """Elimina referencias temporales del Shelf al cerrar sin borrar descargas reales del usuario."""
        before = len(self.items)
        self.items = [it for it in self.items if not it.temporary]
        removed = before - len(self.items)
        if removed:
            self.shelf_changed.emit()
        return removed

    def add_image(self, image: QImage, name_prefix: str = "Recorte") -> Optional[ShelfItem]:
        if image.isNull():
            return None
        self._shelf_dir.mkdir(parents=True, exist_ok=True)
        out = self._shelf_dir / f"{name_prefix}_{uuid.uuid4().hex[:8]}.png"
        if not image.save(str(out), "PNG"):
            return None
        item = ShelfItem(
            id=uuid.uuid4().hex[:10],
            kind="image",
            name=out.name,
            path=str(out),
        )
        self.items.insert(0, item)
        self.shelf_changed.emit()
        return item

    def add_text_snippet(self, text: str) -> Optional[ShelfItem]:
        clean = text.strip()
        if not clean:
            return None
        self._shelf_dir.mkdir(parents=True, exist_ok=True)
        out = self._shelf_dir / f"Nota_{uuid.uuid4().hex[:8]}.txt"
        out.write_text(clean, encoding="utf-8")
        preview = " ".join(clean.splitlines())[:120]
        item = ShelfItem(
            id=uuid.uuid4().hex[:10],
            kind="text",
            name=out.name,
            path=str(out),
            preview_text=preview,
        )
        self.items.insert(0, item)
        self.shelf_changed.emit()
        return item

    def compress_all_to_zip_async(self) -> bool:
        """Comprime todos los archivos y carpetas actuales del Estante en un ZIP en segundo plano."""
        paths = self.existing_paths()
        if not paths:
            return False
        self._shelf_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        out_zip = self._shelf_dir / f"Estante_{stamp}.zip"
        idx = 1
        while out_zip.exists():
            out_zip = self._shelf_dir / f"Estante_{stamp}_{idx}.zip"
            idx += 1

        out_str = str(out_zip)

        def _build_zip() -> None:
            try:
                used_names: set[str] = set()

                def _unique_name(arc: str) -> str:
                    norm = arc.replace("\\", "/")
                    if norm.lower() not in used_names:
                        used_names.add(norm.lower())
                        return norm
                    p_arc = Path(norm)
                    parent = p_arc.parent.as_posix()
                    stem, suf = p_arc.stem, p_arc.suffix
                    k = 2
                    while True:
                        cand_name = f"{stem}_{k}{suf}"
                        cand = f"{parent}/{cand_name}" if parent and parent != "." else cand_name
                        if cand.lower() not in used_names:
                            used_names.add(cand.lower())
                            return cand
                        k += 1

                with zipfile.ZipFile(out_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                    for p_raw in paths:
                        if self._shutdown_event.is_set():
                            raise InterruptedError("Compresión cancelada por cierre")
                        p = Path(p_raw)
                        if not p.exists():
                            continue
                        if p.is_file():
                            zf.write(p, arcname=_unique_name(p.name))
                        elif p.is_dir():
                            base_name = p.name or "carpeta"
                            for root, _dirs, files in os.walk(p):
                                if self._shutdown_event.is_set():
                                    raise InterruptedError("Compresión cancelada por cierre")
                                for fn in files:
                                    fp = Path(root) / fn
                                    rel = fp.relative_to(p).as_posix()
                                    zf.write(fp, arcname=_unique_name(f"{base_name}/{rel}"))

                if not self._shutdown_event.is_set():
                    try:
                        self.zip_created.emit(out_str)
                    except RuntimeError:
                        pass
            except Exception as exc:
                try:
                    out_zip.unlink(missing_ok=True)
                except OSError:
                    pass
                if not self._shutdown_event.is_set():
                    log.warning("Error creando ZIP del Estante: %s", exc)
                    try:
                        self.zip_failed.emit(str(exc)[:120])
                    except RuntimeError:
                        pass
            finally:
                with self._zip_threads_lock:
                    cur = threading.current_thread()
                    self._zip_threads = [t for t in self._zip_threads if t is not cur and t.is_alive()]

        t = threading.Thread(target=_build_zip, name="ailand-shelf-zip", daemon=True)
        with self._zip_threads_lock:
            self._zip_threads = [th for th in self._zip_threads if th.is_alive()]
            self._zip_threads.append(t)
        t.start()
        return True

    def remove_item(self, item_id: str) -> None:
        for i, it in enumerate(self.items):
            if it.id == item_id:
                if self._is_managed_path(it.path):
                    try:
                        Path(it.path).unlink(missing_ok=True)
                    except OSError:
                        pass
                self.items.pop(i)
                self.shelf_changed.emit()
                return

    def clear_all(self) -> None:
        for it in self.items:
            if self._is_managed_path(it.path):
                try:
                    Path(it.path).unlink(missing_ok=True)
                except OSError:
                    pass
        self.items.clear()
        self.shelf_changed.emit()
