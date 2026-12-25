"""Persistencia JSON y gestor asíncrono DisplayAudioManager."""

from __future__ import annotations

import json
import logging
import os
import re
import time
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
    _extract_hw_id,
    _extract_mfg_prefix,
    _extract_port_instance,
    _GENERIC_MONITOR_NAMES,
    _is_topology_already_active,
    capture_active_displays,
    list_displays,
    list_monitors_hdr,
    set_monitor_hdr,
    toggle_monitor_hdr,
)

log = logging.getLogger("ailand.display_audio")

EDID_SETTLE_DELAY_MS = 1500
TRANSIENT_RETRY_DELAY_MS = 1000
AUDIO_RETRY_DELAY_MS = 1000
AUDIO_MAX_RETRIES = 4
DISPLAY_MAX_RETRIES = 2
EDID_SWAP_WATCH_WINDOW_S = 15.0
SELF_SWITCH_COOLDOWN_S = 6.0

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
        audio_retry_delay_ms: int = AUDIO_RETRY_DELAY_MS,
        audio_max_retries: int = AUDIO_MAX_RETRIES,
    ) -> None:
        super().__init__(parent)
        self._profiles_path = Path(profiles_path) if profiles_path else default_profiles_path()
        self._edid_delay_ms = max(0, int(edid_delay_ms))
        self._retry_delay_ms = max(100, int(retry_delay_ms))
        self._audio_retry_delay_ms = max(100, int(audio_retry_delay_ms))
        self._audio_max_retries = max(1, int(audio_max_retries))
        self._pending_profile_name: Optional[str] = None
        self._pending_profile_data: Optional[dict[str, object]] = None
        self._pending_force = False
        self._pending_attempt = 0
        self._audio_attempt = 0
        self._last_self_switch_mono = 0.0
        self._last_active_displays: list[dict[str, object]] = []
        self._last_active_profile_id: str = ""
        self._pending_edid_swap: Optional[dict[str, object]] = None

        self._retry_timer = QTimer(self)
        self._retry_timer.setSingleShot(True)
        self._retry_timer.timeout.connect(self._execute_display_attempt)

        self._edid_audio_timer = QTimer(self)
        self._edid_audio_timer.setSingleShot(True)
        self._edid_audio_timer.timeout.connect(self._apply_pending_audio)

        self._display_event_timer = QTimer(self)
        self._display_event_timer.setSingleShot(True)
        self._display_event_timer.timeout.connect(self._handle_system_display_change)

        self._edid_swap_poll_timer = QTimer(self)
        self._edid_swap_poll_timer.setSingleShot(True)
        self._edid_swap_poll_timer.timeout.connect(self._handle_system_display_change)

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
    def stop(self, cancel_watcher: bool = False) -> None:
        self._retry_timer.stop()
        self._edid_audio_timer.stop()
        self._pending_profile_name = None
        self._pending_profile_data = None
        self._pending_force = False
        self._pending_attempt = 0
        self._audio_attempt = 0
        if cancel_watcher:
            self._display_event_timer.stop()
            self._edid_swap_poll_timer.stop()
            self._pending_edid_swap = None

    @Slot(str)
    def switch_profile(self, profile_name: str, force: bool = False) -> bool:
        self.stop()
        self._pending_edid_swap = None
        self._edid_swap_poll_timer.stop()
        profile = self.get_profile(profile_name)
        if not profile or not profile.get("monitors"):
            label = str(profile.get("name")) if profile else profile_name
            self.profile_switched.emit(False, f"Perfil '{label}' no encontrado o sin monitores.")
            return False
        self._last_self_switch_mono = time.monotonic()
        self._pending_profile_name = str(profile.get("id") or profile_name)
        self._pending_profile_data = profile
        self._pending_force = bool(force)
        self._pending_attempt = 0
        self._audio_attempt = 0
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
        self._last_self_switch_mono = time.monotonic()
        monitors = list(self._pending_profile_data.get("monitors") or [])
        ok, _rc, msg = _apply_display_topology(monitors, force=self._pending_force)
        if ok:
            self._last_active_profile_id = self._pending_profile_name
            try:
                active = capture_active_displays()
                if active:
                    self._last_active_displays = active
            except Exception:
                pass
            self._audio_attempt = 0
            self._edid_audio_timer.start(self._edid_delay_ms)
            return
        if self._pending_attempt < DISPLAY_MAX_RETRIES:
            self._pending_attempt += 1
            log.info(
                "Error transitorio al despertar monitor (%s); reintentando (%d/%d) en %d ms...",
                msg,
                self._pending_attempt,
                DISPLAY_MAX_RETRIES,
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
        if not profile_id or not profile_data:
            self.stop()
            return
        profile_label = str(profile_data.get("name") or profile_id)
        audio_info = profile_data.get("audio")
        if isinstance(audio_info, dict) and (audio_info.get("id") or audio_info.get("name")):
            ok, detail = set_default_audio_device(
                device_id=str(audio_info.get("id") or ""),
                fallback_name=str(audio_info.get("name") or ""),
            )
            if not ok:
                if self._audio_attempt + 1 < self._audio_max_retries:
                    self._audio_attempt += 1
                    log.info(
                        "Audio HDMI aún no disponible (%s); reintentando (%d/%d)...",
                        detail,
                        self._audio_attempt + 1,
                        self._audio_max_retries,
                    )
                    self._edid_audio_timer.start(self._audio_retry_delay_ms)
                    return
                self.stop()
                self.refresh_baseline()
                self.profile_switched.emit(False, f"{profile_label}: {detail}")
                return
        self.stop()
        self.refresh_baseline()
        self.profile_switched.emit(True, profile_id)

    @Slot()
    def refresh_baseline(self) -> None:
        try:
            active = capture_active_displays()
            if active:
                self._last_active_displays = active
        except Exception:
            pass
        try:
            detected = self.detect_active_profile()
            if detected:
                self._last_active_profile_id = detected
        except Exception:
            pass

    @Slot()
    def on_system_display_event(self) -> None:
        if self.is_switching:
            return
        self._display_event_timer.start(650)

    @staticmethod
    def _same_physical_edid_swap(prev_mon: dict[str, object], live_mon: dict[str, object]) -> bool:
        prev_path = str(prev_mon.get("device_path") or "")
        live_path = str(live_mon.get("device_path") or "")
        prev_port = str(prev_mon.get("port_instance") or _extract_port_instance(prev_path)).strip().upper()
        live_port = str(live_mon.get("port_instance") or _extract_port_instance(live_path)).strip().upper()
        if not prev_port or not live_port or prev_port != live_port:
            return False
        prev_hw = str(prev_mon.get("hw_id") or _extract_hw_id(prev_path)).strip().upper()
        live_hw = str(live_mon.get("hw_id") or _extract_hw_id(live_path)).strip().upper()
        if not prev_hw or not live_hw or prev_hw == live_hw:
            return False
        prev_mfg = _extract_mfg_prefix(prev_hw)
        live_mfg = _extract_mfg_prefix(live_hw)
        if prev_mfg and live_mfg and prev_mfg == live_mfg:
            return True
        prev_name = str(prev_mon.get("name") or "").strip().lower()
        live_name = str(live_mon.get("name") or "").strip().lower()
        return bool(
            prev_name
            and live_name
            and prev_name == live_name
            and prev_name not in _GENERIC_MONITOR_NAMES
        )

    @Slot()
    def _handle_system_display_change(self) -> None:
        if self.is_switching:
            return
        live = list_displays()
        live_active = [d for d in live if d.get("active")]
        live_inactive = [d for d in live if not d.get("active")]
        now = time.monotonic()

        if (now - self._last_self_switch_mono) < SELF_SWITCH_COOLDOWN_S:
            if live_active:
                self._last_active_displays = [dict(d) for d in live_active]
            return

        pending = self._pending_edid_swap
        if pending is not None:
            lost = pending.get("lost")
            expires_mono = float(pending.get("expires_mono") or 0.0)
            if isinstance(lost, dict):
                if any(self._same_physical_edid_swap(lost, cand) for cand in live_active):
                    self._pending_edid_swap = None
                    self._edid_swap_poll_timer.stop()
                    self.refresh_baseline()
                    return
                swapped = next((cand for cand in live_inactive if self._same_physical_edid_swap(lost, cand)), None)
                if swapped is not None:
                    self._recover_edid_swap(pending, swapped)
                    return
            if now >= expires_mono:
                self._pending_edid_swap = None
                self._edid_swap_poll_timer.stop()
                if live_active:
                    self._last_active_displays = [dict(d) for d in live_active]
                    self._last_active_profile_id = self.detect_active_profile()
            else:
                self._edid_swap_poll_timer.start(1500)
            return

        if self._last_active_displays:
            active_hws = {
                str(d.get("hw_id") or _extract_hw_id(str(d.get("device_path") or ""))).strip().upper()
                for d in live_active
            }
            active_ports = {
                str(d.get("port_instance") or _extract_port_instance(str(d.get("device_path") or ""))).strip().upper()
                for d in live_active
            }
            inactive_hws = {
                str(d.get("hw_id") or _extract_hw_id(str(d.get("device_path") or ""))).strip().upper()
                for d in live_inactive
            }
            for prev in self._last_active_displays:
                prev_path = str(prev.get("device_path") or "")
                prev_hw = str(prev.get("hw_id") or _extract_hw_id(prev_path)).strip().upper()
                prev_port = str(prev.get("port_instance") or _extract_port_instance(prev_path)).strip().upper()
                still_active = (prev_hw and prev_hw in active_hws) or (prev_port and prev_port in active_ports)
                if still_active:
                    continue
                swapped = next((cand for cand in live_inactive if self._same_physical_edid_swap(prev, cand)), None)
                if swapped is not None:
                    ctx: dict[str, object] = {
                        "lost": prev,
                        "prev_topology": list(self._last_active_displays),
                        "prev_profile_id": self._last_active_profile_id,
                    }
                    self._recover_edid_swap(ctx, swapped)
                    return
                if not (prev_hw and prev_hw in inactive_hws):
                    self._pending_edid_swap = {
                        "lost": prev,
                        "prev_topology": list(self._last_active_displays),
                        "prev_profile_id": self._last_active_profile_id,
                        "expires_mono": now + EDID_SWAP_WATCH_WINDOW_S,
                    }
                    self._edid_swap_poll_timer.start(1500)
                    return

        if live_active:
            self._last_active_displays = [dict(d) for d in live_active]
            self._last_active_profile_id = self.detect_active_profile()

    def _recover_edid_swap(self, ctx: dict[str, object], cand: dict[str, object]) -> None:
        self._pending_edid_swap = None
        self._edid_swap_poll_timer.stop()
        lost = ctx.get("lost") if isinstance(ctx.get("lost"), dict) else {}
        old_hw = str(lost.get("hw_id") or _extract_hw_id(str(lost.get("device_path") or "")))
        new_hw = str(cand.get("hw_id") or _extract_hw_id(str(cand.get("device_path") or "")))
        port = str(cand.get("port_instance") or _extract_port_instance(str(cand.get("device_path") or "")))
        log.info("Cambio de EDID detectado en puerto %s (%s -> %s); reactivando topología.", port, old_hw, new_hw)

        prev_profile_id = str(ctx.get("prev_profile_id") or "")
        if prev_profile_id and self.get_profile(prev_profile_id) is not None:
            self.switch_profile(prev_profile_id, force=True)
            return

        prev_topo = ctx.get("prev_topology")
        if not isinstance(prev_topo, list) or not prev_topo:
            return
        rebuilt: list[dict[str, object]] = []
        lost_port = str(lost.get("port_instance") or _extract_port_instance(str(lost.get("device_path") or ""))).upper()
        for mon in prev_topo:
            if not isinstance(mon, dict):
                continue
            item = dict(mon)
            m_hw = str(item.get("hw_id") or _extract_hw_id(str(item.get("device_path") or ""))).upper()
            m_port = str(item.get("port_instance") or _extract_port_instance(str(item.get("device_path") or ""))).upper()
            if (lost_port and m_port == lost_port) or (old_hw and m_hw == old_hw.upper()):
                item["hw_id"] = cand.get("hw_id") or new_hw
                item["device_path"] = cand.get("device_path") or item.get("device_path")
                item["name"] = cand.get("name") or item.get("name")
                item["port_instance"] = port or item.get("port_instance")
            rebuilt.append(item)

        self._last_self_switch_mono = time.monotonic()
        ok, _rc, msg = _apply_display_topology(rebuilt, force=True)
        if not ok:
            log.warning("No se pudo reactivar topología tras cambio EDID (%s -> %s): %s", old_hw, new_hw, msg)
        self.refresh_baseline()
