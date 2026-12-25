"""Topología de monitores EDID y control HDR vía Win32 DisplayConfig."""

from __future__ import annotations

import ctypes
import logging
import re
import struct
from ctypes import wintypes
from typing import Optional

from app.services.win32_common import LUID as _LUID

log = logging.getLogger("ailand.display_config")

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
_PORT_INSTANCE_PATTERN = re.compile(r"DISPLAY#[^#]+#([^#]+)#", re.IGNORECASE)
_GENERIC_MONITOR_NAMES = {
    "",
    "generic pnp monitor",
    "monitor pnp genérico",
    "monitor pnp generico",
    "generic non-pnp monitor",
}


class _RATIONAL(ctypes.Structure):
    _fields_ = [("Numerator", wintypes.UINT), ("Denominator", wintypes.UINT)]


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


_user32 = ctypes.WinDLL("user32", use_last_error=True)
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


def _extract_hw_id(device_path: str) -> str:
    match = _HW_ID_PATTERN.search(device_path or "")
    return match.group(1).upper() if match else ""


def _extract_port_instance(device_path: str) -> str:
    match = _PORT_INSTANCE_PATTERN.search(device_path or "")
    return match.group(1).upper() if match else ""


def _extract_mfg_prefix(hw_id: str) -> str:
    clean = (hw_id or "").strip().upper()
    if len(clean) >= 3 and clean[:3].isascii() and clean[:3].isalpha():
        return clean[:3]
    return ""


def _query_config(
    flags: int,
) -> tuple[bool, list[_DISPLAYCONFIG_PATH_INFO], list[_DISPLAYCONFIG_MODE_INFO], int]:
    num_paths = wintypes.UINT(0)
    num_modes = wintypes.UINT(0)
    rc = int(_user32.GetDisplayConfigBufferSizes(flags, ctypes.byref(num_paths), ctypes.byref(num_modes)))
    if rc != 0:
        return False, [], [], rc

    paths = (_DISPLAYCONFIG_PATH_INFO * max(1, num_paths.value))()
    modes = (_DISPLAYCONFIG_MODE_INFO * max(1, num_modes.value))()
    rc = int(
        _user32.QueryDisplayConfig(
            flags, ctypes.byref(num_paths), paths, ctypes.byref(num_modes), modes, None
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
                "mfg": _extract_mfg_prefix(hw_id),
                "port_instance": _extract_port_instance(path),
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
    """Empareja monitores guardados con destinos físicos sin reutilizar ningún destino."""
    used_keys: set[object] = set()
    matched_by_idx: dict[int, dict[str, object]] = {}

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

    # Pass 3: Same physical GPU port + EDID-swap tolerance (e.g. TV Game Mode SAM7591 <-> SAM7595).
    for idx, mon in enumerate(saved_monitors):
        if idx in matched_by_idx:
            continue
        saved_path = str(mon.get("device_path") or "")
        saved_port = str(mon.get("port_instance") or _extract_port_instance(saved_path)).strip().upper()
        if not saved_port:
            continue
        saved_hw = str(mon.get("hw_id") or _extract_hw_id(saved_path))
        saved_mfg = _extract_mfg_prefix(saved_hw)
        saved_name = str(mon.get("name") or "").strip().lower()
        for target in live_targets:
            t_key = target.get("key")
            if t_key in used_keys:
                continue
            live_path = str(target.get("device_path") or "")
            live_port = str(target.get("port_instance") or _extract_port_instance(live_path)).strip().upper()
            if not live_port or live_port != saved_port:
                continue
            live_hw = str(target.get("hw_id") or _extract_hw_id(live_path))
            live_mfg = _extract_mfg_prefix(live_hw)
            live_name = str(target.get("name") or "").strip().lower()
            same_mfg = bool(saved_mfg and live_mfg and saved_mfg == live_mfg)
            same_name = bool(
                saved_name
                and live_name
                and saved_name == live_name
                and saved_name not in _GENERIC_MONITOR_NAMES
            )
            if same_mfg or same_name:
                matched_by_idx[idx] = target
                used_keys.add(t_key)
                break

    # Pass 4: Same non-generic friendly name + same manufacturer prefix.
    for idx, mon in enumerate(saved_monitors):
        if idx in matched_by_idx:
            continue
        saved_name = str(mon.get("name") or "").strip().lower()
        if not saved_name or saved_name in _GENERIC_MONITOR_NAMES:
            continue
        saved_path = str(mon.get("device_path") or "")
        saved_hw = str(mon.get("hw_id") or _extract_hw_id(saved_path))
        saved_mfg = _extract_mfg_prefix(saved_hw)
        for target in live_targets:
            t_key = target.get("key")
            if t_key in used_keys:
                continue
            live_name = str(target.get("name") or "").strip().lower()
            if live_name != saved_name:
                continue
            live_path = str(target.get("device_path") or "")
            live_hw = str(target.get("hw_id") or _extract_hw_id(live_path))
            live_mfg = _extract_mfg_prefix(live_hw)
            if not saved_mfg or not live_mfg or saved_mfg == live_mfg:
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
        name, dev_path = _try_get_target_name(aid, tid)
        if not dev_path:
            return False
        live_targets.append(
            {
                "key": (int(aid.LowPart), int(aid.HighPart), tid),
                "device_path": dev_path,
                "hw_id": _extract_hw_id(dev_path),
                "port_instance": _extract_port_instance(dev_path),
                "name": name,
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
        name, dev_path = _try_get_target_name(aid, tid)
        live_targets.append(
            {
                "key": (int(aid.LowPart), int(aid.HighPart), tid),
                "device_path": dev_path,
                "hw_id": _extract_hw_id(dev_path),
                "port_instance": _extract_port_instance(dev_path),
                "name": name,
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


def snapshot_active_topology() -> Optional[dict]:
    """Captura una instantánea reversible de la topología y modos activos antes de cambiar pantallas."""
    ok, act_paths, act_modes, _rc = _query_config(_QDC_ONLY_ACTIVE_PATHS)
    if not ok or not act_paths:
        return None
    paths_copy: list[bytes] = [bytes(p) for p in act_paths]
    modes_copy: list[bytes] = [bytes(m) for m in act_modes]
    return {
        "paths": paths_copy,
        "modes": modes_copy,
    }


def restore_topology_snapshot(snapshot: Optional[dict]) -> tuple[bool, int, str]:
    """Restaura una instantánea previa de DisplayConfig si un cambio de topología falla o deja 0 pantallas."""
    if not snapshot or not isinstance(snapshot, dict):
        return False, 87, "Snapshot de topología vacío."
    raw_paths = list(snapshot.get("paths") or [])
    raw_modes = list(snapshot.get("modes") or [])
    if not raw_paths:
        return False, 87, "Snapshot sin rutas activas."
    try:
        p_arr = (_DISPLAYCONFIG_PATH_INFO * len(raw_paths))()
        for i, buf in enumerate(raw_paths):
            p_arr[i] = _DISPLAYCONFIG_PATH_INFO.from_buffer_copy(buf)
        m_arr = None
        m_cnt = 0
        if raw_modes:
            m_arr = (_DISPLAYCONFIG_MODE_INFO * len(raw_modes))()
            for i, buf in enumerate(raw_modes):
                m_arr[i] = _DISPLAYCONFIG_MODE_INFO.from_buffer_copy(buf)
            m_cnt = len(raw_modes)
    except Exception as exc:
        return False, 87, f"Snapshot inválido: {exc}"

    rc = int(
        _user32.SetDisplayConfig(
            len(raw_paths),
            p_arr,
            m_cnt,
            m_arr,
            _SDC_APPLY | _SDC_USE_SUPPLIED_DISPLAY_CONFIG | _SDC_ALLOW_CHANGES | _SDC_SAVE_TO_DATABASE,
        )
    )
    if rc == 0:
        return True, 0, "snapshot_restored"

    rc_fb = int(
        _user32.SetDisplayConfig(
            len(raw_paths),
            p_arr,
            0,
            None,
            _SDC_APPLY | _SDC_TOPOLOGY_SUPPLIED | _SDC_ALLOW_PATH_ORDER_CHANGES,
        )
    )
    if rc_fb == 0:
        return True, 0, "snapshot_restored_topology"
    return False, rc_fb, f"No se pudo restaurar snapshot DisplayConfig (rc={rc}, fb={rc_fb})"


def _apply_display_topology(
    saved_monitors: list[dict[str, object]],
    force: bool = False,
) -> tuple[bool, int, str]:
    """Aplica topología mediante cascada de 3 intentos con snapshot previo y rollback de seguridad."""
    if not saved_monitors:
        return False, 2, "Perfil sin monitores configurados."
    if not force and _is_topology_already_active(saved_monitors):
        return True, 0, "already_active"

    prev_snapshot = snapshot_active_topology()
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
            name, dev_path = _try_get_target_name(aid, tid)
            if not dev_path:
                continue
            entry = {
                "key": t_key,
                "device_path": dev_path,
                "hw_id": _extract_hw_id(dev_path),
                "port_instance": _extract_port_instance(dev_path),
                "name": name,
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
            ctypes.memmove(ctypes.byref(copied), ctypes.byref(picked), ctypes.sizeof(_DISPLAYCONFIG_PATH_INFO))
            copied.sourceInfo.id = desired_source_id
            chosen_paths.append(copied)
            chosen_specs.append(mon_spec)

    if not chosen_paths or (len(saved_monitors) == 1 and len(chosen_paths) != 1):
        return False, 2, "Monitor destino no disponible o desconectado."

    primary_spec = next((m for m in chosen_specs if m.get("primary")), chosen_specs[0])

    topo_paths = (_DISPLAYCONFIG_PATH_INFO * len(chosen_paths))()
    for i, p in enumerate(chosen_paths):
        ctypes.memmove(ctypes.byref(topo_paths[i]), ctypes.byref(p), ctypes.sizeof(_DISPLAYCONFIG_PATH_INFO))
        topo_paths[i].flags = _DISPLAYCONFIG_PATH_ACTIVE
        topo_paths[i].sourceInfo.modeInfoIdx = _INVALID_MODE_IDX
        topo_paths[i].targetInfo.modeInfoIdx = _INVALID_MODE_IDX
        topo_paths[i].sourceInfo.statusFlags = 0
        topo_paths[i].targetInfo.statusFlags = 0

    rc1 = int(
        _user32.SetDisplayConfig(
            len(chosen_paths), topo_paths, 0, None, _SDC_APPLY | _SDC_TOPOLOGY_SUPPLIED | _SDC_ALLOW_PATH_ORDER_CHANGES
        )
    )
    if rc1 == 0:
        if len(chosen_paths) > 1:
            rc_prim = _ensure_primary_monitor(primary_spec)
            if rc_prim != 0:
                log.warning("No se pudo fijar monitor principal tras topology_supplied (rc=%s).", rc_prim)
                ok_check, act_after, _m_after, _ = _query_config(_QDC_ONLY_ACTIVE_PATHS)
                if ok_check and not act_after and prev_snapshot is not None:
                    log.warning("Topología quedó sin monitores activos; restaurando snapshot previo.")
                    restore_topology_snapshot(prev_snapshot)
        return True, 0, "topology_supplied"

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

        ctypes.memmove(ctypes.byref(src_paths[i]), ctypes.byref(p), ctypes.sizeof(_DISPLAYCONFIG_PATH_INFO))
        src_paths[i].flags = _DISPLAYCONFIG_PATH_ACTIVE
        src_paths[i].sourceInfo.modeInfoIdx = i
        src_paths[i].sourceInfo.statusFlags = 0
        src_paths[i].targetInfo.modeInfoIdx = _INVALID_MODE_IDX
        src_paths[i].targetInfo.statusFlags = 0
        src_paths[i].targetInfo.rotation = int(spec.get("rotation") or _DISPLAYCONFIG_ROTATION_IDENTITY)
        src_paths[i].targetInfo.scaling = _DISPLAYCONFIG_SCALING_PREFERRED
        src_paths[i].targetInfo.refreshRate = _RATIONAL(0, 0)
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
            _SDC_APPLY | _SDC_USE_SUPPLIED_DISPLAY_CONFIG | _SDC_ALLOW_CHANGES | _SDC_SAVE_TO_DATABASE,
        )
    )
    if rc2 == 0:
        return True, 0, "supplied_with_modes"

    fallback_paths = (_DISPLAYCONFIG_PATH_INFO * len(chosen_paths))()
    for i in range(len(chosen_paths)):
        ctypes.memmove(ctypes.byref(fallback_paths[i]), ctypes.byref(topo_paths[i]), ctypes.sizeof(_DISPLAYCONFIG_PATH_INFO))
        fallback_paths[i].targetInfo.refreshRate = _RATIONAL(0, 0)
        fallback_paths[i].targetInfo.scaling = _DISPLAYCONFIG_SCALING_PREFERRED
        fallback_paths[i].targetInfo.rotation = _DISPLAYCONFIG_ROTATION_IDENTITY
        fallback_paths[i].targetInfo.scanLineOrdering = 0

    rc3 = int(
        _user32.SetDisplayConfig(
            len(chosen_paths),
            fallback_paths,
            0,
            None,
            _SDC_APPLY | _SDC_USE_SUPPLIED_DISPLAY_CONFIG | _SDC_ALLOW_CHANGES | _SDC_SAVE_TO_DATABASE,
        )
    )
    if rc3 == 0:
        if len(chosen_paths) > 1:
            _ensure_primary_monitor(primary_spec)
        return True, 0, "supplied_fallback"

    if prev_snapshot is not None:
        ok_check, act_after, _m_after, _ = _query_config(_QDC_ONLY_ACTIVE_PATHS)
        if not ok_check or not act_after:
            log.warning("SetDisplayConfig falló y alteró rutas activas; restaurando snapshot previo.")
            restore_topology_snapshot(prev_snapshot)

    return False, rc3, f"SetDisplayConfig falló (rc1={rc1}, rc2={rc2}, rc3={rc3})"


def _query_hdr_state(adapter_id: _LUID, target_id: int) -> tuple[bool, bool, int]:
    req = _DISPLAYCONFIG_GET_ADVANCED_COLOR_INFO()
    req.header.type = _DISPLAYCONFIG_DEVICE_INFO_GET_ADVANCED_COLOR_INFO
    req.header.size = ctypes.sizeof(_DISPLAYCONFIG_GET_ADVANCED_COLOR_INFO)
    req.header.adapterId = adapter_id
    req.header.id = int(target_id)
    if int(_user32.DisplayConfigGetDeviceInfo(ctypes.byref(req))) == 0:
        val = int(req.value)
        return bool(val & 0x1), bool(val & 0x2), int(req.bitsPerColorChannel or 8)

    req2 = _DISPLAYCONFIG_GET_ADVANCED_COLOR_INFO_2()
    req2.header.type = _DISPLAYCONFIG_DEVICE_INFO_GET_ADVANCED_COLOR_INFO_2
    req2.header.size = ctypes.sizeof(_DISPLAYCONFIG_GET_ADVANCED_COLOR_INFO_2)
    req2.header.adapterId = adapter_id
    req2.header.id = int(target_id)
    if int(_user32.DisplayConfigGetDeviceInfo(ctypes.byref(req2))) == 0:
        val2 = int(req2.value)
        supported = bool(val2 & 0x10) or bool(val2 & 0x1)
        enabled = bool(val2 & 0x20) or int(req2.activeColorMode) == 2 or bool(val2 & 0x2)
        return supported, enabled, int(req2.bitsPerColorChannel or 8)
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
