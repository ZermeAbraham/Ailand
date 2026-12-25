"""Pruebas de integración de recuperación del actualizador (descargas interrumpidas, SHA-256 y rollback PS1)."""

from __future__ import annotations

import ctypes
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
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
        last_exc: Exception | None = None
        for _ in range(15):
            try:
                self._td.cleanup()
                return
            except PermissionError as exc:
                last_exc = exc
                time.sleep(0.2)
        if last_exc is not None:
            raise last_exc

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

    @unittest.skipUnless(os.name == "nt", "Scripts PowerShell solo en Windows")
    def test_zip_update_removes_obsolete_files_and_preserves_user_data(self) -> None:
        app_dir = self.tmp / "clean_upd_app"
        int_dir = app_dir / "_internal"
        int_dir.mkdir(parents=True)
        (app_dir / "Ailand.exe").write_bytes(b"OLD_EXE")
        (int_dir / "keep.dll").write_bytes(b"old_keep")
        (int_dir / "old_obsolete.dll").write_bytes(b"obsolete")
        (app_dir / "old_extra.txt").write_text("tracked_old", encoding="utf-8")
        (app_dir / "my_portable_notes.txt").write_text("USER_DATA_KEEP", encoding="utf-8")
        (app_dir / upd.INSTALLED_MANIFEST_FILENAME).write_text(
            json.dumps(
                {
                    "version": "4.6.3",
                    "files": [
                        "Ailand.exe",
                        "old_extra.txt",
                        "_internal/keep.dll",
                        "_internal/old_obsolete.dll",
                    ],
                }
            ),
            encoding="utf-8",
        )

        upd_dir = self.tmp / "clean_upd_dir"
        upd_dir.mkdir()
        zip_path = upd_dir / "update.zip"
        zip_path.write_bytes(
            _make_zip(
                lambda zf: (
                    zf.writestr("Ailand.exe", b"NEW_EXE"),
                    zf.writestr("_internal/keep.dll", b"new_keep"),
                    zf.writestr("_internal/new.dll", b"new_dll"),
                )
            )
        )
        ps_path = upd_dir / "run_clean.ps1"
        ps_path.write_text(
            upd._build_zip_update_ps_script(
                999999999,
                zip_path,
                app_dir / "Ailand.exe",
                upd_dir,
                relaunch=False,
                target_version="4.6.9",
                previous_version="4.6.3",
            ),
            encoding="utf-8-sig",
        )
        r = subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(ps_path)],
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        self.assertEqual((app_dir / "Ailand.exe").read_bytes(), b"NEW_EXE")
        self.assertEqual((int_dir / "keep.dll").read_bytes(), b"new_keep")
        self.assertEqual((int_dir / "new.dll").read_bytes(), b"new_dll")
        self.assertFalse((int_dir / "old_obsolete.dll").exists())
        self.assertFalse((app_dir / "old_extra.txt").exists())
        self.assertEqual((app_dir / "my_portable_notes.txt").read_text(encoding="utf-8"), "USER_DATA_KEEP")

    @unittest.skipUnless(os.name == "nt", "Supervisión de proceso solo en Windows")
    def test_supervised_startup_healthy_handshake_cleans_backup(self) -> None:
        cmd_exe = Path(os.environ.get("COMSPEC", r"C:\Windows\System32\cmd.exe"))
        app_dir = self.tmp / "sup_ok_app"
        int_dir = app_dir / "_internal"
        int_dir.mkdir(parents=True)
        shutil.copy2(cmd_exe, app_dir / "Ailand.exe")
        (int_dir / "old.dll").write_bytes(b"old")

        upd_dir = self.tmp / "sup_ok_upd"
        upd_dir.mkdir()
        new_zip = upd_dir / "ok_sup.zip"
        new_zip.write_bytes(
            _make_zip(
                lambda zf: (
                    zf.write(cmd_exe, "Ailand.exe"),
                    zf.writestr("_internal/new.dll", b"new_ok"),
                )
            )
        )
        update_id = "supok001"
        health_file = upd_dir / upd.UPDATE_HEALTH_FILENAME
        health_json = json.dumps({"update_id": update_id, "stage": "app_healthy", "version": "4.6.9"})
        helper_ps = upd_dir / "emit_health.ps1"
        helper_ps.write_text(
            f"[System.IO.File]::WriteAllText('{upd._ps_q(health_file)}', '{upd._ps_q(health_json)}', (New-Object System.Text.UTF8Encoding($false)))\n"
            "Start-Sleep -Milliseconds 600\n",
            encoding="utf-8-sig",
        )
        relaunch_args = [
            "/c",
            f'powershell.exe -NoProfile -ExecutionPolicy Bypass -File "{helper_ps}"',
        ]
        ps_path = upd_dir / "run_sup_ok.ps1"
        ps_path.write_text(
            upd._build_zip_update_ps_script(
                999999999,
                new_zip,
                app_dir / "Ailand.exe",
                upd_dir,
                relaunch=True,
                supervise_startup=True,
                health_timeout_sec=12,
                expected_sha256=upd._compute_file_sha256(new_zip),
                target_version="4.6.9",
                previous_version="4.6.3",
                update_id=update_id,
                relaunch_args=relaunch_args,
            ),
            encoding="utf-8-sig",
        )
        r = subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(ps_path)],
            capture_output=True,
            text=True,
            timeout=30,
        )
        err_log_path = upd_dir / "update_error.log"
        err_detail = err_log_path.read_text(encoding="utf-8-sig", errors="replace") if err_log_path.exists() else ""
        state_dbg = upd.read_update_state(upd_dir)
        self.assertEqual(
            r.returncode,
            0,
            f"stdout={r.stdout!r} stderr={r.stderr!r} err_log={err_detail!r} state={state_dbg!r}",
        )
        self.assertTrue((int_dir / "new.dll").exists())
        self.assertFalse((upd_dir / "backup_prev").exists())
        self.assertFalse((upd_dir / upd.UPDATE_STATE_FILENAME).exists())
        self.assertFalse((upd_dir / upd.UPDATE_LOCK_FILENAME).exists())

    @unittest.skipUnless(os.name == "nt", "Supervisión de proceso solo en Windows")
    def test_supervised_startup_crash_triggers_automatic_rollback(self) -> None:
        cmd_exe = Path(os.environ.get("COMSPEC", r"C:\Windows\System32\cmd.exe"))
        hostname_exe = Path(r"C:\Windows\System32\hostname.exe")
        old_pe = hostname_exe if hostname_exe.is_file() else cmd_exe

        app_dir = self.tmp / "sup_rb_app"
        int_dir = app_dir / "_internal"
        int_dir.mkdir(parents=True)
        shutil.copy2(old_pe, app_dir / "Ailand.exe")
        (int_dir / "old_good.dll").write_bytes(b"OLD_GOOD_DLL")

        upd_dir = self.tmp / "sup_rb_upd"
        upd_dir.mkdir()
        crash_zip = upd_dir / "crash.zip"
        crash_zip.write_bytes(
            _make_zip(
                lambda zf: (
                    zf.write(cmd_exe, "Ailand.exe"),
                    zf.writestr("_internal/broken_new.dll", b"BAD_NEW"),
                )
            )
        )
        ps_path = upd_dir / "run_sup_rb.ps1"
        ps_path.write_text(
            upd._build_zip_update_ps_script(
                999999999,
                crash_zip,
                app_dir / "Ailand.exe",
                upd_dir,
                relaunch=True,
                supervise_startup=True,
                health_timeout_sec=8,
                expected_sha256=upd._compute_file_sha256(crash_zip),
                target_version="4.6.9",
                previous_version="4.6.3",
                update_id="suprb001",
                relaunch_args=["/c", "exit /b 1"],
            ),
            encoding="utf-8-sig",
        )
        r = subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(ps_path)],
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual((int_dir / "old_good.dll").read_bytes(), b"OLD_GOOD_DLL")
        self.assertFalse((int_dir / "broken_new.dll").exists())
        self.assertEqual((app_dir / "Ailand.exe").read_bytes(), old_pe.read_bytes())
        state = upd.read_update_state(upd_dir)
        self.assertIsNotNone(state)
        err_log_path = upd_dir / "update_error.log"
        err_detail = err_log_path.read_text(encoding="utf-8-sig", errors="replace") if err_log_path.exists() else ""
        self.assertEqual(
            state.get("phase"),
            "rolled_back",
            f"state={state!r} err_log={err_detail!r} stdout={r.stdout!r} stderr={r.stderr!r}",
        )
        self.assertTrue(err_log_path.exists())

    @unittest.skipUnless(os.name == "nt", "Scripts PowerShell solo en Windows")
    def test_ps1_sha256_works_with_polluted_psmodulepath(self) -> None:
        app_dir = self.tmp / "psmod_app"
        int_dir = app_dir / "_internal"
        int_dir.mkdir(parents=True)
        (app_dir / "Ailand.exe").write_bytes(b"MZ" + b"OLD")
        (int_dir / "keep.dll").write_bytes(b"old")

        upd_dir = self.tmp / "psmod_upd"
        upd_dir.mkdir()
        zip_path = upd_dir / "upd.zip"
        zip_path.write_bytes(
            _make_zip(
                lambda zf: (
                    zf.writestr("Ailand.exe", b"MZ" + b"NEW"),
                    zf.writestr("_internal/keep.dll", b"new"),
                )
            )
        )
        ps_path = upd_dir / "run_psmod.ps1"
        ps_path.write_text(
            upd._build_zip_update_ps_script(
                999999999,
                zip_path,
                app_dir / "Ailand.exe",
                upd_dir,
                relaunch=False,
                expected_sha256=upd._compute_file_sha256(zip_path),
                target_version="4.7.0",
                previous_version="4.6.9",
            ),
            encoding="utf-8-sig",
        )
        polluted_env = dict(os.environ)
        polluted_env["PSModulePath"] = str(self.tmp / "nonexistent_ps7_modules")
        r = subprocess.run(
            ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(ps_path)],
            capture_output=True,
            text=True,
            timeout=30,
            env=polluted_env,
        )
        err_log_path = upd_dir / "update_error.log"
        err_detail = err_log_path.read_text(encoding="utf-8-sig", errors="replace") if err_log_path.exists() else ""
        self.assertEqual(r.returncode, 0, f"stdout={r.stdout!r} stderr={r.stderr!r} err_log={err_detail!r}")
        self.assertEqual((app_dir / "Ailand.exe").read_bytes(), b"MZ" + b"NEW")
        self.assertEqual((int_dir / "keep.dll").read_bytes(), b"new")
        # _clean_win_ps_env debe retirar PSModulePath sin importar mayúsculas/minúsculas
        with mock.patch.dict(os.environ, {"PSModulePath": "C:\\pwsh\\Modules"}, clear=False):
            cleaned = upd._clean_win_ps_env()
            self.assertFalse(any(k.lower() == "psmodulepath" for k in cleaned))

    @unittest.skipUnless(os.name == "nt", "Lock Win32 solo en Windows")
    def test_copy_error_triggers_rollback(self) -> None:
        app_dir = self.tmp / "lock_err_app"
        int_dir = app_dir / "_internal"
        int_dir.mkdir(parents=True)
        (app_dir / "Ailand.exe").write_bytes(b"PREV_EXE")
        locked_dll = int_dir / "locked.dll"
        locked_dll.write_bytes(b"PREV_DLL")

        upd_dir = self.tmp / "lock_err_upd"
        upd_dir.mkdir()
        zip_path = upd_dir / "upd.zip"
        zip_path.write_bytes(
            _make_zip(
                lambda zf: (
                    zf.writestr("Ailand.exe", b"NEW_EXE"),
                    zf.writestr("_internal/locked.dll", b"NEW_DLL"),
                    zf.writestr("_internal/added.dll", b"ADDED"),
                )
            )
        )
        ps_path = upd_dir / "run_lock_err.ps1"
        ps_path.write_text(
            upd._build_zip_update_ps_script(
                999999999,
                zip_path,
                app_dir / "Ailand.exe",
                upd_dir,
                relaunch=False,
            ),
            encoding="utf-8-sig",
        )
        # Mantener locked.dll abierto con CreateFileW sin share write/read para forzar fallo de copia
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateFileW.argtypes = [
            ctypes.c_wchar_p,
            ctypes.c_uint32,
            ctypes.c_uint32,
            ctypes.c_void_p,
            ctypes.c_uint32,
            ctypes.c_uint32,
            ctypes.c_void_p,
        ]
        k32.CreateFileW.restype = ctypes.c_void_p
        k32.CloseHandle.argtypes = [ctypes.c_void_p]
        # FILE_SHARE_READ (1) permite crear backup de lectura pero bloquea sobrescritura Copy-Item
        h = k32.CreateFileW(str(locked_dll), 0x80000000, 1, None, 3, 0, None)
        self.assertNotIn(h, (None, 0, ctypes.c_void_p(-1).value))
        try:
            r = subprocess.run(
                ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(ps_path)],
                capture_output=True,
                text=True,
                timeout=30,
            )
        finally:
            k32.CloseHandle(h)

        self.assertNotEqual(r.returncode, 0)
        self.assertEqual((app_dir / "Ailand.exe").read_bytes(), b"PREV_EXE")
        self.assertEqual(locked_dll.read_bytes(), b"PREV_DLL")
        self.assertFalse((int_dir / "added.dll").exists())
        self.assertTrue((upd_dir / "update_error.log").exists())

    def test_reconcile_startup_recovers_interrupted_update_and_detects_incomplete_rollback(self) -> None:
        upd_dir = self.tmp / "rec_upd"
        app_dir = self.tmp / "rec_app"
        backup_dir = upd_dir / "backup_prev"
        app_dir.mkdir(parents=True)
        backup_dir.mkdir(parents=True)
        (app_dir / "Ailand.exe").write_bytes(b"CORRUPT_HALF")
        (backup_dir / "Ailand.exe").write_bytes(b"GOOD_BACKUP")
        upd.write_update_state(
            {
                "update_id": "pwr001",
                "phase": "applying",
                "app_dir": str(app_dir),
                "backup_dir": str(backup_dir),
            },
            upd_dir,
        )
        res = upd.reconcile_update_state_on_startup(updates_dir=upd_dir, app_dir=app_dir)
        self.assertEqual(res.get("action"), "recovered_rollback")
        self.assertEqual((app_dir / "Ailand.exe").read_bytes(), b"GOOD_BACKUP")

        # rollback_incomplete conserva backup_prev para diagnóstico manual
        upd_dir2 = self.tmp / "rec_inc_upd"
        bak2 = upd_dir2 / "backup_prev"
        bak2.mkdir(parents=True)
        (bak2 / "Ailand.exe").write_bytes(b"KEEP_BAK")
        upd.write_update_state(
            {
                "update_id": "inc001",
                "phase": "rollback_incomplete",
                "backup_dir": str(bak2),
                "error": "perm error",
            },
            upd_dir2,
        )
        res2 = upd.reconcile_update_state_on_startup(updates_dir=upd_dir2)
        self.assertEqual(res2.get("action"), "rollback_incomplete")
        self.assertTrue((bak2 / "Ailand.exe").exists())
        self.assertIsNotNone(upd.read_update_state(upd_dir2))

    @unittest.skipUnless(os.name == "nt", "Scripts PowerShell solo en Windows")
    def test_concurrent_update_lock_blocks_second_updater(self) -> None:
        upd_dir = self.tmp / "conc_upd"
        app_dir = self.tmp / "conc_app"
        upd_dir.mkdir()
        app_dir.mkdir()
        (app_dir / "Ailand.exe").write_bytes(b"SAFE")
        zip_path = upd_dir / "upd.zip"
        zip_path.write_bytes(_make_zip(lambda zf: zf.writestr("Ailand.exe", b"OTHER")))

        with upd.UpdateProcessLock(upd_dir, owner="holder"):
            us = upd.UpdaterService()
            try:
                with mock.patch.object(upd, "UPDATES_DIR", upd_dir):
                    ok, msg = us.apply_update_and_restart(str(zip_path))
                self.assertFalse(ok)
                self.assertIn("progreso", msg.lower())
            finally:
                us.shutdown()

            ps_path = upd_dir / "second.ps1"
            ps_path.write_text(
                upd._build_zip_update_ps_script(999999999, zip_path, app_dir / "Ailand.exe", upd_dir, relaunch=False),
                encoding="utf-8-sig",
            )
            r = subprocess.run(
                ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(ps_path)],
                capture_output=True,
                text=True,
                timeout=15,
            )
            self.assertEqual(r.returncode, 2)
            self.assertEqual((app_dir / "Ailand.exe").read_bytes(), b"SAFE")

    def test_toctou_sha256_mismatch_before_apply_rejected(self) -> None:
        dl_dir = self.tmp / "toctou"
        dl_dir.mkdir()
        payload = _make_zip(lambda zf: zf.writestr("Ailand.exe", b"MZ" + b"clean"))
        good_sha = hashlib.sha256(payload).hexdigest()
        us = upd.UpdaterService()
        try:
            resp = _InterruptingDownloadResp(self.dl_url, [payload])
            sha_bytes = f"{good_sha}  Ailand-Windows.zip\n".encode("utf-8")
            with (
                mock.patch.object(upd, "UPDATES_DIR", dl_dir),
                mock.patch.object(upd.urllib.request, "urlopen", return_value=resp),
                mock.patch.object(upd, "http_get_bytes", return_value=(200, sha_bytes)),
            ):
                us._download_worker(self.info)

            dest = Path(us.downloaded_path)
            self.assertTrue(dest.is_file())
            # Alterar archivo después de descarga verificada
            dest.write_bytes(payload + b"TAMPERED")
            with mock.patch.object(upd, "UPDATES_DIR", dl_dir):
                ok, msg = us.apply_update_and_restart(str(dest))
            self.assertFalse(ok)
            self.assertIn("SHA-256", msg)
        finally:
            us.shutdown()


if __name__ == "__main__":
    unittest.main()
