"""Pruebas unitarias de persistencia SQLite (StorageManager) y cifrado DPAPI."""

from __future__ import annotations

import os
import sqlite3
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from app.storage import StorageManager


class StoragePersistenceUnitTests(unittest.TestCase):
    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory()
        self.tmp = Path(self._td.name)

    def tearDown(self) -> None:
        self._td.cleanup()

    def test_pragmas_integrity_and_migration_from_user_version_0(self) -> None:
        db = self.tmp / "migrate.db"
        conn = sqlite3.connect(str(db))
        conn.executescript(
            """
            CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
            INSERT INTO settings(key, value) VALUES ('legacy_k', '"legacy_v"');
            PRAGMA user_version = 0;
            """
        )
        conn.commit()
        conn.close()

        st = StorageManager(db)
        try:
            jm = str(st._conn.execute("PRAGMA journal_mode;").fetchone()[0]).lower()
            busy = int(st._conn.execute("PRAGMA busy_timeout;").fetchone()[0])
            uver = int(st._conn.execute("PRAGMA user_version;").fetchone()[0])
            self.assertEqual(jm, "wal")
            self.assertGreaterEqual(busy, 5000)
            self.assertGreaterEqual(uver, 1)
            self.assertEqual(st.check_integrity(), (True, "ok"))
            self.assertEqual(st.get_setting("legacy_k"), "legacy_v")
            st.add_todo("Persistir", "alta")
        finally:
            st.close()

        # Reopen to verify persistence across sessions
        st2 = StorageManager(db)
        try:
            self.assertEqual(st2.get_setting("legacy_k"), "legacy_v")
            self.assertEqual([t["title"] for t in st2.list_todos("all")], ["Persistir"])
        finally:
            st2.close()

    def test_atomic_rollback_and_deferred_unlink(self) -> None:
        st = StorageManager(self.tmp / "atomic.db")
        try:
            st.replace_events_for_source(
                "ics",
                [
                    {"title": "A", "start_iso": "2026-12-22T10:00:00+00:00", "end_iso": "2026-12-22T11:00:00+00:00"},
                ],
            )
            with self.assertRaises(KeyError):
                st.replace_events_for_source("ics", [{"title": "Broken"}])
            self.assertEqual(len(st.list_events()), 1)

            img_path = self.tmp / "deferred.png"
            img_path.write_bytes(b"PNG")
            cid = st.upsert_clipboard_item("image", "h_def_1", image_path=str(img_path), width=8, height=8)
            with mock.patch("app.storage._safe_unlink_paths") as m_unlink:
                with self.assertRaises(RuntimeError):
                    with st._transaction():
                        raise RuntimeError("boom")
                self.assertEqual(m_unlink.call_count, 0)
                self.assertTrue(img_path.exists())
            st.delete_clipboard_item(cid)
            self.assertFalse(img_path.exists())
        finally:
            st.close()

    def test_clipboard_pruning_respects_pinned_and_like_escapes(self) -> None:
        st = StorageManager(self.tmp / "clip.db")
        try:
            st.set_clipboard_limits(max_texts=2, max_images=1)
            pin_tid = st.upsert_clipboard_item("text", "h_pin", content_text="Fijado")
            self.assertTrue(st.toggle_clipboard_pin(pin_tid))
            for i in range(5):
                st.upsert_clipboard_item("text", f"h_t_{i}", content_text=f"Nota {i}")
            texts = st.list_clipboard_items("text")
            self.assertTrue(any(r["content_text"] == "Fijado" for r in texts))
            unpinned = [r for r in texts if not r["pinned"]]
            self.assertLessEqual(len(unpinned), 2)

            img_pin = self.tmp / "img_pin.png"
            img_pin.write_bytes(b"P")
            pin_iid = st.upsert_clipboard_item("image", "h_ip", image_path=str(img_pin), width=1, height=1)
            self.assertTrue(st.toggle_clipboard_pin(pin_iid))
            for i in range(3):
                p = self.tmp / f"img_{i}.png"
                p.write_bytes(b"X")
                st.upsert_clipboard_item("image", f"h_i_{i}", image_path=str(p), width=1, height=1)
            imgs = st.list_clipboard_items("image")
            self.assertTrue(any(r["content_hash"] == "h_ip" for r in imgs))
            self.assertTrue(img_pin.exists())
            self.assertLessEqual(len([r for r in imgs if not r["pinned"]]), 1)

            # Literal LIKE escaping for %, _ and \
            st.set_clipboard_limits(max_texts=50, max_images=20)
            st.upsert_clipboard_item("text", "lk_1", content_text="100% ok")
            st.upsert_clipboard_item("text", "lk_2", content_text="1000 ok")
            st.upsert_clipboard_item("text", "lk_3", content_text="a_b")
            st.upsert_clipboard_item("text", "lk_4", content_text="axb")
            st.upsert_clipboard_item("text", "lk_5", content_text=r"c:\temp")
            self.assertEqual([r["content_text"] for r in st.list_clipboard_items(search="100%")], ["100% ok"])
            self.assertEqual([r["content_text"] for r in st.list_clipboard_items(search="a_b")], ["a_b"])
            self.assertEqual([r["content_text"] for r in st.list_clipboard_items(search=r"c:\temp")], [r"c:\temp"])
        finally:
            st.close()

    def test_close_idempotent_and_concurrent_access(self) -> None:
        st = StorageManager(self.tmp / "conc.db")
        errors: list[Exception] = []

        def _worker(idx: int) -> None:
            try:
                for j in range(15):
                    st.add_todo(f"T-{idx}-{j}", "media")
                    st.set_setting(f"s_{idx}", j)
                    st.list_todos("all")
            except Exception as exc:
                errors.append(exc)

        threads = [threading.Thread(target=_worker, args=(i,)) for i in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=10.0)
            self.assertFalse(t.is_alive())
        self.assertEqual(errors, [])
        self.assertEqual(st.todo_counts(), (0, 60))

        st.close()
        st.close()
        self.assertTrue(st.is_closed)
        with self.assertRaises(sqlite3.ProgrammingError):
            st.get_setting("s_0")

    @unittest.skipUnless(os.name == "nt", "DPAPI solo disponible en Windows")
    def test_dpapi_roundtrip_and_corrupt_handling(self) -> None:
        from app.crypto import dpapi_decrypt_b64, dpapi_encrypt_b64

        secret = "AIzaTest-Secret-Value-98765"
        enc = dpapi_encrypt_b64(secret)
        self.assertTrue(enc)
        self.assertNotIn(secret, enc)
        self.assertEqual(dpapi_decrypt_b64(enc), secret)
        self.assertEqual(dpapi_encrypt_b64(""), "")
        self.assertEqual(dpapi_decrypt_b64(""), "")
        self.assertEqual(dpapi_decrypt_b64("!!!not-base64!!!"), "")
        self.assertEqual(dpapi_decrypt_b64("YWJjZA=="), "")


if __name__ == "__main__":
    unittest.main()
