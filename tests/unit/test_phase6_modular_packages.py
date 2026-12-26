"""Pruebas unitarias de Fase 6: paquetes modulares display y gamer_hub (sin VramGuard/telemetría)."""

from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from PySide6.QtWidgets import QApplication

from app.themes import get_theme
from app.ui import game_bar_widget, gamer_hub
from app.ui.game_bar_widget import GamerHubWidget
from modules import display, display_audio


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

        self.assertFalse(hasattr(game_bar_widget, "ResourceAlertWidget"))
        self.assertFalse(hasattr(gamer_hub, "ResourceAlertWidget"))
        self.assertFalse(hasattr(gamer_hub, "PerfPage"))
        self.assertIs(game_bar_widget._round_cover_rect, gamer_hub._round_cover_rect)
        self.assertNotIn("tv_couch", (ROOT_DIR / "app" / "ui" / "game_bar_widget.py").read_text(encoding="utf-8"))

    def test_gamer_hub_all_tabs_and_playnite(self) -> None:
        playnite_calls: list[int] = []
        gb = GamerHubWidget(
            on_select_profile=lambda _p: None,
            on_open_playnite=lambda: playnite_calls.append(1),
            on_close=lambda: None,
        )
        try:
            self.assertEqual(GamerHubWidget.TABS_ORDER, ("games", "display", "devices", "media", "discord"))
            self.assertEqual(gb.current_tab(), "games")
            for tab_id in GamerHubWidget.TABS_ORDER:
                gb.switch_tab(tab_id)
                self.assertEqual(gb.current_tab(), tab_id)
            gb.switch_tab("games")
            self.assertFalse(gb.games_page.btn_playnite.isHidden())
            gb.games_page.btn_playnite.click()
            self.assertEqual(playnite_calls, [1])
            gb.apply_theme(get_theme("oled_dynamic"))
        finally:
            gb.close()


if __name__ == "__main__":
    unittest.main()
