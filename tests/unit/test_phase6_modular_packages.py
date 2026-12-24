"""Pruebas unitarias de Fase 6: paquetes modulares display, vram y gamer_hub."""

from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from PySide6.QtWidgets import QApplication

from app.themes import get_theme
from app.ui import game_bar_widget, gamer_hub
from app.ui.game_bar_widget import GamerHubWidget, ResourceAlertWidget
from modules import display, display_audio, vram, vram_guard
from modules.vram import pdh_reader


class Phase6ModularPackagesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._app = QApplication.instance() or QApplication([])

    def test_reexports_and_guards(self) -> None:
        self.assertIs(display_audio.DisplayAudioManager, display.DisplayAudioManager)
        self.assertIs(display_audio.list_displays, display.list_displays)
        self.assertIs(display_audio.list_audio_devices, display.list_audio_devices)
        self.assertIs(display_audio.is_oled_monitor_name, display.is_oled_monitor_name)
        self.assertNotIn("MonitorSwitch", (ROOT_DIR / "modules" / "display_audio.py").read_text(encoding="utf-8"))

        self.assertIs(vram_guard.VramGuard, vram.VramGuard)
        self.assertIs(vram_guard.find_top_background_ram_process, vram.find_top_background_ram_process)
        self.assertIs(vram_guard.read_system_ram, vram.read_system_ram)

        self.assertIs(game_bar_widget.ResourceAlertWidget, gamer_hub.ResourceAlertWidget)
        self.assertIs(game_bar_widget._round_cover_rect, gamer_hub._round_cover_rect)
        self.assertNotIn("tv_couch", (ROOT_DIR / "app" / "ui" / "game_bar_widget.py").read_text(encoding="utf-8"))

    def test_top_background_process_cache_ttl(self) -> None:
        pdh_reader._clear_top_process_cache()
        try:
            with (
                mock.patch.object(pdh_reader, "_get_foreground_pid", return_value=111),
                mock.patch.object(pdh_reader._kernel32, "CreateToolhelp32Snapshot", return_value=0) as m_snap,
            ):
                pdh_reader.find_top_background_ram_process()
                pdh_reader._top_proc_cache = (pdh_reader.time.monotonic(), frozenset({os.getpid(), 111}), {"name": "chrome.exe", "pid": 900, "ram_mb": 512.0})
                cached = pdh_reader.find_top_background_ram_process()
                self.assertEqual(cached, {"name": "chrome.exe", "pid": 900, "ram_mb": 512.0})
                self.assertEqual(m_snap.call_count, 1)

                pdh_reader.find_top_background_ram_process(force_refresh=True)
                self.assertEqual(m_snap.call_count, 2)
        finally:
            pdh_reader._clear_top_process_cache()

    def test_gamer_hub_all_tabs_and_resource_alert(self) -> None:
        gb = GamerHubWidget(
            on_select_profile=lambda _p: None,
            on_open_playnite=lambda: None,
            on_close=lambda: None,
        )
        try:
            for tab_id in GamerHubWidget.TABS_ORDER:
                gb.switch_tab(tab_id)
                self.assertEqual(gb.current_tab(), tab_id)
            gb.switch_tab("perf")
            gb.update_metrics({"gpu_usage_percent": 40.0, "gpu_temp_c": 55.0, "cpu_usage_percent": 25.0, "vram_percent": 30.0, "ram_percent": 45.0})
            self.assertIn("55°C", gb._temp_badges["gpu"].text())
            gb.apply_theme(get_theme("oled_dynamic"))
        finally:
            gb.close()

        alert = ResourceAlertWidget(on_kill_process=lambda: None, on_dismiss=lambda: None)
        try:
            alert.apply_theme(get_theme("oled_dynamic"))
            alert.set_alert({"reasons": ["Temp GPU 88°C"], "gpu_usage_percent": 99, "gpu_temp_c": 88, "vram_percent": 80, "ram_percent": 60})
            self.assertIn("88°C", alert.metric_badge.text())
        finally:
            alert.close()


if __name__ == "__main__":
    unittest.main()
