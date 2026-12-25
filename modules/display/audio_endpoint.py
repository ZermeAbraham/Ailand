"""Enumeración y cambio de dispositivo de audio predeterminado vía CoreAudio COM."""

from __future__ import annotations

import ctypes
import re
from ctypes import wintypes
from typing import Optional

from app.services.win32_common import (
    GUID as _GUID,
    make_guid as _make_guid,
    vtbl_fn as _vtbl_fn,
)


class _PROPERTYKEY(ctypes.Structure):
    _fields_ = [("fmtid", _GUID), ("pid", wintypes.DWORD)]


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

_ole32 = ctypes.WinDLL("ole32", use_last_error=True)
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


def _com_enter() -> bool:
    return int(_ole32.CoInitializeEx(None, _COINIT_APARTMENTTHREADED)) in (0, 1)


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
    if (
        _vtbl_fn(dev, 5, ctypes.c_long, ctypes.POINTER(wintypes.LPWSTR))(dev, ctypes.byref(id_ptr)) == 0
        and id_ptr.value
    ):
        did = str(id_ptr.value)
        _ole32.CoTaskMemFree(id_ptr)

    fname = ""
    ps = ctypes.c_void_p()
    if (
        _vtbl_fn(dev, 4, ctypes.c_long, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p))(
            dev, _STGM_READ, ctypes.byref(ps)
        )
        == 0
        and ps.value
    ):
        try:
            pv = _PROPVARIANT()
            if (
                _vtbl_fn(ps, 5, ctypes.c_long, ctypes.POINTER(_PROPERTYKEY), ctypes.POINTER(_PROPVARIANT))(
                    ps, ctypes.byref(_PKEY_DEVICE_FRIENDLY_NAME), ctypes.byref(pv)
                )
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
        if (
            _vtbl_fn(enum, 4, ctypes.c_long, wintypes.UINT, wintypes.UINT, ctypes.POINTER(ctypes.c_void_p))(
                enum, _ERENDER, 0, ctypes.byref(def_dev)
            )
            == 0
            and def_dev.value
        ):
            try:
                default_id, _ = _get_mmdevice_id_and_name(def_dev)
            finally:
                _release_com(def_dev)

        coll = ctypes.c_void_p()
        if (
            _vtbl_fn(enum, 3, ctypes.c_long, wintypes.UINT, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p))(
                enum, _ERENDER, _DEVICE_STATE_ACTIVE, ctypes.byref(coll)
            )
            == 0
            and coll.value
        ):
            try:
                count = wintypes.UINT(0)
                _vtbl_fn(coll, 3, ctypes.c_long, ctypes.POINTER(wintypes.UINT))(coll, ctypes.byref(count))
                for idx in range(int(count.value)):
                    dev = ctypes.c_void_p()
                    if (
                        _vtbl_fn(coll, 4, ctypes.c_long, wintypes.UINT, ctypes.POINTER(ctypes.c_void_p))(
                            coll, idx, ctypes.byref(dev)
                        )
                        == 0
                        and dev.value
                    ):
                        try:
                            did, fname = _get_mmdevice_id_and_name(dev)
                            if did:
                                devices.append({"id": did, "name": fname, "is_default": (did == default_id)})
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


def _strip_endpoint_index_prefix(name: str) -> str:
    return re.sub(r"^\d+\s*-\s*", "", (name or "").strip().lower())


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
            stripped_needle = _strip_endpoint_index_prefix(fallback_name)
            if stripped_needle:
                for dev in active:
                    if _strip_endpoint_index_prefix(str(dev["name"])) == stripped_needle:
                        target_id = str(dev["id"])
                        break
                if not target_id and len(stripped_needle) >= 4:
                    for dev in active:
                        if stripped_needle in _strip_endpoint_index_prefix(str(dev["name"])):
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

        set_default = _vtbl_fn(policy_cfg, 13, ctypes.c_long, wintypes.LPCWSTR, wintypes.UINT)
        for role in (0, 1, 2):
            hr_role = int(set_default(policy_cfg, target_id, role))
            if hr_role != 0:
                return False, f"SetDefaultEndpoint(role={role}) falló (hr=0x{hr_role & 0xFFFFFFFF:08X})"
        return True, target_id
    finally:
        _release_com(policy_cfg)
        _com_exit(should_uninit)
