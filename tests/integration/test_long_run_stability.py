"""Pruebas de estabilidad de larga duración (soak simulado, handles, timers, threads y shutdown)."""

from __future__ import annotations

import gc
import sys
import tempfile
import threading
import unittest
from pathlib import Path

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from app.storage import StorageManager
from app.ui.island_window import IslandWindow
from tests._qt_helpers import ensure_qapp, isolated_network_services


class LongRunStabilityIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        ensure_qapp()

    def test_soak_60_cycles_bounded_timers_handles_and_clean_shutdown(self) -> None:
        app = QApplication.instance()
        self.assertIsNotNone(app)
        with tempfile.TemporaryDirectory() as td, isolated_network_services():
            st = StorageManager(Path(td) / "soak.db")
            win = IslandWindow(st)
            win.show()
            try:
                for _ in range(4):
                    app.processEvents()
                m_start = win.telemetry.sample()
                timers_start = len(win.findChildren(QTimer))

                for i in range(60):
                    if i % 3 == 0:
                        win.expand("home")
                    elif i % 3 == 1:
                        win.expand("gemini")
                    else:
                        win.open_gemini_quick()
                    app.processEvents()
                    if i % 6 == 0:
                        win.toggle_ui_mode()
                        app.processEvents()
                    if i % 4 == 0:
                        win.show_toast(f"T{i}", "Soak", duration_ms=100, category="info")
                        app.processEvents()
                    win.collapse()
                    app.processEvents()

                # Limpieza estándar no agresiva (no vacía WorkingSet OS)
                win.telemetry.trim_memory(aggressive=False)
                gc.collect()
                app.processEvents()

                m_end = win.telemetry.sample()
                timers_end = len(win.findChildren(QTimer))
                # Crecimiento de QTimers y memoria privada acotado
                self.assertLessEqual(timers_end - timers_start, 6)
                self.assertLess(m_end.private_mb - m_start.private_mb, 60.0)
                if m_start.handle_count > 0 and m_end.handle_count > 0:
                    self.assertLess(m_end.handle_count - m_start.handle_count, 80)
            finally:
                before_threads = set(threading.enumerate())
                win.shutdown()
                win.shutdown()  # idempotente
                app.processEvents()
                st.close()

            active_after = [t for t in win.findChildren(QTimer) if t.isActive()]
            self.assertEqual(active_after, [])
            # Ningún worker nuevo vivo tras shutdown
            leaked = [
                t
                for t in threading.enumerate()
                if t in before_threads and t is not threading.current_thread() and t.name.startswith(("ailand-", "Ailand"))
            ]
            self.assertEqual(leaked, [])


if __name__ == "__main__":
    unittest.main()
