"""Pruebas unitarias de mejoras de Gemini, QuickAsk y Conversor (Opción C)."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from PySide6.QtCore import QEvent, QMimeData, Qt, QUrl
from PySide6.QtGui import QColor, QGuiApplication, QImage, QKeyEvent
from PySide6.QtWidgets import QPushButton

from app.services.converter_service import SmartConverterService
from app.services.gemini_service import GeminiService
from app.storage import StorageManager
from app.themes import get_theme
from app.ui.gemini_tab import GeminiTab
from app.ui.markdown_view import (
    MarkdownMessageWidget,
    parse_markdown_segments,
    render_markdown_text_html,
)
from app.ui.quick_ask_widget import QuickAskWidget
from tests._qt_helpers import ensure_qapp


class GeminiQuickAskConverterImprovementsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        ensure_qapp()

    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory()
        self.tmp = Path(self._td.name)
        self.storage = StorageManager(db_path=self.tmp / "opt_c.db")
        self.conv = SmartConverterService(self.storage)
        self.gem = GeminiService(self.storage)
        self.gem.set_api_key("fake-test-key")

    def tearDown(self) -> None:
        self.gem.shutdown()
        self.conv.shutdown()
        self.storage.close()
        self._td.cleanup()

    def test_markdown_segments_html_and_copy_code_button(self) -> None:
        md = (
            "# Titulo\n"
            "Texto con **negrita**, *cursiva* y `inline`.\n"
            "- Uno\n"
            "* Dos\n"
            "```python\n"
            "print('hola')\n"
            "```\n"
            "```js\n"
            "const x = 1;"
        )
        segs = parse_markdown_segments(md)
        self.assertEqual([s.kind for s in segs], ["text", "code", "code"])
        self.assertEqual(segs[1].language, "python")
        self.assertEqual(segs[1].content, "print('hola')")
        # Bloque abierto durante streaming también se renderiza como código
        self.assertEqual(segs[2].language, "js")
        self.assertEqual(segs[2].content, "const x = 1;")

        rendered = render_markdown_text_html(segs[0].content, get_theme("minimal_snow"))
        self.assertIn("font-size:15px", rendered)
        self.assertIn("<b>negrita</b>", rendered)
        self.assertIn("<i>cursiva</i>", rendered)
        self.assertIn("• Uno", rendered)
        self.assertIn("• Dos", rendered)
        self.assertIn("rgba(20,24,33,14)", rendered)

        copied: list[str] = []
        mw = MarkdownMessageWidget(md, theme=get_theme("album_aura"), on_copy_code=copied.append)
        try:
            self.assertEqual(mw.text(), md)
            self.assertEqual(mw.code_blocks(), ["print('hola')", "const x = 1;"])
            copy_btns = [b for b in mw.findChildren(QPushButton) if b.text() == "Copiar código"]
            self.assertEqual(len(copy_btns), 2)
            copy_btns[0].click()
            self.assertEqual(copied, ["print('hola')"])
            mw.apply_theme(get_theme("minimal_snow"))
            self.assertEqual(len(mw.code_blocks()), 2)
        finally:
            mw.close()

    def test_quick_ask_theme_dividers_stop_button_and_prompt_history(self) -> None:
        toasts: list[tuple[str, str]] = []
        qa = QuickAskWidget(
            self.gem,
            self.conv,
            get_context_fn=lambda: {},
            on_open_full_chat=lambda: None,
            on_close=lambda: None,
            on_toast=lambda t, s: toasts.append((t, s)),
        )
        try:
            # Divisores derivados de ThemeSpec (visibles en minimal_snow)
            light = get_theme("minimal_snow")
            qa.apply_theme(light)
            self.assertIn(light.border_color, qa.conv_card.styleSheet())
            self.assertIn(light.border_color, qa.reply_card.styleSheet())
            self.assertNotIn("rgba(255,255,255,20)", qa.conv_card.styleSheet())

            # Botón Detener durante streaming y descarte de chunks tardíos
            with (
                mock.patch.object(self.gem, "ask_quick", return_value=77),
                mock.patch.object(self.gem, "cancel_request", return_value=True) as m_cancel,
            ):
                qa.prompt_in.setText("Explica asyncio")
                qa._on_submit()
                self.assertFalse(qa.btn_stop.isHidden())
                qa.on_quick_stream_chunk("```python\nasync def f(): pass\n```", "gemini-3.5-flash-lite")
                self.assertEqual(qa.reply_lbl.code_blocks(), ["async def f(): pass"])
                qa.btn_stop.click()
                m_cancel.assert_called_once_with(77)
                self.assertTrue(qa.btn_stop.isHidden())
                self.assertEqual(qa.reply_meta_lbl.text(), "Cancelado")
                # Chunk tardío tras cancelar no debe sobrescribir ni mostrar código nuevo
                qa.on_quick_stream_chunk("LATE CHUNK", "gemini-3.5-flash-lite")
                self.assertNotIn("LATE CHUNK", qa.reply_lbl.text())

            # Historial de prompts navegable con ↑ / ↓ preservando borrador
            with mock.patch.object(self.gem, "ask_quick", return_value=0):
                qa.prompt_in.setText("primer prompt")
                qa._on_submit()
                qa.prompt_in.setText("segundo prompt")
                qa._on_submit()

            qa.prompt_in.setText("borrador")
            up_ev = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Up, Qt.KeyboardModifier.NoModifier)
            down_ev = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Down, Qt.KeyboardModifier.NoModifier)

            self.assertTrue(qa.eventFilter(qa.prompt_in, up_ev))
            self.assertEqual(qa.prompt_in.text(), "segundo prompt")
            self.assertTrue(qa.eventFilter(qa.prompt_in, up_ev))
            self.assertEqual(qa.prompt_in.text(), "primer prompt")
            self.assertTrue(qa.eventFilter(qa.prompt_in, down_ev))
            self.assertEqual(qa.prompt_in.text(), "segundo prompt")
            self.assertTrue(qa.eventFilter(qa.prompt_in, down_ev))
            self.assertEqual(qa.prompt_in.text(), "borrador")
        finally:
            qa.cleanup()
            qa.close()

    def test_gemini_tab_code_stop_paste_image_and_removable_chip(self) -> None:
        toasts: list[tuple[str, str]] = []
        gtab = GeminiTab(
            self.gem,
            self.conv,
            get_context_fn=lambda: {},
            on_open_settings=lambda: None,
            on_toast=lambda t, s: toasts.append((t, s)),
        )
        gtab._paste_dir = self.tmp / "pasted"
        try:
            light = get_theme("minimal_snow")
            gtab.apply_theme(light)
            self.assertIn(light.border_color, gtab.key_missing_banner.styleSheet())
            self.assertIn(light.border_color, gtab.conv_strip.styleSheet())

            # Streaming + botón Detener conservando texto parcial con bloque de código
            with (
                mock.patch.object(self.gem, "ask", return_value=99),
                mock.patch.object(self.gem, "cancel_request", return_value=True) as m_cancel,
            ):
                gtab.prompt_in.setText("Dame ejemplo")
                gtab._send_prompt()
                self.assertFalse(gtab.btn_stop.isHidden())
                self.assertTrue(gtab.btn_send.isHidden())
                gtab.on_stream_chunk("```py\nprint(1)\n```", "gemini-3.5-flash-lite")
                gtab.btn_stop.click()
                m_cancel.assert_called_once_with(99)
                self.assertTrue(gtab.btn_stop.isHidden())
                self.assertFalse(gtab.btn_send.isHidden())
                last_card = gtab.msgs_layout.itemAt(gtab.msgs_layout.count() - 2).widget()
                self.assertIn("print(1)", last_card._body_lbl.text())

            # Pegar imagen vía URL local en portapapeles (funciona de forma determinista en offscreen)
            img_file = self.tmp / "sample.png"
            img = QImage(32, 24, QImage.Format.Format_RGBA8888)
            img.fill(QColor("#2563EB"))
            self.assertTrue(img.save(str(img_file), "PNG"))

            fake_mime = QMimeData()
            fake_mime.setUrls([QUrl.fromLocalFile(str(img_file))])
            fake_cb = mock.Mock()
            fake_cb.mimeData.return_value = fake_mime

            paste_ev = QKeyEvent(
                QEvent.Type.KeyPress, Qt.Key.Key_V, Qt.KeyboardModifier.ControlModifier
            )
            with mock.patch.object(QGuiApplication, "clipboard", return_value=fake_cb):
                self.assertTrue(gtab.eventFilter(gtab.prompt_in, paste_ev))
            self.assertEqual(gtab._attached_image_path, str(img_file))
            self.assertFalse(gtab.attach_chip.isHidden())

            # Quitar adjunto con botón ×
            gtab.btn_remove_attach.click()
            self.assertEqual(gtab._attached_image_path, "")
            self.assertTrue(gtab.attach_chip.isHidden())

            # Pegar imagen directa (hasImage) y limpiar archivo temporal al quitar chip
            fake_img_mime = QMimeData()
            fake_img_mime.setImageData(img)
            fake_cb2 = mock.Mock()
            fake_cb2.mimeData.return_value = fake_img_mime
            fake_cb2.image.return_value = img
            with mock.patch.object(QGuiApplication, "clipboard", return_value=fake_cb2):
                self.assertTrue(gtab.eventFilter(gtab.prompt_in, paste_ev))
            temp_path = Path(gtab._attached_image_path)
            self.assertTrue(temp_path.is_file())
            self.assertFalse(gtab.attach_chip.isHidden())
            gtab.btn_remove_attach.click()
            self.assertFalse(temp_path.exists())
        finally:
            gtab.cleanup()
            gtab.close()

    def test_converter_data_units_colors_and_datetime_diffs(self) -> None:
        # Datos SI (1000) vs IEC (1024)
        r_mb = self.conv.evaluate("1 GB to MB=")
        self.assertIsNotNone(r_mb)
        assert r_mb is not None
        self.assertEqual(r_mb.result_text, "1,000 MB")

        r_tb = self.conv.evaluate("1 TB to GB=")
        self.assertIsNotNone(r_tb)
        assert r_tb is not None
        self.assertEqual(r_tb.result_text, "1,000 GB")

        r_mib = self.conv.evaluate("1 GiB to MiB=")
        self.assertIsNotNone(r_mib)
        assert r_mib is not None
        self.assertEqual(r_mib.result_text, "1,024 MiB")

        r_gib = self.conv.evaluate("1024 MiB to GiB=")
        self.assertIsNotNone(r_gib)
        assert r_gib is not None
        self.assertEqual(r_gib.result_text, "1 GiB")

        r_mix = self.conv.evaluate("1 GB to GiB=")
        self.assertIsNotNone(r_mix)
        assert r_mix is not None
        self.assertIn("0.93", r_mix.result_text)
        self.assertIn("GiB", r_mix.result_text)

        # #HEX ↔ RGB
        r_hex = self.conv.evaluate("#FF5733")
        self.assertIsNotNone(r_hex)
        assert r_hex is not None
        self.assertEqual(r_hex.kind, "color")
        self.assertEqual(r_hex.result_text, "rgb(255, 87, 51)")

        r_hex3 = self.conv.evaluate("#F53 to rgb=")
        self.assertIsNotNone(r_hex3)
        assert r_hex3 is not None
        self.assertEqual(r_hex3.result_text, "rgb(255, 85, 51)")

        r_rgb = self.conv.evaluate("rgb(255, 87, 51) to hex=")
        self.assertIsNotNone(r_rgb)
        assert r_rgb is not None
        self.assertEqual(r_rgb.kind, "color")
        self.assertEqual(r_rgb.result_text, "#FF5733")

        self.assertIsNone(self.conv.evaluate("rgb(300, 0, 0)"))

        # Diferencias de horas y fechas
        r_t1 = self.conv.evaluate("18:30 - 09:15")
        self.assertIsNotNone(r_t1)
        assert r_t1 is not None
        self.assertEqual(r_t1.kind, "datetime")
        self.assertEqual(r_t1.result_text, "9h 15 min")

        r_t2 = self.conv.evaluate("23:30 to 01:15")
        self.assertIsNotNone(r_t2)
        assert r_t2 is not None
        self.assertEqual(r_t2.result_text, "1h 45 min")

        r_d1 = self.conv.evaluate("2026-12-31 - 2026-12-01")
        self.assertIsNotNone(r_d1)
        assert r_d1 is not None
        self.assertEqual(r_d1.kind, "datetime")
        self.assertEqual(r_d1.result_text, "30 días")

        r_d2 = self.conv.evaluate("01/12/2026 a 31/12/2026")
        self.assertIsNotNone(r_d2)
        assert r_d2 is not None
        self.assertEqual(r_d2.result_text, "30 días")

        r_shift = self.conv.evaluate("2026-12-01 + 30d")
        self.assertIsNotNone(r_shift)
        assert r_shift is not None
        self.assertEqual(r_shift.result_text, "2026-12-31")

        # Regresión: matemáticas puras siguen funcionando
        r_math = self.conv.evaluate("250*1.16=")
        self.assertIsNotNone(r_math)
        assert r_math is not None
        self.assertEqual(r_math.kind, "math")
        self.assertEqual(r_math.result_text, "= 290")


if __name__ == "__main__":
    unittest.main()
