"""Pruebas de integración de transiciones de interfaz e interrupciones rápidas de morph."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from app.storage import StorageManager
from app.ui.island_window import IslandWindow
from tests._qt_helpers import (
    clear_qt_warnings,
    ensure_qapp,
    isolated_live_monitors,
    isolated_network_services,
    pump_events,
    qt_warnings,
    wait_morph,
)


class UiTransitionsIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        ensure_qapp()

    def setUp(self) -> None:
        clear_qt_warnings()
        self.enterContext(isolated_live_monitors())
        self.enterContext(isolated_network_services())
        self._td = tempfile.TemporaryDirectory()
        self.tmp = Path(self._td.name)
        self.storage = StorageManager(self.tmp / "ui_trans.db")
        self.island = IslandWindow(self.storage)
        self.island.show()
        pump_events(0.05)

    def tearDown(self) -> None:
        self.island.shutdown()
        self.island.close()
        pump_events(0.03)
        self.storage.close()
        self._td.cleanup()

    def _assert_inside_stage(self) -> None:
        pr = self.island.visible_pill_rect()
        self.assertGreater(pr.width(), 0.0)
        self.assertGreater(pr.height(), 0.0)
        self.assertGreaterEqual(pr.left(), -0.5)
        self.assertGreaterEqual(pr.top(), -0.5)
        self.assertLessEqual(pr.right(), self.island.width() + 0.5)
        self.assertLessEqual(pr.bottom(), self.island.height() + 0.5)

    def test_full_state_transition_matrix(self) -> None:
        isl = self.island
        isl._pinned_open = True

        isl.expand("home")
        wait_morph(isl)
        self.assertEqual(isl._state, "expanded")
        self._assert_inside_stage()

        isl.set_ui_mode("minimal")
        wait_morph(isl)
        self.assertEqual(isl._state, "expanded")
        self.assertIsNotNone(isl._minimal_hub)
        self._assert_inside_stage()

        isl.open_gemini_quick()
        wait_morph(isl)
        self.assertEqual(isl._state, "quick_ask")
        self._assert_inside_stage()

        isl.enter_orb_mode()
        wait_morph(isl)
        self.assertEqual(isl._state, "orb")
        self._assert_inside_stage()

        isl._on_fullscreen_changed(True)
        wait_morph(isl)
        self.assertEqual(isl._state, "fullscreen_micro")
        isl._on_fullscreen_changed(False)
        wait_morph(isl)
        self.assertEqual(isl._state, "orb")

        isl.exit_orb_mode()
        wait_morph(isl)
        self.assertEqual(isl._state, "compact")
        self._assert_inside_stage()

        isl.open_game_bar()
        wait_morph(isl)
        self.assertEqual(isl._state, "game_bar")
        self._assert_inside_stage()

        isl.collapse_game_bar()
        wait_morph(isl)
        self.assertEqual(isl._state, "compact")

        isl.show_toast("Test", "Sub", duration_ms=1500)
        wait_morph(isl)
        self.assertEqual(isl._state, "toast")
        self._assert_inside_stage()

        isl.collapse()
        wait_morph(isl)
        self.assertEqual(isl._state, "compact")
        self.assertEqual(qt_warnings, [], f"Warnings Qt en matriz de transiciones: {qt_warnings}")

    def test_rapid_interrupted_morph_stress_and_module_toggle(self) -> None:
        isl = self.island
        isl.set_ui_mode("full")
        isl.expand("home")
        isl.switch_tab("music")
        isl.set_ui_mode("minimal")
        isl.open_gemini_quick()
        isl.enter_orb_mode()
        isl.open_game_bar()
        isl.collapse()
        isl.show_toast("Ráfaga", "OK", duration_ms=1000)
        isl.collapse()
        wait_morph(isl)
        self.assertEqual(isl._state, "compact")
        self._assert_inside_stage()

        isl.set_ui_mode("full")
        isl._pinned_open = True
        isl.expand("home")
        wait_morph(isl)
        for mod in ("gemini", "pomodoro", "shelf", "weather"):
            isl.set_module_enabled(mod, False)
            pump_events(0.01)
            self.assertFalse(isl._modules[mod])
            isl.set_module_enabled(mod, True)
            pump_events(0.01)
            self.assertTrue(isl._modules[mod])
        self.assertEqual(qt_warnings, [], f"Warnings Qt en estrés de morphs: {qt_warnings}")


    def test_no_stray_toplevel_popup_windows_on_expand_and_tabs(self) -> None:
        from PySide6.QtCore import QEvent, QObject

        from app.services.media_service import MediaSnapshot, _generate_demo_artwork

        app = ensure_qapp()
        popups: list[tuple[str, str, str]] = []

        class _PopupSpy(QObject):
            def eventFilter(self, obj, ev):
                if (
                    ev.type() in (QEvent.Type.Show, QEvent.Type.WinIdChange)
                    and hasattr(obj, "isWindow")
                    and obj.isWindow()
                ):
                    name = type(obj).__name__
                    if name not in ("IslandWindow", "SettingsWindow"):
                        popups.append((str(ev.type()).split(".")[-1], name, obj.objectName()))
                return False

        spy = _PopupSpy()
        app.installEventFilter(spy)
        try:
            isl = self.island
            isl._pinned_open = True
            for tid in ("home", "music", "todos", "weather", "pomodoro", "clipboard", "gemini", "shelf", "notifications"):
                if tid == "home":
                    isl.expand("home")
                else:
                    isl.switch_tab(tid, animate=False)
                pump_events(0.03)
            isl.set_ui_mode("minimal")
            wait_morph(isl)
            isl.open_gemini_quick()
            wait_morph(isl)
            isl.open_game_bar()
            wait_morph(isl)
            isl.collapse()
            wait_morph(isl)
            self.assertEqual(popups, [], f"Se detectaron ventanas pop-up huérfanas: {popups}")

            # Verificar que colapsar con música + letras fija _oled_mix=1.0 desde el primer frame
            isl.set_ui_mode("full")
            isl.media.inject_preview(
                MediaSnapshot(
                    source="smtc",
                    app_name="Spotify",
                    title="All I Need",
                    artist="Radiohead",
                    is_playing=True,
                    position_ms=10000,
                    duration_ms=228000,
                    has_art=True,
                ),
                _generate_demo_artwork(),
            )
            isl.expand("home")
            wait_morph(isl)
            isl._oled_mix = 0.0
            isl.collapse()
            self.assertEqual(isl._oled_mix, 1.0, "collapse() con música debe iniciar en _oled_mix=1.0 sin destello")
            wait_morph(isl)
            self.assertEqual(qt_warnings, [], f"Warnings Qt en regresión pop-up/colapso: {qt_warnings}")
        finally:
            app.removeEventFilter(spy)


if __name__ == "__main__":
    unittest.main()
