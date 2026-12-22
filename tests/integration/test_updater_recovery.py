"""Pruebas de integración de recuperación del actualizador (descargas interrumpidas, SHA-256 y rollback PS1)."""

from __future__ import annotations

import hashlib
import io
import os
import subprocess
import sys
import tempfile
import unittest
import urllib.error
import zipfile
from pathlib import Path
from unittest import mock

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from app.services import updater_service as upd
from tests._qt_helpers import ensure_qapp


def _make_zip(builder) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        builder(zf)
    return buf.getvalue()


class _InterruptingDownloadResp:
    status = 200

    def __init__(self, url: str, chunks: list[bytes], exc: Exception | None = None, on_chunk=None) -> None:
        self._url = url
        self._chunks = list(chunks)
        self._exc = exc
        self._on_chunk = on_chunk
        total = sum(len(c) for c in chunks) + (1024 if exc is not None else 0)
        self.headers = {"Content-Length": str(total)}

    def geturl(self) -> str:
        return self._url

    def read(self, _n: int = -1) -> bytes:
        if self._chunks:
            chunk = self._chunks.pop(0)
            if self._on_chunk is not None:
                self._on_chunk()
            return chunk
        if self._exc is not None:
            raise self._exc
        return b""

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False


class UpdaterRecoveryIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        ensure_qapp()

    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory()
        self.tmp = Path(self._td.name)
        self.dl_url = f"https://github.com/{upd.GITHUB_REPO}/releases/download/v9.9.9/Ailand-Windows.zip"
        self.sha_url = f"{self.dl_url}.sha256"
        self.info = upd.UpdateInfo(
            version="9.9.9",
            tag_name="v9.9.9",
            release_notes="",
            asset_name="Ailand-Windows.zip",
            download_url=self.dl_url,
            sha256_url=self.sha_url,
        )

    def tearDown(self) -> None:
        self._td.cleanup()

    def test_interrupted_download_cleans_partial_and_emits_failed(self) -> None:
        dl_dir = self.tmp / "dl_int"
        dl_dir.mkdir()
        us = upd.UpdaterService()
        errs: list[str] = []
        us.download_failed.connect(errs.append)
        resp = _InterruptingDownloadResp(
            self.dl_url,
            [b"chunk1", b"chunk2"],
            exc=urllib.error.URLError("connection dropped"),
        )
        try:
            with (
                mock.patch.object(upd, "UPDATES_DIR", dl_dir),
                mock.patch.object(upd.urllib.request, "urlopen", return_value=resp),
            ):
                us._download_worker(self.info)
            self.assertEqual(list(dl_dir.glob(".partial_*")), [])
            self.assertFalse((dl_dir / "update_9.9.9_Ailand-Windows.zip").exists())
            self.assertEqual(len(errs), 1)
        finally:
            us.shutdown()

    def test_shutdown_mid_download_cleans_partial_and_stays_silent(self) -> None:
        dl_dir = self.tmp / "dl_stop"
        dl_dir.mkdir()
        us = upd.UpdaterService()
        errs: list[str] = []
        ready: list[str] = []
        us.download_failed.connect(errs.append)
        us.download_ready.connect(ready.append)

        resp = _InterruptingDownloadResp(
            self.dl_url,
            [b"chunk1", b"chunk2", b"chunk3"],
            on_chunk=us.shutdown,
        )
        with (
            mock.patch.object(upd, "UPDATES_DIR", dl_dir),
            mock.patch.object(upd.urllib.request, "urlopen", return_value=resp),
        ):
            us._download_worker(self.info)
        self.assertEqual(list(dl_dir.glob(".partial_*")), [])
        self.assertFalse((dl_dir / "update_9.9.9_Ailand-Windows.zip").exists())
        self.assertEqual(errs, [])
        self.assertEqual(ready, [])

    def test_sha256_mismatch_fail_closed_removes_file(self) -> None:
        dl_dir = self.tmp / "dl_sha"
        dl_dir.mkdir()
        us = upd.UpdaterService()
        errs: list[str] = []
        ready: list[str] = []
        us.download_failed.connect(errs.append)
        us.download_ready.connect(ready.append)
        payload = _make_zip(lambda zf: zf.writestr("Ailand.exe", b"MZ"))
        wrong_sha = f"{'a' * 64}  Ailand-Windows.zip\n".encode("utf-8")
        resp = _InterruptingDownloadResp(self.dl_url, [payload])
        try:
            with (
                mock.patch.object(upd, "UPDATES_DIR", dl_dir),
                mock.patch.object(upd.urllib.request, "urlopen", return_value=resp),
                mock.patch.object(upd, "http_get_bytes", return_value=(200, wrong_sha)),
            ):
                us._download_worker(self.info)
            self.assertEqual(list(dl_dir.glob(".partial_*")), [])
            self.assertFalse((dl_dir / "update_9.9.9_Ailand-Windows.zip").exists())
            self.assertEqual(ready, [])
            self.assertEqual(len(errs), 1)
            # Confirm real SHA differs from fake
            self.assertNotEqual(hashlib.sha256(payload).hexdigest(), "a" * 64)
        finally:
            us.shutdown()

    @unittest.skipUnless(os.name == "nt", "Scripts PowerShell solo en Windows")
    def test_ps1_zip_update_success_and_rollback(self) -> None:
        app_ok = self.tmp / "zip_ok_app"
        app_ok.mkdir()
        (app_ok / "Ailand.exe").write_bytes(b"OLD")
        upd_ok = self.tmp / "zip_ok_upd"
        upd_ok.mkdir()
        good_zip = upd_ok / "ok.zip"
        good_zip.write_bytes(_make_zip(lambda zf: zf.writestr("Ailand.exe", b"NEW")))
        ps_ok = upd_ok / "run.ps1"
        ps_ok.write_text(
            upd._build_zip_update_ps_script(999999999, good_zip, app_ok / "Ailand.exe", upd_ok, relaunch=False),
            encoding="utf-8-sig",
        )
        r_ok = subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(ps_ok)],
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(r_ok.returncode, 0, r_ok.stderr + r_ok.stdout)
        self.assertEqual((app_ok / "Ailand.exe").read_bytes(), b"NEW")

        app_rb = self.tmp / "zip_rb_app"
        app_rb.mkdir()
        (app_rb / "Ailand.exe").write_bytes(b"GOOD_PREV")
        upd_rb = self.tmp / "zip_rb_upd"
        upd_rb.mkdir()
        bad_zip = upd_rb / "bad.zip"
        bad_zip.write_bytes(b"corrupt")
        ps_rb = upd_rb / "run.ps1"
        ps_rb.write_text(
            upd._build_zip_update_ps_script(999999999, bad_zip, app_rb / "Ailand.exe", upd_rb, relaunch=False),
            encoding="utf-8-sig",
        )
        r_rb = subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(ps_rb)],
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertNotEqual(
            r_rb.returncode,
            0,
            f"stdout={r_rb.stdout!r} stderr={r_rb.stderr!r}",
        )
        self.assertEqual((app_rb / "Ailand.exe").read_bytes(), b"GOOD_PREV")
        self.assertTrue((upd_rb / "update_error.log").exists())
        self.assertFalse((upd_rb / "stage_unzip").exists())

    @unittest.skipUnless(os.name == "nt", "Scripts PowerShell solo en Windows")
    def test_ps1_exe_update_success_and_missing_source_rollback(self) -> None:
        app_ok = self.tmp / "exe_ok_app"
        app_ok.mkdir()
        (app_ok / "Ailand.exe").write_bytes(b"OLD_EXE")
        upd_ok = self.tmp / "exe_ok_upd"
        upd_ok.mkdir()
        src_ok = upd_ok / "new.exe"
        src_ok.write_bytes(b"NEW_EXE")
        ps_ok = upd_ok / "run.ps1"
        ps_ok.write_text(
            upd._build_exe_update_ps_script(999999999, src_ok, app_ok / "Ailand.exe", upd_ok, relaunch=False),
            encoding="utf-8-sig",
        )
        r_ok = subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(ps_ok)],
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(r_ok.returncode, 0, r_ok.stderr + r_ok.stdout)
        self.assertEqual((app_ok / "Ailand.exe").read_bytes(), b"NEW_EXE")

        app_rb = self.tmp / "exe_rb_app"
        app_rb.mkdir()
        (app_rb / "Ailand.exe").write_bytes(b"KEEP_EXE")
        upd_rb = self.tmp / "exe_rb_upd"
        upd_rb.mkdir()
        missing_src = upd_rb / "missing.exe"
        ps_rb = upd_rb / "run.ps1"
        ps_rb.write_text(
            upd._build_exe_update_ps_script(999999999, missing_src, app_rb / "Ailand.exe", upd_rb, relaunch=False),
            encoding="utf-8-sig",
        )
        r_rb = subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(ps_rb)],
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertNotEqual(r_rb.returncode, 0)
        self.assertEqual((app_rb / "Ailand.exe").read_bytes(), b"KEEP_EXE")


if __name__ == "__main__":
    unittest.main()
