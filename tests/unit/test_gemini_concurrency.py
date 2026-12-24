"""Pruebas unitarias de concurrencia, aislamiento Quick Ask y cancelación selectiva en GeminiService."""

from __future__ import annotations

import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from app.http_client import HttpClientError
from app.services.gemini_service import GeminiService
from app.storage import StorageManager
from tests._qt_helpers import ensure_qapp


def _wait_event(ev: threading.Event, timeout_sec: float = 5.0) -> bool:
    app = ensure_qapp()
    deadline = time.monotonic() + timeout_sec
    while not ev.is_set() and time.monotonic() < deadline:
        app.processEvents()
        time.sleep(0.01)
    app.processEvents()
    return ev.is_set()


class GeminiConcurrencyUnitTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        ensure_qapp()

    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory()
        self.tmp = Path(self._td.name)
        self.storage = StorageManager(self.tmp / "gem.db")
        self.gs = GeminiService(self.storage)
        self.gs.set_api_key("fake-test-api-key")

    def tearDown(self) -> None:
        self.gs.shutdown()
        self.storage.close()
        self._td.cleanup()

    def test_quick_ask_is_isolated_from_main_chat_and_sqlite(self) -> None:
        def _fake_sse(url, payload, **_kwargs):
            txt = payload["contents"][-1]["parts"][-1]["text"]
            yield {"candidates": [{"content": {"parts": [{"text": f"Resp:{txt}"}]}}]}

        done_quick = threading.Event()
        done_main = threading.Event()
        quick_replies: list[str] = []
        main_replies: list[str] = []
        self.gs.quick_response_ready.connect(lambda r, _m: (quick_replies.append(r), done_quick.set()))
        self.gs.response_ready.connect(lambda r, _m: (main_replies.append(r), done_main.set()))

        with mock.patch("app.services.gemini_service.http_post_sse", side_effect=_fake_sse):
            rq = self.gs.ask_quick("pregunta rapida")
            rm = self.gs.ask("pregunta principal")
            self.assertGreater(rq, 0)
            self.assertGreater(rm, 0)
            self.assertNotEqual(rq, rm)
            self.assertTrue(_wait_event(done_quick, 5.0))
            self.assertTrue(_wait_event(done_main, 5.0))

        self.assertEqual(len(self.gs.quick_history), 2)
        self.assertEqual(self.gs.quick_history[0]["text"], "pregunta rapida")
        # El chat principal y SQLite NO deben contener la consulta rápida.
        main_texts = [m["text"] for m in self.gs.history]
        self.assertIn("pregunta principal", main_texts)
        self.assertNotIn("pregunta rapida", main_texts)
        db_texts = [r["text"] for r in self.storage.list_gemini_messages(limit=20)]
        self.assertEqual(db_texts, ["pregunta principal", "Resp:pregunta principal"])

    def test_main_chat_fifo_serialization_preserves_order(self) -> None:
        order: list[str] = []
        done = threading.Event()
        self.gs.response_ready.connect(lambda r, _m: (order.append(r), done.set() if len(order) == 3 else None))

        def _fake_sse(url, payload, **_kwargs):
            txt = payload["contents"][-1]["parts"][-1]["text"]
            if txt == "uno":
                time.sleep(0.08)
            yield {"candidates": [{"content": {"parts": [{"text": f"R-{txt}"}]}}]}

        with mock.patch("app.services.gemini_service.http_post_sse", side_effect=_fake_sse):
            self.gs.ask("uno")
            self.gs.ask("dos")
            self.gs.ask("tres")
            self.assertTrue(_wait_event(done, 5.0))

        self.assertEqual(order, ["R-uno", "R-dos", "R-tres"])
        db_rows = self.storage.list_gemini_messages(limit=20)
        self.assertEqual(
            [r["text"] for r in db_rows],
            ["uno", "R-uno", "dos", "R-dos", "tres", "R-tres"],
        )

    def test_failed_request_rolls_back_only_its_own_turn(self) -> None:
        self.gs.history.append({"role": "user", "text": "prev-u", "_req_id": "10"})
        self.gs.history.append({"role": "user", "text": "other-u", "_req_id": "20"})
        self.gs._rollback_failed_user_turn(10, "prev-u", quick_mode=False)
        self.assertEqual([h["text"] for h in self.gs.history], ["other-u"])

        # Integración: fallo HTTP en turno 2 no borra turno 1 ya guardado
        done_err = threading.Event()
        done_ok = threading.Event()
        self.gs.response_ready.connect(lambda _r, _m: done_ok.set())
        self.gs.error_occurred.connect(lambda _e: done_err.set())

        def _fake_sse(url, payload, **_kwargs):
            txt = payload["contents"][-1]["parts"][-1]["text"]
            if txt == "fail-turn":
                raise HttpClientError(500, "boom")
            yield {"candidates": [{"content": {"parts": [{"text": "OK-1"}]}}]}

        with mock.patch("app.services.gemini_service.http_post_sse", side_effect=_fake_sse):
            self.gs.ask("ok-turn")
            self.assertTrue(_wait_event(done_ok, 5.0))
            self.gs.ask("fail-turn")
            self.assertTrue(_wait_event(done_err, 5.0))

        db_rows = self.storage.list_gemini_messages(limit=20)
        self.assertEqual([r["text"] for r in db_rows], ["ok-turn", "OK-1"])

    def test_cancel_single_request_leaves_other_running(self) -> None:
        started_q = threading.Event()
        started_m = threading.Event()
        done_m = threading.Event()
        main_replies: list[str] = []
        quick_replies: list[str] = []
        self.gs.response_ready.connect(lambda r, _m: (main_replies.append(r), done_m.set()))
        self.gs.quick_response_ready.connect(lambda r, _m: quick_replies.append(r))

        def _fake_sse(url, payload, should_stop=None, **_kwargs):
            txt = payload["contents"][-1]["parts"][-1]["text"]
            if txt == "quick-cancel":
                started_q.set()
                for _ in range(20):
                    if should_stop is not None and should_stop():
                        return
                    time.sleep(0.02)
                yield {"candidates": [{"content": {"parts": [{"text": "SHOULD_NOT_FINISH"}]}}]}
            else:
                started_m.set()
                time.sleep(0.12)
                yield {"candidates": [{"content": {"parts": [{"text": "MAIN_OK"}]}}]}

        with mock.patch("app.services.gemini_service.http_post_sse", side_effect=_fake_sse):
            req_q = self.gs.ask_quick("quick-cancel")
            req_m = self.gs.ask("main-keep")
            self.assertTrue(started_q.wait(3.0))
            self.assertTrue(started_m.wait(3.0))
            self.assertTrue(self.gs.cancel_request(req_q))
            self.assertTrue(_wait_event(done_m, 5.0))
            # Dar tiempo a que el hilo cancelado salga limpio
            time.sleep(0.1)
            ensure_qapp().processEvents()

        self.assertEqual(quick_replies, [])
        self.assertEqual(main_replies, ["MAIN_OK"])
        self.assertGreater(req_m, 0)


if __name__ == "__main__":
    unittest.main()
