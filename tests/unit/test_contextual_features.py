"""Pruebas unitarias e integración ligera para Ailand v4.4.0 (Nectar Wine, contexto, editor y acciones)."""

from __future__ import annotations

import sys
import tempfile
import threading
import unittest
import zipfile
from pathlib import Path
from unittest import mock

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from PySide6.QtCore import QPointF, QRectF, QTimer
from PySide6.QtGui import QColor, QImage

from app.glass import DEFAULT_NECTAR_ACCENT, extract_album_palette_and_wash
from app.services.context_service import (
    LONG_SESSION_SEC,
    STUDY_DWELL_SEC,
    ContextService,
    classify_foreground_activity,
)
from app.services.screenshot_service import ScreenshotService
from app.services.system_monitor import is_known_game_path, prettify_game_name
from app.services.media_service import MediaSnapshot
from app.storage import StorageManager
from app.themes import THEMES, get_theme
from app.ui.compact_pill import ToastAction, compute_toast_action_rects
from app.ui.island_window import IslandWindow, _extract_zip_safely
from app.ui.screenshot_editor import (
    ImagePreviewDialog,
    ScreenshotEditorDialog,
    _ArrowCmd,
    _BlurCmd,
    _CropCmd,
    _RectCmd,
    _StepCmd,
    _TextCmd,
    _pixelate_region,
    _snap_arrow_end,
    _snap_rect_square,
)
from tests._qt_helpers import clear_qt_warnings, ensure_qapp, pump_events, qt_warnings


class ContextualFeaturesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        ensure_qapp()

    def setUp(self) -> None:
        clear_qt_warnings()
        self._td = tempfile.TemporaryDirectory()
        self.tmp = Path(self._td.name)

    def tearDown(self) -> None:
        self._td.cleanup()

    def test_nectar_wine_base_theme(self) -> None:
        aura = extract_album_palette_and_wash(None)
        self.assertEqual(aura.accent_hex.upper(), DEFAULT_NECTAR_ACCENT.upper())
        # Tono vino/carmesí: componente rojo claramente dominante sobre verde y azul
        self.assertGreater(aura.primary.red(), aura.primary.green() * 2)
        self.assertGreater(aura.primary.red(), aura.primary.blue() * 1.8)
        self.assertEqual(THEMES["album_aura"].accent.upper(), "#E0526D")
        self.assertEqual(get_theme("oled_dynamic").window_bg, "#000000")
        self.assertEqual(get_theme("oled_dynamic").pill_bg, "#000000")

    def test_classify_foreground_activity(self) -> None:
        self.assertEqual(classify_foreground_activity("obsidian.exe").kind, "study")
        self.assertEqual(classify_foreground_activity("code.exe").kind, "coding")
        self.assertEqual(classify_foreground_activity("blender.exe").kind, "creative")
        self.assertEqual(classify_foreground_activity("winword.exe").kind, "writing")
        self.assertEqual(classify_foreground_activity("teams.exe").kind, "meeting")
        self.assertEqual(classify_foreground_activity("chrome.exe", "Google Meet - Reunión").kind, "meeting")
        self.assertEqual(classify_foreground_activity("msedge.exe", "Wikipedia - Cálculo").kind, "study")
        self.assertEqual(classify_foreground_activity("firefox.exe", "GitHub - Ailand").kind, "coding")
        self.assertEqual(classify_foreground_activity("explorer.exe", "Descargas").kind, "idle")

    def test_context_service_dwell_and_cooldowns(self) -> None:
        svc = ContextService()
        seen: list[object] = []
        svc.suggestion_ready.connect(seen.append)
        try:
            # Reunión + música -> sugerencia inmediata de pausar
            svc.process_foreground("zoom.exe", "Zoom Meeting", now_mono=100.0, media_playing=True)
            self.assertEqual(len(seen), 1)
            self.assertEqual(seen[0].action_id, "pause_music")

            # Cooldown evita repetir sugerencia de reunión enseguida
            svc.process_foreground("zoom.exe", "Zoom Meeting", now_mono=120.0, media_playing=True)
            self.assertEqual(len(seen), 1)

            # Estudio durante 180s -> sugiere Pomodoro
            svc.process_foreground("obsidian.exe", "Notas", now_mono=200.0)
            self.assertIsNone(svc.evaluate_dwell(now_mono=300.0, idle_sec=0.0))
            s_pomo = svc.evaluate_dwell(now_mono=200.0 + STUDY_DWELL_SEC + 5.0, idle_sec=0.0)
            self.assertIsNotNone(s_pomo)
            self.assertEqual(s_pomo.action_id, "start_pomodoro")

            # Sesión larga (50+ min) después de respetar gap global -> sugiere descanso
            s_break = svc.evaluate_dwell(now_mono=200.0 + LONG_SESSION_SEC + 10.0, idle_sec=5.0)
            self.assertIsNotNone(s_break)
            self.assertEqual(s_break.action_id, "start_break")

            # Si el usuario está inactivo >= 180s, no sugiere descanso
            self.assertIsNone(svc.evaluate_dwell(now_mono=9999.0, idle_sec=240.0))
        finally:
            svc.stop()

        active_timers = [t for t in svc.findChildren(QTimer) if t.isActive()]
        self.assertEqual(active_timers, [])

    def test_game_path_and_pretty_name(self) -> None:
        self.assertTrue(is_known_game_path("hades.exe", r"C:\SteamLibrary\steamapps\common\Hades\x64\Hades.exe"))
        self.assertFalse(is_known_game_path("crashhandler.exe", r"C:\Steam\steamapps\common\Game\crashhandler.exe"))
        self.assertFalse(is_known_game_path("steamwebhelper.exe", r"C:\Steam\steamapps\common\Game\steamwebhelper.exe"))
        self.assertEqual(prettify_game_name("cs2.exe"), "Counter-Strike 2")
        self.assertEqual(prettify_game_name("VALORANT-Win64-Shipping.exe"), "Valorant")
        self.assertEqual(
            prettify_game_name("game.exe", r"D:\Games\steamapps\common\Hollow Knight\game.exe"),
            "Hollow Knight",
        )

    def test_toast_action_rects_bounds(self) -> None:
        pill = QRectF(0.0, 0.0, 484.0, 56.0)
        actions = [
            ToastAction("edit", "Editar", True),
            ToastAction("shelf", "Estante", False),
        ]
        rects = compute_toast_action_rects(pill, actions, 1.0)
        self.assertEqual(len(rects), 2)
        self.assertLess(rects[0].right(), rects[1].left())
        for r in rects:
            self.assertGreaterEqual(r.left(), pill.left())
            self.assertLessEqual(r.right(), pill.right())
            self.assertGreaterEqual(r.top(), pill.top())
            self.assertLessEqual(r.bottom(), pill.bottom())

    def test_extract_zip_safely_and_rejects_zip_slip(self) -> None:
        good_zip = self.tmp / "ok.zip"
        with zipfile.ZipFile(good_zip, "w") as zf:
            zf.writestr("hello.txt", "hola mundo")
        out_dir = _extract_zip_safely(good_zip)
        self.assertIsNotNone(out_dir)
        self.assertTrue((out_dir / "hello.txt").exists())

        evil_zip = self.tmp / "evil.zip"
        with zipfile.ZipFile(evil_zip, "w") as zf:
            zf.writestr("../escape.txt", "boom")
        self.assertIsNone(_extract_zip_safely(evil_zip))

    def test_screenshot_editor_lifecycle(self) -> None:
        img = QImage(320, 200, QImage.Format.Format_ARGB32)
        img.fill(QColor("#202430"))
        img_path = self.tmp / "sample.png"
        self.assertTrue(img.save(str(img_path), "PNG"))

        # Pixelado rápido no bloquea y modifica el área
        pix = _pixelate_region(img, QRectF(10, 10, 120, 80), block_size=12)
        self.assertFalse(pix.isNull())

        dlg = ScreenshotEditorDialog(image_path=str(img_path))
        closed_flag: list[bool] = []
        dlg.closed.connect(lambda: closed_flag.append(True))
        dlg.show()
        pump_events(0.05)
        dlg._select_tool("highlight")
        dlg._select_stroke("L", 6.2)
        dlg._select_tool("rect")
        dlg._select_color("#22C55E")
        dlg.canvas._push_undo()
        dlg.canvas._image.setPixelColor(10, 10, QColor("#FFFFFF"))
        self.assertTrue(dlg.canvas.undo())
        self.assertTrue(dlg.canvas.can_redo)
        self.assertTrue(dlg.canvas.redo())

        # Guardar debe guardar PNG y cerrar automáticamente el editor
        with mock.patch("PySide6.QtGui.QClipboard.setImage"):
            out = dlg._save_image(close_after=True)
        pump_events(0.05)
        self.assertIsNotNone(out)
        self.assertTrue(out.exists())
        self.assertTrue(closed_flag)

        # Visor no modal independiente
        prev = ImagePreviewDialog(image_path=str(img_path))
        prev.show()
        pump_events(0.04)
        prev.close()
        pump_events(0.04)
        self.assertEqual(qt_warnings, [], f"Warnings Qt en ScreenshotEditor: {qt_warnings}")

    def test_phase_a_vector_editor_theme_and_cancelable_capture(self) -> None:
        img = QImage(400, 300, QImage.Format.Format_ARGB32)
        img.fill(QColor("#1E2430"))
        shots_dir = self.tmp / "shots"
        shots_dir.mkdir()
        orig_path = shots_dir / "Captura_orig.png"
        self.assertTrue(img.save(str(orig_path), "PNG"))

        # Shift snapping helpers
        snapped_a = _snap_arrow_end(QPointF(0, 0), QPointF(100, 12), shift_held=True)
        self.assertLess(abs(snapped_a.y()), 1.0)
        sq = _snap_rect_square(QPointF(10, 20), QPointF(90, 50), shift_held=True)
        self.assertAlmostEqual(sq.width(), sq.height(), places=2)

        light_theme = get_theme("minimal_snow")
        dlg = ScreenshotEditorDialog(image_path=str(orig_path), theme=light_theme)
        closed_flag: list[bool] = []
        dlg.closed.connect(lambda: closed_flag.append(True))
        dlg.show()
        pump_events(0.04)

        # Vector commands must NOT store QImage snapshots
        c = dlg.canvas
        c._commit_command(_ArrowCmd(QPointF(10, 10), QPointF(80, 10), QColor("#E0526D"), 4.0))
        c._commit_command(_RectCmd(QRectF(20, 20, 60, 60), QColor("#22C55E"), 4.0))
        c._commit_command(_StepCmd(QPointF(120, 40), c._next_step_number(), QColor("#38BDF8"), 14.0))
        self.assertEqual(c._next_step_number(), 2)
        c._commit_command(_StepCmd(QPointF(160, 40), c._next_step_number(), QColor("#38BDF8"), 14.0))
        self.assertEqual(c._next_step_number(), 3)
        c._commit_command(_TextCmd(QPointF(30, 120), "Paso clave", QColor("#FFFFFF"), 18.0))
        c._commit_command(_BlurCmd(QRectF(200, 100, 60, 40), block_size=8))
        c._commit_command(_CropCmd(QRectF(0, 0, 320, 240)))
        self.assertEqual((c.image.width(), c.image.height()), (320, 240))
        self.assertTrue(all(not isinstance(cmd, QImage) for cmd in c._undo_stack))

        # Undo restores crop and step numbering coherently
        self.assertTrue(c.undo())
        self.assertEqual((c.image.width(), c.image.height()), (400, 300))
        for _ in range(3):
            self.assertTrue(c.undo())
        self.assertEqual(c._next_step_number(), 2)
        self.assertTrue(c.redo())
        self.assertEqual(c._next_step_number(), 3)

        # Ctrl+C copy MUST keep editor open
        with mock.patch("PySide6.QtGui.QClipboard.setImage"):
            dlg._copy_image()
        pump_events(0.02)
        self.assertFalse(closed_flag)

        # _target_save_path MUST NOT overwrite the original capture
        with mock.patch("app.ui.screenshot_editor.get_screenshots_dir", return_value=shots_dir):
            target = dlg._target_save_path()
            self.assertNotEqual(target.resolve(), orig_path.resolve())
            self.assertIn("_edit", target.stem)
            with mock.patch("PySide6.QtGui.QClipboard.setImage"):
                saved = dlg._save_image(close_after=False)
            self.assertIsNotNone(saved)
            self.assertTrue(orig_path.exists())
            self.assertEqual(dlg._target_save_path(), saved)

        dlg.close()
        pump_events(0.03)

        # Light theme preview renders without Qt warnings
        prev = ImagePreviewDialog(image_path=str(orig_path), theme=light_theme)
        prev.show()
        pump_events(0.03)
        prev.resize(680, 440)
        pump_events(0.02)
        prev.close()
        pump_events(0.03)

        # Cancelable delayed capture timer
        svc = ScreenshotService()
        try:
            svc.capture_region(delay_ms=5000)
            self.assertTrue(svc._delay_timer.isActive())
            self.assertTrue(svc.cancel_pending_capture())
            self.assertFalse(svc._delay_timer.isActive())
            self.assertFalse(svc.cancel_pending_capture())
        finally:
            svc.shutdown()
        self.assertEqual(qt_warnings, [], f"Warnings Qt en Fase A: {qt_warnings}")

    def test_island_contextual_actions_and_clean_shutdown(self) -> None:
        st = StorageManager(self.tmp / "ctx_island.db")
        with (
            mock.patch("app.services.lyrics_service.http_get_json", return_value=(404, {})),
            mock.patch("app.services.weather_service.http_get_json", return_value=(200, {})),
            mock.patch("PySide6.QtGui.QClipboard.setImage"),
        ):
            isl = IslandWindow(st)
            isl.show()
            pump_events(0.05)
            try:
                # Captura nativa (Alt+Shift+S) -> abre inmediatamente el editor rápido
                shot = QImage(200, 120, QImage.Format.Format_ARGB32)
                shot.fill(QColor("#331122"))
                shot_path = str(self.tmp / "shot.png")
                shot.save(shot_path, "PNG")
                isl._on_screenshot_done(shot_path, shot)
                pump_events(0.05)
                self.assertIsNotNone(isl._screenshot_editor)
                isl._screenshot_editor.close()
                pump_events(0.05)
                self.assertIsNone(isl._screenshot_editor)

                # Visor no modal también se limpia al colapsar o cerrar
                isl.open_image_preview(shot_path)
                pump_events(0.04)
                self.assertIsNotNone(isl.contextual.image_preview)
                isl.collapse()
                pump_events(0.04)
                isl.contextual._close_image_preview()
                self.assertIsNone(isl.contextual.image_preview)

                # Descarga ZIP -> toast accionable [Extraer, Carpeta]
                dl_zip = self.tmp / "bundle.zip"
                with zipfile.ZipFile(dl_zip, "w") as zf:
                    zf.writestr("a.txt", "ok")
                isl._on_file_downloaded(str(dl_zip))
                self.assertEqual(isl._state, "toast")
                self.assertEqual([a.id for a in isl._toast_actions], ["extract", "reveal"])
                isl._end_toast()
                pump_events(0.05)

                # Contexto en reposo sin música no enciende _compact_pulse_timer
                isl.media.inject_preview(MediaSnapshot(), None)
                isl.collapse()
                pump_events(0.05)
                isl._on_context_changed(classify_foreground_activity("obsidian.exe"))
                isl._wave_level = 0.0
                isl._audio_peak = 0.0
                isl._update_pulse_rate()
                self.assertEqual(isl._current_context.kind, "study")
                self.assertFalse(isl._compact_pulse_timer.isActive())
            finally:
                isl.shutdown()
                isl.close()
                pump_events(0.05)

        active_timers = [t for t in isl.findChildren(QTimer) if t.isActive()]
        self.assertEqual(active_timers, [], f"Timers activos tras shutdown: {active_timers}")
        alive_non_main = [t.name for t in threading.enumerate() if t is not threading.main_thread() and t.is_alive()]
        self.assertEqual(alive_non_main, [], f"Hilos activos tras shutdown: {alive_non_main}")
        self.assertEqual(qt_warnings, [], f"Warnings Qt en integración contextual: {qt_warnings}")


if __name__ == "__main__":
    unittest.main()
