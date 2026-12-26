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


if __name__ == "__main__":
    unittest.main()
