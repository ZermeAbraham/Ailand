"""Servicio de Estante Flotante (Drop Shelf) para archivos temporales, imágenes y notas."""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QImage

from app.config import SHELF_DIR, ensure_directories

log = logging.getLogger("ailand.shelf")


@dataclass
class ShelfItem:
    id: str
    kind: str  # "file" | "image" | "text"
    name: str
    path: str
    preview_text: str = ""
    temporary: bool = False


class ShelfOcrService(QObject):
    """Gestiona archivos temporales arrastrados a la isla (sin dependencia WinRT OCR)."""

    shelf_changed = Signal()

    def __init__(self, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        ensure_directories()
        self.items: list[ShelfItem] = []

    def add_files(self, paths: list[str], temporary: bool = False) -> int:
        added = 0
        for p_str in paths:
            p = Path(p_str)
            if not p.exists():
                continue
            if any(it.path == str(p) for it in self.items):
                continue
            ext = p.suffix.lower()
            kind = "image" if ext in (".png", ".jpg", ".jpeg", ".bmp", ".webp") else "file"
            self.items.insert(
                0,
                ShelfItem(
                    id=uuid.uuid4().hex[:10],
                    kind=kind,
                    name=p.name,
                    path=str(p),
                    temporary=bool(temporary),
                ),
            )
            added += 1
        if added:
            self.shelf_changed.emit()
        return added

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
        ensure_directories()
        out = SHELF_DIR / f"{name_prefix}_{uuid.uuid4().hex[:8]}.png"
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
        ensure_directories()
        out = SHELF_DIR / f"Nota_{uuid.uuid4().hex[:8]}.txt"
        out.write_text(clean, encoding="utf-8")
        preview = " ".join(clean.splitlines())[:80]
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

    def remove_item(self, item_id: str) -> None:
        for i, it in enumerate(self.items):
            if it.id == item_id:
                if Path(it.path).parent == SHELF_DIR:
                    try:
                        Path(it.path).unlink(missing_ok=True)
                    except OSError:
                        pass
                self.items.pop(i)
                self.shelf_changed.emit()
                return

    def clear_all(self) -> None:
        for it in self.items:
            if Path(it.path).parent == SHELF_DIR:
                try:
                    Path(it.path).unlink(missing_ok=True)
                except OSError:
                    pass
        self.items.clear()
        self.shelf_changed.emit()
