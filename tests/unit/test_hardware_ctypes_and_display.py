"""Pruebas unitarias de estructuras ctypes (64-bit) y snapshot/rollback seguro de DisplayConfig."""

from __future__ import annotations

import ctypes
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from app.services import telemetry_service, updater_service, win32_common
from modules.display import audio_endpoint, display_config, profiles_store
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

    def test_match_monitors_port_fallback_for_tv_game_mode_edid_swap(self) -> None:
        tv_saved = [
            {
                "hw_id": "SAM7591",
                "name": "SAMSUNG",
                "device_path": r"\\?\DISPLAY#SAM7591#7&37f225a3&0&UID256#{e6f07b5f-ee97-4a90-b076-33f57bf4eaa7}",
            }
        ]
        # 1) Same port + same mfg (SAM7595 Game Mode) matches
        live_targets = [
            {
                "key": (1, 0, 260),
                "hw_id": "SAM79CF",
                "name": "LS27FG53x",
                "device_path": r"\\?\DISPLAY#SAM79CF#7&37f225a3&0&UID260#{e6f07b5f-ee97-4a90-b076-33f57bf4eaa7}",
            },
            {
                "key": (1, 0, 256),
                "hw_id": "SAM7595",
                "name": "SAMSUNG",
                "device_path": r"\\?\DISPLAY#SAM7595#7&37f225a3&0&UID256#{e6f07b5f-ee97-4a90-b076-33f57bf4eaa7}",
            },
        ]
        pairs = display_config.match_monitors_to_targets(tv_saved, live_targets)
        self.assertEqual(len(pairs), 1)
        self.assertEqual(pairs[0][1]["hw_id"], "SAM7595")

        # 2) Different monitor (SAM79CF on UID260) must NOT match SAM7591 on UID256
        only_other_sam = [live_targets[0]]
        self.assertEqual(display_config.match_monitors_to_targets(tv_saved, only_other_sam), [])

        # 3) Different brand + different name on UID256 must NOT match
        different_brand_same_port = [
            {
                "key": (1, 0, 256),
                "hw_id": "GSM5CE9",
                "name": "LG ULTRAGEAR+",
                "device_path": r"\\?\DISPLAY#GSM5CE9#7&37f225a3&0&UID256#{e6f07b5f-ee97-4a90-b076-33f57bf4eaa7}",
            }
        ]
        self.assertEqual(display_config.match_monitors_to_targets(tv_saved, different_brand_same_port), [])

    def test_apply_display_topology_attempt2_uses_zero_refresh_rate(self) -> None:
        saved = [
            {
                "hw_id": "SAM7591",
                "name": "SAMSUNG",
                "device_path": r"\\?\DISPLAY#SAM7591#7&37f225a3&0&UID256#{e6f07b5f-ee97-4a90-b076-33f57bf4eaa7}",
                "width": 3840,
                "height": 2160,
                "x": 0,
                "y": 0,
                "primary": True,
                "refresh_num": 60,
                "refresh_den": 1,
                "rotation": 1,
                "scaling": 1,
            }
        ]
        fake_path = display_config._DISPLAYCONFIG_PATH_INFO()
        fake_path.targetInfo.targetAvailable = True
        fake_path.targetInfo.id = 256
        fake_path.targetInfo.refreshRate = display_config._RATIONAL(60, 1)
        fake_path.targetInfo.scaling = 1

        captured: list[tuple[int, int, int, int]] = []

        def _fake_set(num_paths, paths_ptr, num_modes, modes_ptr, flags):
            if len(captured) == 0:
                captured.append((0, 0, 0, 0))
                return 87  # Attempt 1 fails so Attempt 2 executes
            p0 = paths_ptr[0]
            captured.append(
                (
                    int(p0.targetInfo.refreshRate.Numerator),
                    int(p0.targetInfo.refreshRate.Denominator),
                    int(p0.targetInfo.scanLineOrdering),
                    int(p0.targetInfo.scaling),
                )
            )
            return 0

        with (
            mock.patch.object(display_config, "_is_topology_already_active", return_value=False),
            mock.patch.object(display_config, "snapshot_active_topology", return_value=None),
            mock.patch.object(display_config, "_query_config", return_value=(True, [fake_path], [], 0)),
            mock.patch.object(
                display_config,
                "_try_get_target_name",
                return_value=(
                    "SAMSUNG",
                    r"\\?\DISPLAY#SAM7595#7&37f225a3&0&UID256#{e6f07b5f-ee97-4a90-b076-33f57bf4eaa7}",
                ),
            ),
            mock.patch.object(display_config._user32, "SetDisplayConfig", side_effect=_fake_set),
        ):
            ok, rc, tag = display_config._apply_display_topology(saved, force=True)

        self.assertTrue(ok)
        self.assertEqual(rc, 0)
        self.assertEqual(tag, "supplied_with_modes")
        self.assertEqual(captured[1], (0, 0, 0, display_config._DISPLAYCONFIG_SCALING_PREFERRED))

    def test_audio_endpoint_matches_renumbered_hdmi_prefix(self) -> None:
        fake_devices = [
            {
                "id": "{0.0.0.00000000}.{new-hdmi-guid}",
                "name": "2 - SAMSUNG (AMD High Definition Audio Device)",
                "is_default": False,
            },
            {
                "id": "{0.0.0.00000000}.{usb-guid}",
                "name": "Altavoces (5- USB Audio CODEC )",
                "is_default": True,
            },
        ]
        chosen_ids: list[str] = []

        def _fake_vtbl(_ptr, idx, _restype, *_argtypes):
            if idx == 13:
                def _set_default(_p, dev_id, _role):
                    chosen_ids.append(str(dev_id))
                    return 0
                return _set_default
            return lambda *_a: 0

        fake_policy = ctypes.c_void_p(0x1234)

        def _fake_cci(_clsid, _outer, _ctx, _iid, out_ptr):
            ctypes.cast(out_ptr, ctypes.POINTER(ctypes.c_void_p))[0] = fake_policy.value
            return 0

        with (
            mock.patch.object(audio_endpoint, "list_audio_devices", return_value=fake_devices),
            mock.patch.object(audio_endpoint, "_com_enter", return_value=False),
            mock.patch.object(audio_endpoint._ole32, "CoCreateInstance", side_effect=_fake_cci),
            mock.patch.object(audio_endpoint, "_vtbl_fn", side_effect=_fake_vtbl),
        ):
            ok, detail = audio_endpoint.set_default_audio_device(
                device_id="{0.0.0.00000000}.{old-hdmi-guid}",
                fallback_name="1 - SAMSUNG (AMD High Definition Audio Device)",
            )

        self.assertTrue(ok)
        self.assertEqual(detail, "{0.0.0.00000000}.{new-hdmi-guid}")
        self.assertEqual(chosen_ids, ["{0.0.0.00000000}.{new-hdmi-guid}"] * 3)

    def test_display_audio_manager_retries_hdmi_audio(self) -> None:
        from PySide6.QtCore import QCoreApplication

        app = QCoreApplication.instance() or QCoreApplication([])
        _ = app
        with tempfile.TemporaryDirectory() as td:
            mgr = profiles_store.DisplayAudioManager(
                profiles_path=Path(td) / "profiles.json",
                edid_delay_ms=10,
                retry_delay_ms=100,
                audio_retry_delay_ms=100,
                audio_max_retries=4,
            )
            mgr.save_profile_entries(
                [
                    {
                        "id": "tv_modo_consola",
                        "name": "TV modo consola",
                        "monitors": [{"hw_id": "SAM7591", "name": "SAMSUNG", "primary": True}],
                        "audio": {"id": "{old}", "name": "1 - SAMSUNG (AMD High Definition Audio Device)"},
                    }
                ]
            )
            results: list[tuple[bool, str]] = []
            mgr.profile_switched.connect(lambda ok, msg: results.append((ok, msg)))
            audio_calls = [0]

            def _fake_audio(**_kwargs):
                audio_calls[0] += 1
                if audio_calls[0] < 3:
                    return False, "Dispositivo de audio no disponible"
                return True, "{new}"

            with (
                mock.patch.object(profiles_store, "_apply_display_topology", return_value=(True, 0, "topology_supplied")),
                mock.patch.object(profiles_store, "capture_active_displays", return_value=[]),
                mock.patch.object(profiles_store, "set_default_audio_device", side_effect=_fake_audio),
            ):
                mgr._pending_profile_name = "tv_modo_consola"
                mgr._pending_profile_data = mgr.get_profile("tv_modo_consola")
                mgr._execute_display_attempt()
                mgr._apply_pending_audio()
                self.assertEqual(results, [])
                self.assertEqual(mgr._audio_attempt, 1)
                mgr._apply_pending_audio()
                self.assertEqual(results, [])
                self.assertEqual(mgr._audio_attempt, 2)
                mgr._apply_pending_audio()
                self.assertEqual(results, [(True, "tv_modo_consola")])
                self.assertEqual(audio_calls[0], 3)
            mgr.stop(cancel_watcher=True)

    def test_edid_swap_auto_recovery_triggers_only_on_same_port_new_hw_id(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            mgr = profiles_store.DisplayAudioManager(profiles_path=Path(td) / "profiles.json")
            tv_prev = {
                "hw_id": "SAM7591",
                "name": "SAMSUNG",
                "device_path": r"\\?\DISPLAY#SAM7591#7&37f225a3&0&UID256#{e6f07b5f-ee97-4a90-b076-33f57bf4eaa7}",
                "active": True,
            }
            lg_active = {
                "hw_id": "GSM5CE9",
                "name": "LG ULTRAGEAR+",
                "device_path": r"\\?\DISPLAY#GSM5CE9#7&37f225a3&0&UID264#{e6f07b5f-ee97-4a90-b076-33f57bf4eaa7}",
                "active": True,
            }
            tv_swapped_inactive = {
                "hw_id": "SAM7595",
                "name": "SAMSUNG",
                "device_path": r"\\?\DISPLAY#SAM7595#7&37f225a3&0&UID256#{e6f07b5f-ee97-4a90-b076-33f57bf4eaa7}",
                "active": False,
            }
            mgr.save_profile_entries(
                [
                    {
                        "id": "dual_tv",
                        "name": "Dual TV",
                        "monitors": [lg_active, tv_prev],
                        "audio": None,
                    }
                ]
            )

            # Case 1: Active SAM7591 vanishes and SAM7595 arrives inactive on same port -> triggers switch_profile
            mgr._last_active_displays = [lg_active, tv_prev]
            mgr._last_active_profile_id = "dual_tv"
            mgr._last_self_switch_mono = 0.0
            with (
                mock.patch.object(profiles_store, "list_displays", return_value=[lg_active, tv_swapped_inactive]),
                mock.patch.object(mgr, "switch_profile", return_value=True) as m_sw,
            ):
                mgr._handle_system_display_change()
            m_sw.assert_called_once_with("dual_tv", force=True)

            # Case 2: Manual disable (same SAM7591 becomes inactive) -> must NOT trigger
            tv_same_inactive = dict(tv_prev, active=False)
            mgr._last_active_displays = [lg_active, tv_prev]
            mgr._last_active_profile_id = "dual_tv"
            mgr._last_self_switch_mono = 0.0
            mgr._pending_edid_swap = None
            with (
                mock.patch.object(profiles_store, "list_displays", return_value=[lg_active, tv_same_inactive]),
                mock.patch.object(mgr, "switch_profile", return_value=True) as m_sw,
            ):
                mgr._handle_system_display_change()
            m_sw.assert_not_called()
            self.assertIsNone(mgr._pending_edid_swap)

            # Case 3: Self-initiated switch cooldown -> must NOT trigger
            mgr._last_active_displays = [lg_active, tv_prev]
            mgr._last_active_profile_id = "dual_tv"
            mgr._last_self_switch_mono = profiles_store.time.monotonic()
            with (
                mock.patch.object(profiles_store, "list_displays", return_value=[lg_active, tv_swapped_inactive]),
                mock.patch.object(mgr, "switch_profile", return_value=True) as m_sw,
            ):
                mgr._handle_system_display_change()
            m_sw.assert_not_called()
            mgr.stop(cancel_watcher=True)


if __name__ == "__main__":
    unittest.main()
