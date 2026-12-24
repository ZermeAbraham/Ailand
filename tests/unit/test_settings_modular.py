"""Pruebas unitarias de la modularización de app/ui/settings/ y la fachada SettingsTab."""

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
from app.ui import settings_tab as st_mod
from app.ui.settings import widgets as sw_mod
from app.ui.settings_tab import SettingsTab


class _FakeGemini:
    def get_api_key(self) -> str:
        return ""

    def set_api_key(self, _k: str) -> None:
        pass

    def refresh_available_models(self, force: bool = False) -> None:
        _ = force


class _FakeDisplayAudio:
    def list_profile_entries(self) -> list[dict]:
        return []


class SettingsModularUnitTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._app = QApplication.instance() or QApplication([])

    def _make_tab(self, **extra) -> SettingsTab:
        noop = lambda *args, **kwargs: None  # noqa: E731
        return SettingsTab(
            gemini=_FakeGemini(),
            current_theme_id="oled_dynamic",
            ui_mode="full",
            font_scale_key="normal",
            is_notch_mode=False,
            hover_to_open=True,
            auto_close_on_leave=True,
            glass_opacity=60,
            show_lyrics=True,
            audio_reactive_waves=True,
            fullscreen_behavior="micro",
            game_mode_action="gamer_hud",
            clipboard_limits=(30, 10),
            on_theme_selected=noop,
            on_ui_mode=noop,
            on_font_scale=noop,
            on_notch_mode=noop,
            on_hover_mode=noop,
            on_leave_close_mode=noop,
            on_glass_opacity=noop,
            on_show_lyrics=noop,
            on_audio_waves=noop,
            on_fullscreen_behavior=noop,
            on_game_mode_action=noop,
            on_clipboard_limits=noop,
            on_dialog_state=noop,
            on_toast=noop,
            display_audio=_FakeDisplayAudio(),
            on_otp_paste_hotkey_changed=lambda spec: (True, f"Guardado {spec}"),
            on_preview_app_launch=noop,
            **extra,
        )

    def test_widget_reexports_and_line_budget(self) -> None:
        self.assertIs(st_mod.MacToggleSwitch, sw_mod.MacToggleSwitch)
        self.assertIs(st_mod.MacSegmentedControl, sw_mod.MacSegmentedControl)
        self.assertIs(st_mod.MacSettingsGroup, sw_mod.MacSettingsGroup)

        facade_lines = len((ROOT_DIR / "app" / "ui" / "settings_tab.py").read_text(encoding="utf-8").splitlines())
        self.assertLess(facade_lines, 250, f"settings_tab.py excede 250 líneas: {facade_lines}")

    def test_lazy_displays_load_and_cross_page_sync(self) -> None:
        with (
            mock.patch("app.ui.settings.displays_page.list_displays", return_value=[{"name": "Main", "active": True}]) as m_disp,
            mock.patch("app.ui.settings.displays_page.list_audio_devices", return_value=[]) as m_aud,
        ):
            tab = self._make_tab()
            try:
                # No debe consultar DisplayConfig ni audio COM al abrir en General
                m_disp.assert_not_called()
                m_aud.assert_not_called()

                tab.select_section("displays")
                m_disp.assert_called_once()
                m_aud.assert_called_once()

                # Volver a seleccionar Displays usa caché lazy; open_displays refresca explícitamente
                tab.select_section("general")
                tab.select_section("displays")
                m_disp.assert_called_once()

                tab.open_displays()
                self.assertEqual(m_disp.call_count, 2)
                self.assertEqual(m_aud.call_count, 2)

                # Sincronización Gemini banner <-> ModulesPage
                self.assertFalse(tab.gemini_disabled_banner.isVisible())
                tab._module_switches["gemini"].setChecked(False)
                self.assertFalse(tab.gemini_disabled_banner.isHidden())
                tab.modules_page.set_module_checked("gemini", True)
                self.assertTrue(tab.gemini_disabled_banner.isHidden())

                # Sincronización atajo OTP -> SystemPage
                tab.otp_hotkey_combo.setCurrentText("Ctrl+Alt+Shift+P")
                tab._save_otp_paste_hotkey()
                self.assertEqual(tab.sys_otp_hotkey_cap.text(), "Ctrl+Alt+Shift+P")

                # Contratos hasattr positivos y negativos
                for removed in ("robot_name_in", "_mascot_anim_sw"):
                    self.assertFalse(hasattr(tab, removed))
                for required in (
                    "_notch_seg",
                    "_theme_cards",
                    "disp_live_lbl",
                    "_module_switches",
                    "key_in",
                    "otp_hotkey_combo",
                    "sys_otp_hotkey_cap",
                    "proc_detail_lbl",
                    "upd_status_lbl",
                ):
                    self.assertTrue(hasattr(tab, required), f"Falta atributo {required}")

                tab.apply_theme(get_theme("oled_dynamic"), "oled_dynamic")
                tab.apply_theme(get_theme("minimal_snow"), "minimal_snow")
                tab.cleanup()
            finally:
                tab.close()


if __name__ == "__main__":
    unittest.main()
