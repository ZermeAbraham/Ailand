"""Pruebas unitarias de la Fase 7: cachés HiDPI/glass/layout, win32 idle, HubFactory y DragDropController."""

from __future__ import annotations

import ast
import tempfile
import unittest
from pathlib import Path

from PySide6.QtCore import QMimeData, QPointF, QRect, QRectF, Qt
from PySide6.QtGui import QColor, QDragEnterEvent, QDragLeaveEvent, QDropEvent, QFont, QImage, QPainter

from tests._qt_helpers import ensure_qapp, isolated_live_monitors, pump_events

ROOT = Path(__file__).resolve().parents[2]


class TestWin32IdleDecoupling(unittest.TestCase):
    def test_idle_seconds_in_win32_common_and_reexported_in_mascot(self) -> None:
        from app.services import win32_common
        from app.ui import mascot

        self.assertEqual(win32_common.IDLE_SLEEP_SEC, 180.0)
        self.assertIs(mascot.get_idle_seconds, win32_common.get_idle_seconds)
        self.assertIs(mascot.IDLE_SLEEP_SEC, win32_common.IDLE_SLEEP_SEC)
        val = win32_common.get_idle_seconds()
        self.assertIsInstance(val, float)
        self.assertGreaterEqual(val, 0.0)

    def test_island_window_and_context_service_do_not_import_mascot(self) -> None:
        for rel in ("app/ui/island_window.py", "app/services/context_service.py"):
            src = (ROOT / rel).read_text(encoding="utf-8")
            tree = ast.parse(src, filename=rel)
            for node in ast.walk(tree):
                if isinstance(node, ast.ImportFrom) and node.module:
                    self.assertNotIn("mascot", node.module, f"{rel} no debe importar {node.module}")
                elif isinstance(node, ast.Import):
                    for alias in node.names:
                        self.assertNotIn("mascot", alias.name, f"{rel} no debe importar {alias.name}")


class TestIconLruCaches(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        ensure_qapp()

    def setUp(self) -> None:
        from app.icons import clear_icon_caches

        clear_icon_caches()

    def test_dpr_normalization_and_cache_hits(self) -> None:
        from app.icons import (
            clear_icon_caches,
            draw_battery_pixmap,
            draw_file_type_pixmap,
            draw_icon_pixmap,
            get_icon,
            icon_cache_stats,
        )

        # DPR 1.25 y 1.5 normalizan al mismo bucket (1.5)
        p1 = draw_icon_pixmap("play", 16, "#FFFFFF", dpr=1.25)
        p2 = draw_icon_pixmap("play", 16, "#FFFFFF", dpr=1.5)
        self.assertEqual(p1.cacheKey(), p2.cacheKey())
        self.assertEqual(p1.devicePixelRatio(), 1.5)

        p_def = draw_icon_pixmap("play", 16, "#FFFFFF")
        self.assertEqual(p_def.devicePixelRatio(), 2.0)

        b1 = draw_battery_pixmap(80, "#FFFFFF", dpr=1.0)
        b2 = draw_battery_pixmap(80, "#FFFFFF", dpr=1.0)
        self.assertEqual(b1.cacheKey(), b2.cacheKey())

        f1 = draw_file_type_pixmap(".PDF", 24, dpr=2.0)
        f2 = draw_file_type_pixmap("pdf", 24, dpr=2.0)
        self.assertEqual(f1.cacheKey(), f2.cacheKey())

        i1 = get_icon("gear", 18, "#FFFFFF", dpr=2.0)
        i2 = get_icon("gear", 18, "#FFFFFF", dpr=2.0)
        self.assertFalse(i1.isNull())
        self.assertEqual(i1.cacheKey(), i2.cacheKey())

        stats = icon_cache_stats()
        self.assertEqual(stats["icon_pixmap"]["hits"], 1)
        self.assertEqual(stats["icon_pixmap"]["misses"], 3)
        self.assertEqual(stats["battery_pixmap"]["hits"], 1)
        self.assertEqual(stats["file_type_pixmap"]["hits"], 1)
        self.assertEqual(stats["icon"]["hits"], 1)

        clear_icon_caches()
        stats_after = icon_cache_stats()
        for entry in stats_after.values():
            self.assertEqual(entry["currsize"], 0)


class TestGlassCaches(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        ensure_qapp()

    def test_path_shadow_gradient_and_shell_caches(self) -> None:
        from app.glass import LiquidGlassRenderer
        from app.themes import THEMES

        gl = LiquidGlassRenderer()
        theme = THEMES["album_aura"]
        img = QImage(380, 120, QImage.Format.Format_ARGB32_Premultiplied)
        img.fill(Qt.GlobalColor.transparent)
        rect = QRectF(14, 14, 300, 40)

        p = QPainter(img)
        gl.paint_island_shell(p, rect, 20.0, theme, is_compact=True)
        self.assertEqual(len(gl._shell_cache), 0)
        self.assertGreaterEqual(len(gl._path_cache), 1)
        self.assertGreaterEqual(len(gl._shadow_cache), 1)
        self.assertGreaterEqual(len(gl._gradient_cache), 1)

        # 2do frame idéntico puebla _shell_cache (contrato verify_app.py)
        gl.paint_island_shell(p, rect, 20.0, theme, is_compact=True)
        self.assertEqual(len(gl._shell_cache), 1)

        # Frame reactivo usa gradient cache (reactive_veil / top_rim / oled_bg)
        gl.paint_island_shell(
            p,
            rect,
            20.0,
            theme,
            is_compact=True,
            oled_mix=1.0,
            audio_reactive=True,
            audio_bass=0.6,
            audio_mid=0.4,
            audio_high=0.3,
        )
        grad_keys = set(gl._gradient_cache.keys())
        self.assertTrue(any(k[0] == "oled_bg" for k in grad_keys))
        self.assertTrue(any(k[0] == "reactive_veil" for k in grad_keys))
        p.end()

        # set_album_aura invalida shell_cache y gradient_cache
        gl.set_album_aura(QColor(20, 120, 220), QColor(10, 60, 140), None)
        self.assertEqual(len(gl._shell_cache), 0)
        self.assertEqual(len(gl._gradient_cache), 0)

        # clear() vacía todas las cachés
        gl.clear()
        self.assertEqual(len(gl._shell_cache), 0)
        self.assertEqual(len(gl._path_cache), 0)
        self.assertEqual(len(gl._shadow_cache), 0)
        self.assertEqual(len(gl._gradient_cache), 0)


class TestIslandLayoutAndFontMetricsCache(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        ensure_qapp()

    def test_font_metrics_cache_and_bounds(self) -> None:
        from app.ui.controllers.island_layout import (
            clear_font_metrics_cache,
            font_metrics_cache_size,
            get_cached_font_metrics,
        )

        clear_font_metrics_cache()
        self.assertEqual(font_metrics_cache_size(), 0)
        f1, fm1 = get_cached_font_metrics("Segoe UI", 12, weight=QFont.Weight.DemiBold)
        f2, fm2 = get_cached_font_metrics("Segoe UI", 12, weight=QFont.Weight.DemiBold)
        self.assertIs(f1, f2)
        self.assertIs(fm1, fm2)
        self.assertEqual(font_metrics_cache_size(), 1)

        clear_font_metrics_cache()
        self.assertEqual(font_metrics_cache_size(), 0)

    def test_geometry_for_states(self) -> None:
        from app.config import GAME_BAR_W, MINIMAL_HUB_W, ORB_DIAMETER
        from app.ui.controllers.island_layout import (
            compute_stage_size,
            compute_window_geometry_for_state,
        )

        s_full = compute_stage_size("full", 1.0)
        s_min = compute_stage_size("minimal", 1.0)
        self.assertGreaterEqual(s_full[0], GAME_BAR_W)
        self.assertGreaterEqual(s_min[0], MINIMAL_HUB_W)

        screen = QRect(0, 0, 1920, 1080)
        base_kwargs = dict(
            ui_mode="full",
            screen_geom=screen,
            x_offset=0,
            is_notch_mode=False,
            font_scale=1.0,
            compact_width=180,
            is_lyric_compact=False,
            has_active_download=False,
            media_source="none",
            pomodoro_running=False,
            quick_ask_height=70,
            toast_actions_count=0,
            gaming_mode_active=False,
            oled_pixel_shift=(0, 0),
        )

        _hw, p_orb = compute_window_geometry_for_state(state="orb", **base_kwargs)
        self.assertEqual((p_orb.width(), p_orb.height()), (ORB_DIAMETER, ORB_DIAMETER))

        _hw, p_t0 = compute_window_geometry_for_state(state="toast", **{**base_kwargs, "toast_actions_count": 0})
        _hw, p_t3 = compute_window_geometry_for_state(state="toast", **{**base_kwargs, "toast_actions_count": 3})
        self.assertGreater(p_t3.width(), p_t0.width())

        _hw, p_base = compute_window_geometry_for_state(state="compact", **base_kwargs)
        _hw, p_shift = compute_window_geometry_for_state(
            state="compact",
            **{**base_kwargs, "gaming_mode_active": True, "oled_pixel_shift": (4, 2)},
        )
        self.assertEqual(p_shift.x() - p_base.x(), 4.0)
        self.assertEqual(p_shift.y() - p_base.y(), 2.0)


class TestHubFactoryAndDragDropController(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        ensure_qapp()

    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmpdir.name)
        self._iso_ctx = isolated_live_monitors()
        self._iso_ctx.__enter__()

    def tearDown(self) -> None:
        self._iso_ctx.__exit__(None, None, None)
        self._tmpdir.cleanup()

    def test_hub_factory_build_and_destroy_idempotent(self) -> None:
        from app.storage import StorageManager
        from app.ui.island_window import IslandWindow

        st = StorageManager(self.tmp / "hub.db")
        island = IslandWindow(st)
        try:
            hub = island._ensure_full_hub()
            self.assertIsNotNone(hub)
            self.assertIs(island._ensure_full_hub(), hub)
            island._destroy_full_hub()
            self.assertIsNone(island._hub_container)
            self.assertIsNone(island.btn_gamer_return)
            island._destroy_full_hub()  # idempotente

            mhub = island._ensure_minimal_hub()
            self.assertIsNotNone(mhub)
            island._destroy_minimal_hub()
            self.assertIsNone(island._minimal_hub)
            island._destroy_minimal_hub()  # idempotente

            qa = island._ensure_quick_ask_widget()
            self.assertIsNotNone(qa)
            island._destroy_quick_ask_widget(force=True)
            self.assertIsNone(island._quick_ask_widget)
            island._destroy_quick_ask_widget(force=True)  # idempotente
        finally:
            island.shutdown()
            island.close()
            pump_events(0.02)

    def test_drag_drop_controller_enter_leave_outgoing_and_drop(self) -> None:
        from app.storage import StorageManager
        from app.ui.island_window import IslandWindow

        st = StorageManager(self.tmp / "dd.db")
        island = IslandWindow(st)
        try:
            mime = QMimeData()
            mime.setText("nota rapida de prueba")
            ev_enter = QDragEnterEvent(
                QPointF(20, 20).toPoint(),
                Qt.DropAction.CopyAction,
                mime,
                Qt.MouseButton.LeftButton,
                Qt.KeyboardModifier.NoModifier,
            )
            island.dragEnterEvent(ev_enter)
            self.assertTrue(island._drag_drop_in_progress)
            self.assertTrue(ev_enter.isAccepted())

            ev_leave = QDragLeaveEvent()
            island.dragLeaveEvent(ev_leave)
            self.assertFalse(island._drag_drop_in_progress)

            # Outgoing drag bloquea drops entrantes
            island._set_outgoing_drag_state(True)
            self.assertFalse(island.acceptDrops())
            ev_blocked = QDragEnterEvent(
                QPointF(20, 20).toPoint(),
                Qt.DropAction.CopyAction,
                mime,
                Qt.MouseButton.LeftButton,
                Qt.KeyboardModifier.NoModifier,
            )
            island.dragEnterEvent(ev_blocked)
            self.assertFalse(ev_blocked.isAccepted())
            island._set_outgoing_drag_state(False)
            self.assertTrue(island.acceptDrops())

            # Drop de texto agrega item al Estante
            ev_drop = QDropEvent(
                QPointF(25, 25),
                Qt.DropAction.CopyAction,
                mime,
                Qt.MouseButton.LeftButton,
                Qt.KeyboardModifier.NoModifier,
            )
            before = len(island.shelf_ocr.items)
            island.dropEvent(ev_drop)
            self.assertTrue(ev_drop.isAccepted())
            self.assertEqual(len(island.shelf_ocr.items), before + 1)
        finally:
            island.shutdown()
            island.close()
            pump_events(0.02)


if __name__ == "__main__":
    unittest.main()
