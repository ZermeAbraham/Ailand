"""Pruebas unitarias de estructuras ctypes (64-bit) y snapshot/rollback seguro de DisplayConfig."""

from __future__ import annotations

import ctypes
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from app.services import telemetry_service, updater_service, win32_common
from modules.display import display_config
from modules.gamepad import hid_io
from modules.vram import dxgi_reader


class HardwareCtypesAndDisplayUnitTests(unittest.TestCase):
    def test_ctypes_struct_sizes_and_alignment_64bit(self) -> None:
        is_64 = ctypes.sizeof(ctypes.c_void_p) == 8
        # Win32 common
        self.assertEqual(ctypes.sizeof(win32_common.GUID), 16)
        self.assertEqual(ctypes.sizeof(win32_common.LUID), 8)
        self.assertEqual(ctypes.sizeof(win32_common.LASTINPUTINFO), 8)
        self.assertEqual(ctypes.sizeof(win32_common.PROCESSENTRY32W), 568 if is_64 else 556)
        # DisplayConfig (Windows SDK wingdi.h)
        self.assertEqual(ctypes.sizeof(display_config._DISPLAYCONFIG_PATH_SOURCE_INFO), 20)
        self.assertEqual(ctypes.sizeof(display_config._DISPLAYCONFIG_PATH_TARGET_INFO), 48)
        self.assertEqual(ctypes.sizeof(display_config._DISPLAYCONFIG_PATH_INFO), 72)
        self.assertEqual(ctypes.sizeof(display_config._DISPLAYCONFIG_MODE_INFO), 64)
        self.assertEqual(ctypes.sizeof(display_config._DISPLAYCONFIG_DEVICE_INFO_HEADER), 20)
        self.assertEqual(ctypes.sizeof(display_config._DISPLAYCONFIG_TARGET_DEVICE_NAME), 420)
        # DXGI
        self.assertEqual(ctypes.sizeof(dxgi_reader._DXGI_QUERY_VIDEO_MEMORY_INFO), 32)
        self.assertEqual(ctypes.sizeof(dxgi_reader._DXGI_ADAPTER_DESC1), 312 if is_64 else 296)
        # HID / Overlapped
        self.assertEqual(ctypes.sizeof(hid_io._SP_DEVICE_INTERFACE_DATA), 32 if is_64 else 28)
        self.assertEqual(ctypes.sizeof(hid_io._HIDD_ATTRIBUTES), 12)
        self.assertEqual(ctypes.sizeof(hid_io._HIDP_CAPS), 64)
        self.assertEqual(ctypes.sizeof(hid_io._OVERLAPPED), 32 if is_64 else 20)
        # Telemetry
        self.assertEqual(ctypes.sizeof(telemetry_service._PROCESS_MEMORY_COUNTERS_EX), 80 if is_64 else 44)
        self.assertEqual(ctypes.sizeof(telemetry_service._FILETIME), 8)
        # WinTrust
        self.assertEqual(ctypes.sizeof(updater_service._WINTRUST_FILE_INFO), 32 if is_64 else 16)
        self.assertEqual(ctypes.sizeof(updater_service._WINTRUST_DATA), 88 if is_64 else 52)

    def test_display_config_snapshot_and_restore_mocked(self) -> None:
        fake_path = display_config._DISPLAYCONFIG_PATH_INFO()
        fake_path.flags = display_config._DISPLAYCONFIG_PATH_ACTIVE
        fake_path.targetInfo.id = 42
        fake_mode = display_config._DISPLAYCONFIG_MODE_INFO()
        fake_mode.infoType = display_config._DISPLAYCONFIG_MODE_INFO_TYPE_SOURCE
        fake_mode.id = 0

        with mock.patch.object(
            display_config, "_query_config", return_value=(True, [fake_path], [fake_mode], 0)
        ):
            snap = display_config.snapshot_active_topology()
        self.assertIsNotNone(snap)
        self.assertEqual(len(snap["paths"]), 1)
        self.assertEqual(len(snap["modes"]), 1)

        with mock.patch.object(display_config._user32, "SetDisplayConfig", return_value=0) as m_set:
            ok, rc, tag = display_config.restore_topology_snapshot(snap)
        self.assertTrue(ok)
        self.assertEqual(rc, 0)
        self.assertEqual(tag, "snapshot_restored")
        self.assertEqual(m_set.call_count, 1)

        # Fallback en caso de snapshot vacío
        ok_empty, _rc, _tag = display_config.restore_topology_snapshot(None)
        self.assertFalse(ok_empty)

    def test_apply_display_topology_triggers_rollback_if_zero_active_after_failure(self) -> None:
        saved = [{"hw_id": "MON1", "primary": True, "width": 1920, "height": 1080}]
        fake_path = display_config._DISPLAYCONFIG_PATH_INFO()
        fake_path.targetInfo.targetAvailable = True
        fake_path.targetInfo.id = 7

        def _fake_query(flags):
            if flags == display_config._QDC_ONLY_ACTIVE_PATHS:
                return (True, [], [], 0)
            return (True, [fake_path], [], 0)

        with (
            mock.patch.object(display_config, "_is_topology_already_active", return_value=False),
            mock.patch.object(display_config, "snapshot_active_topology", return_value={"paths": [bytes(fake_path)], "modes": []}),
            mock.patch.object(display_config, "_query_config", side_effect=_fake_query),
            mock.patch.object(display_config, "_try_get_target_name", return_value=("Mon 1", r"\\?\DISPLAY#MON1#1")),
            mock.patch.object(display_config._user32, "SetDisplayConfig", return_value=50),
            mock.patch.object(display_config, "restore_topology_snapshot", return_value=(True, 0, "snapshot_restored")) as m_restore,
        ):
            ok, rc, _msg = display_config._apply_display_topology(saved, force=True)
        self.assertFalse(ok)
        self.assertEqual(rc, 50)
        m_restore.assert_called_once()


if __name__ == "__main__":
    unittest.main()
