"""Pruebas unitarias de endurecimiento de seguridad (DPAPI estricto, OAuth Discord, cierre seguro y ZIP)."""

from __future__ import annotations

import io
import os
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from app.crypto import DpapiError, dpapi_decrypt_result, dpapi_encrypt_b64, dpapi_encrypt_strict
from app.services import archive_utils, discord_ipc, discord_oauth
from app.services.discord_service import DiscordService
from app.services.gemini_service import GeminiService
from app.storage import StorageManager
from tests._qt_helpers import ensure_qapp


def _make_zip(path: Path, builder) -> Path:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        builder(zf)
    path.write_bytes(buf.getvalue())
    return path


class SecurityHardeningUnitTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        ensure_qapp()

    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory()
        self.tmp = Path(self._td.name)

    def tearDown(self) -> None:
        self._td.cleanup()

    @unittest.skipUnless(os.name == "nt", "DPAPI solo en Windows")
    def test_dpapi_strict_and_decrypt_result(self) -> None:
        self.assertEqual(dpapi_encrypt_strict(""), "")
        empty_res = dpapi_decrypt_result("")
        self.assertTrue(empty_res.ok)
        self.assertEqual(empty_res.value, "")

        bad_b64 = dpapi_decrypt_result("!!!not-valid-base64!!!")
        self.assertFalse(bad_b64.ok)
        self.assertEqual(bad_b64.error, "invalid_base64")

        bad_blob = dpapi_decrypt_result("YWJjZA==")
        self.assertFalse(bad_blob.ok)
        self.assertTrue(bad_blob.error.startswith("winerr="))

        with mock.patch("app.crypto._crypt32.CryptProtectData", return_value=0):
            with self.assertRaises(DpapiError):
                dpapi_encrypt_strict("secret-value")
            self.assertEqual(dpapi_encrypt_b64("secret-value"), "")

    @unittest.skipUnless(os.name == "nt", "DPAPI solo en Windows")
    def test_dpapi_failure_never_overwrites_discord_or_gemini_secrets(self) -> None:
        st = StorageManager(self.tmp / "sec.db")
        ds = DiscordService(st)
        gs = GeminiService(st)
        try:
            valid_secret = dpapi_encrypt_b64("existing-discord-secret")
            valid_acc = dpapi_encrypt_b64("existing-access-token")
            valid_ref = dpapi_encrypt_b64("existing-refresh-token")
            valid_gem = dpapi_encrypt_b64("existing-gemini-key")
            st.set_setting("discord_client_secret_dpapi", valid_secret)
            st.set_setting("discord_access_token_dpapi", valid_acc)
            st.set_setting("discord_refresh_token_dpapi", valid_ref)
            st.set_setting("gemini_api_key_dpapi", valid_gem)

            with (
                mock.patch("app.services.discord_service.dpapi_encrypt_b64", return_value=""),
                mock.patch("app.services.gemini_service.dpapi_encrypt_b64", return_value=""),
            ):
                ds.save_config(client_secret="new-secret-fails")
                ds._save_tokens("new-access-fails", "new-refresh-fails")
                self.assertFalse(gs.set_api_key("new-gemini-key-fails"))

            self.assertEqual(st.get_setting("discord_client_secret_dpapi"), valid_secret)
            self.assertEqual(st.get_setting("discord_access_token_dpapi"), valid_acc)
            self.assertEqual(st.get_setting("discord_refresh_token_dpapi"), valid_ref)
            self.assertEqual(st.get_setting("gemini_api_key_dpapi"), valid_gem)
        finally:
            gs.shutdown()
            ds.shutdown()
            st.close()

    def test_discord_oauth_url_validation_and_no_redirect_leak(self) -> None:
        self.assertTrue(discord_oauth._is_discord_token_url("https://discord.com/api/oauth2/token"))
        for bad in (
            "http://discord.com/api/oauth2/token",
            "https://evil.example/api/oauth2/token",
            "https://discord.com/other/endpoint",
            "https://discord.com.evil.example/api/oauth2/token",
        ):
            self.assertFalse(discord_oauth._is_discord_token_url(bad))

        class _RedirectedResp:
            status = 200
            headers = {}

            def geturl(self):
                return "https://attacker.example/steal"

            def read(self, _n=-1):
                return b'{"access_token":"stolen"}'

            def close(self):
                pass

            def __enter__(self):
                return self

            def __exit__(self, *_a):
                return False

        with mock.patch.object(discord_oauth.urllib.request, "urlopen", return_value=_RedirectedResp()):
            with self.assertRaises(RuntimeError):
                discord_oauth._exchange_oauth_token("cid", "csecret", code="abc")

    def test_close_discord_cleanly_no_unauthorized_force_kill(self) -> None:
        with (
            mock.patch("app.services.discord_ipc._find_discord_pids", return_value=[5555]),
            mock.patch.object(discord_ipc._user32, "EnumWindows", return_value=True),
            mock.patch.object(discord_ipc._kernel32, "OpenProcess") as m_open,
            mock.patch.object(discord_ipc._kernel32, "TerminateProcess") as m_term,
        ):
            closed = discord_ipc.close_discord_cleanly(allow_force_kill=False, graceful_timeout_sec=0.05)
            self.assertFalse(closed)
            m_open.assert_not_called()
            m_term.assert_not_called()

        fake_handle = 1234
        with (
            mock.patch("app.services.discord_ipc._find_discord_pids", return_value=[5555]),
            mock.patch.object(discord_ipc._user32, "EnumWindows", return_value=True),
            mock.patch.object(discord_ipc._kernel32, "OpenProcess", return_value=fake_handle),
            mock.patch.object(discord_ipc._kernel32, "TerminateProcess", return_value=1) as m_term,
            mock.patch.object(discord_ipc._kernel32, "CloseHandle"),
        ):
            closed = discord_ipc.close_discord_cleanly(allow_force_kill=True, graceful_timeout_sec=0.05)
            self.assertTrue(closed)
            m_term.assert_called_once()

    def test_archive_utils_hardening_rejects_malicious_zips(self) -> None:
        def _symlink(zf: zipfile.ZipFile) -> None:
            zi = zipfile.ZipInfo("evil_link")
            zi.create_system = 3
            zi.external_attr = 0o120777 << 16
            zf.writestr(zi, "target")

        def _encrypted_zip(path: Path) -> Path:
            _make_zip(path, lambda zf: zf.writestr("secret.txt", b"data"))
            raw = bytearray(path.read_bytes())
            cd = raw.find(b"PK\x01\x02")
            raw[cd + 8] |= 0x01
            path.write_bytes(bytes(raw))
            return path

        cases = [
            ("traversal", _make_zip(self.tmp / "t.zip", lambda zf: zf.writestr("../bad.txt", b"x"))),
            ("reserved_con", _make_zip(self.tmp / "c.zip", lambda zf: zf.writestr("CON.txt", b"x"))),
            ("reserved_nul", _make_zip(self.tmp / "n.zip", lambda zf: zf.writestr("NUL", b"x"))),
            ("abs_win", _make_zip(self.tmp / "a.zip", lambda zf: zf.writestr("C:\\bad.txt", b"x"))),
            ("symlink", _make_zip(self.tmp / "s.zip", _symlink)),
            ("encrypted", _encrypted_zip(self.tmp / "e.zip")),
            ("zip_bomb", _make_zip(self.tmp / "b.zip", lambda zf: zf.writestr("big.bin", b"0" * (2 * 1024 * 1024)))),
        ]
        for label, zp in cases:
            with self.subTest(case=label):
                self.assertIsNone(archive_utils.extract_zip_safely(zp))

        if os.name == "nt":
            target = self.tmp / "j_target"
            target.mkdir()
            j_dir = self.tmp / "j_origin"
            r = subprocess.run(
                ["cmd.exe", "/c", "mklink", "/J", str(j_dir), str(target)],
                capture_output=True,
                text=True,
                timeout=10,
            )
            if r.returncode == 0:
                try:
                    ok_zip = _make_zip(self.tmp / "ok_in_real.zip", lambda zf: zf.writestr("hello.txt", b"hi"))
                    self.assertIsNone(archive_utils.extract_zip_safely(j_dir / ok_zip.name))
                finally:
                    subprocess.run(["cmd.exe", "/c", "rmdir", str(j_dir)], capture_output=True, timeout=10)

        good_zip = _make_zip(self.tmp / "good.zip", lambda zf: zf.writestr("ok.txt", b"hello"))
        out = archive_utils.extract_zip_safely(good_zip)
        self.assertIsNotNone(out)
        self.assertEqual((out / "ok.txt").read_bytes(), b"hello")


if __name__ == "__main__":
    unittest.main()
