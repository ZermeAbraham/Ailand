"""Servicio de monitor de Portapapeles (texto e imágenes) con debounce, dedup sin I/O extra, TTL y modo incógnito."""

from __future__ import annotations

import hashlib
import logging
import time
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

_IGNORE_HASH_TTL_SEC = 2.5
_MAX_HASH_PIXELS = 1_600_000
_MAX_HASH_SIDE = 1280


def compute_text_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", errors="ignore")).hexdigest()


def compute_image_hash(image: QImage) -> str:
    """Hash SHA-256 sobre píxeles reales (o máx 1280px en imágenes enormes) para evitar colisiones 32×32."""
    target = image
    if target.width() * target.height() > _MAX_HASH_PIXELS:
        target = target.scaled(
            _MAX_HASH_SIDE,
            _MAX_HASH_SIDE,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.FastTransformation,
        )
    norm = target.convertToFormat(QImage.Format.Format_RGBA8888)
    raw = bytes(norm.constBits())
    header = f"{image.width()}x{image.height()}:{norm.width()}x{norm.height()}:".encode()
    return hashlib.sha256(header + raw).hexdigest()


class ClipboardService(QObject):
    """Observa el portapapeles de Windows con debounce de 65ms y guarda texto e imágenes."""

    history_changed = Signal()
    item_captured = Signal(str)  # "Texto guardado" / "Imagen capturada"
    recent_captured = Signal(dict)
    suspended_changed = Signal(bool)

    def __init__(self, storage: StorageManager, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        ensure_directories()
        self.storage = storage
        self._clipboard = QGuiApplication.clipboard()
        self._ignore_hash: str = ""
        self._ignore_hash_until: float = 0.0
        self._suspended: bool = False
        self._debounce = QTimer(self)
        self._debounce.setSingleShot(True)
        self._debounce.setInterval(65)
        self._debounce.timeout.connect(self._process_clipboard)
        self._resume_timer = QTimer(self)
        self._resume_timer.setSingleShot(True)
        self._resume_timer.timeout.connect(lambda: self.set_suspended(False))
        if self._clipboard is not None:
            self._clipboard.dataChanged.connect(self._on_data_changed)
        self.cleanup_orphan_images()

    @property
    def is_suspended(self) -> bool:
        return self._suspended

    def _set_ignore_hash(self, digest: str) -> None:
        self._ignore_hash = digest
        self._ignore_hash_until = time.monotonic() + _IGNORE_HASH_TTL_SEC

    def _consume_if_ignored(self, digest: str) -> bool:
        if not self._ignore_hash:
            return False
        if time.monotonic() > self._ignore_hash_until:
            self._ignore_hash = ""
            self._ignore_hash_until = 0.0
            return False
        if digest == self._ignore_hash:
            self._ignore_hash = ""
            self._ignore_hash_until = 0.0
            return True
        return False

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

    def set_suspended(self, suspended: bool, auto_resume_minutes: int = 0) -> None:
        target = bool(suspended)
        changed = target != self._suspended
        self._suspended = target
        if target:
            self._debounce.stop()
            if auto_resume_minutes > 0:
                self._resume_timer.start(int(auto_resume_minutes) * 60 * 1000)
            else:
                self._resume_timer.stop()
        else:
            self._resume_timer.stop()
        if changed:
            self.suspended_changed.emit(self._suspended)

    def shutdown(self) -> None:
        self._suspended = True
        self._debounce.stop()
        self._resume_timer.stop()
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
        if self._consume_if_ignored(img_hash):
            return None

        # Deduplicar antes de escribir PNG en disco
        existing = self.storage.touch_clipboard_item_by_hash("image", img_hash)
        if existing is not None:
            item_id, existing_path = existing
            out_path_str = existing_path
        else:
            filename = f"clip_{uuid.uuid4().hex[:12]}.png"
            out_path = CLIPBOARD_IMAGES_DIR / filename
            if not image.save(str(out_path), "PNG"):
                return None
            out_path_str = str(out_path)
            item_id = self.storage.upsert_clipboard_item(
                item_type="image",
                content_hash=img_hash,
                content_text=f"Imagen {image.width()}×{image.height()} px",
                image_path=out_path_str,
                width=image.width(),
                height=image.height(),
            )

        self.history_changed.emit()
        self.recent_captured.emit(
            {
                "id": item_id,
                "item_type": "image",
                "content_text": f"Imagen {image.width()}×{image.height()} px",
                "image_path": out_path_str,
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
        if self._consume_if_ignored(txt_hash):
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

    def copy_text_to_clipboard(self, text: str) -> bool:
        """Copia texto arbitrario al portapapeles marcándolo temporalmente para evitar re-captura."""
        if self._clipboard is None or not text:
            return False
        self._set_ignore_hash(compute_text_hash(text))
        self._clipboard.setText(text)
        return True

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
            self._set_ignore_hash(compute_image_hash(img))
            self._clipboard.setImage(img)
            return True

        text = item.get("content_text", "")
        if text:
            return self.copy_text_to_clipboard(text)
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
