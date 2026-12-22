"""Pruebas unitarias de seguridad del actualizador (URLs, ZIP anti-bomb/traversal, SHA-256, PE y limpieza)."""

from __future__ import annotations

import hashlib
import io
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from app.services import updater_service as upd


def _build_zip_bytes(fn) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        fn(zf)
    return buf.getvalue()


class UpdaterSecurityUnitTests(unittest.TestCase):
    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory()
        self.tmp = Path(self._td.name)

    def tearDown(self) -> None:
        self._td.cleanup()

    def test_validate_github_https_url(self) -> None:
        repo = upd.GITHUB_REPO
        self.assertTrue(upd._validate_github_https_url(f"https://github.com/{repo}/releases/download/v1/A.zip"))
        self.assertTrue(upd._validate_github_https_url(f"https://api.github.com/repos/{repo}/releases/latest"))
        self.assertTrue(upd._validate_github_https_url("https://objects.githubusercontent.com/some/asset.zip"))
        for bad in (
            "",
            f"http://github.com/{repo}/releases/download/v1/A.zip",
            "https://github.com/attacker/evil/releases/download/v1/A.zip",
            "https://api.github.com/repos/attacker/evil/releases/latest",
            "https://evil.example/Ailand-Windows.zip",
        ):
            self.assertFalse(upd._validate_github_https_url(bad), f"Debió rechazar URL: {bad}")

    def test_validate_zip_rejects_all_malicious_and_corrupt_cases(self) -> None:
        def _symlink(zf: zipfile.ZipFile) -> None:
            zf.writestr("Ailand.exe", b"MZ")
            zi = zipfile.ZipInfo("link")
            zi.create_system = 3
            zi.external_attr = 0o120777 << 16
            zf.writestr(zi, "target")

        def _encrypted() -> bytes:
            raw = bytearray(_build_zip_bytes(lambda zf: (zf.writestr("Ailand.exe", b"MZ"), zf.writestr("s.txt", b"x"))))
            cd = raw.find(b"PK\x01\x02", raw.find(b"s.txt"))
            if cd < 0:
                cd = raw.find(b"PK\x01\x02")
            raw[cd + 8] |= 0x01
            return bytes(raw)

        def _bad_crc() -> bytes:
            raw = bytearray(_build_zip_bytes(lambda zf: zf.writestr("Ailand.exe", b"MZ" + b"payload" * 40)))
            # Flip CRC-32 byte in Central Directory header (PK\x01\x02, offset +16)
            cd = raw.find(b"PK\x01\x02")
            raw[cd + 16] ^= 0xFF
            return bytes(raw)

        long_name = "a" * 245 + ".txt"
        cases: list[tuple[str, bytes]] = [
            ("empty", _build_zip_bytes(lambda _zf: None)),
            ("traversal_slash", _build_zip_bytes(lambda zf: zf.writestr("../evil.exe", b"MZ"))),
            ("traversal_backslash", _build_zip_bytes(lambda zf: zf.writestr("..\\evil.exe", b"MZ"))),
            ("traversal_nested", _build_zip_bytes(lambda zf: zf.writestr("sub\\..\\..\\evil.exe", b"MZ"))),
            ("abs_win", _build_zip_bytes(lambda zf: zf.writestr("C:\\evil.exe", b"MZ"))),
            ("abs_posix", _build_zip_bytes(lambda zf: zf.writestr("/etc/passwd", b"x"))),
            ("reserved_con", _build_zip_bytes(lambda zf: (zf.writestr("Ailand.exe", b"MZ"), zf.writestr("CON.txt", b"x")))),
            ("reserved_nul", _build_zip_bytes(lambda zf: (zf.writestr("Ailand.exe", b"MZ"), zf.writestr("NUL", b"x")))),
            ("reserved_prn", _build_zip_bytes(lambda zf: (zf.writestr("Ailand.exe", b"MZ"), zf.writestr("PRN.dat", b"x")))),
            ("reserved_aux", _build_zip_bytes(lambda zf: (zf.writestr("Ailand.exe", b"MZ"), zf.writestr("AUX", b"x")))),
            ("reserved_com1", _build_zip_bytes(lambda zf: (zf.writestr("Ailand.exe", b"MZ"), zf.writestr("COM1.exe", b"x")))),
            ("reserved_lpt1", _build_zip_bytes(lambda zf: (zf.writestr("Ailand.exe", b"MZ"), zf.writestr("LPT1.dll", b"x")))),
            ("invalid_qmark", _build_zip_bytes(lambda zf: (zf.writestr("Ailand.exe", b"MZ"), zf.writestr("bad?name.txt", b"x")))),
            ("invalid_colon", _build_zip_bytes(lambda zf: (zf.writestr("Ailand.exe", b"MZ"), zf.writestr("a:b.txt", b"x")))),
            ("too_long", _build_zip_bytes(lambda zf: (zf.writestr("Ailand.exe", b"MZ"), zf.writestr(long_name, b"x")))),
            ("symlink", _build_zip_bytes(_symlink)),
            ("encrypted", _encrypted()),
            ("zip_bomb_ratio", _build_zip_bytes(lambda zf: zf.writestr("Ailand.exe", b"0" * (2 * 1024 * 1024)))),
            ("bad_crc", _bad_crc()),
            ("missing_exe", _build_zip_bytes(lambda zf: zf.writestr("readme.txt", b"hello"))),
        ]
        for label, payload in cases:
            zp = self.tmp / f"bad_{label}.zip"
            zp.write_bytes(payload)
            ok, reason = upd._validate_zip_archive_safe(zp, require_ailand_exe=True)
            self.assertFalse(ok, f"Debió rechazar ZIP '{label}': {reason}")

    def test_validate_zip_limits_and_valid_layouts(self) -> None:
        zp_many = self.tmp / "many.zip"
        zp_many.write_bytes(
            _build_zip_bytes(
                lambda zf: (
                    zf.writestr("Ailand.exe", b"MZ"),
                    zf.writestr("a.txt", b"1"),
                    zf.writestr("b.txt", b"2"),
                )
            )
        )
        ok_entries, _ = upd._validate_zip_archive_safe(zp_many, max_entries=2, require_ailand_exe=True)
        self.assertFalse(ok_entries)

        zp_big = self.tmp / "big.zip"
        zp_big.write_bytes(_build_zip_bytes(lambda zf: zf.writestr("Ailand.exe", b"MZ" + b"X" * 4096)))
        ok_entry_b, _ = upd._validate_zip_archive_safe(zp_big, max_entry_bytes=1024, require_ailand_exe=True)
        self.assertFalse(ok_entry_b)
        ok_total_b, _ = upd._validate_zip_archive_safe(zp_big, max_uncompressed_bytes=1024, require_ailand_exe=True)
        self.assertFalse(ok_total_b)

        zp_root = self.tmp / "ok_root.zip"
        zp_root.write_bytes(_build_zip_bytes(lambda zf: (zf.writestr("Ailand.exe", b"MZ"), zf.writestr("ok.txt", b"1"))))
        self.assertEqual(upd._validate_zip_archive_safe(zp_root, require_ailand_exe=True), (True, ""))

        zp_sub = self.tmp / "ok_sub.zip"
        zp_sub.write_bytes(_build_zip_bytes(lambda zf: zf.writestr("Ailand/Ailand.exe", b"MZ")))
        self.assertEqual(upd._validate_zip_archive_safe(zp_sub, require_ailand_exe=True), (True, ""))

    def test_verify_sha256_text_fail_closed(self) -> None:
        target = self.tmp / "Ailand-Windows.zip"
        data = b"verified-release-payload"
        target.write_bytes(data)
        digest = hashlib.sha256(data).hexdigest()
        wrong = "0" * 64

        self.assertTrue(upd._verify_sha256_text(target, f"{digest}  Ailand-Windows.zip\n", "Ailand-Windows.zip"))
        self.assertTrue(upd._verify_sha256_text(target, digest, "Ailand-Windows.zip"))
        self.assertFalse(upd._verify_sha256_text(target, f"{wrong}  Ailand-Windows.zip\n", "Ailand-Windows.zip"))
        self.assertFalse(upd._verify_sha256_text(target, f"{digest}  Other.zip\n", "Ailand-Windows.zip"))
        self.assertFalse(upd._verify_sha256_text(target, "", "Ailand-Windows.zip"))
        self.assertFalse(upd._verify_sha256_text(target, "not-a-hash", "Ailand-Windows.zip"))

    def test_verify_pe_rejects_non_mz(self) -> None:
        bad = self.tmp / "not_pe.exe"
        bad.write_bytes(b"NOPE")
        ok, _ = upd._verify_pe_and_authenticode(bad)
        self.assertFalse(ok)

    def test_cleanup_stale_update_artifacts(self) -> None:
        partial = self.tmp / ".partial_123_Ailand.zip"
        partial.write_bytes(b"half")
        stage = self.tmp / "stage_unzip"
        stage.mkdir()
        (stage / "temp.txt").write_text("x", encoding="utf-8")
        keep = self.tmp / "keep.zip"
        keep.write_bytes(b"ok")

        upd._cleanup_stale_update_artifacts(self.tmp)
        self.assertFalse(partial.exists())
        self.assertFalse(stage.exists())
        self.assertTrue(keep.exists())


if __name__ == "__main__":
    unittest.main()
