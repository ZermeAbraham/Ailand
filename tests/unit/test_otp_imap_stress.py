"""Pruebas de estrés, recuperación y privacidad para OTP e IMAP IDLE."""

from __future__ import annotations

import logging
import socket
import sys
import tempfile
import threading
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from app.crypto import dpapi_decrypt_b64, dpapi_encrypt_b64
from app.storage import StorageManager
from app.ui.controllers.otp_controller import OtpController
from modules.otp.imap_watcher import (
    ImapOtpWatcher,
    _extract_email_body,
    _parse_imap_message_age_seconds,
)
from modules.otp_reader import OtpReader
from tests._qt_helpers import ensure_qapp


def _make_msg_entry(uid: int, code: str | None, *, age_sec: int = 5, in_body: bool = False) -> tuple[bytes, bytes]:
    dt = datetime.now(timezone.utc) - timedelta(seconds=age_sec)
    imap_date = dt.strftime("%d-%b-%Y %H:%M:%S +0000").encode("ascii")
    if code and not in_body:
        hdr = f"Subject: Tu codigo de verificacion es {code}\r\nContent-Type: text/plain; charset=utf-8\r\n".encode("utf-8")
        body = b"Gracias."
    elif code and in_body:
        hdr = b"Subject: Verificacion de acceso\r\nContent-Type: text/plain; charset=utf-8\r\n"
        body = f"Usa el codigo temporal {code} para iniciar sesion.".encode("utf-8")
    else:
        hdr = b"Subject: Boletin semanal\r\nContent-Type: text/plain; charset=utf-8\r\n"
        body = b"Novedades y noticias sin codigos."
    head_meta = f'{uid} (INTERNALDATE "'.encode("ascii") + imap_date + b'" BODY[HEADER.FIELDS (...)])'
    return (head_meta, hdr), body


class _BurstFakeImapConn:
    def __init__(
        self,
        messages: dict[int, tuple[tuple[bytes, bytes], bytes]],
        *,
        fail_header_once: set[int] | None = None,
        fail_body_once: set[int] | None = None,
        fail_header_always: set[int] | None = None,
        drop_on_uid: int | None = None,
        uid_validity: str = "1001",
    ) -> None:
        self.messages = messages
        self.fail_header_once = set(fail_header_once or ())
        self.fail_body_once = set(fail_body_once or ())
        self.fail_header_always = set(fail_header_always or ())
        self.drop_on_uid = drop_on_uid
        self.dropped = False
        self.uid_validity = uid_validity
        self.search_calls = 0

    def response(self, key: str):
        if key == "UIDVALIDITY":
            return ("OK", [self.uid_validity.encode("ascii")])
        if key == "UIDNEXT":
            nxt = (max(self.messages) + 1) if self.messages else 1
            return ("OK", [str(nxt).encode("ascii")])
        return ("OK", [None])

    def uid(self, cmd: str, *args):
        if cmd == "SEARCH":
            self.search_calls += 1
            spec = str(args[1]) if len(args) > 1 else ""
            if spec == "ALL":
                all_u = sorted(self.messages.keys())
                return ("OK", [" ".join(str(u) for u in all_u).encode("ascii")])
            if spec.startswith("UID "):
                start = int(spec[4:].split(":", 1)[0])
                hits = sorted(u for u in self.messages if u >= start)
                return ("OK", [" ".join(str(u) for u in hits).encode("ascii")])
            return ("OK", [b""])

        if cmd == "FETCH":
            uid_int = int(args[0])
            spec = str(args[1])
            if self.drop_on_uid is not None and uid_int == self.drop_on_uid and not self.dropped:
                self.dropped = True
                raise EOFError("simulated mid-batch drop")
            if uid_int not in self.messages:
                return ("NO", [])
            (head_meta, hdr), body = self.messages[uid_int]
            if "HEADER.FIELDS" in spec:
                if uid_int in self.fail_header_always:
                    return ("NO", [])
                if uid_int in self.fail_header_once:
                    self.fail_header_once.discard(uid_int)
                    return ("NO", [])
                return ("OK", [(head_meta, hdr)])
            if "BODY.PEEK[TEXT]" in spec:
                if uid_int in self.fail_body_once:
                    self.fail_body_once.discard(uid_int)
                    return ("NO", [])
                return ("OK", [(f"{uid_int} (BODY[TEXT]<0> {{{len(body)}}}".encode("ascii"), body)])
        return ("NO", [])


class OtpImapStressUnitTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        ensure_qapp()

    def test_burst_batches_1_5_10_50_100_zero_uid_loss_zero_duplicates(self) -> None:
        for batch_size in (1, 5, 10, 50, 100):
            with self.subTest(batch_size=batch_size):
                messages = {}
                expected_codes: list[str] = []
                for idx in range(1, batch_size + 1):
                    code = f"{100000 + idx:06d}"
                    in_body = idx % 2 == 0
                    messages[idx] = _make_msg_entry(idx, code, in_body=in_body)
                    expected_codes.append(code)

                conn = _BurstFakeImapConn(messages)
                watcher = ImapOtpWatcher()
                received: list[tuple[str, str, str]] = []
                watcher.otp_email_arrived.connect(
                    lambda lbl, subj, body, _rec=received: _rec.append((lbl, subj, body))
                )
                try:
                    watcher._last_uid = 0
                    watcher._uid_validity = "1001"
                    processed = watcher._fetch_new_uids(conn, "imap.gmail.com")
                    self.assertEqual(processed, batch_size)
                    self.assertEqual(len(received), batch_size)
                    self.assertEqual(watcher._last_uid, batch_size)
                    # Segundo ciclo no debe duplicar ninguno
                    processed2 = watcher._fetch_new_uids(conn, "imap.gmail.com")
                    self.assertEqual(processed2, 0)
                    self.assertEqual(len(received), batch_size)
                finally:
                    watcher.stop()

    def test_partial_fetch_failures_hold_checkpoint_and_retry_without_duplicates(self) -> None:
        messages = {
            uid: _make_msg_entry(uid, f"{200000 + uid:06d}", in_body=True)
            for uid in range(1, 21)
        }
        conn = _BurstFakeImapConn(
            messages,
            fail_header_once={5},
            fail_body_once={12},
        )
        watcher = ImapOtpWatcher()
        received: list[str] = []
        watcher.otp_email_arrived.connect(lambda _l, s, b: received.append(f"{s}|{b}"))
        try:
            watcher._uid_validity = "1001"
            watcher._last_uid = 0
            watcher._fetch_new_uids(conn, "imap.gmail.com")
            # Checkpoint NO debe avanzar más allá del primer UID fallido (5)
            self.assertEqual(watcher._last_uid, 4)
            self.assertEqual(len(received), 18)  # 20 - 2 fallidos
            self.assertIn(5, watcher._failed_uid_retries)
            self.assertIn(12, watcher._failed_uid_retries)

            # Reintento: recupera UID 5 y 12 sin duplicar los otros 18
            watcher._fetch_new_uids(conn, "imap.gmail.com")
            self.assertEqual(watcher._last_uid, 20)
            self.assertEqual(len(received), 20)
            self.assertEqual(watcher._failed_uid_retries, {})
        finally:
            watcher.stop()

    def test_permanent_bad_uid_exhausts_retries_without_blocking_queue(self) -> None:
        messages = {
            1: _make_msg_entry(1, "300001"),
            2: _make_msg_entry(2, "300002"),
            3: _make_msg_entry(3, "300003"),
        }
        conn = _BurstFakeImapConn(messages, fail_header_always={2})
        watcher = ImapOtpWatcher()
        received: list[str] = []
        watcher.otp_email_arrived.connect(lambda _l, s, b: received.append(f"{s}|{b}"))
        try:
            watcher._uid_validity = "1001"
            watcher._last_uid = 0
            for _ in range(watcher._MAX_UID_RETRIES):
                watcher._fetch_new_uids(conn, "imap.gmail.com")
            self.assertEqual(watcher._last_uid, 3)
            self.assertEqual(len(received), 2)
            self.assertEqual(watcher._failed_uid_retries, {})
        finally:
            watcher.stop()

    def test_mid_batch_connection_drop_resumes_cleanly(self) -> None:
        messages = {
            uid: _make_msg_entry(uid, f"{400000 + uid:06d}")
            for uid in range(1, 51)
        }
        conn = _BurstFakeImapConn(messages, drop_on_uid=15)
        watcher = ImapOtpWatcher()
        received: list[str] = []
        watcher.otp_email_arrived.connect(lambda _l, s, b: received.append(f"{s}|{b}"))
        try:
            watcher._uid_validity = "1001"
            watcher._last_uid = 0
            with self.assertRaises(EOFError):
                watcher._fetch_new_uids(conn, "imap.gmail.com")
            self.assertEqual(watcher._last_uid, 14)
            self.assertEqual(len(received), 14)

            watcher._fetch_new_uids(conn, "imap.gmail.com")
            self.assertEqual(watcher._last_uid, 50)
            self.assertEqual(len(received), 50)
        finally:
            watcher.stop()

    def test_uidvalidity_change_resets_checkpoint(self) -> None:
        msgs_v1 = {10: _make_msg_entry(10, "500010"), 11: _make_msg_entry(11, "500011")}
        msgs_v2 = {1: _make_msg_entry(1, "600001"), 2: _make_msg_entry(2, "600002")}
        watcher = ImapOtpWatcher()
        received: list[str] = []
        watcher.otp_email_arrived.connect(lambda _l, s, _b: received.append(s))
        try:
            watcher._sync_mailbox_baseline(_BurstFakeImapConn(msgs_v1, uid_validity="111"), "imap.gmail.com")
            self.assertEqual(watcher._uid_validity, "111")
            self.assertEqual(watcher._last_uid, 11)
            self.assertEqual(len(received), 2)

            watcher._sync_mailbox_baseline(_BurstFakeImapConn(msgs_v2, uid_validity="222"), "imap.gmail.com")
            self.assertEqual(watcher._uid_validity, "222")
            self.assertEqual(watcher._last_uid, 2)
            self.assertEqual(len(received), 4)
        finally:
            watcher.stop()

    def test_idle_resume_fast_no_8s_hang_and_reconfigure_after_stop(self) -> None:
        server_sock, client_sock = socket.socketpair()
        try:
            class _FakeIdleConn:
                capabilities = (b"IMAP4REV1", b"IDLE")

                def __init__(self, sock: socket.socket) -> None:
                    self.sock = sock
                    self._tag_n = 0
                    self._buf = bytearray()

                def _new_tag(self) -> bytes:
                    self._tag_n += 1
                    return f"A{self._tag_n:03d}".encode("ascii")

                def send(self, data: bytes) -> None:
                    self.sock.sendall(data)

                def readline(self) -> bytes:
                    while b"\n" not in self._buf:
                        chunk = self.sock.recv(4096)
                        if not chunk:
                            return b""
                        self._buf.extend(chunk)
                    idx = self._buf.index(b"\n") + 1
                    out = bytes(self._buf[:idx])
                    del self._buf[:idx]
                    return out

            def _server() -> None:
                try:
                    req = server_sock.recv(1024)
                    if b"IDLE" in req:
                        server_sock.sendall(b"+ idling\r\n")
                        # Intencionalmente NO responder a DONE para comprobar que resume no espera 8s
                        time.sleep(2.0)
                except OSError:
                    pass

            srv = threading.Thread(target=_server, daemon=True)
            srv.start()

            watcher = ImapOtpWatcher()
            watcher._enabled = True
            watcher._host = "imap.gmail.com"
            watcher._email = "u@example.com"
            watcher._password = "pwd"
            watcher._config_gen = 1

            def _trigger_resume() -> None:
                time.sleep(0.15)
                watcher._force_reconnect = True
                watcher._signal_wake()

            threading.Thread(target=_trigger_resume, daemon=True).start()
            t0 = time.monotonic()
            outcome = watcher._idle_step(_FakeIdleConn(client_sock), 1)
            elapsed = time.monotonic() - t0
            self.assertEqual(outcome, "wake")
            self.assertLess(elapsed, 1.5, f"IDLE wake tardó demasiado ({elapsed:.2f}s)")

            # stop() + re-configure() debe recrear socketpair sin fallos
            watcher.stop()
            self.assertIsNone(watcher._wake_r)
            watcher.configure(False, "", "", "")
            self.assertIsNotNone(watcher._wake_r)
            watcher.stop()
        finally:
            server_sock.close()
            client_sock.close()

    def test_internaldate_utc_and_multi_html_long_body(self) -> None:
        ref = datetime(2026, 12, 23, 18, 0, 0, tzinfo=timezone.utc)
        for raw, expected_age in (
            (b'1 (INTERNALDATE "23-Dec-2026 17:59:00 +0000")', 60.0),
            (b'1 (INTERNALDATE "23-Dec-2026 11:59:00 -0600")', 60.0),
            (b'1 (INTERNALDATE "23-Dec-2026 23:29:00 +0530")', 60.0),
        ):
            age = _parse_imap_message_age_seconds(raw, "", now_utc=ref)
            self.assertIsNotNone(age)
            self.assertAlmostEqual(age, expected_age, places=1)

        import email

        filler = "x" * 5200
        raw_mail = (
            "Subject: Seguridad\r\n"
            "MIME-Version: 1.0\r\n"
            'Content-Type: multipart/mixed; boundary="b"\r\n\r\n'
            "--b\r\n"
            "Content-Type: text/html; charset=utf-8\r\n\r\n"
            f"<html><head><style>body{{color:red}}</style></head><body>{filler}</body></html>\r\n"
            "--b\r\n"
            "Content-Type: text/html; charset=utf-8\r\n\r\n"
            "<html><body><p>Tu código de verificación es <b>741852</b></p></body></html>\r\n"
            "--b--\r\n"
        ).encode("utf-8")
        body = _extract_email_body(email.message_from_bytes(raw_mail))
        self.assertIn("741852", body)

    def test_privacy_no_sqlite_no_logs_and_dpapi_failure_preserves_secret(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            db_path = Path(td) / "priv.db"
            st = StorageManager(db_path)
            reader = OtpReader()
            secret_otp = "864209"
            try:
                log_records: list[str] = []

                class _Capture(logging.Handler):
                    def emit(self, record: logging.LogRecord) -> None:
                        log_records.append(record.getMessage())

                handler = _Capture()
                logger = logging.getLogger("ailand.otp")
                logger.addHandler(handler)
                try:
                    reader.on_notification(
                        "imap_email",
                        "Gmail",
                        "Verificación",
                        f"Tu código de verificación es {secret_otp}",
                    )
                    # Verificar que no hubo pegado automático sin autorización explícita
                    self.assertFalse(reader._paste_in_progress)
                    # Verificar que no se guardó en SQLite
                    raw_db = db_path.read_bytes()
                    self.assertNotIn(secret_otp.encode("utf-8"), raw_db)
                    # Verificar que el código no aparece en logs
                    self.assertFalse(any(secret_otp in m for m in log_records))
                finally:
                    logger.removeHandler(handler)

                # Verificar que fallo DPAPI NO sobrescribe contraseña IMAP previa válida
                valid_blob = dpapi_encrypt_b64("valid-app-pass", description="Test")
                self.assertTrue(valid_blob)
                st.set_setting("otp_imap_password_dpapi", valid_blob)
                st.set_setting("otp_imap_enabled", True)

                from PySide6.QtCore import QObject

                class _FakeWin(QObject):
                    def __init__(self) -> None:
                        super().__init__()
                        self.storage = st
                        self.otp_reader = reader
                        self.notifications = mock.Mock(listener_enabled=True, access_status_label="Activo")
                        self._settings_window = None

                ctrl = OtpController(_FakeWin())
                with mock.patch("app.ui.controllers.otp_controller.dpapi_encrypt_b64", return_value=""):
                    saved = ctrl.configure_otp_imap(
                        {
                            "enabled": True,
                            "provider": "gmail",
                            "host": "imap.gmail.com",
                            "port": 993,
                            "email": "user@example.com",
                            "password": "new-password-fail",
                        }
                    )
                self.assertFalse(saved)
                kept = st.get_setting("otp_imap_password_dpapi", "")
                self.assertEqual(kept, valid_blob)
                self.assertEqual(dpapi_decrypt_b64(kept), "valid-app-pass")
            finally:
                reader.shutdown()
                st.close()


if __name__ == "__main__":
    unittest.main()
