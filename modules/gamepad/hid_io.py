"""Entrada/salida HID overlapped, enumeración de controles y listener WM_DEVICECHANGE/WM_INPUT."""

from __future__ import annotations

import ctypes
import os
from ctypes import wintypes
from typing import Callable, Optional

from app.services.win32_common import (
    GUID as _GUID,
    is_valid_handle as _is_valid_handle,
)
from modules.gamepad.battery_bt import (
    _DIGCF_PRESENT,
    _bt_path_is_disconnected,
    _connected_bt_macs_map,
)
from modules.gamepad.controller_parser import (
    _UnifiedInput,
    is_raw_consumer_home_report,
    parse_dualsense_report,
    parse_dualshock4_report,
    parse_generic_hid_report,
)

# ---------------------------------------------------------------------------
# Constantes de identificación VID/PID
# ---------------------------------------------------------------------------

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
# Constantes y estructuras Win32 HID / RawInput
# ---------------------------------------------------------------------------

_ERROR_IO_PENDING = 997
_WAIT_OBJECT_0 = 0x00000000

_GENERIC_READ = 0x80000000
_GENERIC_WRITE = 0x40000000
_FILE_SHARE_READ = 0x00000001
_FILE_SHARE_WRITE = 0x00000002
_OPEN_EXISTING = 3
_FILE_FLAG_OVERLAPPED = 0x40000000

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


# ---------------------------------------------------------------------------
# DLLs Win32 aisladas y firmas explícitas
# ---------------------------------------------------------------------------

_user32 = ctypes.WinDLL("user32", use_last_error=True)
_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_setupapi = ctypes.WinDLL("setupapi", use_last_error=True)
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
# Backend Sony HID y HID genérico (hid.dll + setupapi.dll, no exclusivo)
# ---------------------------------------------------------------------------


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
        """Controladores HID genéricos no exponen reporte estándar de vibración."""
        _ = (left, right)
        return False

    def close(self) -> None:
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

        parsed = parse_generic_hid_report(raw)
        if parsed is not None:
            self.last_input = parsed
        return self.last_input

    def set_vibration(self, left: float, right: float) -> bool:
        """Controladores HID genéricos no exponen reporte estándar de vibración."""
        _ = (left, right)
        return False

    def close(self) -> None:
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
        self.disconnected = True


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

    found: list[tuple[str, str, bool]] = []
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

                sig = (vid, pid, "ig" if is_xinput_iface else "other")
                if sig in seen_pairs:
                    continue
                seen_pairs.add(sig)
                found.append((name, transport, is_xinput_iface))
            finally:
                _kernel32.CloseHandle(h_dev)
    finally:
        _setupapi.SetupDiDestroyDeviceInfoList(h_dev_info)

    found.sort(key=lambda item: (0 if item[2] else 1, item[0]))
    return [(name, transport) for name, transport, _ in found]


# ---------------------------------------------------------------------------
# Listener nativo WM_DEVICECHANGE / WM_INPUT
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
                _RAWINPUTDEVICE(0x0C, 0x01, _RIDEV_INPUTSINK, self._hwnd),
                _RAWINPUTDEVICE(0x01, 0x05, _RIDEV_INPUTSINK, self._hwnd),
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
