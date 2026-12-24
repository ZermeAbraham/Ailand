"""Pruebas unitarias de parsers puros de mandos, reportes rumble y lógica GamepadMonitor sin hardware."""

from __future__ import annotations

import sys
import unittest
import zlib
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from modules import gamepad_monitor
from modules.gamepad import battery_bt, controller_parser, hid_io, monitor
from modules.gamepad.battery_bt import _bt_path_is_disconnected, _clean_audio_device_name
from modules.gamepad.controller_parser import (
    _GUIDE_DEBOUNCE_SEC,
    _XINPUT_GAMEPAD,
    _XINPUT_GAMEPAD_A,
    _XINPUT_GAMEPAD_B,
    _XINPUT_GAMEPAD_BACK,
    _XINPUT_GAMEPAD_DPAD_UP,
    _XINPUT_GAMEPAD_GUIDE,
    _XINPUT_GAMEPAD_LEFT_SHOULDER,
    _XINPUT_GAMEPAD_RIGHT_SHOULDER,
    _XINPUT_GAMEPAD_START,
    _UnifiedInput,
    _decode_dualsense_battery,
    _decode_dualshock4_battery,
    _parse_xinput_state,
    build_dualshock4_rumble_report,
    build_dualsense_rumble_report,
    is_raw_consumer_home_report,
    parse_dualshock4_report,
    parse_dualsense_report,
    parse_generic_hid_report,
)
from modules.gamepad.monitor import GamepadMonitor


class GamepadParserUnitTests(unittest.TestCase):
    def test_reexports_match_submodules(self) -> None:
        self.assertIs(gamepad_monitor.GamepadMonitor, monitor.GamepadMonitor)
        self.assertIs(gamepad_monitor.parse_dualsense_report, controller_parser.parse_dualsense_report)
        self.assertIs(gamepad_monitor.parse_dualshock4_report, controller_parser.parse_dualshock4_report)
        self.assertIs(gamepad_monitor.parse_generic_hid_report, controller_parser.parse_generic_hid_report)
        self.assertIs(gamepad_monitor.build_dualsense_rumble_report, controller_parser.build_dualsense_rumble_report)
        self.assertIs(gamepad_monitor.build_dualshock4_rumble_report, controller_parser.build_dualshock4_rumble_report)
        self.assertIs(gamepad_monitor._bt_path_is_disconnected, battery_bt._bt_path_is_disconnected)
        self.assertIs(gamepad_monitor._GenericHidDevice, hid_io._GenericHidDevice)
        self.assertIs(gamepad_monitor._SonyHidDevice, hid_io._SonyHidDevice)

    def test_dualsense_reports_usb_and_bt(self) -> None:
        self.assertIsNone(parse_dualsense_report(b"", is_bluetooth=False))
        self.assertIsNone(parse_dualsense_report(b"\x01\x02", is_bluetooth=False))

        # USB 0x01 (54+ bytes)
        usb = bytearray(64)
        usb[0] = 0x01
        usb[1] = 128  # lx
        usb[2] = 128  # ly
        usb[3] = 240  # rx +
        usb[4] = 20   # ry -
        usb[8] = 0x02 | 0x20 | 0x40  # hat=right + Cruz + Círculo
        usb[9] = 0x01 | 0x02 | 0x10 | 0x20  # L1 + R1 + Create + Options
        usb[10] = 0x01  # PS button
        usb[53] = 0x17  # charging (0x1), level 7 -> 70%
        parsed_usb = parse_dualsense_report(bytes(usb), is_bluetooth=False)
        self.assertIsNotNone(parsed_usb)
        assert parsed_usb is not None
        self.assertEqual(parsed_usb.direction, "right")
        self.assertTrue(parsed_usb.confirm)
        self.assertTrue(parsed_usb.back)
        self.assertTrue(parsed_usb.tab_prev)
        self.assertTrue(parsed_usb.tab_next)
        self.assertTrue(parsed_usb.combo_held)
        self.assertEqual(parsed_usb.battery_percent, 70)
        self.assertTrue(parsed_usb.battery_charging)
        self.assertGreater(parsed_usb.rstick_x, 0.5)
        self.assertLess(parsed_usb.rstick_y, -0.5)

        # BT extendido 0x31 (55+ bytes)
        bt = bytearray(78)
        bt[0] = 0x31
        bt[2] = 20   # lx left
        bt[3] = 128  # ly neutral
        bt[4] = 135  # dentro de zona muerta
        bt[5] = 122  # dentro de zona muerta
        bt[9] = 0x08  # hat neutral -> usa stick izquierdo
        bt[54] = 0x2A  # status=full (0x2) -> 100%, no charging
        parsed_bt = parse_dualsense_report(bytes(bt), is_bluetooth=True)
        self.assertIsNotNone(parsed_bt)
        assert parsed_bt is not None
        self.assertEqual(parsed_bt.direction, "left")
        self.assertEqual(parsed_bt.rstick_x, 0.0)
        self.assertEqual(parsed_bt.rstick_y, 0.0)
        self.assertEqual(parsed_bt.battery_percent, 100)
        self.assertFalse(parsed_bt.battery_charging)

        # BT corto 0x01 (sin batería)
        bt_short = bytes([0x01, 128, 240, 128, 128, 0x08, 0x00, 0x00])
        parsed_short = parse_dualsense_report(bt_short, is_bluetooth=True)
        self.assertIsNotNone(parsed_short)
        assert parsed_short is not None
        self.assertEqual(parsed_short.direction, "down")
        self.assertIsNone(parsed_short.battery_percent)

        # Batería descargando
        self.assertEqual(_decode_dualsense_battery(0x05), (50, False))

    def test_dualshock4_reports_and_battery(self) -> None:
        self.assertIsNone(parse_dualshock4_report(b"", is_bluetooth=True))
        self.assertIsNone(parse_dualshock4_report(b"\x11\x01", is_bluetooth=True))

        # USB 0x01
        usb = bytearray(32)
        usb[0] = 0x01
        usb[1] = 128
        usb[2] = 10   # stick up
        usb[3] = 128
        usb[4] = 128
        usb[5] = 0x08  # hat neutral
        usb[30] = 0x16  # cable + level 6 -> 60%, charging
        p_usb = parse_dualshock4_report(bytes(usb), is_bluetooth=False)
        self.assertIsNotNone(p_usb)
        assert p_usb is not None
        self.assertEqual(p_usb.direction, "up")
        self.assertEqual(p_usb.battery_percent, 60)
        self.assertTrue(p_usb.battery_charging)

        # BT extendido 0x11
        bt = bytearray(40)
        bt[0] = 0x11
        bt[3] = 128
        bt[4] = 128
        bt[5] = 240
        bt[6] = 128
        bt[7] = 0x04  # hat=down
        bt[32] = 0x1A  # cable + level 10 -> 100%, charging False
        p_bt = parse_dualshock4_report(bytes(bt), is_bluetooth=True)
        self.assertIsNotNone(p_bt)
        assert p_bt is not None
        self.assertEqual(p_bt.direction, "down")
        self.assertEqual(p_bt.battery_percent, 100)
        self.assertFalse(p_bt.battery_charging)

        # BT corto 0x01
        p_short = parse_dualshock4_report(bytes([0x01, 128, 128, 128, 128, 0x28, 0x02, 0x00]), is_bluetooth=True)
        self.assertIsNotNone(p_short)
        assert p_short is not None
        self.assertTrue(p_short.confirm)
        self.assertTrue(p_short.tab_next)
        self.assertEqual(_decode_dualshock4_battery(0x04), (40, False))

    def test_generic_hid_report_parser(self) -> None:
        self.assertIsNone(parse_generic_hid_report(b"\x01\x02\x03"))
        parsed = parse_generic_hid_report(bytes([0x01, 128, 128, 128, 128, 0x16, 0x31]))
        self.assertIsNotNone(parsed)
        assert parsed is not None
        self.assertEqual(parsed.direction, "left")
        self.assertTrue(parsed.confirm)
        self.assertTrue(parsed.tab_prev)
        self.assertTrue(parsed.combo_held)

    def test_xinput_state_parser(self) -> None:
        gp = _XINPUT_GAMEPAD()
        gp.wButtons = (
            _XINPUT_GAMEPAD_DPAD_UP
            | _XINPUT_GAMEPAD_A
            | _XINPUT_GAMEPAD_B
            | _XINPUT_GAMEPAD_LEFT_SHOULDER
            | _XINPUT_GAMEPAD_RIGHT_SHOULDER
            | _XINPUT_GAMEPAD_BACK
            | _XINPUT_GAMEPAD_START
            | _XINPUT_GAMEPAD_GUIDE
        )
        gp.sThumbRX = 25000
        gp.sThumbRY = -25000  # invertido en _parse_xinput_state -> positivo
        parsed = _parse_xinput_state(gp, bat_pct=60, charging=False)
        self.assertEqual(parsed.direction, "up")
        self.assertTrue(parsed.confirm)
        self.assertTrue(parsed.back)
        self.assertTrue(parsed.tab_prev)
        self.assertTrue(parsed.tab_next)
        self.assertTrue(parsed.combo_held)
        self.assertTrue(parsed.guide_pressed)
        self.assertGreater(parsed.rstick_x, 0.7)
        self.assertGreater(parsed.rstick_y, 0.7)
        self.assertEqual(parsed.battery_percent, 60)

        # Deadzone en stick derecho
        gp_dz = _XINPUT_GAMEPAD()
        gp_dz.sThumbLX = 25000
        gp_dz.sThumbRX = 2000
        gp_dz.sThumbRY = -2000
        p_dz = _parse_xinput_state(gp_dz, bat_pct=None, charging=False)
        self.assertEqual(p_dz.direction, "right")
        self.assertEqual(p_dz.rstick_x, 0.0)
        self.assertEqual(p_dz.rstick_y, 0.0)

    def test_rumble_reports_and_clamping(self) -> None:
        ds_usb = build_dualsense_rumble_report(-0.5, 2.0, is_bluetooth=False)
        self.assertEqual(len(ds_usb), 48)
        self.assertEqual((ds_usb[0], ds_usb[1], ds_usb[3], ds_usb[4]), (0x02, 0x03, 255, 0))

        ds_bt = build_dualsense_rumble_report(0.5, 1.0, is_bluetooth=True)
        self.assertEqual(len(ds_bt), 78)
        self.assertEqual(ds_bt[0], 0x31)
        self.assertEqual(int.from_bytes(ds_bt[74:78], "little"), zlib.crc32(b"\xa2" + ds_bt[:74]) & 0xFFFFFFFF)

        ds4_usb = build_dualshock4_rumble_report(1.5, -1.0, is_bluetooth=False)
        self.assertEqual(len(ds4_usb), 32)
        self.assertEqual((ds4_usb[0], ds4_usb[1], ds4_usb[4], ds4_usb[5]), (0x05, 0x01, 0, 255))

        ds4_bt = build_dualshock4_rumble_report(0.25, 0.75, is_bluetooth=True)
        self.assertEqual(len(ds4_bt), 78)
        self.assertEqual(ds4_bt[0], 0x11)
        self.assertEqual(int.from_bytes(ds4_bt[74:78], "little"), zlib.crc32(b"\xa2" + ds4_bt[:74]) & 0xFFFFFFFF)

    def test_bt_and_consumer_helpers(self) -> None:
        self.assertTrue(is_raw_consumer_home_report(bytes([0x0C, 0x23, 0x02])))
        self.assertFalse(is_raw_consumer_home_report(bytes([0x01, 0x02])))
        self.assertFalse(is_raw_consumer_home_report(bytes([0x23, 0x02]) * 8))

        self.assertEqual(_clean_audio_device_name("Sony WH-1000XM5 Hands-Free AG Audio"), "Sony WH-1000XM5")
        self.assertEqual(_clean_audio_device_name("AirPods Pro Stereo"), "AirPods Pro")
        self.assertEqual(_clean_audio_device_name("Pixel Buds"), "Pixel Buds")

        macs = {"d42f4bdd4970": False, "aabbccddeeff": True}
        self.assertTrue(_bt_path_is_disconnected(r"\\?\hid#{00001124-0000-1000-8000-00805f9b34fb}_d42f4bdd4970", macs))
        self.assertFalse(_bt_path_is_disconnected(r"\\?\hid#{00001124-0000-1000-8000-00805f9b34fb}_aabbccddeeff", macs))
        self.assertFalse(_bt_path_is_disconnected(r"\\?\hid#vid_054c&pid_0ce6#usb", macs))

    def test_monitor_process_unified_input_without_hardware(self) -> None:
        gm = GamepadMonitor(combo_hold_ms=500)
        combos: list[int] = []
        actions: list[str] = []
        scrolls: list[tuple[float, float]] = []
        gm.combo_triggered.connect(lambda: combos.append(1))
        gm.dpad_action.connect(actions.append)
        gm.right_stick_scroll.connect(lambda x, y: scrolls.append((x, y)))

        # Debounce del botón Guide
        guide_in = _UnifiedInput(None, False, False, False, None, False, guide_pressed=True)
        gm._process_unified_input("k1", guide_in, "Pad", "USB", now=10.0)
        gm._process_unified_input("k1", _UnifiedInput(None, False, False, False, None, False), "Pad", "USB", now=10.1)
        gm._process_unified_input("k1", guide_in, "Pad", "USB", now=10.1 + (_GUIDE_DEBOUNCE_SEC / 2))
        self.assertEqual(len(combos), 1)
        gm._process_unified_input("k1", _UnifiedInput(None, False, False, False, None, False), "Pad", "USB", now=10.5)
        gm._process_unified_input("k1", guide_in, "Pad", "USB", now=10.6)
        self.assertEqual(len(combos), 2)

        # Hold de combo 500 ms
        combo_in = _UnifiedInput(None, False, False, True, None, False)
        gm._process_unified_input("k2", combo_in, "Pad", "USB", now=20.0)
        gm._process_unified_input("k2", combo_in, "Pad", "USB", now=20.4)
        self.assertEqual(len(combos), 2)
        gm._process_unified_input("k2", combo_in, "Pad", "USB", now=20.55)
        self.assertEqual(len(combos), 3)

        # Modo navegación: suppress_nav_until_release, repetición y scroll derecho
        gm.set_navigation_mode(True)
        held_down = _UnifiedInput("down", False, False, False, None, False)
        gm._process_unified_input("k2", held_down, "Pad", "USB", now=21.0)
        self.assertEqual(actions, [])
        gm._process_unified_input("k2", _UnifiedInput(None, False, False, False, None, False), "Pad", "USB", now=21.1)
        gm._process_unified_input("k2", held_down, "Pad", "USB", now=21.2)
        gm._process_unified_input("k2", held_down, "Pad", "USB", now=21.7)
        self.assertEqual(actions, ["down", "down"])

        scroll_in = _UnifiedInput(None, False, False, False, None, False, rstick_x=0.8, rstick_y=-0.6)
        gm._process_unified_input("k2", scroll_in, "Pad", "USB", now=21.8)
        self.assertEqual(scrolls, [(0.8, -0.6)])
        gm.stop()


if __name__ == "__main__":
    unittest.main()
