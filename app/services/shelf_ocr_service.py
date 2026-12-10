"""Servicio sorpresa: Estante Flotante (Drop Shelf) + OCR Mágico 100% Offline con Windows WinRT."""

from __future__ import annotations

import asyncio
import logging
import shutil
import threading
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QImage

from app.config import SHELF_DIR, ensure_directories

log = logging.getLogger("ailand.shelf_ocr")


@dataclass
class ShelfItem:
    id: str
    kind: str  # "file" | "image" | "text"
    name: str
    path: str
    preview_text: str = ""


async def _run_winrt_ocr_async(image_path: str) -> str:
    from winrt.windows.globalization import Language
    from winrt.windows.graphics.imaging import BitmapDecoder
    from winrt.windows.media.ocr import OcrEngine
    from winrt.windows.storage.streams import DataWriter, InMemoryRandomAccessStream

    raw_bytes = Path(image_path).read_bytes()
    stream = InMemoryRandomAccessStream()
    writer = DataWriter(stream)
    writer.write_bytes(raw_bytes)
    await writer.store_async()
    writer.detach_stream()
    stream.seek(0)

    decoder = await BitmapDecoder.create_async(stream)
    bitmap = await decoder.get_software_bitmap_async()

    engine = None
    for lang_tag in ("es-MX", "es-ES", "en-US"):
        try:
            lang = Language(lang_tag)
            if OcrEngine.is_language_supported(lang):
                engine = OcrEngine.try_create_from_language(lang)
                if engine is not None:
                    break
        except Exception:
            continue
    if engine is None:
        engine = OcrEngine.try_create_from_user_profile_languages()
    if engine is None:
        raise RuntimeError("No hay idioma OCR disponible en Windows.")

    result = await engine.recognize_async(bitmap)
    lines = [line.text for line in result.lines] if result and result.lines else []
    if lines:
        return "\n".join(lines).strip()
    return (result.text or "").strip() if result else ""


def recognize_text_offline(image_path: str) -> str:
    """Ejecuta OCR nativo de Windows 11 de forma síncrona sobre su propio loop asyncio."""
    loop = asyncio.new_event_loop()
    try:
        asyncio.set_event_loop(loop)
        return loop.run_until_complete(_run_winrt_ocr_async(image_path))
    finally:
        loop.close()


class ShelfOcrService(QObject):
    """Gestiona archivos temporales arrastrados a la isla y extracción OCR instantánea offline."""

    shelf_changed = Signal()
    ocr_finished = Signal(str, str)  # extracted_text, source_label
    ocr_error = Signal(str)

    def __init__(self, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        ensure_directories()
        self.items: list[ShelfItem] = []

    def add_files(self, paths: list[str]) -> int:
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
                ),
            )
            added += 1
        if added:
            self.shelf_changed.emit()
        return added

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

    def run_ocr_on_file(self, image_path: str, label: str = "") -> None:
        threading.Thread(
            target=self._ocr_worker, args=(image_path, label or Path(image_path).name), daemon=True
        ).start()

    def run_ocr_on_image(self, image: QImage, label: str = "Captura OCR") -> None:
        if image.isNull():
            self.ocr_error.emit("Imagen inválida para OCR.")
            return
        ensure_directories()
        tmp = SHELF_DIR / f"ocr_tmp_{uuid.uuid4().hex[:8]}.png"
        image.save(str(tmp), "PNG")
        self.run_ocr_on_file(str(tmp), label)

    def _ocr_worker(self, image_path: str, label: str) -> None:
        try:
            text = recognize_text_offline(image_path)
            if text:
                self.ocr_finished.emit(text, label)
            else:
                self.ocr_error.emit("No se detectó texto legible en la imagen.")
        except Exception as exc:
            log.info("OCR WinRT falló: %s", exc)
            self.ocr_error.emit(f"Error ejecutando OCR de Windows: {exc}")
        finally:
            p = Path(image_path)
            if p.parent == SHELF_DIR and p.name.startswith("ocr_tmp_"):
                try:
                    p.unlink(missing_ok=True)
                except OSError:
                    pass
