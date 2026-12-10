"""Servicio de Calendario integrable con Outlook (URL ICS, Outlook Clásico COM y eventos locales)."""

from __future__ import annotations

import calendar
import logging
import os
import re
import threading
import uuid
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any, Optional

from PySide6.QtCore import QObject, Signal

from app.config import DATA_DIR, USER_AGENT
from app.http_client import http_get_bytes
from app.storage import StorageManager

log = logging.getLogger("ailand.outlook")


def _to_local_datetime(dt_val: Any) -> tuple[datetime, bool]:
    """Normaliza date o datetime (con o sin tzinfo) a datetime local naive."""
    local_tz = datetime.now().astimezone().tzinfo
    if isinstance(dt_val, datetime):
        if dt_val.tzinfo is not None:
            dt_local = dt_val.astimezone(local_tz).replace(tzinfo=None)
        else:
            dt_local = dt_val
        return dt_local, False
    if isinstance(dt_val, date):
        return datetime.combine(dt_val, time.min), True
    return datetime.now(), False


def parse_ics_bytes(raw_bytes: bytes, days_back: int = 31, days_ahead: int = 90) -> list[dict[str, Any]]:
    """Parsea un calendario iCalendar expandiendo eventos recurrentes (RRULE) en el rango dado."""
    import recurring_ical_events
    from icalendar import Calendar

    cal = Calendar.from_ical(raw_bytes)
    start_bound = datetime.now() - timedelta(days=days_back)
    end_bound = datetime.now() + timedelta(days=days_ahead)
    expanded = recurring_ical_events.of(cal).between(start_bound.date(), end_bound.date())

    events: list[dict[str, Any]] = []
    for comp in expanded:
        summary = str(comp.get("SUMMARY", "Evento Outlook"))
        dtstart_prop = comp.get("DTSTART")
        if dtstart_prop is None:
            continue
        start_dt, all_day = _to_local_datetime(dtstart_prop.dt)
        dtend_prop = comp.get("DTEND")
        if dtend_prop is not None:
            end_dt, _ = _to_local_datetime(dtend_prop.dt)
        else:
            end_dt = start_dt + (timedelta(days=1) if all_day else timedelta(hours=1))

        events.append(
            {
                "uid": str(comp.get("UID", uuid.uuid4())),
                "title": summary,
                "start_iso": start_dt.isoformat(timespec="minutes"),
                "end_iso": end_dt.isoformat(timespec="minutes"),
                "location": str(comp.get("LOCATION", "") or ""),
                "description": str(comp.get("DESCRIPTION", "") or "")[:400],
                "all_day": all_day,
            }
        )
    events.sort(key=lambda e: e["start_iso"])
    return events


class OutlookCalendarService(QObject):
    """Sincroniza calendarios de Outlook vía ICS URL, Outlook Clásico COM e importación/exportación .ics."""

    events_updated = Signal()
    sync_status = Signal(str, bool)  # mensaje, is_error

    def __init__(self, storage: StorageManager, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self.storage = storage

    def get_ics_url(self) -> str:
        return str(self.storage.get_setting("outlook_ics_url", "") or "")

    def set_ics_url(self, url: str) -> None:
        clean = url.strip()
        # Convertir webcal:// a https:// para requests
        if clean.lower().startswith("webcal://"):
            clean = "https://" + clean[9:]
        self.storage.set_setting("outlook_ics_url", clean)

    def sync_all(self, include_com_if_enabled: bool = True) -> None:
        url = self.get_ics_url()
        if url:
            self.sync_ics_url(url)
        if include_com_if_enabled and self.storage.get_setting("outlook_com_enabled", False):
            self.sync_outlook_com()

    def sync_ics_url(self, url: str) -> None:
        self.set_ics_url(url)
        clean_url = self.get_ics_url()
        if not clean_url:
            self.sync_status.emit("Ingresa una URL ICS válida de Outlook.", True)
            return
        threading.Thread(target=self._ics_url_worker, args=(clean_url,), daemon=True).start()

    def _ics_url_worker(self, url: str) -> None:
        try:
            _status, raw = http_get_bytes(url, headers={"User-Agent": USER_AGENT}, timeout=12.0)
            events = parse_ics_bytes(raw)
            self.storage.replace_events_for_source("outlook_ics", events)
            self.events_updated.emit()
            self.sync_status.emit(f"Outlook ICS sincronizado ({len(events)} eventos).", False)
        except Exception as exc:
            log.warning("Error sincronizando URL ICS Outlook: %s", exc)
            self.sync_status.emit(f"No se pudo sincronizar ICS: {exc}", True)

    def import_ics_file(self, file_path: str) -> int:
        raw = Path(file_path).read_bytes()
        events = parse_ics_bytes(raw)
        self.storage.replace_events_for_source("ics_file", events)
        self.events_updated.emit()
        self.sync_status.emit(f"Archivo .ics importado ({len(events)} eventos).", False)
        return len(events)

    def sync_outlook_com(self) -> None:
        """Lee citas de Outlook Clásico local usando MAPI COM en hilo secundario con CoInitialize."""
        self.storage.set_setting("outlook_com_enabled", True)
        threading.Thread(target=self._outlook_com_worker, daemon=True).start()

    def _outlook_com_worker(self) -> None:
        import pythoncom
        import win32com.client

        pythoncom.CoInitialize()
        try:
            outlook = win32com.client.Dispatch("Outlook.Application")
            namespace = outlook.GetNamespace("MAPI")
            calendar = namespace.GetDefaultFolder(9)  # olFolderCalendar
            items = calendar.Items
            items.IncludeRecurrences = True
            items.Sort("[Start]")

            now = datetime.now()
            start_str = (now - timedelta(days=1)).strftime("%m/%d/%Y %I:%M %p")
            end_str = (now + timedelta(days=21)).strftime("%m/%d/%Y %I:%M %p")
            restricted = items.Restrict(f"[Start] >= '{start_str}' AND [Start] <= '{end_str}'")

            events: list[dict[str, Any]] = []
            count = 0
            for appt in restricted:
                if count >= 150:
                    break
                try:
                    start_dt = _to_local_datetime(appt.Start)[0]
                    end_dt = _to_local_datetime(appt.End)[0]
                    events.append(
                        {
                            "uid": str(getattr(appt, "EntryID", "") or uuid.uuid4()),
                            "title": str(getattr(appt, "Subject", "Cita Outlook") or "Cita Outlook"),
                            "start_iso": start_dt.isoformat(timespec="minutes"),
                            "end_iso": end_dt.isoformat(timespec="minutes"),
                            "location": str(getattr(appt, "Location", "") or ""),
                            "description": str(getattr(appt, "Body", "") or "")[:300],
                            "all_day": bool(getattr(appt, "AllDayEvent", False)),
                        }
                    )
                    count += 1
                except Exception:
                    continue

            self.storage.replace_events_for_source("outlook_com", events)
            self.events_updated.emit()
            self.sync_status.emit(f"Outlook Clásico conectado ({len(events)} eventos).", False)
        except Exception as exc:
            log.info("Outlook COM no disponible o sin perfil configurado: %s", exc)
            self.sync_status.emit(
                "Outlook Clásico sin perfil activo; usa URL ICS de Nuevo Outlook.", True
            )
        finally:
            pythoncom.CoUninitialize()

    def add_quick_event(
        self,
        title: str,
        start_dt: datetime,
        duration_min: int = 45,
        location: str = "",
        open_in_outlook: bool = False,
    ) -> int:
        end_dt = start_dt + timedelta(minutes=max(15, duration_min))
        ev_id = self.storage.add_local_event(
            title=title,
            start_iso=start_dt.isoformat(timespec="minutes"),
            end_iso=end_dt.isoformat(timespec="minutes"),
            location=location,
            source="local",
            uid=str(uuid.uuid4()),
        )
        self.events_updated.emit()
        if open_in_outlook:
            self.open_event_in_outlook(title, start_dt, end_dt, location)
        return ev_id

    def open_event_in_outlook(
        self, title: str, start_dt: datetime, end_dt: datetime, location: str = ""
    ) -> None:
        """Crea un archivo .ics temporal y lo abre con Outlook predeterminado para agendarlo."""
        from icalendar import Calendar, Event as ICalEvent

        cal = Calendar()
        cal.add("prodid", "-//Ailand//Outlook Bridge//ES")
        cal.add("version", "2.0")
        ev = ICalEvent()
        ev.add("uid", str(uuid.uuid4()))
        ev.add("summary", title)
        ev.add("dtstart", start_dt)
        ev.add("dtend", end_dt)
        if location:
            ev.add("location", location)
        cal.add_component(ev)
        out_path = DATA_DIR / "evento_outlook.ics"
        out_path.write_bytes(cal.to_ical())
        try:
            os.startfile(str(out_path))
        except Exception as exc:
            log.warning("No se pudo abrir .ics en Outlook: %s", exc)

    def get_upcoming_events(self, days: int = 7) -> list[dict[str, Any]]:
        now = datetime.now()
        start_iso = datetime.combine(now.date(), time.min).isoformat(timespec="minutes")
        end_iso = (now + timedelta(days=days)).isoformat(timespec="minutes")
        return self.storage.list_events(start_iso=start_iso, end_iso=end_iso)

    def get_events_for_month(self, year: int, month: int) -> list[dict[str, Any]]:
        last_day = calendar.monthrange(year, month)[1]
        start_iso = datetime(year, month, 1, 0, 0).isoformat(timespec="minutes")
        end_iso = datetime(year, month, last_day, 23, 59).isoformat(timespec="minutes")
        return self.storage.list_events(start_iso=start_iso, end_iso=end_iso)

    def get_next_event(self) -> Optional[dict[str, Any]]:
        now_iso = datetime.now().isoformat(timespec="minutes")
        end_iso = (datetime.now() + timedelta(days=2)).isoformat(timespec="minutes")
        events = self.storage.list_events(start_iso=now_iso, end_iso=end_iso)
        return events[0] if events else None


_MEETING_URL_RE = re.compile(
    r"https?://[^\s<>\"')]*?(?:teams\.microsoft\.com|teams\.live\.com|meet\.google\.com|zoom\.us/j/|webex\.com)[^\s<>\"')]*",
    re.IGNORECASE,
)


def extract_meeting_url(event: dict[str, Any]) -> str:
    """Extrae un enlace de reunión (Teams, Meet, Zoom, Webex) de ubicación o descripción."""
    blob = f"{event.get('location', '')}\n{event.get('description', '')}"
    m = _MEETING_URL_RE.search(blob)
    return m.group(0).rstrip(".,;") if m else ""
