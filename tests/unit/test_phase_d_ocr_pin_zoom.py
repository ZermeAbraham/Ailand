"""Pruebas unitarias de Fase D: OCR con Gemini, Sticky Screenshot Pin y Zoom/Pan en el editor."""

from __future__ import annotations

import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor, QImage, QWheelEvent

from app.services.gemini_service import GeminiService
from app.services.screenshot_service import ScreenshotService
from app.storage import StorageManager
from app.themes import THEMES, get_theme
from app.ui.island_window import IslandWindow
from app.ui.screenshot_editor import (
    PinnedScreenshotWindow,
    ScreenshotEditorDialog,
    _ArrowCmd,
    _relative_luma,
    _resolve_editor_palette,
)
from tests._qt_helpers import ensure_qapp, pump_events


class PhaseDOcrPinZoomTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        ensure_qapp()

    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory()
        self.tmp = Path(self._td.name)

    def tearDown(self) -> None:
        self._td.cleanup()

    def test_gemini_extract_text_from_image_isolated_from_history(self) -> None:
        st = StorageManager(self.tmp / "ocr_gem.db")
        try:
            gs = GeminiService(st)
            try:
                errors: list[str] = []
                ready: list[tuple[str, str]] = []
                gs.ocr_failed.connect(errors.append)
                gs.ocr_text_ready.connect(lambda t, l: ready.append((t, l)))

                # Sin API key
                with mock.patch.object(gs, "get_api_key", return_value=""):
                    self.assertFalse(gs.extract_text_from_image(image_png_bytes=b"png", source_label="Test"))
                self.assertEqual(errors, ["MISSING_API_KEY"])

                # Éxito con respuesta simulada (no debe contaminar history ni quick_history)
                errors.clear()
                fake_resp = {"candidates": [{"content": {"parts": [{"text": "Hola mundo\nLínea 2"}]}}]}
                with (
                    mock.patch.object(gs, "get_api_key", return_value="fake-key"),
                    mock.patch.object(gs, "_post_generate_content", return_value=fake_resp),
                ):
                    self.assertTrue(gs.extract_text_from_image(image_png_bytes=b"\x89PNG", source_label="Recorte"))
                    deadline = time.monotonic() + 3.0
                    while not ready and not errors and time.monotonic() < deadline:
                        pump_events(0.02)
                self.assertEqual(errors, [])
                self.assertEqual(ready, [("Hola mundo\nLínea 2", "Recorte")])
                self.assertEqual(gs.history, [])
                self.assertEqual(gs.quick_history, [])

                # [SIN_TEXTO] -> ocr_failed
                ready.clear()
                empty_resp = {"candidates": [{"content": {"parts": [{"text": "[SIN_TEXTO]"}]}}]}
                with (
                    mock.patch.object(gs, "get_api_key", return_value="fake-key"),
                    mock.patch.object(gs, "_post_generate_content", return_value=empty_resp),
                ):
                    self.assertTrue(gs.extract_text_from_image(image_png_bytes=b"\x89PNG", source_label="Vacío"))
                    deadline = time.monotonic() + 3.0
                    while not errors and time.monotonic() < deadline:
                        pump_events(0.02)
                self.assertEqual(len(errors), 1)
                self.assertEqual(ready, [])
            finally:
                gs.shutdown()
        finally:
            st.close()

    def test_island_ocr_flow_and_screenshot_ocr_mode(self) -> None:
        svc = ScreenshotService()
        try:
            svc.capture_region_for_ocr(delay_ms=4000)
            self.assertEqual(svc._pending_mode, "region_ocr")
            self.assertTrue(svc.cancel_pending_capture())
            self.assertEqual(svc._pending_mode, "")
        finally:
            svc.shutdown()

        st = StorageManager(self.tmp / "ocr_isl.db")
        with (
            mock.patch("app.services.lyrics_service.http_get_json", return_value=(404, {})),
            mock.patch("app.services.weather_service.http_get_json", return_value=(200, {})),
            mock.patch("PySide6.QtGui.QClipboard.setText"),
        ):
            isl = IslandWindow(st)
            try:
                toasts: list[dict] = []
                orig_toast = isl.contextual.show_toast

                def _spy(title, subtitle="", **kw):
                    toasts.append({"title": title, "subtitle": subtitle, "actions": kw.get("actions") or []})
                    return orig_toast(title, subtitle, **kw)

                with mock.patch.object(isl.contextual, "show_toast", side_effect=_spy):
                    isl.contextual.on_ocr_text_ready("Factura #90210", "Región OCR")
                self.assertTrue(any("extraído" in t["title"].lower() for t in toasts))
                self.assertEqual(isl.clipboard.counts(), (1, 0))
                self.assertTrue(any(a.label == "+ Estante" for a in toasts[-1]["actions"]))

                # Pin lifecycle and cleanup in shutdown
                img = QImage(240, 160, QImage.Format.Format_ARGB32)
                img.fill(QColor("#224466"))
                pin = isl.contextual.pin_screenshot_image(img)
                self.assertIsInstance(pin, PinnedScreenshotWindow)
                self.assertEqual(len(isl.contextual.pinned_screenshots), 1)

                # Ctrl+Wheel clamping on opacity
                ev_down = QWheelEvent(
                    QPointF(20, 20),
                    QPointF(20, 20),
                    QPointF(0, 0).toPoint(),
                    QPointF(0, -120).toPoint(),
                    Qt.MouseButton.NoButton,
                    Qt.KeyboardModifier.ControlModifier,
                    Qt.ScrollPhase.NoScrollPhase,
                    False,
                )
                for _ in range(15):
                    pin.wheelEvent(ev_down)
                self.assertGreaterEqual(pin._opacity, 0.25)

                isl.shutdown()
                self.assertEqual(isl.contextual.pinned_screenshots, [])
            finally:
                isl.shutdown()
                st.close()

    def test_editor_zoom_pan_and_vector_mapping(self) -> None:
        img = QImage(400, 300, QImage.Format.Format_ARGB32)
        img.fill(QColor("#1A1F2B"))
        dlg = ScreenshotEditorDialog(image=img)
        try:
            dlg.resize(800, 600)
            dlg.show()
            pump_events(0.03)
            c = dlg.canvas
            r1 = c._image_display_rect()
            c.set_zoom(2.0)
            r2 = c._image_display_rect()
            self.assertAlmostEqual(r2.width(), r1.width() * 2.0, delta=1.5)
            self.assertAlmostEqual(r2.height(), r1.height() * 2.0, delta=1.5)
            self.assertEqual(dlg.btn_zoom.text(), "200%")

            # Exact mapping under 200% zoom
            center_img = c._widget_to_image(r2.center())
            self.assertAlmostEqual(center_img.x(), 200.0, delta=1.5)
            self.assertAlmostEqual(center_img.y(), 150.0, delta=1.5)

            # Vector command works while zoomed
            c._commit_command(_ArrowCmd(QPointF(20, 20), QPointF(120, 20), QColor("#E0526D"), 4.0))
            self.assertTrue(c.can_undo)

            # Reset zoom returns to 100% and pan (0, 0)
            c.reset_zoom()
            self.assertEqual(c._zoom, 1.0)
            self.assertEqual(c._pan, QPointF(0.0, 0.0))
            self.assertEqual(dlg.btn_zoom.text(), "100%")
        finally:
            dlg.close()
            pump_events(0.02)

    def test_editor_palette_contrast_and_toolbar_width_all_themes(self) -> None:
        for theme in THEMES.values():
            pal = _resolve_editor_palette(theme)
            bar_luma = _relative_luma(QColor(pal["bar_bg"]))
            txt_luma = _relative_luma(QColor(pal["text_col"]))
            acc_luma = _relative_luma(QColor(pal["accent"]))
            on_acc_luma = _relative_luma(QColor(pal["on_accent"]))
            if theme.is_dark:
                self.assertLess(bar_luma, 0.30, f"Barra demasiado clara en tema oscuro {theme.id}: {pal['bar_bg']}")
                self.assertGreater(txt_luma, 0.75, f"Texto poco claro en tema oscuro {theme.id}: {pal['text_col']}")
            else:
                self.assertGreater(bar_luma, 0.80, f"Barra demasiado oscura en tema claro {theme.id}: {pal['bar_bg']}")
                self.assertLess(txt_luma, 0.25, f"Texto poco oscuro en tema claro {theme.id}: {pal['text_col']}")
            self.assertGreaterEqual(
                abs(acc_luma - on_acc_luma),
                0.35,
                f"Contraste insuficiente en acento para {theme.id}: {pal['accent']} vs {pal['on_accent']}",
            )

        img = QImage(320, 200, QImage.Format.Format_ARGB32)
        img.fill(QColor("#1A1F2B"))
        dlg = ScreenshotEditorDialog(image=img, theme=get_theme("album_aura"))
        try:
            dlg.show()
            pump_events(0.02)
            # La fuente monoespaciada de fallback en offscreen es ~30% más ancha que Segoe UI Variable
            import os

            max_w = 1150 if os.environ.get("QT_QPA_PLATFORM") == "offscreen" else 920
            self.assertLessEqual(dlg.minimumSizeHint().width(), max_w)
        finally:
            dlg.close()
            pump_events(0.02)


if __name__ == "__main__":
    unittest.main()
