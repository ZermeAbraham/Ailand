"""Módulo 2 de Ailand: monitor de controles (DualSense/DualShock 4 HID + XInput) y audio Bluetooth.

Combina detección nativa de conexión/desconexión mediante ``WM_DEVICECHANGE``,
backend HID nativo para mandos Sony (DualSense y DualShock 4, por USB y
Bluetooth simultáneamente vía ``hid.dll`` + ``setupapi.dll`` en modo compartido
no exclusivo), soporte XInput (``xinput1_4.dll``) y lectura lenta cada 45 s
de batería de audífonos Bluetooth vía Windows PnP (``SetupAPI`` / ``CfgMgr32``),
usando exclusivamente librería estándar, ``ctypes`` y ``PySide6.QtCore``.
"""

from __future__ import annotations

import ctypes
import logging
import os
import signal
import sys
import threading
import time
import zlib
from ctypes import wintypes
from dataclasses import dataclass
from typing import Callable, Optional

from PySide6.QtCore import QCoreApplication, QObject, Qt, QTimer, Signal, Slot

log = logging.getLogger("ailand.gamepad_monitor")

# ---------------------------------------------------------------------------
# Constantes de sondeo y tiempos
# ---------------------------------------------------------------------------

ACTIVE_POLL_MS = 50
BATTERY_IDLE_POLL_MS = 2000
NO_CONTROLLER_CHECK_MS = 750
BT_AUDIO_POLL_MS = 10_000
HOTPLUG_DEBOUNCE_MS = 350
XINPUT_SCAN_INTERVAL_SEC = 0.50
HID_LIVENESS_INTERVAL_SEC = 1.50

COMBO_HOLD_MS = 500
NAV_REPEAT_DELAY_MS = 380
NAV_REPEAT_INTERVAL_MS = 140
XINPUT_STICK_THRESHOLD = 16000
DUALSENSE_STICK_THRESHOLD = 64

SONY_VID = 0x054C
GAMESIR_VID = 0x3537
GAMESIR_DONGLE_PIDS: dict[int, str] = {
    0x100B: "GameSir Cyclone 2",
    0x1040: "GameSir Cyclone 2",
    0x0575: "GameSir Cyclone 2",
}
XINPUT_FRIENDLY_BY_VID_PID: dict[tuple[int, int], tuple[str, str]] = {
    (0x3537, 0x100B): ("GameSir Cyclone 2", "2.4G / XInput"),
    (0x3537, 0x1040): ("GameSir Cyclone 2", "2.4G / XInput"),
    (0x3537, 0x0575): ("GameSir Cyclone 2", "2.4G / XInput"),
    (0x2DC8, 0x310A): ("8BitDo Controller", "2.4G / XInput"),
    (0x045E, 0x0B12): ("Xbox Wireless", "Xbox / XInput"),
    (0x045E, 0x02FF): ("Xbox Wireless", "Xbox / XInput"),
    (0x045E, 0x02EA): ("Xbox One Controller", "USB / XInput"),
    (0x045E, 0x028E): ("Xbox 360 Controller", "USB / XInput"),
}
DUALSENSE_PIDS: dict[int, str] = {
    0x0CE6: "DualSense",
    0x0DF2: "DualSense Edge",
}
SONY_HID_PIDS: dict[int, tuple[str, str]] = {
    0x0CE6: ("DualSense", "dualsense"),
    0x0DF2: ("DualSense Edge", "dualsense"),
    0x05C4: ("DualShock 4", "ds4"),
    0x09CC: ("DualShock 4", "ds4"),
}
_SONY_PID_HEX = ("0ce6", "0df2", "05c4", "09cc")

# ---------------------------------------------------------------------------
# Estructuras y constantes Win32 compartidas
# ---------------------------------------------------------------------------

_INVALID_HANDLE_VALUE = wintypes.HANDLE(-1).value
_ERROR_SUCCESS = 0
_ERROR_IO_PENDING = 997
_WAIT_OBJECT_0 = 0x00000000

_GENERIC_READ = 0x80000000
_GENERIC_WRITE = 0x40000000
_FILE_SHARE_READ = 0x00000001
_FILE_SHARE_WRITE = 0x00000002
_OPEN_EXISTING = 3
_FILE_FLAG_OVERLAPPED = 0x40000000

_DIGCF_PRESENT = 0x00000002
_DIGCF_ALLCLASSES = 0x00000004
_DIGCF_DEVICEINTERFACE = 0x00000010

_WM_DEVICECHANGE = 0x0219
_WM_INPUT = 0x00FF
_DBT_DEVNODES_CHANGED = 0x0007
_DBT_DEVICEARRIVAL = 0x8000
_DBT_DEVICEREMOVECOMPLETE = 0x8004
_DBT_DEVTYP_DEVICEINTERFACE = 0x00000005
_DEVICE_NOTIFY_WINDOW_HANDLE = 0x00000000
_DEVICE_NOTIFY_ALL_INTERFACE_CLASSES = 0x00000004
_RIDEV_REMOVE = 0x00000001
_RIDEV_INPUTSINK = 0x00000100
_RID_INPUT = 0x10000003
_RIM_TYPEHID = 2

_CR_SUCCESS = 0
_DEVPROP_TYPE_BYTE = 3
_DEVPROP_TYPE_INT32 = 6
_DEVPROP_TYPE_UINT32 = 7
_DEVPROP_TYPE_BOOLEAN = 17
_DEVPROP_TYPE_STRING = 18

_AUDIO_SERVICE_UUIDS = (
    "0000110b",  # A2DP Sink
    "0000110c",  # AVRCP Target
    "0000110e",  # AVRCP Controller
    "0000111e",  # Hands-Free Profile (HFP)
    "00001108",  # Headset Profile (HSP)
    "0000184e",  # LE Audio ASCS
    "00001850",  # LE Audio PACS
)


class _GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", wintypes.DWORD),
        ("Data2", wintypes.WORD),
        ("Data3", wintypes.WORD),
        ("Data4", ctypes.c_ubyte * 8),
    ]


class _DEVPROPKEY(ctypes.Structure):
    _fields_ = [
        ("fmtid", _GUID),
        ("pid", wintypes.ULONG),
    ]


class _SP_DEVINFO_DATA(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("ClassGuid", _GUID),
        ("DevInst", wintypes.DWORD),
        ("Reserved", ctypes.c_size_t),
    ]


class _SP_DEVICE_INTERFACE_DATA(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("InterfaceClassGuid", _GUID),
        ("Flags", wintypes.DWORD),
        ("Reserved", ctypes.c_size_t),
    ]


class _HIDD_ATTRIBUTES(ctypes.Structure):
    _fields_ = [
        ("Size", wintypes.ULONG),
        ("VendorID", wintypes.USHORT),
        ("ProductID", wintypes.USHORT),
        ("VersionNumber", wintypes.USHORT),
    ]


class _HIDP_CAPS(ctypes.Structure):
    _fields_ = [
        ("Usage", wintypes.USHORT),
        ("UsagePage", wintypes.USHORT),
        ("InputReportByteLength", wintypes.USHORT),
        ("OutputReportByteLength", wintypes.USHORT),
        ("FeatureReportByteLength", wintypes.USHORT),
        ("Reserved", wintypes.USHORT * 17),
        ("NumberLinkCollectionNodes", wintypes.USHORT),
        ("NumberInputButtonCaps", wintypes.USHORT),
        ("NumberInputValueCaps", wintypes.USHORT),
        ("NumberInputDataIndices", wintypes.USHORT),
        ("NumberOutputButtonCaps", wintypes.USHORT),
        ("NumberOutputValueCaps", wintypes.USHORT),
        ("NumberOutputDataIndices", wintypes.USHORT),
        ("NumberFeatureButtonCaps", wintypes.USHORT),
        ("NumberFeatureValueCaps", wintypes.USHORT),
        ("NumberFeatureDataIndices", wintypes.USHORT),
    ]


class _OVERLAPPED(ctypes.Structure):
    _fields_ = [
        ("Internal", ctypes.c_size_t),
        ("InternalHigh", ctypes.c_size_t),
        ("Offset", wintypes.DWORD),
        ("OffsetHigh", wintypes.DWORD),
        ("hEvent", wintypes.HANDLE),
    ]


_WNDPROC = ctypes.WINFUNCTYPE(
    ctypes.c_ssize_t,
    wintypes.HWND,
    wintypes.UINT,
    wintypes.WPARAM,
    wintypes.LPARAM,
)


class _WNDCLASSW(ctypes.Structure):
    _fields_ = [
        ("style", wintypes.UINT),
        ("lpfnWndProc", _WNDPROC),
        ("cbClsExtra", ctypes.c_int),
        ("cbWndExtra", ctypes.c_int),
        ("hInstance", wintypes.HINSTANCE),
        ("hIcon", wintypes.HICON),
        ("hCursor", wintypes.HANDLE),
        ("hbrBackground", wintypes.HBRUSH),
        ("lpszMenuName", wintypes.LPCWSTR),
        ("lpszClassName", wintypes.LPCWSTR),
    ]


class _DEV_BROADCAST_DEVICEINTERFACE_W(ctypes.Structure):
    _fields_ = [
        ("dbcc_size", wintypes.DWORD),
        ("dbcc_devicetype", wintypes.DWORD),
        ("dbcc_reserved", wintypes.DWORD),
        ("dbcc_classguid", _GUID),
        ("dbcc_name", wintypes.WCHAR * 1),
    ]


class _RAWINPUTDEVICE(ctypes.Structure):
    _fields_ = [
        ("usUsagePage", wintypes.USHORT),
        ("usUsage", wintypes.USHORT),
        ("dwFlags", wintypes.DWORD),
        ("hwndTarget", wintypes.HWND),
    ]


class _RAWINPUTHEADER(ctypes.Structure):
    _fields_ = [
        ("dwType", wintypes.DWORD),
        ("dwSize", wintypes.DWORD),
        ("hDevice", wintypes.HANDLE),
        ("wParam", wintypes.WPARAM),
    ]


class _RAWHID_HDR(ctypes.Structure):
    _fields_ = [
        ("dwSizeHid", wintypes.DWORD),
        ("dwCount", wintypes.DWORD),
    ]


def is_raw_consumer_home_report(raw_bytes: bytes) -> bool:
    """Detecta reporte HID Consumer Control AC Home (0x0223) dentro de tramas cortas."""
    if not raw_bytes or len(raw_bytes) > 12:
        return False
    # En reportes HID Consumer Control (con o sin Report ID inicial), AC Home = 0x0223 little-endian
    for idx in range(0, len(raw_bytes) - 1):
        if raw_bytes[idx] == 0x23 and raw_bytes[idx + 1] == 0x02:
            return True
    return False


def _make_guid(d1: int, d2: int, d3: int, d4_hex: str) -> _GUID:
    return _GUID(d1, d2, d3, (ctypes.c_ubyte * 8)(*bytes.fromhex(d4_hex)))


_DEVPKEY_BT_BATTERY_LEVEL = _DEVPROPKEY(
    _make_guid(0x104EA319, 0x6EE2, 0x4701, "BD478DDBF425BBE5"),
    2,
)
_DEVPKEY_DEVICE_DESC = _DEVPROPKEY(
    _make_guid(0xA45C254E, 0xDF1C, 0x4EFD, "802067D146A850E0"),
    2,
)
_DEVPKEY_DEVICE_CLASS = _DEVPROPKEY(
    _make_guid(0xA45C254E, 0xDF1C, 0x4EFD, "802067D146A850E0"),
    9,
)
_DEVPKEY_DEVICE_FRIENDLY_NAME = _DEVPROPKEY(
    _make_guid(0xA45C254E, 0xDF1C, 0x4EFD, "802067D146A850E0"),
    14,
)
_DEVPKEY_DEVICE_INSTANCE_ID = _DEVPROPKEY(
    _make_guid(0x78C34FC8, 0x104A, 0x4ACA, "9EA4524D52996E57"),
    256,
)
_DEVPKEY_DEVICE_CONTAINER_ID = _DEVPROPKEY(
    _make_guid(0x8C7ED206, 0x3F8A, 0x4827, "B3ABAE9E1FAEFC6C"),
    2,
)
_DEVPKEY_DEVICE_IS_CONNECTED = _DEVPROPKEY(
    _make_guid(0x83DA6326, 0x97A6, 0x4088, "9453A1923F573B29"),
    15,
)

# ---------------------------------------------------------------------------
# DLLs Win32 aisladas y firmas explícitas
# ---------------------------------------------------------------------------

_user32 = ctypes.WinDLL("user32", use_last_error=True)
_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_setupapi = ctypes.WinDLL("setupapi", use_last_error=True)
_cfgmgr32 = ctypes.WinDLL("cfgmgr32", use_last_error=True)
_hid = ctypes.WinDLL("hid", use_last_error=True)

_user32.RegisterClassW.argtypes = [ctypes.POINTER(_WNDCLASSW)]
_user32.RegisterClassW.restype = wintypes.ATOM

_user32.UnregisterClassW.argtypes = [wintypes.LPCWSTR, wintypes.HINSTANCE]
_user32.UnregisterClassW.restype = wintypes.BOOL

_user32.CreateWindowExW.argtypes = [
    wintypes.DWORD,
    wintypes.LPCWSTR,
    wintypes.LPCWSTR,
    wintypes.DWORD,
    ctypes.c_int,
    ctypes.c_int,
    ctypes.c_int,
    ctypes.c_int,
    wintypes.HWND,
    wintypes.HMENU,
    wintypes.HINSTANCE,
    wintypes.LPVOID,
]
_user32.CreateWindowExW.restype = wintypes.HWND

_user32.DestroyWindow.argtypes = [wintypes.HWND]
_user32.DestroyWindow.restype = wintypes.BOOL

_user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
_user32.DefWindowProcW.restype = ctypes.c_ssize_t

_user32.RegisterDeviceNotificationW.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD]
_user32.RegisterDeviceNotificationW.restype = wintypes.HANDLE

_user32.UnregisterDeviceNotification.argtypes = [wintypes.HANDLE]
_user32.UnregisterDeviceNotification.restype = wintypes.BOOL

_user32.RegisterRawInputDevices.argtypes = [ctypes.POINTER(_RAWINPUTDEVICE), wintypes.UINT, wintypes.UINT]
_user32.RegisterRawInputDevices.restype = wintypes.BOOL

_user32.GetRawInputData.argtypes = [
    ctypes.c_void_p,
    wintypes.UINT,
    ctypes.c_void_p,
    ctypes.POINTER(wintypes.UINT),
    wintypes.UINT,
]
_user32.GetRawInputData.restype = wintypes.UINT

_kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
_kernel32.GetModuleHandleW.restype = wintypes.HMODULE

_kernel32.CreateFileW.argtypes = [
    wintypes.LPCWSTR,
    wintypes.DWORD,
    wintypes.DWORD,
    ctypes.c_void_p,
    wintypes.DWORD,
    wintypes.DWORD,
    wintypes.HANDLE,
]
_kernel32.CreateFileW.restype = wintypes.HANDLE

_kernel32.ReadFile.argtypes = [
    wintypes.HANDLE,
    ctypes.c_void_p,
    wintypes.DWORD,
    ctypes.POINTER(wintypes.DWORD),
    ctypes.POINTER(_OVERLAPPED),
]
_kernel32.ReadFile.restype = wintypes.BOOL

_kernel32.WriteFile.argtypes = [
    wintypes.HANDLE,
    ctypes.c_void_p,
    wintypes.DWORD,
    ctypes.POINTER(wintypes.DWORD),
    ctypes.POINTER(_OVERLAPPED),
]
_kernel32.WriteFile.restype = wintypes.BOOL

_kernel32.GetOverlappedResult.argtypes = [
    wintypes.HANDLE,
    ctypes.POINTER(_OVERLAPPED),
    ctypes.POINTER(wintypes.DWORD),
    wintypes.BOOL,
]
_kernel32.GetOverlappedResult.restype = wintypes.BOOL

_kernel32.CancelIoEx.argtypes = [wintypes.HANDLE, ctypes.POINTER(_OVERLAPPED)]
_kernel32.CancelIoEx.restype = wintypes.BOOL

_kernel32.CreateEventW.argtypes = [
    ctypes.c_void_p,
    wintypes.BOOL,
    wintypes.BOOL,
    wintypes.LPCWSTR,
]
_kernel32.CreateEventW.restype = wintypes.HANDLE

_kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
_kernel32.WaitForSingleObject.restype = wintypes.DWORD

_kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
_kernel32.CloseHandle.restype = wintypes.BOOL

_setupapi.SetupDiGetClassDevsW.argtypes = [
    ctypes.POINTER(_GUID),
    wintypes.LPCWSTR,
    wintypes.HWND,
    wintypes.DWORD,
]
_setupapi.SetupDiGetClassDevsW.restype = wintypes.HANDLE

_setupapi.SetupDiEnumDeviceInfo.argtypes = [
    wintypes.HANDLE,
    wintypes.DWORD,
    ctypes.POINTER(_SP_DEVINFO_DATA),
]
_setupapi.SetupDiEnumDeviceInfo.restype = wintypes.BOOL

_setupapi.SetupDiEnumDeviceInterfaces.argtypes = [
    wintypes.HANDLE,
    ctypes.c_void_p,
    ctypes.POINTER(_GUID),
    wintypes.DWORD,
    ctypes.POINTER(_SP_DEVICE_INTERFACE_DATA),
]
_setupapi.SetupDiEnumDeviceInterfaces.restype = wintypes.BOOL

_setupapi.SetupDiGetDeviceInterfaceDetailW.argtypes = [
    wintypes.HANDLE,
    ctypes.POINTER(_SP_DEVICE_INTERFACE_DATA),
    ctypes.c_void_p,
    wintypes.DWORD,
    ctypes.POINTER(wintypes.DWORD),
    ctypes.c_void_p,
]
_setupapi.SetupDiGetDeviceInterfaceDetailW.restype = wintypes.BOOL

_setupapi.SetupDiDestroyDeviceInfoList.argtypes = [wintypes.HANDLE]
_setupapi.SetupDiDestroyDeviceInfoList.restype = wintypes.BOOL

_cfgmgr32.CM_Get_DevNode_PropertyW.argtypes = [
    wintypes.DWORD,
    ctypes.POINTER(_DEVPROPKEY),
    ctypes.POINTER(wintypes.ULONG),
    ctypes.c_void_p,
    ctypes.POINTER(wintypes.ULONG),
    wintypes.ULONG,
]
_cfgmgr32.CM_Get_DevNode_PropertyW.restype = wintypes.DWORD

_hid.HidD_GetHidGuid.argtypes = [ctypes.POINTER(_GUID)]
_hid.HidD_GetHidGuid.restype = None

_hid.HidD_GetAttributes.argtypes = [wintypes.HANDLE, ctypes.POINTER(_HIDD_ATTRIBUTES)]
_hid.HidD_GetAttributes.restype = wintypes.BOOL

_hid.HidD_GetPreparsedData.argtypes = [wintypes.HANDLE, ctypes.POINTER(ctypes.c_void_p)]
_hid.HidD_GetPreparsedData.restype = wintypes.BOOL

_hid.HidD_FreePreparsedData.argtypes = [ctypes.c_void_p]
_hid.HidD_FreePreparsedData.restype = wintypes.BOOL

_hid.HidP_GetCaps.argtypes = [ctypes.c_void_p, ctypes.POINTER(_HIDP_CAPS)]
_hid.HidP_GetCaps.restype = ctypes.c_long

_hid.HidD_GetFeature.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.ULONG]
_hid.HidD_GetFeature.restype = wintypes.BOOL

_hid.HidD_FlushQueue.argtypes = [wintypes.HANDLE]
_hid.HidD_FlushQueue.restype = wintypes.BOOL

_hid.HidD_GetProductString.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.ULONG]
_hid.HidD_GetProductString.restype = wintypes.BOOL

# ---------------------------------------------------------------------------
# Capa XInput (xinput1_4.dll)
# ---------------------------------------------------------------------------

_XUSER_MAX_COUNT = 4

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

_BATTERY_DEVTYPE_GAMEPAD = 0x00
_BATTERY_TYPE_DISCONNECTED = 0x00
_BATTERY_TYPE_WIRED = 0x01
_BATTERY_LEVEL_EMPTY = 0x00
_BATTERY_LEVEL_LOW = 0x01
_BATTERY_LEVEL_MEDIUM = 0x02
_BATTERY_LEVEL_FULL = 0x03

_XINPUT_BATTERY_PERCENT: dict[int, int] = {
    _BATTERY_LEVEL_EMPTY: 5,
    _BATTERY_LEVEL_LOW: 25,
    _BATTERY_LEVEL_MEDIUM: 60,
    _BATTERY_LEVEL_FULL: 100,
}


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


class _XINPUT_STATE(ctypes.Structure):
    _fields_ = [
        ("dwPacketNumber", wintypes.DWORD),
        ("Gamepad", _XINPUT_GAMEPAD),
    ]


class _XINPUT_BATTERY_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("BatteryType", wintypes.BYTE),
        ("BatteryLevel", wintypes.BYTE),
    ]


class _XINPUT_VIBRATION(ctypes.Structure):
    _fields_ = [
        ("wLeftMotorSpeed", wintypes.WORD),
        ("wRightMotorSpeed", wintypes.WORD),
    ]


_xinput_get_state_ex = None


def _load_xinput_dll() -> Optional[ctypes.WinDLL]:
    global _xinput_get_state_ex
    for dll_name in ("xinput1_4", "xinput1_3", "xinput9_1_0"):
        try:
            dll = ctypes.WinDLL(dll_name)
        except OSError:
            continue
        if hasattr(dll, "XInputGetState"):
            dll.XInputGetState.argtypes = [wintypes.DWORD, ctypes.POINTER(_XINPUT_STATE)]
            dll.XInputGetState.restype = wintypes.DWORD
        if hasattr(dll, "XInputSetState"):
            dll.XInputSetState.argtypes = [wintypes.DWORD, ctypes.POINTER(_XINPUT_VIBRATION)]
            dll.XInputSetState.restype = wintypes.DWORD
        if dll_name in ("xinput1_4", "xinput1_3"):
            try:
                fn_proto = ctypes.WINFUNCTYPE(wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(_XINPUT_STATE))
                _xinput_get_state_ex = fn_proto((100, dll))
            except Exception:
                _xinput_get_state_ex = None
        if hasattr(dll, "XInputGetBatteryInformation"):
            dll.XInputGetBatteryInformation.argtypes = [
                wintypes.DWORD,
                wintypes.BYTE,
                ctypes.POINTER(_XINPUT_BATTERY_INFORMATION),
            ]
            dll.XInputGetBatteryInformation.restype = wintypes.DWORD
        return dll
    return None


_xinput = _load_xinput_dll()


def _is_valid_handle(handle: Optional[int]) -> bool:
    return bool(handle) and handle != _INVALID_HANDLE_VALUE


# ---------------------------------------------------------------------------
# Entrada unificada entre DualSense, DualShock 4 y XInput
# ---------------------------------------------------------------------------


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


# ---------------------------------------------------------------------------
# Backend Sony HID (hid.dll + setupapi.dll, no exclusivo)
# ---------------------------------------------------------------------------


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


class _SonyHidDevice:
    """Dispositivo HID Sony (DualSense / DualShock 4) en modo compartido."""

    def __init__(
        self,
        h_dev: int,
        path: str,
        name: str,
        family: str,
        is_bluetooth: bool,
        input_len: int,
        output_len: int = 0,
        can_write: bool = False,
    ) -> None:
        self._h_dev = h_dev
        self.path = path
        self.key = path.lower()
        self.short_name = name
        self.family = family
        self.is_bluetooth = is_bluetooth
        self.transport = "Bluetooth" if is_bluetooth else "USB"
        self.display_name = f"{name} ({self.transport})"
        self._buf_len = max(64, input_len)
        self._buf = (ctypes.c_ubyte * self._buf_len)()
        self._output_len = max(0, int(output_len))
        self._can_write = bool(can_write)
        self._h_event = _kernel32.CreateEventW(None, True, False, None)
        self._ov = _OVERLAPPED()
        self._ov.hEvent = self._h_event
        self._w_event = _kernel32.CreateEventW(None, True, False, None)
        self._w_ov = _OVERLAPPED()
        self._w_ov.hEvent = self._w_event
        self._read_pending = False
        self.disconnected = not _is_valid_handle(self._h_event)
        self.last_input: Optional[_UnifiedInput] = None
        if not self.disconnected:
            self._arm_read()

    def _arm_read(self) -> None:
        if self.disconnected or not _is_valid_handle(self._h_dev):
            return
        self._ov.Internal = 0
        self._ov.InternalHigh = 0
        self._ov.Offset = 0
        self._ov.OffsetHigh = 0
        self._ov.hEvent = self._h_event

        bytes_read = wintypes.DWORD(0)
        ctypes.set_last_error(0)
        ok = _kernel32.ReadFile(
            self._h_dev,
            self._buf,
            self._buf_len,
            ctypes.byref(bytes_read),
            ctypes.byref(self._ov),
        )
        if ok:
            self._read_pending = True
            return
        err = ctypes.get_last_error()
        if err == _ERROR_IO_PENDING:
            self._read_pending = True
        else:
            self._read_pending = False
            self.disconnected = True

    def poll_input(self, wait_ms: int = 0) -> Optional[_UnifiedInput]:
        """Lee el reporte más reciente (0 ms no bloqueante por defecto)."""
        if self.disconnected:
            return None
        if not self._read_pending:
            self._arm_read()
            return self.last_input

        wait_res = int(_kernel32.WaitForSingleObject(self._h_event, max(0, int(wait_ms))))
        if wait_res != _WAIT_OBJECT_0:
            return self.last_input

        n_read = wintypes.DWORD(0)
        ok = _kernel32.GetOverlappedResult(
            self._h_dev,
            ctypes.byref(self._ov),
            ctypes.byref(n_read),
            False,
        )
        self._read_pending = False
        if not ok or n_read.value == 0:
            self.disconnected = True
            return None

        raw = bytes(self._buf[: int(n_read.value)])
        _hid.HidD_FlushQueue(self._h_dev)
        self._arm_read()

        if self.family == "ds4":
            parsed = parse_dualshock4_report(raw, self.is_bluetooth)
        else:
            parsed = parse_dualsense_report(raw, self.is_bluetooth)

        if parsed is not None:
            self.last_input = parsed
        return self.last_input

    def is_alive(self) -> bool:
        """Verifica que el handle HID siga vivo en Windows (evita fantasmas Bluetooth)."""
        if self.disconnected or not _is_valid_handle(self._h_dev):
            return False
        attrs = _HIDD_ATTRIBUTES()
        attrs.Size = ctypes.sizeof(_HIDD_ATTRIBUTES)
        if not _hid.HidD_GetAttributes(self._h_dev, ctypes.byref(attrs)):
            self.disconnected = True
            return False
        return True

    def set_vibration(self, left: float, right: float) -> bool:
        """Envía paquete HID de vibración no bloqueante (USB/Bluetooth) sin frenar la UI."""
        if not self._can_write or self.disconnected or not _is_valid_handle(self._h_dev):
            return False
        if not _is_valid_handle(self._w_event):
            return False
        if self.family == "ds4":
            pkt = build_dualshock4_rumble_report(left, right, self.is_bluetooth)
        else:
            pkt = build_dualsense_rumble_report(left, right, self.is_bluetooth)
        if self._output_len > len(pkt):
            pkt = pkt + b"\x00" * (self._output_len - len(pkt))

        buf = (ctypes.c_ubyte * len(pkt)).from_buffer_copy(pkt)
        self._w_ov.Internal = 0
        self._w_ov.InternalHigh = 0
        self._w_ov.Offset = 0
        self._w_ov.OffsetHigh = 0
        self._w_ov.hEvent = self._w_event
        written = wintypes.DWORD(0)
        ctypes.set_last_error(0)
        ok = _kernel32.WriteFile(
            self._h_dev,
            buf,
            len(pkt),
            ctypes.byref(written),
            ctypes.byref(self._w_ov),
        )
        if ok:
            return True
        if ctypes.get_last_error() != _ERROR_IO_PENDING:
            return False
        wait_res = int(_kernel32.WaitForSingleObject(self._w_event, 12))
        if wait_res == _WAIT_OBJECT_0:
            return bool(_kernel32.GetOverlappedResult(self._h_dev, ctypes.byref(self._w_ov), ctypes.byref(written), False))
        _kernel32.CancelIoEx(self._h_dev, ctypes.byref(self._w_ov))
        return False

    def close(self) -> None:
        if self._can_write and not self.disconnected and _is_valid_handle(self._h_dev):
            try:
                self.set_vibration(0.0, 0.0)
            except Exception:
                pass
        if _is_valid_handle(self._h_dev):
            if self._read_pending:
                _kernel32.CancelIoEx(self._h_dev, ctypes.byref(self._ov))
                if _is_valid_handle(self._h_event):
                    _kernel32.WaitForSingleObject(self._h_event, 100)
                self._read_pending = False
            _kernel32.CloseHandle(self._h_dev)
            self._h_dev = 0
        if _is_valid_handle(self._h_event):
            _kernel32.CloseHandle(self._h_event)
            self._h_event = 0
        if _is_valid_handle(self._w_event):
            _kernel32.CloseHandle(self._w_event)
            self._w_event = 0
        self.disconnected = True


class _GenericHidDevice:
    """Controlador HID estándar genérico (UsagePage=0x01, Usage=0x04/0x05) no-Sony y no-XInput."""

    def __init__(
        self,
        h_dev: int,
        path: str,
        name: str,
        is_bluetooth: bool,
        input_len: int,
    ) -> None:
        self._h_dev = h_dev
        self.path = path
        self.key = f"ghid::{path.lower()}"
        self.short_name = name
        self.is_bluetooth = is_bluetooth
        self.transport = "Bluetooth" if is_bluetooth else "USB / HID"
        self.display_name = f"{name} ({self.transport})"
        self._buf_len = max(64, input_len)
        self._buf = (ctypes.c_ubyte * self._buf_len)()
        self._h_event = _kernel32.CreateEventW(None, True, False, None)
        self._ov = _OVERLAPPED()
        self._ov.hEvent = self._h_event
        self._read_pending = False
        self.disconnected = not _is_valid_handle(self._h_event)
        self.last_input: Optional[_UnifiedInput] = None
        if not self.disconnected:
            self._arm_read()

    def _arm_read(self) -> None:
        if self.disconnected or not _is_valid_handle(self._h_dev):
            return
        self._ov.Internal = 0
        self._ov.InternalHigh = 0
        self._ov.Offset = 0
        self._ov.OffsetHigh = 0
        self._ov.hEvent = self._h_event

        bytes_read = wintypes.DWORD(0)
        ctypes.set_last_error(0)
        ok = _kernel32.ReadFile(
            self._h_dev,
            self._buf,
            self._buf_len,
            ctypes.byref(bytes_read),
            ctypes.byref(self._ov),
        )
        if ok:
            self._read_pending = True
            return
        err = ctypes.get_last_error()
        if err == _ERROR_IO_PENDING:
            self._read_pending = True
        else:
            self._read_pending = False
            self.disconnected = True

    def is_alive(self) -> bool:
        if self.disconnected or not _is_valid_handle(self._h_dev):
            return False
        attrs = _HIDD_ATTRIBUTES()
        attrs.Size = ctypes.sizeof(_HIDD_ATTRIBUTES)
        if not _hid.HidD_GetAttributes(self._h_dev, ctypes.byref(attrs)):
            self.disconnected = True
            return False
        return True

    def poll_input(self, wait_ms: int = 0) -> Optional[_UnifiedInput]:
        if self.disconnected:
            return None
        if not self._read_pending:
            self._arm_read()
            return self.last_input

        wait_res = int(_kernel32.WaitForSingleObject(self._h_event, max(0, int(wait_ms))))
        if wait_res != _WAIT_OBJECT_0:
            return self.last_input

        n_read = wintypes.DWORD(0)
        ok = _kernel32.GetOverlappedResult(
            self._h_dev,
            ctypes.byref(self._ov),
            ctypes.byref(n_read),
            False,
        )
        self._read_pending = False
        if not ok or n_read.value == 0:
            self.disconnected = True
            return None

        raw = bytes(self._buf[: int(n_read.value)])
        _hid.HidD_FlushQueue(self._h_dev)
        self._arm_read()

        if len(raw) >= 7:
            # Parseo conservador estándar HID (stick/hat/botones básicos)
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
            self.last_input = _UnifiedInput(
                direction=direction,
                confirm=bool(b0 & 0x10) or bool(b0 & 0x20),
                back=bool(b0 & 0x40),
                combo_held=(bool(b1 & 0x10) and bool(b1 & 0x20)),
                battery_percent=None,
                battery_charging=False,
                tab_prev=bool(b1 & 0x01),
                tab_next=bool(b1 & 0x02),
            )
        return self.last_input

    def set_vibration(self, left: float, right: float) -> bool:
        """Envía paquete HID de vibración no bloqueante (USB/Bluetooth) sin frenar la UI."""
        if not self._can_write or self.disconnected or not _is_valid_handle(self._h_dev):
            return False
        if not _is_valid_handle(self._w_event):
            return False
        if self.family == "ds4":
            pkt = build_dualshock4_rumble_report(left, right, self.is_bluetooth)
        else:
            pkt = build_dualsense_rumble_report(left, right, self.is_bluetooth)
        if self._output_len > len(pkt):
            pkt = pkt + b"\x00" * (self._output_len - len(pkt))

        buf = (ctypes.c_ubyte * len(pkt)).from_buffer_copy(pkt)
        self._w_ov.Internal = 0
        self._w_ov.InternalHigh = 0
        self._w_ov.Offset = 0
        self._w_ov.OffsetHigh = 0
        self._w_ov.hEvent = self._w_event
        written = wintypes.DWORD(0)
        ctypes.set_last_error(0)
        ok = _kernel32.WriteFile(
            self._h_dev,
            buf,
            len(pkt),
            ctypes.byref(written),
            ctypes.byref(self._w_ov),
        )
        if ok:
            return True
        if ctypes.get_last_error() != _ERROR_IO_PENDING:
            return False
        wait_res = int(_kernel32.WaitForSingleObject(self._w_event, 12))
        if wait_res == _WAIT_OBJECT_0:
            return bool(_kernel32.GetOverlappedResult(self._h_dev, ctypes.byref(self._w_ov), ctypes.byref(written), False))
        _kernel32.CancelIoEx(self._h_dev, ctypes.byref(self._w_ov))
        return False

    def close(self) -> None:
        if self._can_write and not self.disconnected and _is_valid_handle(self._h_dev):
            try:
                self.set_vibration(0.0, 0.0)
            except Exception:
                pass
        if _is_valid_handle(self._h_dev):
            if self._read_pending:
                _kernel32.CancelIoEx(self._h_dev, ctypes.byref(self._ov))
                if _is_valid_handle(self._h_event):
                    _kernel32.WaitForSingleObject(self._h_event, 100)
                self._read_pending = False
            _kernel32.CloseHandle(self._h_dev)
            self._h_dev = 0
        if _is_valid_handle(self._h_event):
            _kernel32.CloseHandle(self._h_event)
            self._h_event = 0
        if _is_valid_handle(self._w_event):
            _kernel32.CloseHandle(self._w_event)
            self._w_event = 0
        self.disconnected = True


def _connected_bt_macs_map() -> dict[str, bool]:
    """Devuelve mapa mac_lower -> is_connected para nodos Bluetooth BTHENUM/BTHLE\\DEV_*."""
    h_dev_info = _setupapi.SetupDiGetClassDevsW(
        None,
        None,
        None,
        _DIGCF_PRESENT | _DIGCF_ALLCLASSES,
    )
    if not _is_valid_handle(h_dev_info):
        return {}

    mac_conn: dict[str, bool] = {}
    try:
        dev_data = _SP_DEVINFO_DATA()
        dev_data.cbSize = ctypes.sizeof(_SP_DEVINFO_DATA)
        idx = 0
        while _setupapi.SetupDiEnumDeviceInfo(h_dev_info, idx, ctypes.byref(dev_data)):
            idx += 1
            dev_inst = int(dev_data.DevInst)
            iid = _get_devnode_str(dev_inst, _DEVPKEY_DEVICE_INSTANCE_ID)
            iid_upper = iid.upper()
            if not iid_upper.startswith(("BTHENUM\\DEV_", "BTHLE\\DEV_")):
                continue
            conn = _get_devnode_bool(dev_inst, _DEVPKEY_DEVICE_IS_CONNECTED)
            if conn is None:
                continue
            # Extraer MAC de BTHENUM\DEV_D42F4BDD4970\... o BTHLE\DEV_...
            tail = iid_upper.split("\\", 2)[1]
            mac = tail.replace("DEV_", "").split("_")[-1].lower()
            if len(mac) == 12:
                mac_conn[mac] = bool(conn)
    finally:
        _setupapi.SetupDiDestroyDeviceInfoList(h_dev_info)
    return mac_conn


def _bt_path_is_disconnected(path_lower: str, bt_macs: dict[str, bool]) -> bool:
    """Devuelve True si la ruta pertenece a un dispositivo Bluetooth con IsConnected=False."""
    if not bt_macs:
        return False
    is_bt_path = ("{00001124-" in path_lower) or ("bth" in path_lower)
    if not is_bt_path:
        return False
    for mac, is_conn in bt_macs.items():
        if mac in path_lower:
            return not is_conn
    return False


def _read_hid_product_name(h_dev: int) -> str:
    buf = ctypes.create_unicode_buffer(128)
    if _hid.HidD_GetProductString(h_dev, buf, 256):
        return buf.value.strip()
    return ""


def _enumerate_hid_controllers(
    existing_sony_keys: set[str],
    existing_generic_keys: Optional[set[str]] = None,
) -> tuple[set[str], list[_SonyHidDevice], set[str], list[_GenericHidDevice]]:
    """Enumera controles Sony HID (DualSense/DS4) y gamepads HID genéricos (no-XInput)."""
    hid_guid = _GUID()
    _hid.HidD_GetHidGuid(ctypes.byref(hid_guid))

    h_dev_info = _setupapi.SetupDiGetClassDevsW(
        ctypes.byref(hid_guid),
        None,
        None,
        _DIGCF_PRESENT | _DIGCF_DEVICEINTERFACE,
    )
    if not _is_valid_handle(h_dev_info):
        return set(), [], set(), []

    bt_macs = _connected_bt_macs_map()
    existing_gen = existing_generic_keys or set()

    present_sony_keys: set[str] = set()
    new_sony: list[_SonyHidDevice] = []
    present_gen_keys: set[str] = set()
    new_gen: list[_GenericHidDevice] = []
    cb_detail = 8 if ctypes.sizeof(ctypes.c_void_p) == 8 else 6

    try:
        iface = _SP_DEVICE_INTERFACE_DATA()
        iface.cbSize = ctypes.sizeof(_SP_DEVICE_INTERFACE_DATA)
        idx = 0
        while _setupapi.SetupDiEnumDeviceInterfaces(
            h_dev_info,
            None,
            ctypes.byref(hid_guid),
            idx,
            ctypes.byref(iface),
        ):
            idx += 1
            req_size = wintypes.DWORD(0)
            _setupapi.SetupDiGetDeviceInterfaceDetailW(
                h_dev_info,
                ctypes.byref(iface),
                None,
                0,
                ctypes.byref(req_size),
                None,
            )
            if req_size.value <= 4:
                continue

            buf = ctypes.create_string_buffer(int(req_size.value))
            ctypes.cast(buf, ctypes.POINTER(wintypes.DWORD))[0] = cb_detail
            if not _setupapi.SetupDiGetDeviceInterfaceDetailW(
                h_dev_info,
                ctypes.byref(iface),
                buf,
                req_size.value,
                None,
                None,
            ):
                continue

            path = ctypes.wstring_at(ctypes.addressof(buf) + 4)
            path_lower = path.lower()
            if _bt_path_is_disconnected(path_lower, bt_macs):
                continue

            is_sony_candidate = "054c" in path_lower and any(p in path_lower for p in _SONY_PID_HEX)
            if is_sony_candidate and path_lower in existing_sony_keys:
                present_sony_keys.add(path_lower)
                continue

            gen_key = f"ghid::{path_lower}"
            if not is_sony_candidate and gen_key in existing_gen:
                present_gen_keys.add(gen_key)
                continue

            # Descartar rápido rutas XInput ('ig_') o virtuales sintéticas para no abrir handles extra
            if "ig_" in path_lower or "synthetic" in path_lower:
                continue

            can_write = False
            if is_sony_candidate:
                h_dev = _kernel32.CreateFileW(
                    path,
                    _GENERIC_READ | _GENERIC_WRITE,
                    _FILE_SHARE_READ | _FILE_SHARE_WRITE,
                    None,
                    _OPEN_EXISTING,
                    _FILE_FLAG_OVERLAPPED,
                    None,
                )
                if _is_valid_handle(h_dev):
                    can_write = True
                else:
                    h_dev = _kernel32.CreateFileW(
                        path,
                        _GENERIC_READ,
                        _FILE_SHARE_READ | _FILE_SHARE_WRITE,
                        None,
                        _OPEN_EXISTING,
                        _FILE_FLAG_OVERLAPPED,
                        None,
                    )
            else:
                h_dev = _kernel32.CreateFileW(
                    path,
                    _GENERIC_READ,
                    _FILE_SHARE_READ | _FILE_SHARE_WRITE,
                    None,
                    _OPEN_EXISTING,
                    _FILE_FLAG_OVERLAPPED,
                    None,
                )
            if not _is_valid_handle(h_dev):
                continue

            attrs = _HIDD_ATTRIBUTES()
            attrs.Size = ctypes.sizeof(_HIDD_ATTRIBUTES)
            if not _hid.HidD_GetAttributes(h_dev, ctypes.byref(attrs)):
                _kernel32.CloseHandle(h_dev)
                continue

            vid = int(attrs.VendorID)
            pid = int(attrs.ProductID)

            preparsed = ctypes.c_void_p()
            if not _hid.HidD_GetPreparsedData(h_dev, ctypes.byref(preparsed)):
                _kernel32.CloseHandle(h_dev)
                continue
            try:
                caps = _HIDP_CAPS()
                status = int(_hid.HidP_GetCaps(preparsed, ctypes.byref(caps)))
            finally:
                _hid.HidD_FreePreparsedData(preparsed)

            if status < 0:
                _kernel32.CloseHandle(h_dev)
                continue

            if vid == SONY_VID and pid in SONY_HID_PIDS:
                if caps.UsagePage != 0x01 or caps.Usage != 0x05:
                    _kernel32.CloseHandle(h_dev)
                    continue

                name, family = SONY_HID_PIDS[pid]
                input_len = int(caps.InputReportByteLength)
                is_bluetooth = (input_len > 64) or ("{00001124-" in path_lower)

                if is_bluetooth:
                    if family == "dualsense":
                        feat_len = max(41, int(caps.FeatureReportByteLength))
                        feat_buf = (ctypes.c_ubyte * feat_len)()
                        feat_buf[0] = 0x05
                        _hid.HidD_GetFeature(h_dev, feat_buf, feat_len)
                    elif family == "ds4":
                        feat_len = max(37, int(caps.FeatureReportByteLength))
                        feat_buf = (ctypes.c_ubyte * feat_len)()
                        feat_buf[0] = 0x02
                        _hid.HidD_GetFeature(h_dev, feat_buf, feat_len)

                present_sony_keys.add(path_lower)
                new_sony.append(
                    _SonyHidDevice(
                        h_dev=int(h_dev),
                        path=path,
                        name=name,
                        family=family,
                        is_bluetooth=is_bluetooth,
                        input_len=input_len,
                        output_len=int(caps.OutputReportByteLength),
                        can_write=can_write,
                    )
                )
                continue

            # Gamepad HID genérico (non-Sony, non-XInput, ej. Cyclone 2 en modo Switch/DInput)
            if vid != SONY_VID and caps.UsagePage == 0x01 and caps.Usage in (0x04, 0x05):
                pname = _read_hid_product_name(h_dev)
                if not pname and (vid, pid) in XINPUT_FRIENDLY_BY_VID_PID:
                    pname = XINPUT_FRIENDLY_BY_VID_PID[(vid, pid)][0]
                if not pname:
                    pname = f"Control HID {vid:04X}:{pid:04X}"
                is_bt = ("{00001124-" in path_lower) or ("bth" in path_lower)
                present_gen_keys.add(gen_key)
                new_gen.append(
                    _GenericHidDevice(
                        h_dev=int(h_dev),
                        path=path,
                        name=pname,
                        is_bluetooth=is_bt,
                        input_len=int(caps.InputReportByteLength),
                    )
                )
                continue

            _kernel32.CloseHandle(h_dev)
    finally:
        _setupapi.SetupDiDestroyDeviceInfoList(h_dev_info)

    return present_sony_keys, new_sony, present_gen_keys, new_gen


def _enumerate_sony_hid_devices(
    existing_keys: set[str],
) -> tuple[set[str], list[_SonyHidDevice]]:
    """Enumera controles Sony HID (DualSense / DualShock 4) vía SetupAPI + HID."""
    present_sony, new_sony, _present_gen, _new_gen = _enumerate_hid_controllers(existing_keys, set())
    return present_sony, new_sony


def _discover_xinput_friendly_devices() -> list[tuple[str, str]]:
    """Busca nombres amigables de dispositivos XInput presentes (GameSir Cyclone 2, Xbox, 8BitDo)."""
    hid_guid = _GUID()
    _hid.HidD_GetHidGuid(ctypes.byref(hid_guid))

    h_dev_info = _setupapi.SetupDiGetClassDevsW(
        ctypes.byref(hid_guid),
        None,
        None,
        _DIGCF_PRESENT | _DIGCF_DEVICEINTERFACE,
    )
    if not _is_valid_handle(h_dev_info):
        return []

    found: list[tuple[str, str]] = []
    seen_pairs: set[tuple[int, int, str]] = set()
    cb_detail = 8 if ctypes.sizeof(ctypes.c_void_p) == 8 else 6
    try:
        iface = _SP_DEVICE_INTERFACE_DATA()
        iface.cbSize = ctypes.sizeof(_SP_DEVICE_INTERFACE_DATA)
        idx = 0
        while _setupapi.SetupDiEnumDeviceInterfaces(
            h_dev_info,
            None,
            ctypes.byref(hid_guid),
            idx,
            ctypes.byref(iface),
        ):
            idx += 1
            req_size = wintypes.DWORD(0)
            _setupapi.SetupDiGetDeviceInterfaceDetailW(
                h_dev_info,
                ctypes.byref(iface),
                None,
                0,
                ctypes.byref(req_size),
                None,
            )
            if req_size.value <= 4:
                continue
            buf = ctypes.create_string_buffer(int(req_size.value))
            ctypes.cast(buf, ctypes.POINTER(wintypes.DWORD))[0] = cb_detail
            if not _setupapi.SetupDiGetDeviceInterfaceDetailW(
                h_dev_info,
                ctypes.byref(iface),
                buf,
                req_size.value,
                None,
                None,
            ):
                continue

            path = ctypes.wstring_at(ctypes.addressof(buf) + 4)
            pl = path.lower()
            is_xinput_iface = ("ig_" in pl) or ("xusb" in pl)
            is_known_vid = ("vid_3537" in pl) or ("vid_045e" in pl) or ("vid_2dc8" in pl)
            if not (is_xinput_iface or is_known_vid):
                continue

            h_dev = _kernel32.CreateFileW(
                path,
                0,
                _FILE_SHARE_READ | _FILE_SHARE_WRITE,
                None,
                _OPEN_EXISTING,
                0,
                None,
            )
            if not _is_valid_handle(h_dev):
                continue
            try:
                attrs = _HIDD_ATTRIBUTES()
                attrs.Size = ctypes.sizeof(_HIDD_ATTRIBUTES)
                if not _hid.HidD_GetAttributes(h_dev, ctypes.byref(attrs)):
                    continue
                vid = int(attrs.VendorID)
                pid = int(attrs.ProductID)
                pname = _read_hid_product_name(h_dev)
                mapped = XINPUT_FRIENDLY_BY_VID_PID.get((vid, pid))
                if mapped is not None:
                    name, transport = mapped
                elif vid == GAMESIR_VID:
                    name = pname or "GameSir Controller"
                    transport = "2.4G / XInput"
                elif pname:
                    name = pname
                    transport = "Bluetooth / XInput" if ("bth" in pl or "{00001124-" in pl) else "XInput"
                else:
                    continue

                # Priorizar interfaces XInput reales ('ig_') sobre el dongle en espera (PID 0575)
                sig = (vid, pid, "ig" if is_xinput_iface else "other")
                if sig in seen_pairs:
                    continue
                seen_pairs.add(sig)
                found.append((name, transport, is_xinput_iface))
            finally:
                _kernel32.CloseHandle(h_dev)
    finally:
        _setupapi.SetupDiDestroyDeviceInfoList(h_dev_info)

    # Ordenar poniendo primero interfaces XInput activas (ig_), luego otros conocidos
    found.sort(key=lambda item: (0 if item[2] else 1, item[0]))
    return [(name, transport) for name, transport, _ in found]


# ---------------------------------------------------------------------------
# Listener nativo WM_DEVICECHANGE (sin escanear SetupDi en bucle)
# ---------------------------------------------------------------------------


class _DeviceChangeListener:
    """Ventana oculta registrada para recibir eventos WM_DEVICECHANGE y WM_INPUT (Raw Input Home/Guide)."""

    def __init__(self, on_change: Callable[[], None], on_guide_pressed: Optional[Callable[[], None]] = None) -> None:
        self._on_change = on_change
        self._on_guide_pressed = on_guide_pressed
        self._hinst = _kernel32.GetModuleHandleW(None)
        self._class_name = f"AilandDevNotify_{os.getpid()}_{id(self)}"
        self._wnd_proc: Optional[_WNDPROC] = None
        self._hwnd: Optional[int] = None
        self._hdevnotify: Optional[int] = None
        self._raw_registered = False
        self._class_registered = False

    @property
    def active(self) -> bool:
        return bool(self._hwnd and self._hdevnotify)

    def _handle_raw_input(self, lparam: int) -> None:
        if self._on_guide_pressed is None or not lparam:
            return
        size = wintypes.UINT(0)
        hdr_size = ctypes.sizeof(_RAWINPUTHEADER)
        _user32.GetRawInputData(ctypes.c_void_p(lparam), _RID_INPUT, None, ctypes.byref(size), hdr_size)
        if size.value <= hdr_size or size.value > 512:
            return
        buf = (ctypes.c_ubyte * size.value)()
        copied = _user32.GetRawInputData(
            ctypes.c_void_p(lparam),
            _RID_INPUT,
            buf,
            ctypes.byref(size),
            hdr_size,
        )
        if copied != size.value:
            return
        raw_bytes = bytes(buf)
        hdr = _RAWINPUTHEADER.from_buffer_copy(raw_bytes[:hdr_size])
        if hdr.dwType != _RIM_TYPEHID:
            return
        hid_hdr_size = ctypes.sizeof(_RAWHID_HDR)
        if len(raw_bytes) < hdr_size + hid_hdr_size + 2:
            return
        hid_hdr = _RAWHID_HDR.from_buffer_copy(raw_bytes[hdr_size : hdr_size + hid_hdr_size])
        payload = raw_bytes[hdr_size + hid_hdr_size : hdr_size + hid_hdr_size + int(hid_hdr.dwSizeHid)]
        if is_raw_consumer_home_report(payload):
            try:
                self._on_guide_pressed()
            except Exception:
                pass

    def start(self) -> bool:
        if self._hwnd:
            return True

        def _proc(hwnd: int, msg: int, wparam: int, lparam: int) -> int:
            if msg == _WM_DEVICECHANGE and int(wparam) in (
                _DBT_DEVICEARRIVAL,
                _DBT_DEVICEREMOVECOMPLETE,
                _DBT_DEVNODES_CHANGED,
            ):
                try:
                    self._on_change()
                except Exception:
                    pass
            elif msg == _WM_INPUT:
                try:
                    self._handle_raw_input(int(lparam))
                except Exception:
                    pass
            return int(_user32.DefWindowProcW(hwnd, msg, wparam, lparam))

        self._wnd_proc = _WNDPROC(_proc)
        wc = _WNDCLASSW()
        wc.lpfnWndProc = self._wnd_proc
        wc.hInstance = self._hinst
        wc.lpszClassName = self._class_name

        atom = _user32.RegisterClassW(ctypes.byref(wc))
        if not atom:
            self._wnd_proc = None
            return False
        self._class_registered = True

        hwnd = _user32.CreateWindowExW(
            0,
            self._class_name,
            "AilandDeviceNotify",
            0,
            0,
            0,
            0,
            0,
            None,
            None,
            self._hinst,
            None,
        )
        if not hwnd:
            self.stop()
            return False
        self._hwnd = int(hwnd)

        hid_guid = _GUID()
        _hid.HidD_GetHidGuid(ctypes.byref(hid_guid))
        flt = _DEV_BROADCAST_DEVICEINTERFACE_W()
        flt.dbcc_size = ctypes.sizeof(_DEV_BROADCAST_DEVICEINTERFACE_W)
        flt.dbcc_devicetype = _DBT_DEVTYP_DEVICEINTERFACE
        flt.dbcc_classguid = hid_guid

        notify = _user32.RegisterDeviceNotificationW(
            self._hwnd,
            ctypes.byref(flt),
            _DEVICE_NOTIFY_WINDOW_HANDLE | _DEVICE_NOTIFY_ALL_INTERFACE_CLASSES,
        )
        if not notify:
            self.stop()
            return False

        self._hdevnotify = int(notify)
        if self._on_guide_pressed is not None:
            rids = (_RAWINPUTDEVICE * 2)(
                _RAWINPUTDEVICE(0x0C, 0x01, _RIDEV_INPUTSINK, self._hwnd),  # Consumer Control (AC Home)
                _RAWINPUTDEVICE(0x01, 0x05, _RIDEV_INPUTSINK, self._hwnd),  # Gamepad HID
            )
            self._raw_registered = bool(
                _user32.RegisterRawInputDevices(rids, 2, ctypes.sizeof(_RAWINPUTDEVICE))
            )
        return True

    def stop(self) -> None:
        if self._raw_registered:
            try:
                rids = (_RAWINPUTDEVICE * 2)(
                    _RAWINPUTDEVICE(0x0C, 0x01, _RIDEV_REMOVE, None),
                    _RAWINPUTDEVICE(0x01, 0x05, _RIDEV_REMOVE, None),
                )
                _user32.RegisterRawInputDevices(rids, 2, ctypes.sizeof(_RAWINPUTDEVICE))
            except Exception:
                pass
            self._raw_registered = False
        if self._hdevnotify:
            _user32.UnregisterDeviceNotification(self._hdevnotify)
            self._hdevnotify = None
        if self._hwnd:
            _user32.DestroyWindow(self._hwnd)
            self._hwnd = None
        if self._class_registered:
            _user32.UnregisterClassW(self._class_name, self._hinst)
            self._class_registered = False
        self._wnd_proc = None


# ---------------------------------------------------------------------------
# Consulta PnP de batería de audífonos Bluetooth (SetupAPI + CfgMgr32)
# ---------------------------------------------------------------------------


def _get_devnode_property(dev_inst: int, key: _DEVPROPKEY) -> tuple[Optional[bytes], int]:
    prop_type = wintypes.ULONG(0)
    buf_size = wintypes.ULONG(0)
    _cfgmgr32.CM_Get_DevNode_PropertyW(
        dev_inst,
        ctypes.byref(key),
        ctypes.byref(prop_type),
        None,
        ctypes.byref(buf_size),
        0,
    )
    if buf_size.value == 0:
        return None, 0
    buf = (ctypes.c_ubyte * buf_size.value)()
    res = int(
        _cfgmgr32.CM_Get_DevNode_PropertyW(
            dev_inst,
            ctypes.byref(key),
            ctypes.byref(prop_type),
            buf,
            ctypes.byref(buf_size),
            0,
        )
    )
    if res != _CR_SUCCESS:
        return None, 0
    return bytes(buf[: buf_size.value]), int(prop_type.value)


def _get_devnode_str(dev_inst: int, key: _DEVPROPKEY) -> str:
    data, prop_type = _get_devnode_property(dev_inst, key)
    if data and prop_type == _DEVPROP_TYPE_STRING:
        return data.decode("utf-16-le", errors="ignore").rstrip("\x00").strip()
    return ""


def _get_devnode_bool(dev_inst: int, key: _DEVPROPKEY) -> Optional[bool]:
    data, prop_type = _get_devnode_property(dev_inst, key)
    if data and prop_type == _DEVPROP_TYPE_BOOLEAN:
        return data[0] != 0
    return None


def _get_devnode_battery_percent(dev_inst: int) -> Optional[int]:
    data, prop_type = _get_devnode_property(dev_inst, _DEVPKEY_BT_BATTERY_LEVEL)
    if not data:
        return None
    if prop_type == _DEVPROP_TYPE_BYTE:
        pct = int(data[0])
    elif prop_type == _DEVPROP_TYPE_INT32 and len(data) >= 4:
        pct = int.from_bytes(data[:4], "little", signed=True)
    elif prop_type == _DEVPROP_TYPE_UINT32 and len(data) >= 4:
        pct = int.from_bytes(data[:4], "little", signed=False)
    else:
        return None
    return pct if 0 <= pct <= 100 else None


def _clean_audio_device_name(name: str) -> str:
    for suffix in (
        " Hands-Free AG Audio",
        " Hands-Free",
        " Stereo",
        " Avrcp Transport",
        " Transporte AVRCP",
    ):
        if name.endswith(suffix) and len(name) > len(suffix):
            return name[: -len(suffix)].strip()
    return name.strip()


def _query_bluetooth_audio_batteries() -> list[dict[str, object]]:
    """Lee batería PnP (DEVPKEY_Device_BatteryLevel) de audífonos Bluetooth conectados."""
    h_dev_info = _setupapi.SetupDiGetClassDevsW(
        None,
        None,
        None,
        _DIGCF_PRESENT | _DIGCF_ALLCLASSES,
    )
    if not _is_valid_handle(h_dev_info):
        return []

    containers: dict[str, dict[str, object]] = {}
    try:
        dev_data = _SP_DEVINFO_DATA()
        dev_data.cbSize = ctypes.sizeof(_SP_DEVINFO_DATA)
        idx = 0
        while _setupapi.SetupDiEnumDeviceInfo(h_dev_info, idx, ctypes.byref(dev_data)):
            idx += 1
            dev_inst = int(dev_data.DevInst)
            iid = _get_devnode_str(dev_inst, _DEVPKEY_DEVICE_INSTANCE_ID)
            iid_upper = iid.upper()
            if not iid_upper.startswith("BTH"):
                continue

            cid_bytes, _ = _get_devnode_property(dev_inst, _DEVPKEY_DEVICE_CONTAINER_ID)
            key = cid_bytes.hex() if cid_bytes else iid_upper

            bucket = containers.get(key)
            if bucket is None:
                bucket = {
                    "name": "",
                    "priority": -1,
                    "percent": None,
                    "is_audio": False,
                    "dev_node_conn": None,
                    "conn_true": False,
                    "conn_false": False,
                    "has_hfp": False,
                }
                containers[key] = bucket

            dev_class = _get_devnode_str(dev_inst, _DEVPKEY_DEVICE_CLASS).upper()
            iid_lower = iid.lower()
            if (
                dev_class in {"MEDIA", "AUDIOENDPOINT"}
                or iid_upper.startswith("BTHHFENUM\\")
                or any(uuid in iid_lower for uuid in _AUDIO_SERVICE_UUIDS)
            ):
                bucket["is_audio"] = True

            if iid_upper.startswith("BTHHFENUM\\"):
                bucket["has_hfp"] = True

            conn = _get_devnode_bool(dev_inst, _DEVPKEY_DEVICE_IS_CONNECTED)
            if iid_upper.startswith(("BTHENUM\\DEV_", "BTHLE\\DEV_")):
                if conn is not None:
                    bucket["dev_node_conn"] = bool(conn)
            if conn is True:
                bucket["conn_true"] = True
            elif conn is False:
                bucket["conn_false"] = True

            pct = _get_devnode_battery_percent(dev_inst)
            if pct is not None:
                bucket["percent"] = pct

            friendly = _get_devnode_str(dev_inst, _DEVPKEY_DEVICE_FRIENDLY_NAME)
            desc = _get_devnode_str(dev_inst, _DEVPKEY_DEVICE_DESC)
            candidate = _clean_audio_device_name(friendly or desc)
            if candidate:
                if iid_upper.startswith(("BTHENUM\\DEV_", "BTHLE\\DEV_")):
                    prio = 3
                elif dev_class == "MEDIA":
                    prio = 2
                elif friendly:
                    prio = 1
                else:
                    prio = 0
                if prio > int(bucket["priority"]):
                    bucket["name"] = candidate
                    bucket["priority"] = prio
    finally:
        _setupapi.SetupDiDestroyDeviceInfoList(h_dev_info)

    results: list[dict[str, object]] = []
    for bucket in containers.values():
        if not bucket["is_audio"] or bucket["percent"] is None:
            continue
        dev_conn = bucket["dev_node_conn"]
        if dev_conn is False:
            continue
        is_connected = bool(
            dev_conn is True or (bucket["conn_true"] and not bucket["conn_false"])
        )
        if not is_connected:
            continue
        results.append(
            {
                "name": str(bucket["name"] or "Bluetooth Audio"),
                "percent": int(bucket["percent"]),
            }
        )

    results.sort(key=lambda item: str(item["name"]).lower())
    return results


def _query_connected_bluetooth_devices() -> list[dict[str, object]]:
    """Enumera dispositivos Bluetooth conectados (audio, mandos y periféricos) vía SetupDi."""
    h_dev_info = _setupapi.SetupDiGetClassDevsW(
        None,
        None,
        None,
        _DIGCF_PRESENT | _DIGCF_ALLCLASSES,
    )
    if not _is_valid_handle(h_dev_info):
        return []

    containers: dict[str, dict[str, object]] = {}
    try:
        dev_data = _SP_DEVINFO_DATA()
        dev_data.cbSize = ctypes.sizeof(_SP_DEVINFO_DATA)
        idx = 0
        while _setupapi.SetupDiEnumDeviceInfo(h_dev_info, idx, ctypes.byref(dev_data)):
            idx += 1
            dev_inst = int(dev_data.DevInst)
            iid = _get_devnode_str(dev_inst, _DEVPKEY_DEVICE_INSTANCE_ID)
            iid_upper = iid.upper()
            if not iid_upper.startswith("BTH"):
                continue
            # Ignorar adaptadores/radios locales USB/PCI
            if iid_upper.startswith("BTH\\MS_"):
                continue

            cid_bytes, _ = _get_devnode_property(dev_inst, _DEVPKEY_DEVICE_CONTAINER_ID)
            key = cid_bytes.hex() if cid_bytes else iid_upper

            bucket = containers.get(key)
            if bucket is None:
                bucket = {
                    "key": key,
                    "name": "",
                    "priority": -1,
                    "percent": None,
                    "kind": "device",
                    "dev_node_conn": None,
                    "conn_true": False,
                    "conn_false": False,
                    "has_hfp": False,
                }
                containers[key] = bucket

            dev_class = _get_devnode_str(dev_inst, _DEVPKEY_DEVICE_CLASS).upper()
            iid_lower = iid.lower()
            if (
                dev_class in {"MEDIA", "AUDIOENDPOINT"}
                or iid_upper.startswith("BTHHFENUM\\")
                or any(uuid in iid_lower for uuid in _AUDIO_SERVICE_UUIDS)
            ):
                bucket["kind"] = "audio"
            elif dev_class == "HIDCLASS" and bucket["kind"] == "device":
                bucket["kind"] = "hid"

            if iid_upper.startswith("BTHHFENUM\\"):
                bucket["has_hfp"] = True

            conn = _get_devnode_bool(dev_inst, _DEVPKEY_DEVICE_IS_CONNECTED)
            if iid_upper.startswith(("BTHENUM\\DEV_", "BTHLE\\DEV_")):
                if conn is not None:
                    bucket["dev_node_conn"] = bool(conn)
            if conn is True:
                bucket["conn_true"] = True
            elif conn is False:
                bucket["conn_false"] = True

            pct = _get_devnode_battery_percent(dev_inst)
            if pct is not None:
                bucket["percent"] = pct

            friendly = _get_devnode_str(dev_inst, _DEVPKEY_DEVICE_FRIENDLY_NAME)
            desc = _get_devnode_str(dev_inst, _DEVPKEY_DEVICE_DESC)
            candidate = _clean_audio_device_name(friendly or desc)
            low_cand = candidate.lower()
            if any(k in low_cand for k in ("dualsense", "dualshock", "wireless controller", "xbox", "gamepad", "gamesir")):
                bucket["kind"] = "gamepad"
            if candidate and not low_cand.startswith(("bluetooth ", "enumerador", "microsoft bluetooth")):
                if iid_upper.startswith(("BTHENUM\\DEV_", "BTHLE\\DEV_")):
                    prio = 3
                elif dev_class == "MEDIA":
                    prio = 2
                elif friendly:
                    prio = 1
                else:
                    prio = 0
                if prio > int(bucket["priority"]):
                    bucket["name"] = candidate
                    bucket["priority"] = prio
    finally:
        _setupapi.SetupDiDestroyDeviceInfoList(h_dev_info)

    results: list[dict[str, object]] = []
    for bucket in containers.values():
        name = str(bucket["name"] or "").strip()
        if not name:
            continue
        dev_conn = bucket["dev_node_conn"]
        if dev_conn is False:
            continue
        is_connected = bool(
            dev_conn is True or (bucket["conn_true"] and not bucket["conn_false"])
        )
        if not is_connected:
            continue
        results.append(
            {
                "key": str(bucket["key"]),
                "name": name,
                "kind": str(bucket["kind"]),
                "percent": bucket["percent"],
            }
        )
    results.sort(key=lambda item: str(item["name"]).lower())
    return results


# ---------------------------------------------------------------------------
# Helpers XInput
# ---------------------------------------------------------------------------


def _xinput_get_state(slot: int, state: _XINPUT_STATE) -> int:
    if _xinput_get_state_ex is not None:
        return int(_xinput_get_state_ex(slot, ctypes.byref(state)))
    if _xinput is None:
        return 1
    return int(_xinput.XInputGetState(slot, ctypes.byref(state)))


def _find_xinput_slot() -> Optional[int]:
    if _xinput is None:
        return None
    state = _XINPUT_STATE()
    for slot in range(_XUSER_MAX_COUNT):
        if _xinput_get_state(slot, state) == _ERROR_SUCCESS:
            return slot
    return None


def _read_xinput_battery(slot: int) -> tuple[Optional[int], bool]:
    if _xinput is None or not hasattr(_xinput, "XInputGetBatteryInformation"):
        return None, False
    info = _XINPUT_BATTERY_INFORMATION()
    res = int(_xinput.XInputGetBatteryInformation(slot, _BATTERY_DEVTYPE_GAMEPAD, ctypes.byref(info)))
    if res != _ERROR_SUCCESS:
        return None, False
    b_type = int(info.BatteryType)
    if b_type == _BATTERY_TYPE_DISCONNECTED:
        return None, False
    if b_type == _BATTERY_TYPE_WIRED:
        return 100, False
    pct = _XINPUT_BATTERY_PERCENT.get(int(info.BatteryLevel))
    return pct, False


def _xinput_set_vibration(slot: int, left: float, right: float) -> bool:
    if _xinput is None or not hasattr(_xinput, "XInputSetState"):
        return False
    vib = _XINPUT_VIBRATION(
        wLeftMotorSpeed=max(0, min(65535, int(round(_clamp_motor(left) * 65535.0)))),
        wRightMotorSpeed=max(0, min(65535, int(round(_clamp_motor(right) * 65535.0)))),
    )
    return int(_xinput.XInputSetState(slot, ctypes.byref(vib))) == _ERROR_SUCCESS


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


# ---------------------------------------------------------------------------
# GamepadMonitor (QObject unificado)
# ---------------------------------------------------------------------------


@dataclass
class _NavState:
    combo_hold_start: Optional[float] = None
    combo_latched: bool = False
    prev_confirm: bool = False
    prev_back: bool = False
    prev_tab_prev: bool = False
    prev_tab_next: bool = False
    prev_guide: bool = False
    active_dir: Optional[str] = None
    dir_next_repeat: float = 0.0
    suppress_nav_until_release: bool = False


class GamepadMonitor(QObject):
    """Monitor unificado Sony HID (DualSense/DS4) + XInput (4 slots) + HID genérico + Audio BT."""

    combo_triggered = Signal()
    dpad_action = Signal(str)
    right_stick_scroll = Signal(float, float)
    batteries_updated = Signal(dict)
    controller_changed = Signal(str)
    controller_event = Signal(str, str, int)  # ("connected"|"disconnected", display_name, total_count)
    bluetooth_device_changed = Signal(bool, dict)
    _async_audio_ready = Signal(object)

    @staticmethod
    def is_standard_gamepad_caps(usage_page: int, usage: int) -> bool:
        """Filtra HID estándar de gamepad/joystick (evita nodos de espera/control de consumo)."""
        return int(usage_page) == 0x01 and int(usage) in (0x04, 0x05)

    def __init__(
        self,
        active_poll_ms: int = ACTIVE_POLL_MS,
        idle_battery_poll_ms: int = BATTERY_IDLE_POLL_MS,
        no_controller_check_ms: int = NO_CONTROLLER_CHECK_MS,
        bt_audio_poll_ms: int = BT_AUDIO_POLL_MS,
        combo_hold_ms: int = COMBO_HOLD_MS,
        parent: Optional[QObject] = None,
    ) -> None:
        super().__init__(parent)
        self._active_poll_ms = max(16, int(active_poll_ms))
        self._idle_battery_poll_ms = max(250, int(idle_battery_poll_ms))
        self._no_controller_check_ms = max(250, int(no_controller_check_ms))
        self._bt_audio_poll_ms = max(5000, int(bt_audio_poll_ms))
        self._combo_hold_sec = max(0.1, combo_hold_ms / 1000.0)
        self._nav_repeat_delay_sec = NAV_REPEAT_DELAY_MS / 1000.0
        self._nav_repeat_interval_sec = NAV_REPEAT_INTERVAL_MS / 1000.0

        self._navigation_mode = False
        self._idle_mode = False
        self._haptics_enabled = True
        self._haptic_seq_id = 0
        self._sony_devices: dict[str, _SonyHidDevice] = {}
        self._generic_hid_devices: dict[str, _GenericHidDevice] = {}
        self._xinput_slots: dict[int, dict[str, object]] = {}
        self._nav_states: dict[str, _NavState] = {}
        self._controller_batteries: dict[str, dict[str, object]] = {}
        self._primary_controller_key: Optional[str] = None

        self._active_label = ""
        self._active_controller_snapshot: dict[str, str] = {}
        self._last_audio_battery: Optional[dict[str, object]] = None
        self._bt_devices_by_key: dict[str, dict[str, object]] = {}
        self._bt_baseline_ready = False
        self._last_xinput_bat_read = 0.0
        self._last_xinput_scan_mono = 0.0
        self._last_hid_liveness_mono = 0.0
        self._last_guide_trigger_mono = 0.0

        self._audio_lock = threading.Lock()
        self._audio_query_running = False

        self._hotplug_listener = _DeviceChangeListener(
            self._on_win32_device_change,
            on_guide_pressed=self._on_raw_guide_pressed,
        )
        self._hotplug_debounce = QTimer(self)
        self._hotplug_debounce.setSingleShot(True)
        self._hotplug_debounce.setInterval(HOTPLUG_DEBOUNCE_MS)
        self._hotplug_debounce.timeout.connect(self._handle_hotplug_event)

        self._poll_timer = QTimer(self)
        self._poll_timer.timeout.connect(self._on_poll_tick)

        self._bt_audio_timer = QTimer(self)
        self._bt_audio_timer.setTimerType(Qt.TimerType.VeryCoarseTimer)
        self._bt_audio_timer.setInterval(self._bt_audio_poll_ms)
        self._bt_audio_timer.timeout.connect(self.request_audio_battery_async)

        self._async_audio_ready.connect(
            self._on_audio_battery_result,
            Qt.ConnectionType.QueuedConnection,
        )

    @property
    def is_running(self) -> bool:
        return self._poll_timer.isActive()

    @property
    def navigation_mode(self) -> bool:
        return self._navigation_mode

    @property
    def idle_mode(self) -> bool:
        return self._idle_mode

    @property
    def active_controller_name(self) -> str:
        return self._active_label

    @property
    def connected_controllers(self) -> list[str]:
        names: list[str] = [dev.display_name for dev in self._sony_devices.values()]
        for slot in sorted(self._xinput_slots.keys()):
            info = self._xinput_slots[slot]
            names.append(str(info.get("display_name") or f"XInput #{slot + 1}"))
        names.extend(dev.display_name for dev in self._generic_hid_devices.values())
        return names

    @property
    def connected_bluetooth_devices(self) -> list[dict[str, object]]:
        return [dict(v) for v in self._bt_devices_by_key.values()]

    @property
    def current_poll_interval_ms(self) -> int:
        return self._poll_timer.interval()

    @property
    def bt_audio_poll_interval_ms(self) -> int:
        return self._bt_audio_timer.interval()

    @property
    def hotplug_active(self) -> bool:
        return self._hotplug_listener.active

    @Slot()
    def start(self) -> bool:
        """Inicia WM_DEVICECHANGE, escaneo inicial y temporizadores adaptativos."""
        if not self._hotplug_listener.start():
            log.warning("No se pudo registrar WM_DEVICECHANGE; se usará verificación periódica.")

        self._rescan_controllers()
        self._bt_audio_timer.start(self._bt_audio_poll_ms)
        self.request_audio_battery_async()
        self._update_poll_timer()
        return True

    @Slot()
    def stop(self) -> None:
        """Cierra handles HID, ventana WM_DEVICECHANGE y temporizadores."""
        self._haptic_seq_id += 1
        self.set_rumble(0.0, 0.0)
        self._poll_timer.stop()
        self._bt_audio_timer.stop()
        self._hotplug_debounce.stop()
        self._close_all_sony_devices()
        self._close_all_generic_devices()
        self._xinput_slots.clear()
        self._active_label = ""
        self._active_controller_snapshot.clear()
        self._nav_states.clear()
        self._controller_batteries.clear()
        self._bt_devices_by_key.clear()
        self._bt_baseline_ready = False
        self._primary_controller_key = None
        self._last_guide_trigger_mono = 0.0
        self._hotplug_listener.stop()

    @property
    def haptics_enabled(self) -> bool:
        return self._haptics_enabled

    def set_haptics_enabled(self, enabled: bool) -> None:
        self._haptics_enabled = bool(enabled)
        if not self._haptics_enabled:
            self._haptic_seq_id += 1
            self.set_rumble(0.0, 0.0)

    def set_rumble(self, left: float, right: float) -> None:
        """Aplica vibración directa (0.0..1.0) a todos los controles XInput y Sony HID activos."""
        lv = _clamp_motor(left)
        rv = _clamp_motor(right)
        for slot in list(self._xinput_slots.keys()):
            _xinput_set_vibration(slot, lv, rv)
        for dev in list(self._sony_devices.values()):
            dev.set_vibration(lv, rv)

    def trigger_haptic(self, pattern: str = "nav") -> None:
        """Dispara pulsos hápticos breves (0% CPU en reposo) sin bloquear la interfaz."""
        if not self._haptics_enabled or not self._has_active_controller():
            return
        pat = (pattern or "nav").strip().lower()
        steps_map: dict[str, tuple[tuple[int, float, float], ...]] = {
            "open": (
                (0, 0.44, 0.60),
                (55, 0.0, 0.0),
                (80, 0.18, 0.32),
                (120, 0.0, 0.0),
            ),
            "close": ((0, 0.22, 0.14), (40, 0.0, 0.0)),
            "nav": ((0, 0.0, 0.24), (22, 0.0, 0.0)),
            "tab": ((0, 0.14, 0.36), (32, 0.0, 0.0)),
            "confirm": ((0, 0.32, 0.48), (48, 0.0, 0.0)),
            "toggle": ((0, 0.26, 0.54), (42, 0.0, 0.0)),
            "alert": (
                (0, 0.45, 0.45),
                (55, 0.0, 0.0),
                (105, 0.45, 0.45),
                (160, 0.0, 0.0),
            ),
        }
        steps = steps_map.get(pat, steps_map["nav"])
        self._haptic_seq_id += 1
        seq_id = self._haptic_seq_id
        for delay_ms, l_val, r_val in steps:
            if delay_ms <= 0:
                self.set_rumble(l_val, r_val)
            else:
                QTimer.singleShot(
                    delay_ms,
                    self,
                    lambda sid=seq_id, lv=l_val, rv=r_val: (
                        self.set_rumble(lv, rv) if sid == self._haptic_seq_id else None
                    ),
                )

    def _on_raw_guide_pressed(self) -> None:
        now = time.monotonic()
        if (now - self._last_guide_trigger_mono) < _GUIDE_DEBOUNCE_SEC:
            return
        self._last_guide_trigger_mono = now
        QTimer.singleShot(0, self.combo_triggered.emit)

    @Slot(bool)
    def set_navigation_mode(self, enabled: bool) -> None:
        """Habilita o deshabilita dpad_action (solo activo con la isla expandida)."""
        enabled_bool = bool(enabled)
        if self._navigation_mode == enabled_bool:
            return
        self._navigation_mode = enabled_bool
        for st in self._nav_states.values():
            st.active_dir = None
            st.dir_next_repeat = 0.0
            st.prev_confirm = False
            st.prev_back = False
            st.prev_tab_prev = False
            st.prev_tab_next = False
            st.suppress_nav_until_release = enabled_bool

    @Slot(bool)
    def set_idle_mode(self, enabled: bool) -> None:
        """Alterna entre sondeo activo (50 ms) y reposo solo-batería (2000 ms)."""
        enabled_bool = bool(enabled)
        if self._idle_mode == enabled_bool:
            return
        self._idle_mode = enabled_bool
        self._update_poll_timer()

    @Slot()
    def get_batteries(self) -> dict[str, object]:
        """Consulta inmediata de controles activos + audífonos Bluetooth y emite baterías."""
        self._refresh_controller_batteries_sync()
        audio_list = _query_bluetooth_audio_batteries()
        self._last_audio_battery = audio_list[0] if audio_list else None
        payload = self._build_batteries_payload()
        self.batteries_updated.emit(payload)
        return payload

    @Slot()
    def request_audio_battery_async(self) -> None:
        """Consulta PnP de batería de audífonos Bluetooth en hilo secundario."""
        with self._audio_lock:
            if self._audio_query_running:
                return
            self._audio_query_running = True

        def _worker() -> None:
            try:
                audio_list = _query_bluetooth_audio_batteries()
                bt_devices = _query_connected_bluetooth_devices()
                primary = audio_list[0] if audio_list else None
                try:
                    self._async_audio_ready.emit((primary, bt_devices))
                except RuntimeError:
                    pass
            finally:
                with self._audio_lock:
                    self._audio_query_running = False

        threading.Thread(target=_worker, name="ailand-bt-audio-pnp", daemon=True).start()

    # ------------------------------------------------------------------
    # Hotplug y gestión de backends
    # ------------------------------------------------------------------

    def _on_win32_device_change(self) -> None:
        try:
            QTimer.singleShot(0, self, self._hotplug_debounce.start)
        except Exception:
            pass

    @Slot()
    def _handle_hotplug_event(self) -> None:
        self._rescan_controllers()
        self.request_audio_battery_async()
        self._update_poll_timer()

    def _close_all_sony_devices(self) -> None:
        for dev in self._sony_devices.values():
            dev.close()
        self._sony_devices.clear()

    def _close_all_generic_devices(self) -> None:
        for dev in self._generic_hid_devices.values():
            dev.close()
        self._generic_hid_devices.clear()

    def _remove_sony_device(self, key: str) -> None:
        dev = self._sony_devices.pop(key, None)
        if dev is not None:
            dev.close()
        self._nav_states.pop(key, None)
        self._controller_batteries.pop(key, None)
        if self._primary_controller_key == key:
            self._primary_controller_key = None

    def _remove_generic_device(self, key: str) -> None:
        dev = self._generic_hid_devices.pop(key, None)
        if dev is not None:
            dev.close()
        self._nav_states.pop(key, None)
        self._controller_batteries.pop(key, None)
        if self._primary_controller_key == key:
            self._primary_controller_key = None

    def _remove_xinput_slot(self, slot: int) -> None:
        x_key = f"xinput_{slot}"
        self._xinput_slots.pop(slot, None)
        self._nav_states.pop(x_key, None)
        self._controller_batteries.pop(x_key, None)
        if self._primary_controller_key == x_key:
            self._primary_controller_key = None

    def _has_active_controller(self) -> bool:
        return bool(self._sony_devices or self._xinput_slots or self._generic_hid_devices)

    def _pick_primary_key(self) -> Optional[str]:
        active_keys: list[str] = (
            list(self._sony_devices.keys())
            + [f"xinput_{s}" for s in sorted(self._xinput_slots.keys())]
            + list(self._generic_hid_devices.keys())
        )
        if self._primary_controller_key in active_keys:
            return self._primary_controller_key
        for key, dev in self._sony_devices.items():
            if dev.family == "dualsense":
                return key
        return active_keys[0] if active_keys else None

    def _current_controller_map(self) -> dict[str, str]:
        cmap: dict[str, str] = {}
        for key, dev in self._sony_devices.items():
            cmap[key] = dev.display_name
        for slot in sorted(self._xinput_slots.keys()):
            info = self._xinput_slots[slot]
            cmap[f"xinput_{slot}"] = str(info.get("display_name") or f"XInput #{slot + 1}")
        for key, dev in self._generic_hid_devices.items():
            cmap[key] = dev.display_name
        return cmap

    def _rescan_controllers(self) -> None:
        """Sincroniza simultáneamente controles Sony HID, los 4 slots XInput y HID genéricos."""
        prev_map = dict(self._active_controller_snapshot)
        prev_label = self._active_label

        # 1) Sony HID + Generic HID (verificando liveness de handles abiertos para evitar fantasmas)
        alive_sony_keys = {k for k, d in self._sony_devices.items() if d.is_alive()}
        alive_gen_keys = {k for k, d in self._generic_hid_devices.items() if d.is_alive()}
        present_sony, new_sony, present_gen, new_gen = _enumerate_hid_controllers(
            alive_sony_keys, alive_gen_keys
        )

        for key in list(self._sony_devices.keys()):
            if key not in present_sony:
                self._remove_sony_device(key)
        for dev in new_sony:
            self._sony_devices[dev.key] = dev
            self._nav_states[dev.key] = _NavState(
                suppress_nav_until_release=self._navigation_mode
            )

        for key in list(self._generic_hid_devices.keys()):
            if key not in present_gen:
                self._remove_generic_device(key)
        for dev in new_gen:
            self._generic_hid_devices[dev.key] = dev
            self._nav_states[dev.key] = _NavState(
                suppress_nav_until_release=self._navigation_mode
            )

        # 2) XInput (todos los slots 0..3 simultáneamente, sin excluir Sony)
        active_x_slots: list[int] = []
        if _xinput is not None:
            st = _XINPUT_STATE()
            for slot in range(_XUSER_MAX_COUNT):
                if _xinput_get_state(slot, st) == _ERROR_SUCCESS:
                    active_x_slots.append(slot)

        for old_slot in list(self._xinput_slots.keys()):
            if old_slot not in active_x_slots:
                self._remove_xinput_slot(old_slot)

        if active_x_slots:
            friendly_list = _discover_xinput_friendly_devices()
            for idx_s, slot in enumerate(active_x_slots):
                x_key = f"xinput_{slot}"
                existing = self._xinput_slots.get(slot)
                if existing is None:
                    if idx_s < len(friendly_list):
                        short_name, transport = friendly_list[idx_s]
                    elif len(friendly_list) == 1:
                        short_name, transport = friendly_list[0]
                    else:
                        short_name, transport = (f"XInput #{slot + 1}", "XInput")
                    display_name = (
                        f"{short_name} ({transport})" if short_name != f"XInput #{slot + 1}" else short_name
                    )
                    self._xinput_slots[slot] = {
                        "key": x_key,
                        "slot": slot,
                        "name": short_name,
                        "transport": transport,
                        "display_name": display_name,
                    }
                    self._nav_states.setdefault(
                        x_key,
                        _NavState(suppress_nav_until_release=self._navigation_mode),
                    )

        # 3) Consolidar mapa, eventos por control y señal unificada
        self._primary_controller_key = self._pick_primary_key()
        new_map = self._current_controller_map()
        new_label = " + ".join(new_map.values())
        self._active_controller_snapshot = new_map
        self._active_label = new_label

        if not new_map:
            self._nav_states.clear()
            self._controller_batteries.clear()

        if new_map != prev_map:
            self._refresh_controller_batteries_sync()
            total = len(new_map)
            for k, disp in new_map.items():
                if k not in prev_map:
                    self.controller_event.emit("connected", disp, total)
            for k, disp in prev_map.items():
                if k not in new_map:
                    self.controller_event.emit("disconnected", disp, total)
            if prev_label != new_label:
                self.controller_changed.emit(new_label)
            self.batteries_updated.emit(self._build_batteries_payload())
        elif prev_label != new_label:
            self.controller_changed.emit(new_label)

    def _target_poll_interval_ms(self) -> int:
        if not self._has_active_controller():
            return self._no_controller_check_ms
        if self._idle_mode:
            return self._idle_battery_poll_ms
        return self._active_poll_ms

    def _update_poll_timer(self) -> None:
        target_ms = self._target_poll_interval_ms()
        timer_type = (
            Qt.TimerType.PreciseTimer
            if target_ms <= self._active_poll_ms
            else Qt.TimerType.CoarseTimer
        )
        self._poll_timer.setTimerType(timer_type)
        if not self._poll_timer.isActive() or self._poll_timer.interval() != target_ms:
            self._poll_timer.start(target_ms)

    # ------------------------------------------------------------------
    # Sondeo y procesamiento de entradas/baterías
    # ------------------------------------------------------------------

    @Slot()
    def _on_poll_tick(self) -> None:
        now = time.monotonic()
        needs_rescan = False

        # 1) Sondear controles Sony HID activos
        if self._sony_devices:
            for key, dev in list(self._sony_devices.items()):
                inp = dev.poll_input(wait_ms=0)
                if dev.disconnected:
                    needs_rescan = True
                    continue
                if inp is not None:
                    self._process_unified_input(
                        key=key,
                        inp=inp,
                        controller_name=dev.short_name,
                        transport=dev.transport,
                        now=now,
                    )

        # 2) Sondear controles HID genéricos activos
        if self._generic_hid_devices:
            for key, dev in list(self._generic_hid_devices.items()):
                inp = dev.poll_input(wait_ms=0)
                if dev.disconnected:
                    needs_rescan = True
                    continue
                if inp is not None:
                    self._process_unified_input(
                        key=key,
                        inp=inp,
                        controller_name=dev.short_name,
                        transport=dev.transport,
                        now=now,
                    )

        # 3) Sondear slots XInput activos
        if self._xinput_slots:
            read_bat_now = (now - self._last_xinput_bat_read) >= 2.0
            if read_bat_now:
                self._last_xinput_bat_read = now
            for slot, info in list(self._xinput_slots.items()):
                state = _XINPUT_STATE()
                if _xinput_get_state(slot, state) != _ERROR_SUCCESS:
                    needs_rescan = True
                    continue
                x_key = str(info["key"])
                short_name = str(info["name"])
                transport = str(info["transport"])
                prev_x_bat = self._controller_batteries.get(x_key)
                bat_pct: Optional[int] = (
                    int(prev_x_bat["percent"])
                    if prev_x_bat and prev_x_bat.get("percent") is not None
                    else None
                )
                bat_chg = bool(prev_x_bat and prev_x_bat.get("charging"))
                if read_bat_now:
                    bat_pct, bat_chg = _read_xinput_battery(slot)
                inp = _parse_xinput_state(state.Gamepad, bat_pct, bat_chg)
                self._process_unified_input(
                    key=x_key,
                    inp=inp,
                    controller_name=short_name,
                    transport=transport,
                    now=now,
                )

        # 4) Escaneo rápido de los 4 slots XInput cada 500ms (detecta dongles como Cyclone 2 al encenderse)
        if not needs_rescan and _xinput is not None and (now - self._last_xinput_scan_mono) >= XINPUT_SCAN_INTERVAL_SEC:
            self._last_xinput_scan_mono = now
            st = _XINPUT_STATE()
            for slot in range(_XUSER_MAX_COUNT):
                is_up = _xinput_get_state(slot, st) == _ERROR_SUCCESS
                if is_up != (slot in self._xinput_slots):
                    needs_rescan = True
                    break

        # 5) Verificación periódica de liveness HID cada 1.5s para evitar fantasmas Bluetooth
        if not needs_rescan and (self._sony_devices or self._generic_hid_devices):
            if (now - self._last_hid_liveness_mono) >= HID_LIVENESS_INTERVAL_SEC:
                self._last_hid_liveness_mono = now
                for dev in list(self._sony_devices.values()) + list(self._generic_hid_devices.values()):
                    if not dev.is_alive():
                        needs_rescan = True
                        break

        if not self._has_active_controller() and not self._hotplug_listener.active:
            needs_rescan = True

        if needs_rescan:
            self._rescan_controllers()
            self._update_poll_timer()

    def _process_unified_input(
        self,
        key: str,
        inp: _UnifiedInput,
        controller_name: str,
        transport: str,
        now: float,
    ) -> None:
        if inp.battery_percent is not None:
            new_bat = {
                "name": controller_name,
                "percent": inp.battery_percent,
                "charging": bool(inp.battery_charging),
                "transport": transport,
            }
            if self._controller_batteries.get(key) != new_bat:
                self._controller_batteries[key] = new_bat
                self.batteries_updated.emit(self._build_batteries_payload())

        if (
            inp.direction is not None
            or inp.confirm
            or inp.back
            or inp.tab_prev
            or inp.tab_next
            or inp.combo_held
        ):
            self._primary_controller_key = key

        st = self._nav_states.setdefault(key, _NavState())
        if inp.guide_pressed and not st.prev_guide:
            if (now - self._last_guide_trigger_mono) >= _GUIDE_DEBOUNCE_SEC:
                self._last_guide_trigger_mono = now
                st.suppress_nav_until_release = True
                self.combo_triggered.emit()
        st.prev_guide = inp.guide_pressed

        if inp.combo_held:
            if st.combo_hold_start is None:
                st.combo_hold_start = now
            elif not st.combo_latched and (now - st.combo_hold_start) >= self._combo_hold_sec:
                st.combo_latched = True
                self.combo_triggered.emit()
        else:
            st.combo_hold_start = None
            st.combo_latched = False

        if not self._navigation_mode:
            st.active_dir = None
            st.dir_next_repeat = 0.0
            st.prev_confirm = False
            st.prev_back = False
            st.prev_tab_prev = False
            st.prev_tab_next = False
            return

        if st.suppress_nav_until_release:
            if (
                inp.direction is None
                and not inp.confirm
                and not inp.back
                and not inp.tab_prev
                and not inp.tab_next
                and not inp.combo_held
            ):
                st.suppress_nav_until_release = False
            st.prev_confirm = inp.confirm
            st.prev_back = inp.back
            st.prev_tab_prev = inp.tab_prev
            st.prev_tab_next = inp.tab_next
            return

        if inp.combo_held:
            st.active_dir = None
            st.dir_next_repeat = 0.0
            st.prev_confirm = inp.confirm
            st.prev_back = inp.back
            st.prev_tab_prev = inp.tab_prev
            st.prev_tab_next = inp.tab_next
            return

        if inp.direction is None:
            st.active_dir = None
            st.dir_next_repeat = 0.0
        elif inp.direction != st.active_dir:
            st.active_dir = inp.direction
            st.dir_next_repeat = now + self._nav_repeat_delay_sec
            self.dpad_action.emit(inp.direction)
        elif now >= st.dir_next_repeat:
            st.dir_next_repeat = now + self._nav_repeat_interval_sec
            self.dpad_action.emit(inp.direction)

        if abs(inp.rstick_x) > 0.25 or abs(inp.rstick_y) > 0.25:
            self.right_stick_scroll.emit(float(inp.rstick_x), float(inp.rstick_y))

        if inp.tab_prev and not st.prev_tab_prev:
            self.dpad_action.emit("tab_prev")
        if inp.tab_next and not st.prev_tab_next:
            self.dpad_action.emit("tab_next")
        if inp.confirm and not st.prev_confirm:
            self.dpad_action.emit("confirm")
        if inp.back and not st.prev_back:
            self.dpad_action.emit("back")

        st.prev_confirm = inp.confirm
        st.prev_back = inp.back
        st.prev_tab_prev = inp.tab_prev
        st.prev_tab_next = inp.tab_next

    def _refresh_controller_batteries_sync(self) -> None:
        active_keys: set[str] = set()

        for key, dev in list(self._sony_devices.items()):
            active_keys.add(key)
            wait_ms = 0 if dev.last_input is not None else 60
            inp = dev.poll_input(wait_ms=wait_ms)
            if inp is not None and inp.battery_percent is not None:
                self._controller_batteries[key] = {
                    "name": dev.short_name,
                    "percent": inp.battery_percent,
                    "charging": bool(inp.battery_charging),
                    "transport": dev.transport,
                }
            elif key not in self._controller_batteries:
                self._controller_batteries[key] = {
                    "name": dev.short_name,
                    "percent": None,
                    "charging": False,
                    "transport": dev.transport,
                }

        for slot, info in list(self._xinput_slots.items()):
            x_key = str(info["key"])
            active_keys.add(x_key)
            pct, chg = _read_xinput_battery(slot)
            self._controller_batteries[x_key] = {
                "name": str(info["name"]),
                "percent": pct,
                "charging": chg,
                "transport": str(info["transport"]),
            }

        for key, dev in list(self._generic_hid_devices.items()):
            active_keys.add(key)
            if key not in self._controller_batteries:
                self._controller_batteries[key] = {
                    "name": dev.short_name,
                    "percent": None,
                    "charging": False,
                    "transport": dev.transport,
                }

        for k in list(self._controller_batteries.keys()):
            if k not in active_keys:
                self._controller_batteries.pop(k, None)

    @Slot(object)
    def _on_audio_battery_result(self, result: object) -> None:
        if isinstance(result, tuple) and len(result) == 2:
            audio_info, bt_devices = result
        else:
            audio_info, bt_devices = result, None

        parsed = dict(audio_info) if isinstance(audio_info, dict) else None
        changed = parsed != self._last_audio_battery
        self._last_audio_battery = parsed

        if isinstance(bt_devices, list):
            new_map = {str(d["key"]): dict(d) for d in bt_devices if isinstance(d, dict) and d.get("key")}
            if new_map != self._bt_devices_by_key:
                changed = True
            if self._bt_baseline_ready:
                for k, dev in new_map.items():
                    if k not in self._bt_devices_by_key:
                        self.bluetooth_device_changed.emit(True, dict(dev))
                for k, old_dev in self._bt_devices_by_key.items():
                    if k not in new_map:
                        self.bluetooth_device_changed.emit(False, dict(old_dev))
            self._bt_devices_by_key = new_map
            self._bt_baseline_ready = True

        if changed:
            self.batteries_updated.emit(self._build_batteries_payload())

    def _build_batteries_payload(self) -> dict[str, object]:
        controllers_list: list[dict[str, object]] = []
        by_key: dict[str, dict[str, object]] = {}

        for key, dev in self._sony_devices.items():
            cached = self._controller_batteries.get(key) or {}
            entry = {
                "key": key,
                "name": dev.short_name,
                "percent": cached.get("percent"),
                "charging": bool(cached.get("charging", False)),
                "transport": dev.transport,
            }
            controllers_list.append(entry)
            by_key[key] = entry

        for slot in sorted(self._xinput_slots.keys()):
            info = self._xinput_slots[slot]
            x_key = str(info["key"])
            cached = self._controller_batteries.get(x_key) or {}
            entry = {
                "key": x_key,
                "name": str(info["name"]),
                "percent": cached.get("percent"),
                "charging": bool(cached.get("charging", False)),
                "transport": str(info["transport"]),
            }
            controllers_list.append(entry)
            by_key[x_key] = entry

        for key, dev in self._generic_hid_devices.items():
            cached = self._controller_batteries.get(key) or {}
            entry = {
                "key": key,
                "name": dev.short_name,
                "percent": cached.get("percent"),
                "charging": bool(cached.get("charging", False)),
                "transport": dev.transport,
            }
            controllers_list.append(entry)
            by_key[key] = entry

        primary: Optional[dict[str, object]] = None
        if self._primary_controller_key and self._primary_controller_key in by_key:
            p = by_key[self._primary_controller_key]
            primary = {
                "name": p["name"],
                "percent": p["percent"],
                "charging": p["charging"],
                "transport": p["transport"],
            }
        elif controllers_list:
            p = controllers_list[0]
            primary = {
                "name": p["name"],
                "percent": p["percent"],
                "charging": p["charging"],
                "transport": p["transport"],
            }

        return {
            "controller": primary,
            "controllers": controllers_list,
            "audio": dict(self._last_audio_battery) if self._last_audio_battery else None,
            "bluetooth_devices": self.connected_bluetooth_devices,
        }


# ---------------------------------------------------------------------------
# Banco de pruebas en consola (__main__)
# ---------------------------------------------------------------------------


if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )

    app = QCoreApplication(sys.argv)
    monitor = GamepadMonitor()

    def _on_controller_changed(label: str) -> None:
        if label:
            print(
                f"[SIGNAL controller_changed] Conectado(s): {label} "
                f"(sondeo={monitor.current_poll_interval_ms} ms)"
            )
        else:
            print(
                f"[SIGNAL controller_changed] Sin control activo "
                f"(sondeo={monitor.current_poll_interval_ms} ms)"
            )

    def _on_combo() -> None:
        new_mode = not monitor.navigation_mode
        monitor.set_navigation_mode(new_mode)
        print(
            f"[SIGNAL combo_triggered] Isla {'EXPANDIDA (navegación ON)' if new_mode else 'CONTRAÍDA (navegación OFF)'}"
        )

    def _on_dpad(action: str) -> None:
        print(f"[SIGNAL dpad_action] '{action}'")

    def _on_batteries(payload: dict) -> None:
        ctrls = payload.get("controllers") or (
            [payload["controller"]] if payload.get("controller") else []
        )
        audio = payload.get("audio")
        if ctrls:
            ctrl_parts = []
            for c in ctrls:
                pct = f"{c['percent']}%" if c.get("percent") is not None else "N/D"
                tr = f" {c['transport']}" if c.get("transport") else ""
                ctrl_parts.append(f"{c['name']}{tr}: {pct} (cargando={c.get('charging', False)})")
            ctrl_txt = " | ".join(ctrl_parts)
        else:
            ctrl_txt = "ninguno"
        audio_txt = f"{audio['name']} -> {audio['percent']}%" if audio else "ninguno"
        print(f"[SIGNAL batteries_updated] Controles: [{ctrl_txt}] | Audífonos BT: {audio_txt}")

    monitor.controller_changed.connect(_on_controller_changed)
    monitor.combo_triggered.connect(_on_combo)
    monitor.dpad_action.connect(_on_dpad)
    monitor.batteries_updated.connect(_on_batteries)
    app.aboutToQuit.connect(monitor.stop)

    signal.signal(signal.SIGINT, lambda *_: app.quit())
    sig_pump = QTimer()
    sig_pump.setInterval(250)
    sig_pump.timeout.connect(lambda: None)
    sig_pump.start()

    monitor.start()
    print("=== Ailand GamepadMonitor (Módulo 2: DualSense/DS4 HID + XInput + Audio BT) ===")
    print(f"Controles detectados: {monitor.active_controller_name or 'Ninguno'}")
    print(
        f"WM_DEVICECHANGE activo: {monitor.hotplug_active} | "
        f"Sondeo control: {monitor.current_poll_interval_ms} ms | "
        f"Audio BT: {monitor.bt_audio_poll_interval_ms} ms"
    )
    monitor.get_batteries()
    print("Mantén Create/Share + Options (o botón PS) 500 ms para abrir/cerrar navegación.")
    print("Con navegación abierta, prueba D-Pad / Stick / Cruz(A) / Círculo(B). Ctrl+C para salir.")

    sys.exit(app.exec())
