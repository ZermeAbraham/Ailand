"""Pruebas unitarias de concurrencia, generaciones anti-carrera y shutdown en servicios."""

from __future__ import annotations

import ctypes
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from app.services.audio_meter_service import AudioMeterService
from app.services.converter_service import SmartConverterService
from app.services.gemini_service import GeminiService
from app.services.lyrics_service import LyricsService
from app.services.notification_service import NotificationService
from app.services.weather_service import WeatherService
from app.storage import StorageManager
from tests._qt_helpers import ensure_qapp


class ServicesConcurrencyUnitTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        ensure_qapp()

    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory()
        self.tmp = Path(self._td.name)
        self.storage = StorageManager(self.tmp / "svc.db")

    def tearDown(self) -> None:
        self.storage.close()
        self._td.cleanup()

    def test_weather_stale_generation_and_shutdown(self) -> None:
        ws = WeatherService(self.storage)
        emitted: list[list] = []
        ws.search_results_ready.connect(emitted.append)

        ws._refresh_gen = 5
        with mock.patch.object(
            ws,
            "_detect_city_by_ip",
            return_value={"name": "Obsoleta", "region": "X", "latitude": 19.4, "longitude": -99.1},
        ):
            ws._refresh_worker(req_gen=2)
        self.assertIsNone(self.storage.get_setting("weather_city"))

        ws._search_gen = 3
        with mock.patch(
            "app.services.weather_service.http_get_json",
            return_value=(200, {"results": [{"name": "Vieja", "latitude": 1.0, "longitude": 2.0}]}),
        ):
            ws._search_worker(1, "Vieja")
        self.assertEqual(emitted, [])

        ws.shutdown()
        self.assertTrue(ws._stop_event.is_set())
        with mock.patch("app.services.weather_service.http_get_json") as m_get:
            ws._search_worker(ws._search_gen, "PostShutdown")
        self.assertEqual(m_get.call_count, 0)

    def test_lyrics_stale_request_and_shutdown(self) -> None:
        ls = LyricsService(self.storage)
        emitted: list[tuple] = []
        ls.lyrics_ready.connect(lambda *args: emitted.append(args))

        ls._active_request_id = 4
        with mock.patch(
            "app.services.lyrics_service.http_get_json",
            return_value=(200, {"syncedLyrics": "[00:00.00] Vieja"}),
        ):
            ls._fetch_worker(1, "old::k", "Old", "Artist", 120)
        self.assertEqual(emitted, [])

        ls.shutdown()
        self.assertTrue(ls._stop_event.is_set())
        with mock.patch(
            "app.services.lyrics_service.http_get_json",
            return_value=(200, {"syncedLyrics": "[00:00.00] Post"}),
        ):
            ls._fetch_worker(ls._active_request_id, "post::k", "Post", "Artist", 120)
        self.assertEqual(emitted, [])

    def test_gemini_clear_and_shutdown_cancel_inflight_stream(self) -> None:
        gs = GeminiService(self.storage)
        chunks: list[tuple[str, str]] = []
        gs.stream_chunk.connect(lambda t, m: chunks.append((t, m)))

        gen_before = gs._generation_id

        def _fake_sse(*_args, should_stop=None, **_kwargs):
            yield {"candidates": [{"content": {"parts": [{"text": "parte1"}]}}]}
            gs.clear_history()
            if should_stop is not None and should_stop():
                return
            yield {"candidates": [{"content": {"parts": [{"text": "parte2"}]}}]}

        with mock.patch("app.services.gemini_service.http_post_sse", side_effect=_fake_sse):
            with mock.patch.object(gs, "_post_generate_content", return_value={}):
                res = gs._stream_generate_content(
                    "fake-key",
                    "gemini-3.5-flash-lite",
                    {"contents": []},
                    5.0,
                    gen_before,
                    False,
                )
        self.assertEqual(res, "")
        self.assertGreater(gs._generation_id, gen_before)

        gen_pre_shutdown = gs._generation_id
        gs.shutdown()
        self.assertTrue(gs._stop_event.is_set())
        self.assertGreater(gs._generation_id, gen_pre_shutdown)

    def test_converter_shutdown(self) -> None:
        cs = SmartConverterService(self.storage)
        self.assertFalse(cs._stop_event.is_set())
        cs.shutdown()
        self.assertTrue(cs._stop_event.is_set())

    def test_notification_recheck_and_shutdown_idempotent(self) -> None:
        ns = NotificationService(self.storage)
        before_threads = set(threading.enumerate())
        ns.recheck_listener()
        ns.recheck_listener()
        ns.shutdown()
        ns.shutdown()
        self.assertTrue(ns._shutting_down)
        # No lingering listener thread created by recheck_listener()
        leaked = [t for t in threading.enumerate() if t not in before_threads and t.name == "ailand-winrt-notif"]
        self.assertEqual(leaked, [])

    def test_audio_meter_com_balance(self) -> None:
        for hr, expect_uninit in ((0, True), (1, True), (0x80010106, False)):
            am = AudioMeterService()
            calls: list[int] = []
            fake_ole = mock.Mock()
            fake_ole.CoInitializeEx.return_value = hr
            fake_ole.CoUninitialize.side_effect = lambda _c=calls: _c.append(1)
            with mock.patch.object(ctypes.windll, "ole32", fake_ole):
                am._ensure_com()
                am.shutdown()
                am.shutdown()  # idempotent
            self.assertEqual(len(calls) == 1, expect_uninit)


if __name__ == "__main__":
    unittest.main()
