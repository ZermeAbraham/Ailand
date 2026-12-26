"""Pruebas unitarias de Modo Gaming aligerado y búsqueda local ligera en QuickAsk."""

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

from PySide6.QtCore import QTimer

from app.services.converter_service import SmartConverterService
from app.services.gemini_service import GeminiService
from app.services.local_search_service import (
    LocalFileMatch,
    LocalFileSearchService,
    filter_local_matches,
    scan_roots_lazy,
)
from app.storage import StorageManager
from app.themes import get_theme
from app.ui.game_bar_widget import GamerHubWidget
from app.ui.quick_ask_widget import QuickAskWidget
from tests._qt_helpers import ensure_qapp, pump_events


class GamingLiteAndLocalSearchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        ensure_qapp()

    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory()
        self.tmp = Path(self._td.name)

    def tearDown(self) -> None:
        self._td.cleanup()

    def test_gamer_hub_is_lite_without_perf_or_vram_alert(self) -> None:
        playnite: list[int] = []
        gb = GamerHubWidget(
            on_select_profile=lambda _k: None,
            on_open_playnite=lambda: playnite.append(1),
            on_close=lambda: None,
        )
        try:
            self.assertEqual(GamerHubWidget.TABS_ORDER, ("games", "display", "devices", "media", "discord"))
            self.assertEqual(gb.current_tab(), "games")
            self.assertNotIn("perf", gb._tab_buttons)
            gb.games_page.btn_playnite.click()
            self.assertEqual(playnite, [1])
        finally:
            gb.close()

    def test_scan_roots_lazy_ignores_heavy_dirs_and_caps_entries(self) -> None:
        root = self.tmp / "Docs"
        root.mkdir()
        (root / "reporte_2026.pdf").write_bytes(b"%PDF")
        sub = root / "Proyectos"
        sub.mkdir()
        (sub / "presupuesto.xlsx").write_bytes(b"PK")
        (root / ".git").mkdir()
        (root / ".git" / "HEAD").write_text("ref", encoding="utf-8")
        (root / "node_modules").mkdir()
        (root / "node_modules" / "pkg.js").write_text("x", encoding="utf-8")
        (root / "__pycache__").mkdir()
        (root / "__pycache__" / "mod.pyc").write_bytes(b"x")

        # Archivo demasiado profundo
        deep = root / "a" / "b" / "c" / "d" / "e"
        deep.mkdir(parents=True)
        (deep / "oculto_profundo.txt").write_text("hi", encoding="utf-8")

        entries = scan_roots_lazy([root], max_entries=100, max_depth=3)
        names = {e.name for e in entries}
        self.assertIn("reporte_2026.pdf", names)
        self.assertIn("Proyectos", names)
        self.assertIn("presupuesto.xlsx", names)
        self.assertNotIn("HEAD", names)
        self.assertNotIn("pkg.js", names)
        self.assertNotIn("mod.pyc", names)
        self.assertNotIn("oculto_profundo.txt", names)

        # Tope estricto max_entries
        capped = scan_roots_lazy([root], max_entries=2, max_depth=3)
        self.assertEqual(len(capped), 2)

    def test_filter_local_matches_ranking(self) -> None:
        items = [
            LocalFileMatch("mi_factura_final.pdf", r"C:\d\mi_factura_final.pdf", "Docs / 2026", False, "pdf", 10.0),
            LocalFileMatch("factura_enero.pdf", r"C:\d\factura_enero.pdf", "Docs", False, "pdf", 20.0),
            LocalFileMatch("factura.pdf", r"C:\d\factura.pdf", "Docs", False, "pdf", 5.0),
            LocalFileMatch("resumen.txt", r"C:\d\factura\resumen.txt", "Docs / factura", False, "txt", 100.0),
        ]
        ranked = filter_local_matches(items, "factura", limit=4)
        self.assertEqual(
            [r.name for r in ranked],
            ["factura.pdf", "factura_enero.pdf", "mi_factura_final.pdf", "resumen.txt"],
        )

    def test_local_search_service_lazy_ttl_and_invalidate(self) -> None:
        root = self.tmp / "SearchRoot"
        root.mkdir()
        (root / "notas_ailand.md").write_text("hola", encoding="utf-8")

        svc = LocalFileSearchService(roots=[root], ttl_sec=60.0, max_entries=100)
        received: list[tuple[str, list]] = []
        svc.results_ready.connect(lambda q, m: received.append((q, m)))
        try:
            # 0% CPU en reposo: no escanea al instanciar
            self.assertEqual(svc._indexed_at, 0.0)
            self.assertEqual(svc._index, [])

            with mock.patch("app.services.local_search_service.scan_roots_lazy", wraps=scan_roots_lazy) as m_scan:
                svc.search("notas")
                deadline = time.monotonic() + 3.0
                while time.monotonic() < deadline and not received:
                    pump_events(0.02)
                self.assertEqual(len(received), 1)
                self.assertEqual([x.name for x in received[0][1]], ["notas_ailand.md"])
                self.assertEqual(m_scan.call_count, 1)

                # Segunda consulta dentro del TTL usa caché en RAM sin re-escanear
                svc.search("ailand")
                pump_events(0.02)
                self.assertEqual(len(received), 2)
                self.assertEqual(m_scan.call_count, 1)

                # Invalidar fuerza nuevo escaneo
                svc.invalidate_cache()
                svc.search("notas")
                deadline = time.monotonic() + 3.0
                while time.monotonic() < deadline and len(received) < 3:
                    pump_events(0.02)
                self.assertEqual(m_scan.call_count, 2)
        finally:
            svc.shutdown()

    def test_quick_ask_local_file_results_and_theme(self) -> None:
        st = StorageManager(self.tmp / "qa_local.db")
        gem = GeminiService(st)
        conv = SmartConverterService(st)
        lsearch = LocalFileSearchService(roots=[self.tmp])
        toasts: list[tuple[str, str]] = []
        qa = QuickAskWidget(
            gem,
            conv,
            get_context_fn=lambda: {},
            on_open_full_chat=lambda: None,
            on_close=lambda: None,
            on_toast=lambda t, s: toasts.append((t, s)),
            local_search=lsearch,
        )
        try:
            light = get_theme("minimal_snow")
            qa.apply_theme(light)
            self.assertIn(light.border_color, qa.files_card.styleSheet())

            qa.prompt_in.setText("presupuesto")
            self.assertTrue(qa._file_search_timer.isActive())
            qa._file_search_timer.stop()

            sample = [
                LocalFileMatch("presupuesto.xlsx", str(self.tmp / "presupuesto.xlsx"), "Docs", False, "xlsx", 10.0)
            ]
            qa.on_local_search_results("presupuesto", sample)
            self.assertFalse(qa.files_card.isHidden())
            self.assertTrue(qa.has_expanded_content())
            self.assertGreater(qa.desired_pill_height(), 100)

            # Al escribir una conversión, los resultados locales se ocultan
            qa.prompt_in.setText("1usd to mxn=")
            self.assertTrue(qa.files_card.isHidden())
            self.assertFalse(qa.conv_card.isHidden())
        finally:
            qa.cleanup()
            qa.close()
            lsearch.shutdown()
            gem.shutdown()
            conv.shutdown()
            st.close()

        active_timers = [t for t in qa.findChildren(QTimer) if t.isActive()]
        self.assertEqual(active_timers, [])

    def test_quick_ask_scoped_divider_qss(self) -> None:
        st = StorageManager(self.tmp / "qa_qss.db")
        gem = GeminiService(st)
        conv = SmartConverterService(st)
        qa = QuickAskWidget(
            gem,
            conv,
            get_context_fn=lambda: {},
            on_open_full_chat=lambda: None,
            on_close=lambda: None,
            on_toast=lambda _t, _s: None,
        )
        try:
            theme = get_theme("minimal_snow")
            qa.apply_theme(theme)
            for card in (qa.conv_card, qa.files_card, qa.reply_card):
                self.assertEqual(card.objectName(), "QuickAskSection")
                css = card.styleSheet()
                self.assertIn("QFrame#QuickAskSection", css)
                self.assertNotIn("QFrame {", css)
                self.assertIn(theme.border_color, css)
        finally:
            qa.cleanup()
            qa.close()
            gem.shutdown()
            conv.shutdown()
            st.close()

    def test_quick_ask_gemini_reply_to_local_search_mutual_exclusion(self) -> None:
        st = StorageManager(self.tmp / "qa_swap.db")
        gem = GeminiService(st)
        conv = SmartConverterService(st)
        lsearch = LocalFileSearchService(roots=[self.tmp])
        height_events: list[int] = []
        qa = QuickAskWidget(
            gem,
            conv,
            get_context_fn=lambda: {},
            on_open_full_chat=lambda: None,
            on_close=lambda: None,
            on_toast=lambda _t, _s: None,
            local_search=lsearch,
        )
        qa.height_changed.connect(lambda: height_events.append(qa.desired_pill_height()))
        try:
            qa.apply_theme(get_theme("album_aura"))
            qa.show()
            qa.on_quick_response(
                "PowerShell). Sin embargo, se usa comúnmente para:\n1. **Programación**: `switch/case`",
                "gemini-3.5-flash-lite",
            )
            qa.resize(560, qa.desired_pill_height())
            pump_events(0.02)
            self.assertFalse(qa.reply_card.isHidden())
            self.assertTrue(qa.files_card.isHidden())

            height_events.clear()
            qa.prompt_in.setText("sw")
            qa._file_search_timer.stop()
            matches = [
                LocalFileMatch("sw.js", str(self.tmp / "sw.js"), "Documentos / web", False, "js", 10.0),
                LocalFileMatch("sw2.js", str(self.tmp / "sw2.js"), "Downloads / public", False, "js", 9.0),
                LocalFileMatch("Switch2", str(self.tmp / "Switch2"), "Downloads", True, "folder", 8.0),
                LocalFileMatch("Swedish.xml", str(self.tmp / "Swedish.xml"), "Downloads / Languages", False, "xml", 7.0),
                LocalFileMatch("switch_notes.txt", str(self.tmp / "switch_notes.txt"), "Downloads", False, "txt", 6.0),
            ]
            qa.on_local_search_results("sw", matches)
            qa.resize(560, qa.desired_pill_height())
            pump_events(0.02)

            self.assertFalse(qa.files_card.isHidden())
            self.assertTrue(qa.reply_card.isHidden())
            self.assertTrue(height_events, "Debe emitirse height_changed al intercambiar reply_card por files_card")

            rows = [
                qa.files_layout.itemAt(i).widget()
                for i in range(qa.files_layout.count())
                if qa.files_layout.itemAt(i).widget() is not None
            ]
            self.assertEqual(len(rows), 5)
            for row in rows:
                self.assertGreaterEqual(row.height(), 28)
            for prev_row, next_row in zip(rows, rows[1:]):
                self.assertLess(prev_row.geometry().bottom(), next_row.geometry().top())
            self.assertLessEqual(rows[-1].geometry().bottom(), qa.files_card.height())
        finally:
            qa.cleanup()
            qa.close()
            lsearch.shutdown()
            gem.shutdown()
            conv.shutdown()
            st.close()

    def test_quick_ask_local_search_to_gemini_reply_clears_files(self) -> None:
        st = StorageManager(self.tmp / "qa_rev.db")
        gem = GeminiService(st)
        conv = SmartConverterService(st)
        lsearch = LocalFileSearchService(roots=[self.tmp])
        qa = QuickAskWidget(
            gem,
            conv,
            get_context_fn=lambda: {},
            on_open_full_chat=lambda: None,
            on_close=lambda: None,
            on_toast=lambda _t, _s: None,
            local_search=lsearch,
        )
        try:
            qa.prompt_in.setText("sw")
            qa._file_search_timer.stop()
            qa.on_local_search_results(
                "sw",
                [LocalFileMatch("Switch2", str(self.tmp / "Switch2"), "Downloads", True, "folder", 8.0)],
            )
            self.assertFalse(qa.files_card.isHidden())
            self.assertTrue(qa.reply_card.isHidden())

            qa.on_quick_response("Respuesta", "gemini-3.5-flash-lite")
            self.assertTrue(qa.files_card.isHidden())
            self.assertFalse(qa.reply_card.isHidden())
        finally:
            qa.cleanup()
            qa.close()
            lsearch.shutdown()
            gem.shutdown()
            conv.shutdown()
            st.close()

    def test_quick_ask_converter_toggle_with_reply_visible_emits_height(self) -> None:
        st = StorageManager(self.tmp / "qa_conv.db")
        gem = GeminiService(st)
        conv = SmartConverterService(st)
        height_events: list[int] = []
        qa = QuickAskWidget(
            gem,
            conv,
            get_context_fn=lambda: {},
            on_open_full_chat=lambda: None,
            on_close=lambda: None,
            on_toast=lambda _t, _s: None,
        )
        qa.height_changed.connect(lambda: height_events.append(qa.desired_pill_height()))
        try:
            qa.on_quick_response("Respuesta previa", "gemini-3.5-flash-lite")
            self.assertEqual(qa.desired_pill_height(), 252)

            height_events.clear()
            qa.prompt_in.setText("1usd to mxn=")
            self.assertEqual(qa.desired_pill_height(), 308)
            self.assertEqual(height_events, [308])

            height_events.clear()
            qa.prompt_in.clear()
            self.assertEqual(qa.desired_pill_height(), 252)
            self.assertEqual(height_events, [252])
        finally:
            qa.cleanup()
            qa.close()
            gem.shutdown()
            conv.shutdown()
            st.close()

    def test_ui_symbols_supported_by_segoe_ui(self) -> None:
        from PySide6.QtGui import QFont, QRawFont
        from PySide6.QtWidgets import QPushButton

        from app.services.clipboard_service import ClipboardService
        from app.services.screenshot_service import ScreenshotService
        from app.themes import UI_FONT_FAMILY, build_stylesheet
        from app.ui.clipboard_tab import ClipboardTab
        from app.ui.home_tab import HomeTab
        from app.ui.music_tab import MusicTab
        from app.ui.onboarding_dialog import OnboardingDialog

        qss = build_stylesheet(get_theme("album_aura"))
        self.assertIn(f'font-family: "{UI_FONT_FAMILY}";', qss)
        self.assertNotIn(", sans-serif", qss)

        rf = QRawFont.fromFont(QFont("Segoe UI", 10))
        st = StorageManager(self.tmp / "glyphs.db")
        conv = SmartConverterService(st)
        clip = ClipboardService(st)
        shot = ScreenshotService()
        home = HomeTab(
            converter=conv,
            on_switch_tab=lambda _: None,
            on_play_pause=lambda: None,
            on_prev=lambda: None,
            on_next=lambda: None,
            on_toggle_pomo=lambda: None,
            on_snip_region=lambda: None,
            on_quick_ask_submit=lambda _: None,
            on_toast=lambda _t, _s: None,
        )
        music = MusicTab(
            on_play_pause=lambda: None,
            on_prev=lambda: None,
            on_next=lambda: None,
            on_seek=lambda _: None,
            on_volume_action=lambda _: None,
            on_offset_delta=lambda _: None,
            on_import_lrc=lambda: None,
            on_dialog_state=lambda _: None,
            on_toggle_lyrics=lambda _: None,
            show_lyrics=True,
            on_select_session=lambda _: None,
        )
        music.set_available_sessions(
            [
                {"aumid": "Spotify", "app_name": "Spotify", "is_playing": True, "is_current": True},
                {"aumid": "Chrome", "app_name": "Chrome", "is_playing": False, "is_current": False},
            ]
        )
        ctab = ClipboardTab(clip, shot, on_snip_region=lambda: None, on_snip_full=lambda: None, on_toast=lambda _t, _s: None)
        ob = OnboardingDialog(st)
        try:
            texts = [home.lyric_preview.text(), music.source_badge.text(), ctab.btn_delay.text()]
            btn_x = ob.findChild(QPushButton, "BtnClose")
            if btn_x is not None:
                texts.append(btn_x.text())
            for txt in texts:
                for ch in txt:
                    if ord(ch) > 255:
                        self.assertTrue(
                            rf.supportsCharacter(ord(ch)),
                            f"Carácter U+{ord(ch):04X} ({ch!r}) en {txt!r} no está en Segoe UI",
                        )
        finally:
            home.cleanup()
            home.close()
            music.cleanup()
            music.close()
            ctab.cleanup()
            ctab.close()
            ob.close()
            shot.shutdown()
            clip.shutdown()
            conv.shutdown()
            st.close()

    def test_deep_idle_trim_releases_hubs_and_trims_aggressively(self) -> None:
        from PySide6.QtWidgets import QApplication

        from app.ui.island_window import IslandWindow

        st = StorageManager(self.tmp / "deep_trim.db")
        with (
            mock.patch("app.ui.island_window.IslandWindow._configure_system_monitor"),
            mock.patch.object(IslandWindow, "_schedule_next_minute_tick"),
        ):
            island = IslandWindow(st)
        try:
            island._weather_init_timer.stop()
            island._initial_trim_timer.stop()
            island.show()
            island.expand("home")
            self.assertFalse(island._deep_idle_trim_timer.isActive())
            pump_events(0.05)
            island.collapse()
            island._morph_anim.stop()
            island._state = "compact"

            with mock.patch.object(island.telemetry, "trim_memory") as m_trim:
                island._trim_if_compact(aggressive=False)
                m_trim.assert_called_once_with(aggressive=False)
                self.assertTrue(island._deep_idle_trim_timer.isActive())

                island.expand("home")
                self.assertFalse(island._deep_idle_trim_timer.isActive())
                island._morph_anim.stop()
                island._state = "compact"

                m_trim.reset_mock()
                island._deep_idle_trim()
                m_trim.assert_called_once_with(aggressive=True)
                self.assertIsNone(island._hub_container)
                self.assertIsNone(island._minimal_hub)
                self.assertIsNone(island._quick_ask_widget)
        finally:
            island.shutdown()
            QApplication.processEvents()
            st.close()

        self.assertFalse(island._deep_idle_trim_timer.isActive())


if __name__ == "__main__":
    unittest.main()
