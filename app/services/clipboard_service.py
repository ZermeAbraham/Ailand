"""Servicio de monitor de Portapapeles (texto e imágenes) con debounce y deduplicación."""

from __future__ import annotations

import hashlib
import logging
import uuid
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtGui import QGuiApplication, QImage

from app.config import (
    CLIPBOARD_IMAGES_DIR,
    MAX_CLIPBOARD_IMAGE_DIM,
    MAX_CLIPBOARD_TEXT_CHARS,
    ensure_directories,
)
from app.storage import StorageManager

log = logging.getLogger("ailand.clipboard")


def compute_text_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", errors="ignore")).hexdigest()


def compute_image_hash(image: QImage) -> str:
    thumb = image.scaled(32, 32)
    thumb = thumb.convertToFormat(QImage.Format.Format_RGBA8888)
    raw = bytes(thumb.constBits())
    return hashlib.sha256(f"{image.width()}x{image.height()}:".encode() + raw).hexdigest()


class ClipboardService(QObject):
    """Observa el portapapeles de Windows con debounce de 60ms y guarda texto e imágenes."""

    history_changed = Signal()
    item_captured = Signal(str)  # "Texto guardado" / "Imagen capturada"
    recent_captured = Signal(dict)

    def __init__(self, storage: StorageManager, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        ensure_directories()
        self.storage = storage
        self._clipboard = QGuiApplication.clipboard()
        self._ignore_hash: str = ""
        self._suspended: bool = False
        self._debounce = QTimer(self)
        self._debounce.setSingleShot(True)
        self._debounce.setInterval(65)
        self._debounce.timeout.connect(self._process_clipboard)
        if self._clipboard is not None:
            self._clipboard.dataChanged.connect(self._on_data_changed)
        self.cleanup_orphan_images()

    def cleanup_orphan_images(self) -> int:
        """Elimina PNGs huérfanos en clipboard_images que ya no están en SQLite."""
        removed = 0
        try:
            referenced = {Path(p).resolve() for p in self.storage.list_clipboard_image_paths()}
            for f in CLIPBOARD_IMAGES_DIR.glob("clip_*.png"):
                if f.resolve() not in referenced:
                    try:
                        f.unlink(missing_ok=True)
                        removed += 1
                    except OSError:
                        pass
        except Exception:
            pass
        return removed

    def set_suspended(self, suspended: bool) -> None:
        self._suspended = bool(suspended)
        if self._suspended:
            self._debounce.stop()

    def shutdown(self) -> None:
        self._suspended = True
        self._debounce.stop()
        if self._clipboard is not None:
            try:
                self._clipboard.dataChanged.disconnect(self._on_data_changed)
            except (RuntimeError, TypeError):
                pass

    def _on_data_changed(self) -> None:
        if self._suspended:
            return
        self._debounce.start()

    def _process_clipboard(self) -> None:
        if self._clipboard is None or self._suspended:
            return
        try:
            from modules.otp.clipboard_win32 import is_clipboard_excluded_from_monitor

            if is_clipboard_excluded_from_monitor():
                return
            mime = self._clipboard.mimeData()
            if mime is None:
                return

            if mime.hasImage():
                img = self._clipboard.image()
                if not img.isNull():
                    self.record_image(img, from_os_clipboard=True)
                    return

            if mime.hasText():
                text = self._clipboard.text()
                if text and text.strip():
                    self.record_text(text)
        except Exception as exc:
            log.debug("Lectura temporal de portapapeles omitida: %s", exc)

    def record_image(
        self,
        image: QImage,
        notify: bool = False,
        from_os_clipboard: bool = False,
    ) -> Optional[int]:
        if image.isNull():
            return None
        if image.width() > MAX_CLIPBOARD_IMAGE_DIM or image.height() > MAX_CLIPBOARD_IMAGE_DIM:
            image = image.scaled(
                MAX_CLIPBOARD_IMAGE_DIM,
                MAX_CLIPBOARD_IMAGE_DIM,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
        img_hash = compute_image_hash(image)
        if img_hash == self._ignore_hash:
            self._ignore_hash = ""
            return None

        filename = f"clip_{uuid.uuid4().hex[:12]}.png"
        out_path = CLIPBOARD_IMAGES_DIR / filename
        if not image.save(str(out_path), "PNG"):
            return None

        item_id = self.storage.upsert_clipboard_item(
            item_type="image",
            content_hash=img_hash,
            content_text=f"Imagen {image.width()}×{image.height()} px",
            image_path=str(out_path),
            width=image.width(),
            height=image.height(),
        )
        self.history_changed.emit()
        self.recent_captured.emit(
            {
                "id": item_id,
                "item_type": "image",
                "content_text": f"Imagen {image.width()}×{image.height()} px",
                "image_path": str(out_path),
                "width": image.width(),
                "height": image.height(),
                "from_os_clipboard": bool(from_os_clipboard),
            }
        )
        if notify:
            self.item_captured.emit(f"Imagen ({image.width()}×{image.height()}) en portapapeles")
        return item_id

    def record_text(self, text: str, notify: bool = False) -> Optional[int]:
        clean = text.strip()
        if not clean:
            return None
        if len(text) > MAX_CLIPBOARD_TEXT_CHARS:
            text = text[:MAX_CLIPBOARD_TEXT_CHARS]
        txt_hash = compute_text_hash(text)
        if txt_hash == self._ignore_hash:
            self._ignore_hash = ""
            return None

        item_id = self.storage.upsert_clipboard_item(
            item_type="text",
            content_hash=txt_hash,
            content_text=text,
        )
        self.history_changed.emit()
        self.recent_captured.emit(
            {
                "id": item_id,
                "item_type": "text",
                "content_text": text,
                "image_path": "",
                "width": 0,
                "height": 0,
            }
        )
        if notify:
            self.item_captured.emit("Texto copiado al historial")
        return item_id

    def copy_item_to_clipboard(self, item: dict) -> bool:
        if self._clipboard is None:
            return False
        if item.get("item_type") == "image":
            img_path = item.get("image_path", "")
            if not img_path or not Path(img_path).exists():
                return False
            img = QImage(img_path)
            if img.isNull():
                return False
            self._ignore_hash = compute_image_hash(img)
            self._clipboard.setImage(img)
            return True

        text = item.get("content_text", "")
        if text:
            self._ignore_hash = compute_text_hash(text)
            self._clipboard.setText(text)
            return True
        return False

    def list_items(self, filter_type: str = "all", search: str = "") -> list[dict]:
        return self.storage.list_clipboard_items(filter_type=filter_type, search=search)

    def toggle_pin(self, item_id: int) -> bool:
        res = self.storage.toggle_clipboard_pin(item_id)
        self.history_changed.emit()
        return res

    def delete_item(self, item_id: int) -> None:
        self.storage.delete_clipboard_item(item_id)
        self.history_changed.emit()

    def clear_unpinned(self) -> None:
        self.storage.clear_unpinned_clipboard()
        self.history_changed.emit()

    def get_limits(self) -> tuple[int, int]:
        return self.storage.get_clipboard_limits()

    def set_limits(self, max_texts: int, max_images: int) -> tuple[int, int]:
        applied = self.storage.set_clipboard_limits(max_texts, max_images)
        self.history_changed.emit()
        return applied

    def counts(self) -> tuple[int, int]:
        return self.storage.clipboard_counts()
