"""Pruebas unitarias de mejoras de Portapapeles (Fase B: hash real, dedup sin PNG extra, TTL, incógnito, evaluador =)."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from PySide6.QtGui import QColor, QImage

from app.services import clipboard_service as clip_mod
from app.storage import StorageManager
from app.ui.island_window import IslandWindow
from tests._qt_helpers import ensure_qapp, pump_events


class ClipboardImprovementsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        ensure_qapp()

    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory()
        self.tmp = Path(self._td.name)

    def tearDown(self) -> None:
        self._td.cleanup()

    def test_compute_image_hash_distinguishes_small_detail(self) -> None:
        a = QImage(200, 200, QImage.Format.Format_ARGB32)
        a.fill(QColor("#112233"))
        b = a.copy()
        b.setPixelColor(100, 100, QColor("#FFFFFF"))
        self.assertNotEqual(clip_mod.compute_image_hash(a), clip_mod.compute_image_hash(b))

    def test_record_image_deduplicates_before_writing_png(self) -> None:
        img_dir = self.tmp / "clip_imgs"
        img_dir.mkdir()
        st = StorageManager(self.tmp / "clip_dedup.db")
        try:
            with mock.patch.object(clip_mod, "CLIPBOARD_IMAGES_DIR", img_dir):
                svc = clip_mod.ClipboardService(st)
                try:
                    img = QImage(80, 60, QImage.Format.Format_ARGB32)
                    img.fill(QColor("#336699"))
                    id1 = svc.record_image(img)
                    id2 = svc.record_image(img)
                    self.assertEqual(id1, id2)
                    pngs = list(img_dir.glob("clip_*.png"))
                    self.assertEqual(len(pngs), 1, "No debe crear un segundo PNG para una imagen duplicada")
                finally:
                    svc.shutdown()
        finally:
            st.close()

    def test_ignore_hash_expires_after_ttl(self) -> None:
        st = StorageManager(self.tmp / "clip_ttl.db")
        try:
            svc = clip_mod.ClipboardService(st)
            try:
                txt = "Prueba TTL 123"
                h = clip_mod.compute_text_hash(txt)
                svc._set_ignore_hash(h)
                # Simular expiración del TTL
                svc._ignore_hash_until = clip_mod.time.monotonic() - 1.0
                self.assertIsNotNone(svc.record_text(txt))
                self.assertEqual(svc.counts(), (1, 0))

                # Dentro de TTL sí se ignora
                svc._set_ignore_hash(h)
                self.assertIsNone(svc.record_text(txt))
            finally:
                svc.shutdown()
        finally:
            st.close()

    def test_set_suspended_emits_signal_and_blocks_capture(self) -> None:
        st = StorageManager(self.tmp / "clip_susp.db")
        try:
            svc = clip_mod.ClipboardService(st)
            try:
                states: list[bool] = []
                svc.suspended_changed.connect(states.append)
                svc.set_suspended(True, auto_resume_minutes=15)
                self.assertTrue(svc.is_suspended)
                self.assertTrue(svc._resume_timer.isActive())
                self.assertEqual(states, [True])
                svc.set_suspended(False)
                self.assertFalse(svc.is_suspended)
                self.assertFalse(svc._resume_timer.isActive())
                self.assertEqual(states, [True, False])
            finally:
                svc.shutdown()
        finally:
            st.close()

    def test_equals_evaluator_shows_actionable_toast_via_recent_captured(self) -> None:
        st = StorageManager(self.tmp / "clip_eval.db")
        with (
            mock.patch("app.services.lyrics_service.http_get_json", return_value=(404, {})),
            mock.patch("app.services.weather_service.http_get_json", return_value=(200, {})),
        ):
            isl = IslandWindow(st)
            try:
                captured_toasts: list[dict] = []
                orig_show_toast = isl.show_toast

                def _spy_toast(title, subtitle="", duration_ms=3000, **kwargs):
                    captured_toasts.append({"title": title, "subtitle": subtitle, "actions": kwargs.get("actions")})
                    return orig_show_toast(title, subtitle, duration_ms=duration_ms, **kwargs)

                with mock.patch.object(isl, "show_toast", side_effect=_spy_toast):
                    isl.clipboard.record_text("15% of 840=")
                    pump_events(0.03)
                self.assertTrue(captured_toasts, "Debió emitir toast de evaluación para expresión '='")
                self.assertIn("126", captured_toasts[0]["title"])
                actions = captured_toasts[0]["actions"] or []
                self.assertTrue(any(a.label == "Copiar resultado" for a in actions))
            finally:
                isl.shutdown()
                st.close()


if __name__ == "__main__":
    unittest.main()
