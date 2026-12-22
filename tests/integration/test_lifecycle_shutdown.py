"""Pruebas de integración de ciclo de vida, apagado idempotente y regresión SlidingNavCapsule."""

from __future__ import annotations

import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from PySide6.QtCore import QTimer

import main as app_main
from app.storage import StorageManager
from app.ui.island_window import IslandWindow
from tests._qt_helpers import clear_qt_warnings, ensure_qapp, pump_events, qt_warnings, wait_morph


class LifecycleShutdownIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        ensure_qapp()

    def setUp(self) -> None:
        clear_qt_warnings()
        self._td = tempfile.TemporaryDirectory()
        self.tmp = Path(self._td.name)

    def tearDown(self) -> None:
        self._td.cleanup()

    def test_island_shutdown_idempotent_zero_timers_and_threads(self) -> None:
        st = StorageManager(self.tmp / "life.db")
        with (
            mock.patch("app.services.lyrics_service.http_get_json", return_value=(404, {})),
            mock.patch("app.services.weather_service.http_get_json", return_value=(200, {})),
        ):
            island = IslandWindow(st)
            island.show()
            pump_events(0.08)

            island.shutdown()
            self.assertTrue(island._shutdown_done)
            island.shutdown()  # idempotent
            pump_events(0.08)

        active_timers = [t for t in island.findChildren(QTimer) if t.isActive()]
        self.assertEqual(active_timers, [], f"Timers activos tras shutdown: {active_timers}")

        alive_non_main = [t.name for t in threading.enumerate() if t is not threading.main_thread() and t.is_alive()]
        self.assertEqual(alive_non_main, [], f"Hilos activos tras shutdown: {alive_non_main}")

        self.assertTrue(st.is_closed)
        self.assertEqual(
            island.test_otp_imap_connection("gmail", "imap.gmail.com", 993, "a@b.com", ""),
            (False, "Almacenamiento cerrado"),
        )
        island.close()
        pump_events(0.03)
        self.assertEqual(qt_warnings, [], f"Warnings Qt detectados: {qt_warnings}")

    def test_settings_window_immediate_close_no_nav_capsule_crash(self) -> None:
        """Regresión P2-1: cerrar SettingsWindow antes de processEvents no debe lanzar RuntimeError."""
        st = StorageManager(self.tmp / "sw_reg.db")
        island = IslandWindow(st)
        island.show()
        pump_events(0.05)
        try:
            sw = island.open_settings_window(open_integrations=False)
            # Cierre inmediato antes de que corra QTimer.singleShot(0, sync_to_active)
            sw.close()
            sw = None
            pump_events(0.15)
            self.assertIsNone(island._settings_window)
            self.assertEqual(qt_warnings, [], f"Warnings Qt tras cierre inmediato: {qt_warnings}")
        finally:
            island.shutdown()
            island.close()
            pump_events(0.03)

    def test_destroy_full_hub_clears_btn_gamer_return_and_survives_deferred_tick(self) -> None:
        """Regresión P2-1/P2-3: cambiar de Full a Minimal inmediato no deja btn_gamer_return ni falla."""
        st = StorageManager(self.tmp / "hub_reg.db")
        island = IslandWindow(st)
        island.show()
        pump_events(0.05)
        try:
            island._pinned_open = True
            island.expand("home")
            island.set_ui_mode("minimal")
            self.assertIsNone(island.btn_gamer_return)
            wait_morph(island)
            pump_events(0.12)
            self.assertEqual(qt_warnings, [], f"Warnings Qt al destruir Full Hub: {qt_warnings}")
        finally:
            island.shutdown()
            island.close()
            pump_events(0.03)

    def test_unregister_hotkeys_only_touches_registered(self) -> None:
        unreg = mock.Mock()
        with mock.patch.object(app_main.ctypes.windll.user32, "UnregisterHotKey", unreg):
            app_main._unregister_hotkeys(
                12345,
                ok_shot=True,
                ok_quick=False,
                ok_ui=True,
                ok_orb=False,
                ok_overlay=True,
                disp_ok={9001: True, 9002: False},
                ok_hdr=True,
            )
        called_ids = [c.args[1] for c in unreg.call_args_list]
        self.assertIn(app_main.HOTKEY_ID_SCREENSHOT, called_ids)
        self.assertNotIn(app_main.HOTKEY_ID_GEMINI_QUICK, called_ids)
        self.assertIn(app_main.HOTKEY_ID_UI_MODE, called_ids)
        self.assertNotIn(app_main.HOTKEY_ID_ORB_MODE, called_ids)
        self.assertIn(app_main.HOTKEY_ID_PERF_OVERLAY, called_ids)
        self.assertIn(app_main.HOTKEY_ID_HDR_TOGGLE, called_ids)
        self.assertIn(9001, called_ids)
        self.assertNotIn(9002, called_ids)


if __name__ == "__main__":
    unittest.main()
