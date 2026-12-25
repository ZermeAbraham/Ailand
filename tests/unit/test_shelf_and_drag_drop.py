"""Pruebas unitarias del Estante Flotante y DragDropController (Fase C)."""

from __future__ import annotations

import sys
import tempfile
import time
import unittest
import zipfile
from pathlib import Path
from unittest import mock

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from PySide6.QtCore import QMimeData, QPointF, Qt
from PySide6.QtGui import QColor, QDragEnterEvent, QDragLeaveEvent, QPixmap

from app.services.shelf_ocr_service import ShelfOcrService
from app.storage import StorageManager
from app.ui.controllers.drag_drop_controller import _extract_mime_image
from app.ui.island_window import IslandWindow
from app.ui.shelf_tab import _DraggableShelfCard
from tests._qt_helpers import ensure_qapp, pump_events


class ShelfAndDragDropTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        ensure_qapp()

    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory()
        self.tmp = Path(self._td.name)

    def tearDown(self) -> None:
        self._td.cleanup()

    def test_orphan_cleanup_folder_kind_and_prune_missing(self) -> None:
        shelf_dir = self.tmp / "shelf_managed"
        shelf_dir.mkdir()
        orphan = shelf_dir / "Nota_huerfana.txt"
        orphan.write_text("vieja", encoding="utf-8")

        sub_dir = self.tmp / "mi_carpeta"
        sub_dir.mkdir()
        (sub_dir / "dentro.txt").write_text("hola", encoding="utf-8")
        temp_file = self.tmp / "borrame.txt"
        temp_file.write_text("contenido", encoding="utf-8")

        svc = ShelfOcrService(shelf_dir=shelf_dir)
        try:
            self.assertFalse(orphan.exists(), "Debe limpiar archivos huérfanos en shelf_dir al arrancar")
            added = svc.add_files([str(sub_dir), str(sub_dir), str(temp_file)])
            self.assertEqual(added, 2, "Debe deduplicar rutas normalizadas")
            kinds = {Path(it.path).name: it.kind for it in svc.items}
            self.assertEqual(kinds["mi_carpeta"], "folder")
            self.assertEqual(kinds["borrame.txt"], "file")

            temp_file.unlink()
            pruned = svc.prune_missing()
            self.assertEqual(pruned, 1)
            self.assertEqual(len(svc.items), 1)
        finally:
            svc.shutdown()

    def test_compress_all_to_zip_async_includes_files_and_folders(self) -> None:
        shelf_dir = self.tmp / "shelf_zip"
        f1 = self.tmp / "doc.txt"
        f1.write_text("texto de prueba", encoding="utf-8")
        d1 = self.tmp / "sub"
        d1.mkdir()
        (d1 / "nested.txt").write_text("anidado", encoding="utf-8")

        svc = ShelfOcrService(shelf_dir=shelf_dir)
        try:
            svc.add_files([str(f1), str(d1)])
            created: list[str] = []
            failed: list[str] = []
            svc.zip_created.connect(created.append)
            svc.zip_failed.connect(failed.append)
            self.assertTrue(svc.compress_all_to_zip_async())

            deadline = time.monotonic() + 5.0
            while not created and not failed and time.monotonic() < deadline:
                pump_events(0.03)

            self.assertEqual(failed, [])
            self.assertEqual(len(created), 1)
            zp = Path(created[0])
            self.assertTrue(zp.exists())
            with zipfile.ZipFile(zp, "r") as zf:
                names = set(zf.namelist())
            self.assertIn("doc.txt", names)
            self.assertIn("sub/nested.txt", names)
        finally:
            svc.shutdown()

    def test_note_drag_mime_includes_text(self) -> None:
        shelf_dir = self.tmp / "shelf_note"
        svc = ShelfOcrService(shelf_dir=shelf_dir)
        try:
            item = svc.add_text_snippet("Nota arrastrable para apps")
            self.assertIsNotNone(item)
            card = _DraggableShelfCard(item)
            mime = card.build_mime_data()
            self.assertTrue(mime.hasUrls())
            self.assertTrue(mime.hasText())
            self.assertEqual(mime.text(), "Nota arrastrable para apps")
        finally:
            svc.shutdown()

    def test_drag_drop_controller_fixes(self) -> None:
        # Normalización QPixmap -> QImage
        px = QPixmap(32, 24)
        px.fill(QColor("#22C55E"))
        mime_px = QMimeData()
        mime_px.setImageData(px)
        extracted = _extract_mime_image(mime_px)
        self.assertIsNotNone(extracted)
        self.assertFalse(extracted.isNull())

        st = StorageManager(self.tmp / "dd_c.db")
        with (
            mock.patch("app.services.lyrics_service.http_get_json", return_value=(404, {})),
            mock.patch("app.services.weather_service.http_get_json", return_value=(200, {})),
        ):
            isl = IslandWindow(st)
            try:
                # 1) paste_to_shelf_from_clipboard respeta módulo shelf=False
                isl._modules["shelf"] = False
                self.assertFalse(isl.drag_drop.paste_to_shelf_from_clipboard())

                # 2) paste_to_shelf_from_clipboard soporta texto
                isl._modules["shelf"] = True
                fake_mime = QMimeData()
                fake_mime.setText("Texto pegado con Ctrl+V")
                with mock.patch("PySide6.QtGui.QClipboard.mimeData", return_value=fake_mime):
                    self.assertTrue(isl.drag_drop.paste_to_shelf_from_clipboard())
                self.assertTrue(any(it.kind == "text" for it in isl.shelf_ocr.items))

                # 3) Salida limpia desde modo orb + cancelación de timer en dragLeave
                isl._state = "orb"
                isl._morph_kind = "to_orb"
                ev_enter = QDragEnterEvent(
                    QPointF(20, 20).toPoint(),
                    Qt.DropAction.CopyAction,
                    fake_mime,
                    Qt.MouseButton.LeftButton,
                    Qt.KeyboardModifier.NoModifier,
                )
                isl.dragEnterEvent(ev_enter)
                self.assertEqual(isl._state, "compact")
                self.assertNotEqual(isl._morph_kind, "to_orb")
                self.assertTrue(isl.drag_drop._open_shelf_timer.isActive())

                isl.dragLeaveEvent(QDragLeaveEvent())
                self.assertFalse(isl.drag_drop._open_shelf_timer.isActive())
            finally:
                isl.shutdown()
                isl.close()
                pump_events(0.02)
                st.close()


if __name__ == "__main__":
    unittest.main()
