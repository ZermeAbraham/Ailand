"""Módulo 4 de Ailand: gestor asíncrono de perfiles de pantalla y audio.

Implementa conmutación segura de topología Win32 en Python puro (``ctypes`` +
``PySide6.QtCore``) mediante ``QueryDisplayConfig`` / ``SetDisplayConfig`` en
cascada de 3 intentos, ``EnsurePrimary`` y verificación de disponibilidad de
destino, junto con cambio automático del dispositivo de audio predeterminado vía
COM ``IPolicyConfig::SetDefaultEndpoint`` tras esperar 1500 ms a la negociación
EDID HDMI/DisplayPort.
"""

from __future__ import annotations

import ctypes
import json
import logging
import os
import re
import struct
import uuid
from ctypes import wintypes
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QObject, QTimer, Signal, Slot

log = logging.getLogger("ailand.display_audio")

# ---------------------------------------------------------------------------
# Constantes de perfiles y temporización
# ---------------------------------------------------------------------------

_LEGACY_MIGRATED_LABELS: dict[str, str] = {
    "tv_couch": "TV",
    "desktop_3mon": "3 Monitores",
    "dual": "Dual",
}


_OLED_EXACT_TOKENS = (
    "oled",
    "qd-oled",
    "woled",
    "ultragear+",
    "gsm5ce9",
    "27gr95",
    "27gs95",
    "32gs95",
    "34gs95",
    "45gr95",
    "aw3423",
    "aw3225",
    "aw2725",
    "fo27q3",
    "fo32u2",
    "pg27aqdm",
    "pg32ucdm",
    "271qrx",
    "321urx",
    "oled80",
    "s90c",
    "s90d",
    "s95c",
    "s95d",
)
_OLED_TV_WORD_RE = re.compile(r"\b(c2|c3|c4|g2|g3|g4)\b", re.IGNORECASE)


def is_oled_monitor_name(name: str, hw_id: str = "") -> bool:
    """Detecta si el nombre o hardware ID de pantalla corresponde a un panel OLED."""
    combined = f"{name or ''} {hw_id or ''}".strip().lower()
    if not combined:
        return False
    if any(tok in combined for tok in _OLED_EXACT_TOKENS):
        return True
    if "lg" in combined and _OLED_TV_WORD_RE.search(combined):
        return True
    return False


def detect_screen_is_oled(screen_name: str = "", screen_model: str = "") -> tuple[bool, str]:
    """Evalúa si la pantalla actual (QScreen + DisplayConfig activo) es OLED."""
    label = (screen_model or screen_name or "").strip()
    if is_oled_monitor_name(screen_model, screen_name):
        return True, label or "OLED Monitor"
    try:
        monitors = list_displays()
        for mon in monitors:
            if not mon.get("active"):
                continue
            fname = str(mon.get("name") or "")
            hwid = str(mon.get("hw_id") or "")
            if screen_name and screen_name.lower() in f"{fname} {hwid}".lower():
                return is_oled_monitor_name(fname, hwid), fname or screen_name
            if screen_model and screen_model.lower() in f"{fname} {hwid}".lower():
                return is_oled_monitor_name(fname, hwid), fname or screen_model
    except Exception:
        pass
    return False, label

EDID_SETTLE_DELAY_MS = 1500
TRANSIENT_RETRY_DELAY_MS = 1000

# ---------------------------------------------------------------------------
# Constantes y estructuras Win32 DisplayConfig (user32.dll)
# ---------------------------------------------------------------------------

_QDC_ALL_PATHS = 0x00000001
_QDC_ONLY_ACTIVE_PATHS = 0x00000002

_DISPLAYCONFIG_PATH_ACTIVE = 0x00000001
_INVALID_MODE_IDX = 0xFFFFFFFF

_SDC_TOPOLOGY_SUPPLIED = 0x00000010
_SDC_USE_SUPPLIED_DISPLAY_CONFIG = 0x00000020
_SDC_APPLY = 0x00000080
_SDC_SAVE_TO_DATABASE = 0x00000200
_SDC_ALLOW_CHANGES = 0x00000400
_SDC_ALLOW_PATH_ORDER_CHANGES = 0x00002000

_DISPLAYCONFIG_DEVICE_INFO_GET_TARGET_NAME = 2
_DISPLAYCONFIG_DEVICE_INFO_GET_ADVANCED_COLOR_INFO = 9
_DISPLAYCONFIG_DEVICE_INFO_SET_ADVANCED_COLOR_STATE = 10
_DISPLAYCONFIG_DEVICE_INFO_GET_ADVANCED_COLOR_INFO_2 = 15
_DISPLAYCONFIG_DEVICE_INFO_SET_HDR_STATE = 16
_DISPLAYCONFIG_MODE_INFO_TYPE_SOURCE = 1
_DISPLAYCONFIG_PIXELFORMAT_32BPP = 4
_DISPLAYCONFIG_ROTATION_IDENTITY = 1
_DISPLAYCONFIG_SCALING_PREFERRED = 128

_HW_ID_PATTERN = re.compile(r"DISPLAY#([^#]+)#", re.IGNORECASE)


class _LUID(ctypes.Structure):
    _fields_ = [
        ("LowPart", wintypes.DWORD),
        ("HighPart", wintypes.LONG),
    ]


class _RATIONAL(ctypes.Structure):
    _fields_ = [
        ("Numerator", wintypes.UINT),
        ("Denominator", wintypes.UINT),
    ]


class _DISPLAYCONFIG_PATH_SOURCE_INFO(ctypes.Structure):
    _fields_ = [
        ("adapterId", _LUID),
        ("id", wintypes.UINT),
        ("modeInfoIdx", wintypes.UINT),
        ("statusFlags", wintypes.UINT),
    ]


class _DISPLAYCONFIG_PATH_TARGET_INFO(ctypes.Structure):
    _fields_ = [
        ("adapterId", _LUID),
        ("id", wintypes.UINT),
        ("modeInfoIdx", wintypes.UINT),
        ("outputTechnology", wintypes.UINT),
        ("rotation", wintypes.UINT),
        ("scaling", wintypes.UINT),
        ("refreshRate", _RATIONAL),
        ("scanLineOrdering", wintypes.UINT),
        ("targetAvailable", wintypes.BOOL),
        ("statusFlags", wintypes.UINT),
    ]


class _DISPLAYCONFIG_PATH_INFO(ctypes.Structure):
    _fields_ = [
        ("sourceInfo", _DISPLAYCONFIG_PATH_SOURCE_INFO),
        ("targetInfo", _DISPLAYCONFIG_PATH_TARGET_INFO),
        ("flags", wintypes.UINT),
    ]


class _DISPLAYCONFIG_MODE_INFO(ctypes.Structure):
    _fields_ = [
        ("infoType", wintypes.UINT),
        ("id", wintypes.UINT),
        ("adapterId", _LUID),
        ("data", ctypes.c_ubyte * 48),
    ]


class _DISPLAYCONFIG_DEVICE_INFO_HEADER(ctypes.Structure):
    _fields_ = [
        ("type", wintypes.UINT),
        ("size", wintypes.UINT),
        ("adapterId", _LUID),
        ("id", wintypes.UINT),
    ]


class _DISPLAYCONFIG_TARGET_DEVICE_NAME(ctypes.Structure):
    _fields_ = [
        ("header", _DISPLAYCONFIG_DEVICE_INFO_HEADER),
        ("flags", wintypes.UINT),
        ("outputTechnology", wintypes.UINT),
        ("edidManufactureId", wintypes.USHORT),
        ("edidProductCodeId", wintypes.USHORT),
        ("connectorInstance", wintypes.UINT),
        ("monitorFriendlyDeviceName", wintypes.WCHAR * 64),
        ("monitorDevicePath", wintypes.WCHAR * 128),
    ]


class _DISPLAYCONFIG_GET_ADVANCED_COLOR_INFO(ctypes.Structure):
    _fields_ = [
        ("header", _DISPLAYCONFIG_DEVICE_INFO_HEADER),
        ("value", wintypes.UINT),
        ("colorEncoding", wintypes.UINT),
        ("bitsPerColorChannel", wintypes.UINT),
    ]


class _DISPLAYCONFIG_GET_ADVANCED_COLOR_INFO_2(ctypes.Structure):
    _fields_ = [
        ("header", _DISPLAYCONFIG_DEVICE_INFO_HEADER),
        ("value", wintypes.UINT),
        ("colorEncoding", wintypes.UINT),
        ("bitsPerColorChannel", wintypes.UINT),
        ("activeColorMode", wintypes.UINT),
    ]


class _DISPLAYCONFIG_SET_ADVANCED_COLOR_STATE(ctypes.Structure):
    _fields_ = [
        ("header", _DISPLAYCONFIG_DEVICE_INFO_HEADER),
        ("value", wintypes.UINT),
    ]


# ---------------------------------------------------------------------------
# Constantes y estructuras COM CoreAudio (ole32.dll + IPolicyConfig)
# ---------------------------------------------------------------------------


class _GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", wintypes.DWORD),
        ("Data2", wintypes.WORD),
        ("Data3", wintypes.WORD),
        ("Data4", ctypes.c_ubyte * 8),
    ]


def _make_guid(d1: int, d2: int, d3: int, d4_hex: str) -> _GUID:
    return _GUID(d1, d2, d3, (ctypes.c_ubyte * 8)(*bytes.fromhex(d4_hex)))


class _PROPERTYKEY(ctypes.Structure):
    _fields_ = [
        ("fmtid", _GUID),
        ("pid", wintypes.DWORD),
    ]


class _PROPVARIANT(ctypes.Structure):
    _fields_ = [
        ("vt", wintypes.USHORT),
        ("wReserved1", wintypes.USHORT),
        ("wReserved2", wintypes.USHORT),
        ("wReserved3", wintypes.USHORT),
        ("pwszVal", wintypes.LPWSTR),
        ("pad", ctypes.c_uint64),
    ]


_COINIT_APARTMENTTHREADED = 0x2
_CLSCTX_ALL = 0x17
_ERENDER = 0
_DEVICE_STATE_ACTIVE = 1
_STGM_READ = 0
_VT_LPWSTR = 31

_CLSID_MMDeviceEnumerator = _make_guid(0xBCDE0395, 0xE52F, 0x467C, "8E3DC4579291692E")
_IID_IMMDeviceEnumerator = _make_guid(0xA95664D2, 0x9614, 0x4F35, "A746DE8DB63617E6")
_CLSID_PolicyConfigClient = _make_guid(0x870AF99C, 0x171D, 0x4F9E, "AF0DE63DF40C2BC9")
_IID_IPolicyConfig = _make_guid(0xF8679F50, 0x850A, 0x41CF, "9C72430F290290C8")
_IID_IPolicyConfigVista = _make_guid(0x568B9108, 0x44BF, 0x40B4, "900686AFE5B5A620")
_PKEY_DEVICE_FRIENDLY_NAME = _PROPERTYKEY(
    _make_guid(0xA45C254E, 0xDF1C, 0x4EFD, "802067D146A850E0"),
    14,
)

# ---------------------------------------------------------------------------
# DLLs Win32 aisladas
# ---------------------------------------------------------------------------

_user32 = ctypes.WinDLL("user32", use_last_error=True)
_ole32 = ctypes.WinDLL("ole32", use_last_error=True)

_user32.GetDisplayConfigBufferSizes.argtypes = [
    wintypes.UINT,
    ctypes.POINTER(wintypes.UINT),
    ctypes.POINTER(wintypes.UINT),
]
_user32.GetDisplayConfigBufferSizes.restype = ctypes.c_long

_user32.QueryDisplayConfig.argtypes = [
    wintypes.UINT,
    ctypes.POINTER(wintypes.UINT),
    ctypes.c_void_p,
    ctypes.POINTER(wintypes.UINT),
    ctypes.c_void_p,
    ctypes.c_void_p,
]
_user32.QueryDisplayConfig.restype = ctypes.c_long

_user32.DisplayConfigGetDeviceInfo.argtypes = [ctypes.c_void_p]
_user32.DisplayConfigGetDeviceInfo.restype = ctypes.c_long

_user32.DisplayConfigSetDeviceInfo.argtypes = [ctypes.c_void_p]
_user32.DisplayConfigSetDeviceInfo.restype = ctypes.c_long

_user32.SetDisplayConfig.argtypes = [
    wintypes.UINT,
    ctypes.c_void_p,
    wintypes.UINT,
    ctypes.c_void_p,
    wintypes.UINT,
]
_user32.SetDisplayConfig.restype = ctypes.c_long

_ole32.CoInitializeEx.argtypes = [ctypes.c_void_p, wintypes.DWORD]
_ole32.CoInitializeEx.restype = ctypes.c_long

_ole32.CoUninitialize.argtypes = []
_ole32.CoUninitialize.restype = None

_ole32.CoCreateInstance.argtypes = [
    ctypes.POINTER(_GUID),
    ctypes.c_void_p,
    wintypes.DWORD,
    ctypes.POINTER(_GUID),
    ctypes.POINTER(ctypes.c_void_p),
]
_ole32.CoCreateInstance.restype = ctypes.c_long

_ole32.CoTaskMemFree.argtypes = [ctypes.c_void_p]
_ole32.CoTaskMemFree.restype = None

_ole32.PropVariantClear.argtypes = [ctypes.POINTER(_PROPVARIANT)]
_ole32.PropVariantClear.restype = ctypes.c_long


def _vtbl_fn(obj_ptr: ctypes.c_void_p, index: int, restype: object, *argtypes: object):
    vtable = ctypes.cast(obj_ptr, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    return ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)(vtable[index])


def default_profiles_path() -> Path:
    """Devuelve la ruta local por defecto para los perfiles JSON."""
    local_appdata = Path(os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData" / "Local")))
    return local_appdata / "Ailand" / "display_audio_profiles.json"


# ---------------------------------------------------------------------------
# Capa DisplayConfig (user32.dll)
# ---------------------------------------------------------------------------


def _extract_hw_id(device_path: str) -> str:
    match = _HW_ID_PATTERN.search(device_path or "")
    return match.group(1).upper() if match else ""


def _query_config(
    flags: int,
) -> tuple[bool, list[_DISPLAYCONFIG_PATH_INFO], list[_DISPLAYCONFIG_MODE_INFO], int]:
    num_paths = wintypes.UINT(0)
    num_modes = wintypes.UINT(0)
    rc = int(
        _user32.GetDisplayConfigBufferSizes(
            flags, ctypes.byref(num_paths), ctypes.byref(num_modes)
        )
    )
    if rc != 0:
        return False, [], [], rc

    paths = (_DISPLAYCONFIG_PATH_INFO * max(1, num_paths.value))()
    modes = (_DISPLAYCONFIG_MODE_INFO * max(1, num_modes.value))()
    rc = int(
        _user32.QueryDisplayConfig(
            flags,
            ctypes.byref(num_paths),
            paths,
            ctypes.byref(num_modes),
            modes,
            None,
        )
    )
    if rc != 0:
        return False, [], [], rc

    return True, list(paths[: int(num_paths.value)]), list(modes[: int(num_modes.value)]), 0


def _try_get_target_name(adapter_id: _LUID, target_id: int) -> tuple[str, str]:
    req = _DISPLAYCONFIG_TARGET_DEVICE_NAME()
    req.header.type = _DISPLAYCONFIG_DEVICE_INFO_GET_TARGET_NAME
    req.header.size = ctypes.sizeof(_DISPLAYCONFIG_TARGET_DEVICE_NAME)
    req.header.adapterId = adapter_id
    req.header.id = target_id
    if _user32.DisplayConfigGetDeviceInfo(ctypes.byref(req)) != 0:
        return "", ""
    return req.monitorFriendlyDeviceName.strip(), req.monitorDevicePath.strip()


def _unpack_source_mode(mode: _DISPLAYCONFIG_MODE_INFO) -> Optional[tuple[int, int, int, int]]:
    if mode.infoType != _DISPLAYCONFIG_MODE_INFO_TYPE_SOURCE:
        return None
    raw = bytes(mode.data)
    if len(raw) < 20:
        return None
    width, height, _pf, pos_x, pos_y = struct.unpack_from("<IIIii", raw, 0)
    return int(width), int(height), int(pos_x), int(pos_y)


def _pack_source_mode(width: int, height: int, pos_x: int, pos_y: int) -> (ctypes.c_ubyte * 48):
    buf = (ctypes.c_ubyte * 48)()
    raw = bytearray(48)
    struct.pack_into(
        "<IIIii",
        raw,
        0,
        max(640, int(width)),
        max(480, int(height)),
        _DISPLAYCONFIG_PIXELFORMAT_32BPP,
        int(pos_x),
        int(pos_y),
    )
    ctypes.memmove(buf, bytes(raw), 48)
    return buf


def list_displays() -> list[dict[str, object]]:
    """Lista todas las pantallas disponibles e indica cuáles están activas."""
    ok_act, act_paths, act_modes, _ = _query_config(_QDC_ONLY_ACTIVE_PATHS)
    active_by_target: dict[int, dict[str, object]] = {}
    if ok_act:
        for p in act_paths:
            tid = int(p.targetInfo.id)
            midx = int(p.sourceInfo.modeInfoIdx)
            w, h, x, y = 0, 0, 0, 0
            if midx < len(act_modes):
                unpacked = _unpack_source_mode(act_modes[midx])
                if unpacked is not None:
                    w, h, x, y = unpacked
            den = int(p.targetInfo.refreshRate.Denominator)
            num = int(p.targetInfo.refreshRate.Numerator)
            hz = round(num / den, 2) if den > 0 and num > 0 else 0.0
            active_by_target[tid] = {
                "width": w,
                "height": h,
                "x": x,
                "y": y,
                "primary": (x == 0 and y == 0),
                "refresh_hz": hz,
                "refresh_num": num,
                "refresh_den": den,
                "rotation": int(p.targetInfo.rotation),
                "scaling": int(p.targetInfo.scaling),
            }

    ok_all, all_paths, _all_modes, _ = _query_config(_QDC_ALL_PATHS)
    if not ok_all:
        return []

    seen_targets: set[int] = set()
    displays: list[dict[str, object]] = []
    for p in all_paths:
        if not p.targetInfo.targetAvailable:
            continue
        tid = int(p.targetInfo.id)
        if tid in seen_targets:
            continue
        seen_targets.add(tid)

        name, path = _try_get_target_name(p.targetInfo.adapterId, tid)
        hw_id = _extract_hw_id(path)
        act_info = active_by_target.get(tid)
        displays.append(
            {
                "target_id": tid,
                "hw_id": hw_id,
                "name": name or hw_id or f"Target {tid}",
                "device_path": path,
                "active": act_info is not None,
                "width": act_info["width"] if act_info else 0,
                "height": act_info["height"] if act_info else 0,
                "x": act_info["x"] if act_info else 0,
                "y": act_info["y"] if act_info else 0,
                "primary": act_info["primary"] if act_info else False,
                "refresh_hz": act_info["refresh_hz"] if act_info else 0.0,
                "refresh_num": act_info["refresh_num"] if act_info else 0,
                "refresh_den": act_info["refresh_den"] if act_info else 0,
                "rotation": act_info["rotation"] if act_info else _DISPLAYCONFIG_ROTATION_IDENTITY,
                "scaling": act_info["scaling"] if act_info else _DISPLAYCONFIG_SCALING_PREFERRED,
            }
        )
    return displays


def capture_active_displays() -> list[dict[str, object]]:
    """Captura los monitores activos actuales ordenando primero el principal."""
    active = [d for d in list_displays() if d["active"]]
    active.sort(key=lambda d: (0 if d["primary"] else 1, int(d["x"]), int(d["y"])))
    return [
        {
            "hw_id": d["hw_id"],
            "name": d["name"],
            "device_path": d["device_path"],
            "width": d["width"],
            "height": d["height"],
            "x": d["x"],
            "y": d["y"],
            "primary": d["primary"],
            "refresh_hz": d["refresh_hz"],
            "refresh_num": d["refresh_num"],
            "refresh_den": d["refresh_den"],
            "rotation": d["rotation"],
            "scaling": d["scaling"],
        }
        for d in active
    ]


def match_monitors_to_targets(
    saved_monitors: list[dict[str, object]],
    live_targets: list[dict[str, object]],
) -> list[tuple[dict[str, object], dict[str, object]]]:
    """Empareja monitores guardados con destinos físicos sin reutilizar ningún destino.

    Paso 1: coincidencia exacta por ``device_path`` normalizado.
    Paso 2: coincidencia por ``hw_id`` únicamente sobre destinos aún no asignados
    (evita colisiones cuando hay dos monitores idénticos del mismo modelo).
    """
    used_keys: set[object] = set()
    matched_by_idx: dict[int, dict[str, object]] = {}

    # Paso 1: identificar por device_path exacto
    for idx, mon in enumerate(saved_monitors):
        saved_path = str(mon.get("device_path") or "").strip().lower()
        if not saved_path:
            continue
        for target in live_targets:
            t_key = target.get("key")
            if t_key in used_keys:
                continue
            live_path = str(target.get("device_path") or "").strip().lower()
            if live_path and live_path == saved_path:
                matched_by_idx[idx] = target
                used_keys.add(t_key)
                break

    # Paso 2: identificar restantes por hw_id sin repetir destino
    for idx, mon in enumerate(saved_monitors):
        if idx in matched_by_idx:
            continue
        hw_id = str(mon.get("hw_id") or "").strip().lower()
        if not hw_id:
            continue
        for target in live_targets:
            t_key = target.get("key")
            if t_key in used_keys:
                continue
            t_hw = str(target.get("hw_id") or "").strip().lower()
            live_path = str(target.get("device_path") or "").strip().lower()
            if (t_hw and t_hw == hw_id) or (live_path and hw_id in live_path):
                matched_by_idx[idx] = target
                used_keys.add(t_key)
                break

    return [(saved_monitors[i], matched_by_idx[i]) for i in range(len(saved_monitors)) if i in matched_by_idx]


def _is_topology_already_active(saved_monitors: list[dict[str, object]]) -> bool:
    ok, act_paths, act_modes, _ = _query_config(_QDC_ONLY_ACTIVE_PATHS)
    if not ok or len(act_paths) != len(saved_monitors) or not saved_monitors:
        return False

    live_targets: list[dict[str, object]] = []
    for p in act_paths:
        tid = int(p.targetInfo.id)
        aid = p.targetInfo.adapterId
        _name, dev_path = _try_get_target_name(aid, tid)
        if not dev_path:
            return False
        live_targets.append(
            {
                "key": (int(aid.LowPart), int(aid.HighPart), tid),
                "device_path": dev_path,
                "hw_id": _extract_hw_id(dev_path),
                "mode_idx": int(p.sourceInfo.modeInfoIdx),
            }
        )

    pairs = match_monitors_to_targets(saved_monitors, live_targets)
    if len(pairs) != len(saved_monitors):
        return False

    primary_spec = next((m for m in saved_monitors if m.get("primary")), saved_monitors[0])
    primary_target = next((t for m, t in pairs if m is primary_spec), None)
    if primary_target is None:
        return False

    midx = int(primary_target["mode_idx"])
    if midx >= len(act_modes):
        return False
    unpacked = _unpack_source_mode(act_modes[midx])
    return unpacked is not None and unpacked[2] == 0 and unpacked[3] == 0


def _ensure_primary_monitor(primary_mon: dict[str, object]) -> int:
    ok, act_paths, act_modes, rc = _query_config(_QDC_ONLY_ACTIVE_PATHS)
    if not ok:
        return rc

    live_targets: list[dict[str, object]] = []
    for p in act_paths:
        tid = int(p.targetInfo.id)
        aid = p.targetInfo.adapterId
        _name, dev_path = _try_get_target_name(aid, tid)
        live_targets.append(
            {
                "key": (int(aid.LowPart), int(aid.HighPart), tid),
                "device_path": dev_path,
                "hw_id": _extract_hw_id(dev_path),
                "mode_idx": int(p.sourceInfo.modeInfoIdx),
            }
        )

    pairs = match_monitors_to_targets([primary_mon], live_targets)
    if not pairs:
        return 0
    primary_mode_idx = int(pairs[0][1]["mode_idx"])

    if primary_mode_idx >= len(act_modes):
        return 0

    unpacked = _unpack_source_mode(act_modes[primary_mode_idx])
    if unpacked is None:
        return 0
    _w, _h, px, py = unpacked
    if px == 0 and py == 0:
        return 0

    for mode in act_modes:
        cur = _unpack_source_mode(mode)
        if cur is not None:
            mw, mh, mx, my = cur
            mode.data = _pack_source_mode(mw, mh, mx - px, my - py)

    p_arr = (_DISPLAYCONFIG_PATH_INFO * len(act_paths))(*act_paths)
    m_arr = (_DISPLAYCONFIG_MODE_INFO * len(act_modes))(*act_modes)
    return int(
        _user32.SetDisplayConfig(
            len(act_paths),
            p_arr,
            len(act_modes),
            m_arr,
            _SDC_APPLY | _SDC_USE_SUPPLIED_DISPLAY_CONFIG | _SDC_SAVE_TO_DATABASE,
        )
    )


def _apply_display_topology(
    saved_monitors: list[dict[str, object]],
    force: bool = False,
) -> tuple[bool, int, str]:
    """Aplica topología mediante cascada de 3 intentos sobre Win32 DisplayConfig."""
    if not saved_monitors:
        return False, 2, "Perfil sin monitores configurados."

    if not force and _is_topology_already_active(saved_monitors):
        return True, 0, "already_active"

    ok_all, all_paths, _all_modes, rc_q = _query_config(_QDC_ALL_PATHS)
    if not ok_all:
        return False, rc_q, f"QueryDisplayConfig(QDC_ALL_PATHS) falló (rc={rc_q})"

    targets_by_key: dict[tuple[int, int, int], dict[str, object]] = {}
    for p in all_paths:
        if not p.targetInfo.targetAvailable:
            continue
        tid = int(p.targetInfo.id)
        aid = p.targetInfo.adapterId
        t_key = (int(aid.LowPart), int(aid.HighPart), tid)
        entry = targets_by_key.get(t_key)
        if entry is None:
            _name, dev_path = _try_get_target_name(aid, tid)
            if not dev_path:
                continue
            entry = {
                "key": t_key,
                "device_path": dev_path,
                "hw_id": _extract_hw_id(dev_path),
                "paths": [],
            }
            targets_by_key[t_key] = entry
        entry["paths"].append(p)

    pairs = match_monitors_to_targets(saved_monitors, list(targets_by_key.values()))
    chosen_paths: list[_DISPLAYCONFIG_PATH_INFO] = []
    chosen_specs: list[dict[str, object]] = []

    for idx, (mon_spec, target) in enumerate(pairs):
        desired_source_id = idx
        t_paths = list(target.get("paths") or [])
        picked = next((p for p in t_paths if int(p.sourceInfo.id) == desired_source_id), None)
        if picked is None and t_paths:
            picked = t_paths[0]
        if picked is not None:
            copied = _DISPLAYCONFIG_PATH_INFO()
            ctypes.memmove(
                ctypes.byref(copied),
                ctypes.byref(picked),
                ctypes.sizeof(_DISPLAYCONFIG_PATH_INFO),
            )
            copied.sourceInfo.id = desired_source_id
            chosen_paths.append(copied)
            chosen_specs.append(mon_spec)

    # Guardia de seguridad: si falta el monitor único o no hay ninguno disponible, abortar.
    if not chosen_paths or (len(saved_monitors) == 1 and len(chosen_paths) != 1):
        return False, 2, "Monitor destino no disponible o desconectado."

    primary_spec = next(
        (m for m in chosen_specs if m.get("primary")),
        chosen_specs[0],
    )

    # Intento 1: SDC_TOPOLOGY_SUPPLIED (restaura Hz/HDR/escala guardados por Windows)
    topo_paths = (_DISPLAYCONFIG_PATH_INFO * len(chosen_paths))()
    for i, p in enumerate(chosen_paths):
        ctypes.memmove(
            ctypes.byref(topo_paths[i]),
            ctypes.byref(p),
            ctypes.sizeof(_DISPLAYCONFIG_PATH_INFO),
        )
        topo_paths[i].flags = _DISPLAYCONFIG_PATH_ACTIVE
        topo_paths[i].sourceInfo.modeInfoIdx = _INVALID_MODE_IDX
        topo_paths[i].targetInfo.modeInfoIdx = _INVALID_MODE_IDX
        topo_paths[i].sourceInfo.statusFlags = 0
        topo_paths[i].targetInfo.statusFlags = 0

    rc1 = int(
        _user32.SetDisplayConfig(
            len(chosen_paths),
            topo_paths,
            0,
            None,
            _SDC_APPLY | _SDC_TOPOLOGY_SUPPLIED | _SDC_ALLOW_PATH_ORDER_CHANGES,
        )
    )
    if rc1 == 0:
        if len(chosen_paths) > 1:
            _ensure_primary_monitor(primary_spec)
        return True, 0, "topology_supplied"

    # Intento 2: SDC_USE_SUPPLIED_DISPLAY_CONFIG + modos fuente serializados del JSON
    src_paths = (_DISPLAYCONFIG_PATH_INFO * len(chosen_paths))()
    src_modes = (_DISPLAYCONFIG_MODE_INFO * len(chosen_paths))()

    base_x = int(primary_spec.get("x") or 0)
    base_y = int(primary_spec.get("y") or 0)
    running_x = 0

    for i, (p, spec) in enumerate(zip(chosen_paths, chosen_specs)):
        width = int(spec.get("width") or 1920)
        height = int(spec.get("height") or 1080)
        if spec.get("x") is not None and spec.get("y") is not None:
            pos_x = int(spec["x"]) - base_x
            pos_y = int(spec["y"]) - base_y
        else:
            pos_x = running_x
            pos_y = 0

        ctypes.memmove(
            ctypes.byref(src_paths[i]),
            ctypes.byref(p),
            ctypes.sizeof(_DISPLAYCONFIG_PATH_INFO),
        )
        src_paths[i].flags = _DISPLAYCONFIG_PATH_ACTIVE
        src_paths[i].sourceInfo.modeInfoIdx = i
        src_paths[i].sourceInfo.statusFlags = 0
        src_paths[i].targetInfo.modeInfoIdx = _INVALID_MODE_IDX
        src_paths[i].targetInfo.statusFlags = 0
        src_paths[i].targetInfo.rotation = int(
            spec.get("rotation") or _DISPLAYCONFIG_ROTATION_IDENTITY
        )
        src_paths[i].targetInfo.scaling = int(
            spec.get("scaling") or _DISPLAYCONFIG_SCALING_PREFERRED
        )
        src_paths[i].targetInfo.refreshRate = _RATIONAL(
            int(spec.get("refresh_num") or 0),
            int(spec.get("refresh_den") or 0),
        )
        src_paths[i].targetInfo.scanLineOrdering = 0

        src_modes[i].infoType = _DISPLAYCONFIG_MODE_INFO_TYPE_SOURCE
        src_modes[i].id = src_paths[i].sourceInfo.id
        src_modes[i].adapterId = src_paths[i].sourceInfo.adapterId
        src_modes[i].data = _pack_source_mode(width, height, pos_x, pos_y)
        running_x += width

    rc2 = int(
        _user32.SetDisplayConfig(
            len(chosen_paths),
            src_paths,
            len(chosen_paths),
            src_modes,
            _SDC_APPLY
            | _SDC_USE_SUPPLIED_DISPLAY_CONFIG
            | _SDC_ALLOW_CHANGES
            | _SDC_SAVE_TO_DATABASE,
        )
    )
    if rc2 == 0:
        return True, 0, "supplied_with_modes"

    # Intento 3: SDC_USE_SUPPLIED_DISPLAY_CONFIG dejando que Windows elija modos
    rc3 = int(
        _user32.SetDisplayConfig(
            len(chosen_paths),
            topo_paths,
            0,
            None,
            _SDC_APPLY
            | _SDC_USE_SUPPLIED_DISPLAY_CONFIG
            | _SDC_ALLOW_CHANGES
            | _SDC_SAVE_TO_DATABASE,
        )
    )
    if rc3 == 0:
        if len(chosen_paths) > 1:
            _ensure_primary_monitor(primary_spec)
        return True, 0, "supplied_fallback"

    return False, rc3, f"SetDisplayConfig falló (rc1={rc1}, rc2={rc2}, rc3={rc3})"


def _query_hdr_state(adapter_id: _LUID, target_id: int) -> tuple[bool, bool, int]:
    """Consulta soporte y estado actual de HDR (Advanced Color + Win11 24H2 INFO_2) en DisplayConfig."""
    req = _DISPLAYCONFIG_GET_ADVANCED_COLOR_INFO()
    req.header.type = _DISPLAYCONFIG_DEVICE_INFO_GET_ADVANCED_COLOR_INFO
    req.header.size = ctypes.sizeof(_DISPLAYCONFIG_GET_ADVANCED_COLOR_INFO)
    req.header.adapterId = adapter_id
    req.header.id = int(target_id)
    if int(_user32.DisplayConfigGetDeviceInfo(ctypes.byref(req))) == 0:
        val = int(req.value)
        supported = bool(val & 0x1)
        enabled = bool(val & 0x2)
        bpc = int(req.bitsPerColorChannel or 8)
        return supported, enabled, bpc

    req2 = _DISPLAYCONFIG_GET_ADVANCED_COLOR_INFO_2()
    req2.header.type = _DISPLAYCONFIG_DEVICE_INFO_GET_ADVANCED_COLOR_INFO_2
    req2.header.size = ctypes.sizeof(_DISPLAYCONFIG_GET_ADVANCED_COLOR_INFO_2)
    req2.header.adapterId = adapter_id
    req2.header.id = int(target_id)
    if int(_user32.DisplayConfigGetDeviceInfo(ctypes.byref(req2))) == 0:
        val2 = int(req2.value)
        supported = bool(val2 & 0x10) or bool(val2 & 0x1)
        enabled = bool(val2 & 0x20) or int(req2.activeColorMode) == 2 or bool(val2 & 0x2)
        bpc = int(req2.bitsPerColorChannel or 8)
        return supported, enabled, bpc

    return False, False, 8


def list_monitors_hdr() -> list[dict[str, object]]:
    """Lista monitores activos con su estado y soporte HDR."""
    ok, act_paths, act_modes, _ = _query_config(_QDC_ONLY_ACTIVE_PATHS)
    if not ok or not act_paths:
        return []

    seen: set[tuple[int, int, int]] = set()
    monitors: list[dict[str, object]] = []
    for p in act_paths:
        tid = int(p.targetInfo.id)
        aid = p.targetInfo.adapterId
        key = (int(aid.LowPart), int(aid.HighPart), tid)
        if key in seen:
            continue
        seen.add(key)

        name, path = _try_get_target_name(aid, tid)
        hw_id = _extract_hw_id(path)
        supported, enabled, bpc = _query_hdr_state(aid, tid)

        primary = False
        midx = int(p.sourceInfo.modeInfoIdx)
        if midx < len(act_modes):
            unpacked = _unpack_source_mode(act_modes[midx])
            if unpacked is not None and unpacked[2] == 0 and unpacked[3] == 0:
                primary = True

        monitors.append(
            {
                "target_id": tid,
                "adapter_low": int(aid.LowPart),
                "adapter_high": int(aid.HighPart),
                "name": name or hw_id or f"Monitor {tid}",
                "hw_id": hw_id,
                "hdr_supported": supported,
                "hdr_enabled": enabled,
                "bpc": bpc,
                "primary": primary,
            }
        )

    monitors.sort(key=lambda m: (0 if m["primary"] else 1, str(m["name"]).lower()))
    return monitors


def set_monitor_hdr(target_id: int, enable: bool) -> tuple[bool, str]:
    """Activa o desactiva HDR en un monitor activo por su target_id."""
    ok, act_paths, _modes, rc_q = _query_config(_QDC_ONLY_ACTIVE_PATHS)
    if not ok:
        return False, f"No se pudo consultar DisplayConfig (rc={rc_q})"

    target_path = next((p for p in act_paths if int(p.targetInfo.id) == int(target_id)), None)
    if target_path is None:
        return False, "Monitor no encontrado o inactivo."

    aid = target_path.targetInfo.adapterId
    name, path = _try_get_target_name(aid, int(target_id))
    label = name or _extract_hw_id(path) or f"Monitor {target_id}"
    supported, _cur, _bpc = _query_hdr_state(aid, int(target_id))
    if not supported:
        return False, f"{label} no soporta HDR en este modo."

    req = _DISPLAYCONFIG_SET_ADVANCED_COLOR_STATE()
    req.header.type = _DISPLAYCONFIG_DEVICE_INFO_SET_ADVANCED_COLOR_STATE
    req.header.size = ctypes.sizeof(_DISPLAYCONFIG_SET_ADVANCED_COLOR_STATE)
    req.header.adapterId = aid
    req.header.id = int(target_id)
    req.value = 1 if enable else 0
    rc = int(_user32.DisplayConfigSetDeviceInfo(ctypes.byref(req)))
    if rc != 0:
        req.header.type = _DISPLAYCONFIG_DEVICE_INFO_SET_HDR_STATE
        rc = int(_user32.DisplayConfigSetDeviceInfo(ctypes.byref(req)))
    if rc != 0:
        return False, f"No se pudo cambiar HDR en {label} (rc={rc})."

    return True, f"{label}: HDR {'ON' if enable else 'OFF'}"


def toggle_monitor_hdr(target_id: Optional[int] = None) -> tuple[bool, str, bool]:
    """Alterna HDR en un monitor específico o en todos los monitores HDR activos."""
    monitors = list_monitors_hdr()
    hdr_mons = [m for m in monitors if bool(m.get("hdr_supported"))]
    if not hdr_mons:
        return False, "Ningún monitor activo soporta HDR.", False

    if target_id is not None:
        match = next((m for m in hdr_mons if int(m["target_id"]) == int(target_id)), None)
        if match is None:
            return False, "Monitor HDR no activo o incompatible.", False
        new_state = not bool(match.get("hdr_enabled"))
        ok, msg = set_monitor_hdr(int(target_id), new_state)
        return ok, msg, new_state

    any_on = any(bool(m.get("hdr_enabled")) for m in hdr_mons)
    new_state = not any_on
    results: list[str] = []
    ok_all = True
    for m in hdr_mons:
        ok, msg = set_monitor_hdr(int(m["target_id"]), new_state)
        if ok:
            results.append(str(m["name"]))
        else:
            ok_all = False
            results.append(msg)
    if not results:
        return False, "Sin cambios HDR.", any_on
    if ok_all:
        names = ", ".join(results[:2]) + ("…" if len(results) > 2 else "")
        return True, f"HDR {'activado' if new_state else 'desactivado'} ({names})", new_state
    return False, "; ".join(results), new_state


# ---------------------------------------------------------------------------
# Capa CoreAudio COM (IMMDeviceEnumerator + IPolicyConfig::SetDefaultEndpoint)
# ---------------------------------------------------------------------------


def _com_enter() -> bool:
    hr = int(_ole32.CoInitializeEx(None, _COINIT_APARTMENTTHREADED))
    return hr in (0, 1)


def _com_exit(should_uninit: bool) -> None:
    if should_uninit:
        _ole32.CoUninitialize()


def _release_com(ptr: Optional[ctypes.c_void_p]) -> None:
    if ptr is not None and ptr.value:
        _vtbl_fn(ptr, 2, wintypes.ULONG)(ptr)
        ptr.value = None


def _get_mmdevice_id_and_name(dev: ctypes.c_void_p) -> tuple[str, str]:
    did = ""
    id_ptr = wintypes.LPWSTR()
    # IMMDevice::GetId = index 5
    if (
        _vtbl_fn(dev, 5, ctypes.c_long, ctypes.POINTER(wintypes.LPWSTR))(
            dev, ctypes.byref(id_ptr)
        )
        == 0
        and id_ptr.value
    ):
        did = str(id_ptr.value)
        _ole32.CoTaskMemFree(id_ptr)

    fname = ""
    ps = ctypes.c_void_p()
    # IMMDevice::OpenPropertyStore = index 4
    if (
        _vtbl_fn(dev, 4, ctypes.c_long, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p))(
            dev, _STGM_READ, ctypes.byref(ps)
        )
        == 0
        and ps.value
    ):
        try:
            pv = _PROPVARIANT()
            # IPropertyStore::GetValue = index 5
            if (
                _vtbl_fn(
                    ps,
                    5,
                    ctypes.c_long,
                    ctypes.POINTER(_PROPERTYKEY),
                    ctypes.POINTER(_PROPVARIANT),
                )(ps, ctypes.byref(_PKEY_DEVICE_FRIENDLY_NAME), ctypes.byref(pv))
                == 0
            ):
                try:
                    if pv.vt == _VT_LPWSTR and pv.pwszVal:
                        fname = str(pv.pwszVal)
                finally:
                    _ole32.PropVariantClear(ctypes.byref(pv))
        finally:
            _release_com(ps)

    return did, fname or did


def list_audio_devices() -> list[dict[str, object]]:
    """Lista los dispositivos activos de reproducción de audio en Windows."""
    should_uninit = _com_enter()
    enum = ctypes.c_void_p()
    devices: list[dict[str, object]] = []
    try:
        hr = int(
            _ole32.CoCreateInstance(
                ctypes.byref(_CLSID_MMDeviceEnumerator),
                None,
                _CLSCTX_ALL,
                ctypes.byref(_IID_IMMDeviceEnumerator),
                ctypes.byref(enum),
            )
        )
        if hr != 0 or not enum.value:
            return []

        default_id = ""
        def_dev = ctypes.c_void_p()
        # IMMDeviceEnumerator::GetDefaultAudioEndpoint = index 4
        if (
            _vtbl_fn(
                enum, 4, ctypes.c_long, wintypes.UINT, wintypes.UINT, ctypes.POINTER(ctypes.c_void_p)
            )(enum, _ERENDER, 0, ctypes.byref(def_dev))
            == 0
            and def_dev.value
        ):
            try:
                default_id, _ = _get_mmdevice_id_and_name(def_dev)
            finally:
                _release_com(def_dev)

        coll = ctypes.c_void_p()
        # IMMDeviceEnumerator::EnumAudioEndpoints = index 3
        if (
            _vtbl_fn(
                enum,
                3,
                ctypes.c_long,
                wintypes.UINT,
                wintypes.DWORD,
                ctypes.POINTER(ctypes.c_void_p),
            )(enum, _ERENDER, _DEVICE_STATE_ACTIVE, ctypes.byref(coll))
            == 0
            and coll.value
        ):
            try:
                count = wintypes.UINT(0)
                # IMMDeviceCollection::GetCount = index 3
                _vtbl_fn(coll, 3, ctypes.c_long, ctypes.POINTER(wintypes.UINT))(
                    coll, ctypes.byref(count)
                )
                for idx in range(int(count.value)):
                    dev = ctypes.c_void_p()
                    # IMMDeviceCollection::Item = index 4
                    if (
                        _vtbl_fn(
                            coll, 4, ctypes.c_long, wintypes.UINT, ctypes.POINTER(ctypes.c_void_p)
                        )(coll, idx, ctypes.byref(dev))
                        == 0
                        and dev.value
                    ):
                        try:
                            did, fname = _get_mmdevice_id_and_name(dev)
                            if did:
                                devices.append(
                                    {
                                        "id": did,
                                        "name": fname,
                                        "is_default": (did == default_id),
                                    }
                                )
                        finally:
                            _release_com(dev)
            finally:
                _release_com(coll)
    finally:
        _release_com(enum)
        _com_exit(should_uninit)

    return devices


def get_default_audio_device() -> Optional[dict[str, str]]:
    """Devuelve el dispositivo de reproducción predeterminado actual."""
    for dev in list_audio_devices():
        if dev.get("is_default"):
            return {"id": str(dev["id"]), "name": str(dev["name"])}
    return None


def set_default_audio_device(
    device_id: Optional[str],
    fallback_name: Optional[str] = None,
) -> tuple[bool, str]:
    """Cambia el audio predeterminado mediante IPolicyConfig::SetDefaultEndpoint."""
    active = list_audio_devices()
    target_id = ""

    if device_id:
        for dev in active:
            if str(dev["id"]).lower() == device_id.strip().lower():
                target_id = str(dev["id"])
                break

    if not target_id and fallback_name:
        needle = fallback_name.strip().lower()
        for dev in active:
            if str(dev["name"]).strip().lower() == needle:
                target_id = str(dev["id"])
                break
        if not target_id:
            for dev in active:
                if needle in str(dev["name"]).strip().lower():
                    target_id = str(dev["id"])
                    break

    if not target_id:
        return False, f"Dispositivo de audio no disponible ({fallback_name or device_id})"

    should_uninit = _com_enter()
    policy_cfg = ctypes.c_void_p()
    try:
        hr = int(
            _ole32.CoCreateInstance(
                ctypes.byref(_CLSID_PolicyConfigClient),
                None,
                _CLSCTX_ALL,
                ctypes.byref(_IID_IPolicyConfig),
                ctypes.byref(policy_cfg),
            )
        )
        if hr != 0 or not policy_cfg.value:
            hr = int(
                _ole32.CoCreateInstance(
                    ctypes.byref(_CLSID_PolicyConfigClient),
                    None,
                    _CLSCTX_ALL,
                    ctypes.byref(_IID_IPolicyConfigVista),
                    ctypes.byref(policy_cfg),
                )
            )
        if hr != 0 or not policy_cfg.value:
            return False, f"No se pudo instanciar IPolicyConfig (hr=0x{hr & 0xFFFFFFFF:08X})"

        # IPolicyConfig::SetDefaultEndpoint = índice vtable 13
        set_default = _vtbl_fn(policy_cfg, 13, ctypes.c_long, wintypes.LPCWSTR, wintypes.UINT)
        for role in (0, 1, 2):  # eConsole, eMultimedia, eCommunications
            hr_role = int(set_default(policy_cfg, target_id, role))
            if hr_role != 0:
                return False, f"SetDefaultEndpoint(role={role}) falló (hr=0x{hr_role & 0xFFFFFFFF:08X})"
        return True, target_id
    finally:
        _release_com(policy_cfg)
        _com_exit(should_uninit)


# ---------------------------------------------------------------------------
# DisplayAudioManager (QObject asíncrono y perfiles genéricos v2)
# ---------------------------------------------------------------------------


def _slugify_profile_id(name: str, used_ids: set[str]) -> str:
    base = re.sub(r"[^a-z0-9]+", "_", (name or "").strip().lower()).strip("_")
    if not base:
        base = f"perfil_{uuid.uuid4().hex[:6]}"
    cand = base
    suffix = 2
    while cand in used_ids:
        cand = f"{base}_{suffix}"
        suffix += 1
    return cand


def _friendly_legacy_name(raw_key: str, val: dict[str, object]) -> str:
    explicit = str(val.get("name") or "").strip()
    if explicit:
        return explicit
    low = raw_key.strip().lower()
    if low in _LEGACY_MIGRATED_LABELS:
        return _LEGACY_MIGRATED_LABELS[low]
    mons = val.get("monitors")
    if isinstance(mons, list) and len(mons) == 1 and isinstance(mons[0], dict):
        mname = str(mons[0].get("name") or "").strip()
        if mname:
            return mname
    return raw_key.strip() or "Perfil"


class DisplayAudioManager(QObject):
    """Gestor ligero y asíncrono de perfiles genéricos de monitores + audio predeterminado."""

    profile_switched = Signal(bool, str)
    profiles_changed = Signal()

    def __init__(
        self,
        profiles_path: Optional[Path | str] = None,
        edid_delay_ms: int = EDID_SETTLE_DELAY_MS,
        retry_delay_ms: int = TRANSIENT_RETRY_DELAY_MS,
        parent: Optional[QObject] = None,
    ) -> None:
        super().__init__(parent)
        self._profiles_path = Path(profiles_path) if profiles_path else default_profiles_path()
        self._edid_delay_ms = max(0, int(edid_delay_ms))
        self._retry_delay_ms = max(100, int(retry_delay_ms))

        self._pending_profile_name: Optional[str] = None
        self._pending_profile_data: Optional[dict[str, object]] = None
        self._pending_force = False
        self._pending_attempt = 0

        self._retry_timer = QTimer(self)
        self._retry_timer.setSingleShot(True)
        self._retry_timer.timeout.connect(self._execute_display_attempt)

        self._edid_audio_timer = QTimer(self)
        self._edid_audio_timer.setSingleShot(True)
        self._edid_audio_timer.timeout.connect(self._apply_pending_audio)

    @property
    def profiles_path(self) -> Path:
        return self._profiles_path

    @property
    def is_switching(self) -> bool:
        return self._pending_profile_name is not None

    def list_profile_entries(self) -> list[dict[str, object]]:
        """Carga perfiles v2 ordenados, migrando automáticamente el formato JSON v1 sin pérdida."""
        if not self._profiles_path.exists():
            return []
        try:
            raw = json.loads(self._profiles_path.read_text(encoding="utf-8"))
        except Exception as exc:
            log.warning("No se pudo leer %s: %s", self._profiles_path, exc)
            return []

        if not isinstance(raw, dict):
            return []

        entries: list[dict[str, object]] = []
        used_ids: set[str] = set()
        needs_migration = False

        if isinstance(raw.get("profiles"), list):
            for item in raw["profiles"]:
                if not isinstance(item, dict):
                    continue
                pid = str(item.get("id") or "").strip()
                pname = str(item.get("name") or pid or "Perfil").strip()
                if not pid or pid in used_ids:
                    pid = _slugify_profile_id(pname, used_ids)
                used_ids.add(pid)
                mons = list(item.get("monitors") or []) if isinstance(item.get("monitors"), list) else []
                audio = item.get("audio") if isinstance(item.get("audio"), dict) else None
                entries.append(
                    {
                        "id": pid,
                        "name": pname,
                        "monitors": mons,
                        "audio": audio,
                    }
                )
        else:
            # Migración automática desde JSON legado v1 (diccionario plano clave -> {monitors, audio})
            for k, v in raw.items():
                if not isinstance(v, dict):
                    continue
                pid = str(k).strip()
                if not pid or pid in used_ids:
                    pid = _slugify_profile_id(str(k), used_ids)
                used_ids.add(pid)
                pname = _friendly_legacy_name(str(k), v)
                mons = list(v.get("monitors") or []) if isinstance(v.get("monitors"), list) else []
                audio = v.get("audio") if isinstance(v.get("audio"), dict) else None
                entries.append(
                    {
                        "id": pid,
                        "name": pname,
                        "monitors": mons,
                        "audio": audio,
                    }
                )
            needs_migration = True

        if needs_migration and entries:
            self._write_v2(entries)
        return entries

    def _write_v2(self, entries: list[dict[str, object]]) -> None:
        self._profiles_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {"version": 2, "profiles": entries}
        self._profiles_path.write_text(
            json.dumps(payload, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )

    def save_profile_entries(self, entries: list[dict[str, object]]) -> None:
        self._write_v2(entries)
        self.profiles_changed.emit()

    def load_profiles(self) -> dict[str, dict[str, object]]:
        return {str(e["id"]): e for e in self.list_profile_entries()}

    def save_profiles(self, profiles: dict[str, dict[str, object]]) -> None:
        entries: list[dict[str, object]] = []
        used_ids: set[str] = set()
        if isinstance(profiles, dict) and isinstance(profiles.get("profiles"), list):
            for item in profiles["profiles"]:
                if isinstance(item, dict):
                    pid = str(item.get("id") or _slugify_profile_id(str(item.get("name") or "perfil"), used_ids))
                    used_ids.add(pid)
                    entries.append(
                        {
                            "id": pid,
                            "name": str(item.get("name") or pid),
                            "monitors": list(item.get("monitors") or []),
                            "audio": item.get("audio") if isinstance(item.get("audio"), dict) else None,
                        }
                    )
        elif isinstance(profiles, dict):
            for k, v in profiles.items():
                if not isinstance(v, dict):
                    continue
                pid = str(v.get("id") or k).strip()
                if not pid or pid in used_ids:
                    pid = _slugify_profile_id(str(k), used_ids)
                used_ids.add(pid)
                entries.append(
                    {
                        "id": pid,
                        "name": _friendly_legacy_name(str(k), v),
                        "monitors": list(v.get("monitors") or []),
                        "audio": v.get("audio") if isinstance(v.get("audio"), dict) else None,
                    }
                )
        self.save_profile_entries(entries)

    def list_profiles(self) -> list[str]:
        return [str(e["id"]) for e in self.list_profile_entries()]

    def get_profile(self, profile_id_or_name: str) -> Optional[dict[str, object]]:
        needle = (profile_id_or_name or "").strip()
        if not needle:
            return None
        entries = self.list_profile_entries()
        for e in entries:
            if str(e["id"]) == needle:
                return e
        low = needle.lower()
        for e in entries:
            if str(e["name"]).strip().lower() == low:
                return e
        return None

    def get_profile_by_slot(self, slot_index: int) -> Optional[dict[str, object]]:
        entries = self.list_profile_entries()
        if 0 <= int(slot_index) < len(entries):
            return entries[int(slot_index)]
        return None

    def profile_label(self, profile_id_or_name: str) -> str:
        prof = self.get_profile(profile_id_or_name)
        if prof is not None:
            return str(prof.get("name") or profile_id_or_name)
        return profile_id_or_name

    def _resolve_audio_entry(self, audio_id: Optional[str]) -> Optional[dict[str, str]]:
        if audio_id:
            for dev in list_audio_devices():
                if str(dev["id"]).lower() == audio_id.strip().lower():
                    return {"id": str(dev["id"]), "name": str(dev["name"])}
        return get_default_audio_device()

    def capture_profile(
        self,
        profile_name: str,
        audio_id: Optional[str] = None,
        profile_id: Optional[str] = None,
    ) -> dict[str, object]:
        """Guarda o actualiza un perfil con los monitores activos y salida de audio seleccionada."""
        clean_name = (profile_name or "").strip() or "Mi perfil"
        monitors = capture_active_displays()
        audio_entry = self._resolve_audio_entry(audio_id)

        entries = self.list_profile_entries()
        if profile_id:
            for idx, existing in enumerate(entries):
                if str(existing["id"]) == profile_id:
                    updated = {
                        "id": str(existing["id"]),
                        "name": clean_name,
                        "monitors": monitors,
                        "audio": audio_entry,
                    }
                    entries[idx] = updated
                    self.save_profile_entries(entries)
                    return updated

        used_ids = {str(e["id"]) for e in entries}
        pid = _slugify_profile_id(clean_name, used_ids)
        entry = {
            "id": pid,
            "name": clean_name,
            "monitors": monitors,
            "audio": audio_entry,
        }
        entries.append(entry)
        self.save_profile_entries(entries)
        return entry

    def overwrite_profile(
        self,
        profile_id: str,
        audio_id: Optional[str] = None,
    ) -> Optional[dict[str, object]]:
        """Sobrescribe monitores y audio de un perfil existente con la disposición actual."""
        entries = self.list_profile_entries()
        for idx, existing in enumerate(entries):
            if str(existing["id"]) == profile_id:
                monitors = capture_active_displays()
                audio_entry = self._resolve_audio_entry(audio_id)
                updated = {
                    "id": str(existing["id"]),
                    "name": str(existing["name"]),
                    "monitors": monitors,
                    "audio": audio_entry,
                }
                entries[idx] = updated
                self.save_profile_entries(entries)
                return updated
        return None

    def rename_profile(self, profile_id: str, new_name: str) -> bool:
        clean = (new_name or "").strip()
        if not clean:
            return False
        entries = self.list_profile_entries()
        for e in entries:
            if str(e["id"]) == profile_id:
                e["name"] = clean
                self.save_profile_entries(entries)
                return True
        return False

    def delete_profile(self, profile_id: str) -> bool:
        entries = self.list_profile_entries()
        kept = [e for e in entries if str(e["id"]) != profile_id]
        if len(kept) == len(entries):
            return False
        self.save_profile_entries(kept)
        return True

    @Slot()
    def stop(self) -> None:
        """Cancela temporizadores pendientes limpiamente."""
        self._retry_timer.stop()
        self._edid_audio_timer.stop()
        self._pending_profile_name = None
        self._pending_profile_data = None
        self._pending_force = False
        self._pending_attempt = 0

    @Slot(str)
    def switch_profile(self, profile_name: str, force: bool = False) -> bool:
        """Aplica el perfil de pantalla, espera 1500 ms EDID y cambia el audio."""
        self.stop()
        profile = self.get_profile(profile_name)
        if not profile or not profile.get("monitors"):
            label = str(profile.get("name")) if profile else profile_name
            self.profile_switched.emit(
                False, f"Perfil '{label}' no encontrado o sin monitores."
            )
            return False

        self._pending_profile_name = str(profile.get("id") or profile_name)
        self._pending_profile_data = profile
        self._pending_force = bool(force)
        self._pending_attempt = 0
        QTimer.singleShot(0, self, self._execute_display_attempt)
        return True

    def detect_active_profile(self) -> str:
        """Identifica cuál de los perfiles guardados coincide con la topología activa."""
        for entry in self.list_profile_entries():
            mons = list(entry.get("monitors") or [])
            if mons and _is_topology_already_active(mons):
                return str(entry["id"])
        return ""

    @staticmethod
    def list_monitors_hdr() -> list[dict[str, object]]:
        return list_monitors_hdr()

    @staticmethod
    def set_monitor_hdr(target_id: int, enable: bool) -> tuple[bool, str]:
        return set_monitor_hdr(target_id, enable)

    @staticmethod
    def toggle_monitor_hdr(target_id: Optional[int] = None) -> tuple[bool, str, bool]:
        return toggle_monitor_hdr(target_id)

    @Slot()
    def _execute_display_attempt(self) -> None:
        if not self._pending_profile_name or not self._pending_profile_data:
            return

        monitors = list(self._pending_profile_data.get("monitors") or [])
        ok, _rc, msg = _apply_display_topology(monitors, force=self._pending_force)

        if ok:
            self._edid_audio_timer.start(self._edid_delay_ms)
            return

        if self._pending_attempt == 0:
            self._pending_attempt = 1
            log.info(
                "Error transitorio al despertar monitor (%s); reintentando en %d ms...",
                msg,
                self._retry_delay_ms,
            )
            self._retry_timer.start(self._retry_delay_ms)
            return

        profile_label = str(self._pending_profile_data.get("name") or self._pending_profile_name)
        self.stop()
        self.profile_switched.emit(False, f"{profile_label}: {msg}")

    @Slot()
    def _apply_pending_audio(self) -> None:
        profile_id = self._pending_profile_name or ""
        profile_data = self._pending_profile_data
        self.stop()

        if not profile_id or not profile_data:
            return

        profile_label = str(profile_data.get("name") or profile_id)
        audio_info = profile_data.get("audio")
        if isinstance(audio_info, dict) and (audio_info.get("id") or audio_info.get("name")):
            ok, detail = set_default_audio_device(
                device_id=str(audio_info.get("id") or ""),
                fallback_name=str(audio_info.get("name") or ""),
            )
            if not ok:
                self.profile_switched.emit(False, f"{profile_label}: {detail}")
                return

        self.profile_switched.emit(True, profile_id)
