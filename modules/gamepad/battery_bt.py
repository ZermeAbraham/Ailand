"""Consultas PnP de batería Bluetooth (SetupAPI/CfgMgr32) y capa XInput."""

from __future__ import annotations

import ctypes
from ctypes import wintypes
from typing import Optional

from app.services.win32_common import (
    GUID as _GUID,
    is_valid_handle as _is_valid_handle,
    make_guid as _make_guid,
)
from modules.gamepad.controller_parser import (
    _XINPUT_GAMEPAD,
    _clamp_motor,
    _decode_dualsense_battery as _decode_dualsense_battery,
    _decode_dualshock4_battery as _decode_dualshock4_battery,
)

# ---------------------------------------------------------------------------
# Constantes y estructuras PnP / Bluetooth
# ---------------------------------------------------------------------------

_ERROR_SUCCESS = 0
_DIGCF_PRESENT = 0x00000002
_DIGCF_ALLCLASSES = 0x00000004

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
# DLLs PnP (SetupAPI / CfgMgr32)
# ---------------------------------------------------------------------------

_setupapi = ctypes.WinDLL("setupapi", use_last_error=True)
_cfgmgr32 = ctypes.WinDLL("cfgmgr32", use_last_error=True)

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

# ---------------------------------------------------------------------------
# Capa XInput (xinput1_4.dll)
# ---------------------------------------------------------------------------

_XUSER_MAX_COUNT = 4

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


def is_xinput_available() -> bool:
    """Indica si hay una DLL XInput disponible en el sistema."""
    return _xinput is not None


# ---------------------------------------------------------------------------
# Consulta PnP de batería de audífonos y dispositivos Bluetooth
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
