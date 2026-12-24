"""Persistencia JSON y gestor asíncrono DisplayAudioManager."""

from __future__ import annotations

import json
import logging
import os
import re
import uuid
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QObject, QTimer, Signal, Slot

from modules.display.audio_endpoint import (
    get_default_audio_device,
    list_audio_devices,
    set_default_audio_device,
)
from modules.display.display_config import (
    _apply_display_topology,
    _is_topology_already_active,
    capture_active_displays,
    list_monitors_hdr,
    set_monitor_hdr,
    toggle_monitor_hdr,
)

log = logging.getLogger("ailand.display_audio")

EDID_SETTLE_DELAY_MS = 1500
TRANSIENT_RETRY_DELAY_MS = 1000

_LEGACY_MIGRATED_LABELS: dict[str, str] = {
    "tv_couch": "TV",
    "desktop_3mon": "3 Monitores",
    "dual": "Dual",
}


def default_profiles_path() -> Path:
    local_appdata = Path(os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData" / "Local")))
    return local_appdata / "Ailand" / "display_audio_profiles.json"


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
                entries.append({"id": pid, "name": pname, "monitors": mons, "audio": audio})
        else:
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
                entries.append({"id": pid, "name": pname, "monitors": mons, "audio": audio})
            needs_migration = True

        if needs_migration and entries:
            self._write_v2(entries)
        return entries

    def _write_v2(self, entries: list[dict[str, object]]) -> None:
        self._profiles_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {"version": 2, "profiles": entries}
        self._profiles_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")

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
        return entries[int(slot_index)] if 0 <= int(slot_index) < len(entries) else None

    def profile_label(self, profile_id_or_name: str) -> str:
        prof = self.get_profile(profile_id_or_name)
        return str(prof.get("name") or profile_id_or_name) if prof is not None else profile_id_or_name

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
        clean_name = (profile_name or "").strip() or "Mi perfil"
        monitors = capture_active_displays()
        audio_entry = self._resolve_audio_entry(audio_id)
        entries = self.list_profile_entries()
        if profile_id:
            for idx, existing in enumerate(entries):
                if str(existing["id"]) == profile_id:
                    updated = {"id": str(existing["id"]), "name": clean_name, "monitors": monitors, "audio": audio_entry}
                    entries[idx] = updated
                    self.save_profile_entries(entries)
                    return updated
        used_ids = {str(e["id"]) for e in entries}
        entry = {"id": _slugify_profile_id(clean_name, used_ids), "name": clean_name, "monitors": monitors, "audio": audio_entry}
        entries.append(entry)
        self.save_profile_entries(entries)
        return entry

    def overwrite_profile(self, profile_id: str, audio_id: Optional[str] = None) -> Optional[dict[str, object]]:
        entries = self.list_profile_entries()
        for idx, existing in enumerate(entries):
            if str(existing["id"]) == profile_id:
                updated = {
                    "id": str(existing["id"]),
                    "name": str(existing["name"]),
                    "monitors": capture_active_displays(),
                    "audio": self._resolve_audio_entry(audio_id),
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
        self._retry_timer.stop()
        self._edid_audio_timer.stop()
        self._pending_profile_name = None
        self._pending_profile_data = None
        self._pending_force = False
        self._pending_attempt = 0

    @Slot(str)
    def switch_profile(self, profile_name: str, force: bool = False) -> bool:
        self.stop()
        profile = self.get_profile(profile_name)
        if not profile or not profile.get("monitors"):
            label = str(profile.get("name")) if profile else profile_name
            self.profile_switched.emit(False, f"Perfil '{label}' no encontrado o sin monitores.")
            return False
        self._pending_profile_name = str(profile.get("id") or profile_name)
        self._pending_profile_data = profile
        self._pending_force = bool(force)
        self._pending_attempt = 0
        QTimer.singleShot(0, self, self._execute_display_attempt)
        return True

    def detect_active_profile(self) -> str:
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
            log.info("Error transitorio al despertar monitor (%s); reintentando en %d ms...", msg, self._retry_delay_ms)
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
