"""Parsers puros de reportes HID (DualSense, DualShock 4, genérico) y XInput sin DLLs Win32."""

from __future__ import annotations

import ctypes
import zlib
from ctypes import wintypes
from dataclasses import dataclass
from typing import Optional

XINPUT_STICK_THRESHOLD = 16000
DUALSENSE_STICK_THRESHOLD = 64

_XINPUT_GAMEPAD_DPAD_UP = 0x0001
_XINPUT_GAMEPAD_DPAD_DOWN = 0x0002
_XINPUT_GAMEPAD_DPAD_LEFT = 0x0004
_XINPUT_GAMEPAD_DPAD_RIGHT = 0x0008
_XINPUT_GAMEPAD_START = 0x0010
_XINPUT_GAMEPAD_BACK = 0x0020
_XINPUT_GAMEPAD_LEFT_SHOULDER = 0x0100
_XINPUT_GAMEPAD_RIGHT_SHOULDER = 0x0200
_XINPUT_GAMEPAD_GUIDE = 0x0400
_XINPUT_GAMEPAD_A = 0x1000
_XINPUT_GAMEPAD_B = 0x2000
_GUIDE_DEBOUNCE_SEC = 0.35


class _XINPUT_GAMEPAD(ctypes.Structure):
    _fields_ = [
        ("wButtons", wintypes.WORD),
        ("bLeftTrigger", wintypes.BYTE),
        ("bRightTrigger", wintypes.BYTE),
        ("sThumbLX", ctypes.c_short),
        ("sThumbLY", ctypes.c_short),
        ("sThumbRX", ctypes.c_short),
        ("sThumbRY", ctypes.c_short),
    ]


@dataclass(frozen=True)
class _UnifiedInput:
    direction: Optional[str]
    confirm: bool
    back: bool
    combo_held: bool
    battery_percent: Optional[int]
    battery_charging: Optional[bool]
    tab_prev: bool = False
    tab_next: bool = False
    guide_pressed: bool = False
    rstick_x: float = 0.0
    rstick_y: float = 0.0


def is_raw_consumer_home_report(raw_bytes: bytes) -> bool:
    """Detecta reporte HID Consumer Control AC Home (0x0223) dentro de tramas cortas."""
    if not raw_bytes or len(raw_bytes) > 12:
        return False
    # En reportes HID Consumer Control (con o sin Report ID inicial), AC Home = 0x0223 little-endian
    for idx in range(0, len(raw_bytes) - 1):
        if raw_bytes[idx] == 0x23 and raw_bytes[idx + 1] == 0x02:
            return True
    return False


def _hat_to_direction(hat: int) -> Optional[str]:
    if hat in (0, 1, 7):
        return "up"
    if hat == 2:
        return "right"
    if hat in (3, 4, 5):
        return "down"
    if hat == 6:
        return "left"
    return None


def _normalize_byte_axis(raw_val: int, deadzone: float = 0.25) -> float:
    norm = max(-1.0, min(1.0, (int(raw_val) - 128) / 127.0))
    return 0.0 if abs(norm) < deadzone else norm


def _decode_sony_stick_and_buttons(
    lx: int,
    ly: int,
    b0: int,
    b1: int,
    b2: int,
    bat_percent: Optional[int],
    bat_charging: Optional[bool],
    rx: int = 128,
    ry: int = 128,
) -> _UnifiedInput:
    direction = _hat_to_direction(b0 & 0x0F)
    if direction is None:
        dx = lx - 128
        dy = ly - 128
        if abs(dy) >= DUALSENSE_STICK_THRESHOLD and abs(dy) >= abs(dx):
            direction = "up" if dy < 0 else "down"
        elif abs(dx) >= DUALSENSE_STICK_THRESHOLD:
            direction = "right" if dx > 0 else "left"

    confirm = bool(b0 & 0x20)  # Cruz
    back = bool(b0 & 0x40)     # Círculo
    tab_prev = bool(b1 & 0x01)  # L1
    tab_next = bool(b1 & 0x02)  # R1
    create_options = bool(b1 & 0x10) and bool(b1 & 0x20)
    ps_button = bool(b2 & 0x01)

    return _UnifiedInput(
        direction=direction,
        confirm=confirm,
        back=back,
        combo_held=(create_options or ps_button),
        battery_percent=bat_percent,
        battery_charging=bat_charging,
        tab_prev=tab_prev,
        tab_next=tab_next,
        rstick_x=_normalize_byte_axis(rx),
        rstick_y=_normalize_byte_axis(ry),
    )


def _decode_dualsense_battery(bat_byte: int) -> tuple[int, bool]:
    """Decodifica byte de batería DualSense (USB byte 53 / BT 0x31 byte 54)."""
    level_raw = bat_byte & 0x0F
    status = (bat_byte >> 4) & 0x0F
    charging = status == 0x1
    percent = 100 if status == 0x2 else min(100, level_raw * 10)
    return percent, charging


def _decode_dualshock4_battery(bat_byte: int) -> tuple[int, bool]:
    """Decodifica byte de batería DualShock 4 (USB byte 30 / BT 0x11 byte 32)."""
    level_raw = bat_byte & 0x0F
    cable = bool(bat_byte & 0x10)
    charging = cable and level_raw < 10
    percent = 100 if level_raw >= 10 else min(100, level_raw * 10)
    return percent, charging


def parse_dualsense_report(report: bytes, is_bluetooth: bool) -> Optional[_UnifiedInput]:
    """Parsea reportes HID de DualSense (USB 0x01 o Bluetooth extendido 0x31)."""
    if not report:
        return None
    report_id = report[0]
    bat_percent: Optional[int] = None
    bat_charging: Optional[bool] = None

    rx, ry = 128, 128
    if report_id == 0x31 and len(report) >= 55:
        lx, ly = report[2], report[3]
        rx, ry = report[4], report[5]
        b0, b1, b2 = report[9], report[10], report[11]
        bat_percent, bat_charging = _decode_dualsense_battery(report[54])
    elif report_id == 0x01 and not is_bluetooth and len(report) >= 54:
        lx, ly = report[1], report[2]
        rx, ry = report[3], report[4]
        b0, b1, b2 = report[8], report[9], report[10]
        bat_percent, bat_charging = _decode_dualsense_battery(report[53])
    elif report_id == 0x01 and is_bluetooth and len(report) >= 8:
        lx, ly = report[1], report[2]
        rx, ry = report[3], report[4]
        b0, b1, b2 = report[5], report[6], report[7]
    else:
        return None

    return _decode_sony_stick_and_buttons(lx, ly, b0, b1, b2, bat_percent, bat_charging, rx=rx, ry=ry)


def parse_dualshock4_report(report: bytes, is_bluetooth: bool) -> Optional[_UnifiedInput]:
    """Parsea reportes HID de DualShock 4 (USB 0x01 o Bluetooth extendido 0x11)."""
    if not report:
        return None
    report_id = report[0]
    bat_percent: Optional[int] = None
    bat_charging: Optional[bool] = None

    rx, ry = 128, 128
    if report_id == 0x11 and len(report) >= 33:
        lx, ly = report[3], report[4]
        rx, ry = report[5], report[6]
        b0, b1, b2 = report[7], report[8], report[9]
        bat_percent, bat_charging = _decode_dualshock4_battery(report[32])
    elif report_id == 0x01 and not is_bluetooth and len(report) >= 31:
        lx, ly = report[1], report[2]
        rx, ry = report[3], report[4]
        b0, b1, b2 = report[5], report[6], report[7]
        bat_percent, bat_charging = _decode_dualshock4_battery(report[30])
    elif report_id == 0x01 and is_bluetooth and len(report) >= 8:
        lx, ly = report[1], report[2]
        rx, ry = report[3], report[4]
        b0, b1, b2 = report[5], report[6], report[7]
    else:
        return None

    return _decode_sony_stick_and_buttons(lx, ly, b0, b1, b2, bat_percent, bat_charging, rx=rx, ry=ry)


def parse_generic_hid_report(raw: bytes) -> Optional[_UnifiedInput]:
    """Parseo conservador de reportes HID estándar (stick/hat/botones básicos)."""
    if len(raw) < 7:
        return None
    lx, ly = raw[1], raw[2]
    b0 = raw[5] if len(raw) > 5 else 0x08
    b1 = raw[6] if len(raw) > 6 else 0
    direction = _hat_to_direction(b0 & 0x0F)
    if direction is None:
        dx = lx - 128
        dy = ly - 128
        if abs(dy) >= DUALSENSE_STICK_THRESHOLD and abs(dy) >= abs(dx):
            direction = "up" if dy < 0 else "down"
        elif abs(dx) >= DUALSENSE_STICK_THRESHOLD:
            direction = "right" if dx > 0 else "left"
    return _UnifiedInput(
        direction=direction,
        confirm=bool(b0 & 0x10) or bool(b0 & 0x20),
        back=bool(b0 & 0x40),
        combo_held=(bool(b1 & 0x10) and bool(b1 & 0x20)),
        battery_percent=None,
        battery_charging=False,
        tab_prev=bool(b1 & 0x01),
        tab_next=bool(b1 & 0x02),
    )


def _parse_xinput_state(gp: _XINPUT_GAMEPAD, bat_pct: Optional[int], charging: bool) -> _UnifiedInput:
    buttons = int(gp.wButtons)
    direction: Optional[str] = None
    if buttons & _XINPUT_GAMEPAD_DPAD_UP:
        direction = "up"
    elif buttons & _XINPUT_GAMEPAD_DPAD_DOWN:
        direction = "down"
    elif buttons & _XINPUT_GAMEPAD_DPAD_LEFT:
        direction = "left"
    elif buttons & _XINPUT_GAMEPAD_DPAD_RIGHT:
        direction = "right"
    else:
        lx = int(gp.sThumbLX)
        ly = int(gp.sThumbLY)
        if abs(ly) >= XINPUT_STICK_THRESHOLD and abs(ly) >= abs(lx):
            direction = "up" if ly > 0 else "down"
        elif abs(lx) >= XINPUT_STICK_THRESHOLD:
            direction = "right" if lx > 0 else "left"

    rx_raw = max(-1.0, min(1.0, float(gp.sThumbRX) / 32767.0))
    ry_raw = max(-1.0, min(1.0, -float(gp.sThumbRY) / 32767.0))
    rx_f = 0.0 if abs(rx_raw) < 0.25 else rx_raw
    ry_f = 0.0 if abs(ry_raw) < 0.25 else ry_raw

    combo_held = (buttons & (_XINPUT_GAMEPAD_BACK | _XINPUT_GAMEPAD_START)) == (
        _XINPUT_GAMEPAD_BACK | _XINPUT_GAMEPAD_START
    )
    return _UnifiedInput(
        direction=direction,
        confirm=bool(buttons & _XINPUT_GAMEPAD_A),
        back=bool(buttons & _XINPUT_GAMEPAD_B),
        combo_held=combo_held,
        battery_percent=bat_pct,
        battery_charging=charging,
        tab_prev=bool(buttons & _XINPUT_GAMEPAD_LEFT_SHOULDER),
        tab_next=bool(buttons & _XINPUT_GAMEPAD_RIGHT_SHOULDER),
        guide_pressed=bool(buttons & _XINPUT_GAMEPAD_GUIDE),
        rstick_x=rx_f,
        rstick_y=ry_f,
    )


def _clamp_motor(val: float) -> float:
    return max(0.0, min(1.0, float(val)))


def build_dualsense_rumble_report(left: float, right: float, is_bluetooth: bool) -> bytes:
    """Construye el paquete HID de vibración para DualSense (USB 48B o BT 0x31 78B + CRC32)."""
    l_byte = max(0, min(255, int(round(_clamp_motor(left) * 255.0))))
    r_byte = max(0, min(255, int(round(_clamp_motor(right) * 255.0))))
    if is_bluetooth:
        buf = bytearray(78)
        buf[0] = 0x31
        buf[1] = 0x02
        buf[2] = 0x03
        buf[3] = 0x00
        buf[4] = r_byte
        buf[5] = l_byte
        crc = zlib.crc32(b"\xa2" + bytes(buf[:74])) & 0xFFFFFFFF
        buf[74:78] = crc.to_bytes(4, "little")
        return bytes(buf)
    buf = bytearray(48)
    buf[0] = 0x02
    buf[1] = 0x03
    buf[2] = 0x00
    buf[3] = r_byte
    buf[4] = l_byte
    return bytes(buf)


def build_dualshock4_rumble_report(left: float, right: float, is_bluetooth: bool) -> bytes:
    """Construye el paquete HID de vibración para DualShock 4 (USB 32B o BT 0x11 78B + CRC32)."""
    l_byte = max(0, min(255, int(round(_clamp_motor(left) * 255.0))))
    r_byte = max(0, min(255, int(round(_clamp_motor(right) * 255.0))))
    if is_bluetooth:
        buf = bytearray(78)
        buf[0] = 0x11
        buf[1] = 0xC0
        buf[3] = 0x01
        buf[6] = r_byte
        buf[7] = l_byte
        crc = zlib.crc32(b"\xa2" + bytes(buf[:74])) & 0xFFFFFFFF
        buf[74:78] = crc.to_bytes(4, "little")
        return bytes(buf)
    buf = bytearray(32)
    buf[0] = 0x05
    buf[1] = 0x01
    buf[4] = r_byte
    buf[5] = l_byte
    return bytes(buf)
