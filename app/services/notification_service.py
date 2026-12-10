"""Servicio de Notificaciones en Tiempo Real (Windows Toast Listener WinRT + Outlook + Música + Batería)."""

from __future__ import annotations

import asyncio
import ctypes
import logging
import threading
import uuid
from ctypes import wintypes
from dataclasses import dataclass
from datetime import datetime
from typing import Optional

from PySide6.QtCore import QObject, QTimer, Signal

from app.storage import StorageManager

log = logging.getLogger("ailand.notifications")


@dataclass
class NotificationItem:
    id: str
    source_app: str
    title: str
    body: str
    timestamp_str: str
    category: str = "system"  # "system" | "outlook" | "music" | "power" | "app"
    unread: bool = True


class _SYSTEM_POWER_STATUS(ctypes.Structure):
    _fields_ = [
        ("ACLineStatus", wintypes.BYTE),
        ("BatteryFlag", wintypes.BYTE),
        ("BatteryLifePercent", wintypes.BYTE),
        ("SystemStatusFlag", wintypes.BYTE),
        ("BatteryLifeTime", wintypes.DWORD),
        ("BatteryFullLifeTime", wintypes.DWORD),
    ]


class NotificationService(QObject):
    """Escucha notificaciones de Windows en tiempo real y genera alertas inteligentes locales."""

    notification_arrived = Signal(object)  # NotificationItem
    notifications_changed = Signal(int)    # unread_count
    listener_status_changed = Signal(str, bool)  # status_text, is_connected

    MAX_ITEMS = 40

    def __init__(self, storage: StorageManager, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self.storage = storage
        self.items: list[NotificationItem] = []
        self.dnd_enabled = bool(storage.get_setting("notif_dnd", False))
        self.notify_track_change = bool(storage.get_setting("notif_track_change", True))
        self.notify_outlook = bool(storage.get_setting("notif_outlook", True))
        self.listener_status_text = "Iniciando monitor de notificaciones..."
        self.listener_connected = False

        self._alerted_event_keys: set[str] = set()
        self._last_ac_status: Optional[int] = None
        self._low_battery_alerted = False
        self._stop_flag = False

        # Señal interna para cruzar del hilo WinRT al hilo principal Qt de forma segura
        self._raw_system_toast.connect(self._on_system_toast_ui)
        self._raw_listener_status.connect(self._on_listener_status_ui)

        # Monitor de energía / batería cada 20s (ultraligero)
        self._power_timer = QTimer(self)
        self._power_timer.setInterval(20000)
        self._power_timer.timeout.connect(self._check_power_status)
        self._power_timer.start()

        self._listener_thread = threading.Thread(target=self._run_winrt_listener, daemon=True)
        self._listener_thread.start()

    _raw_system_toast = Signal(str, str, str)  # source_app, title, body
    _raw_listener_status = Signal(str, bool)

    def shutdown(self) -> None:
        self._stop_flag = True
        self._power_timer.stop()

    def set_dnd(self, enabled: bool) -> None:
        self.dnd_enabled = bool(enabled)
        self.storage.set_setting("notif_dnd", self.dnd_enabled)

    def set_notify_track_change(self, enabled: bool) -> None:
        self.notify_track_change = bool(enabled)
        self.storage.set_setting("notif_track_change", self.notify_track_change)

    def set_notify_outlook(self, enabled: bool) -> None:
        self.notify_outlook = bool(enabled)
        self.storage.set_setting("notif_outlook", self.notify_outlook)

    @property
    def unread_count(self) -> int:
        return sum(1 for it in self.items if it.unread)

    def mark_all_read(self) -> None:
        changed = False
        for it in self.items:
            if it.unread:
                it.unread = False
                changed = True
        if changed:
            self.notifications_changed.emit(0)

    def clear_all(self) -> None:
        self.items.clear()
        self.notifications_changed.emit(0)

    def push_notification(
        self,
        source_app: str,
        title: str,
        body: str = "",
        category: str = "app",
        trigger_toast: bool = True,
    ) -> NotificationItem:
        item = NotificationItem(
            id=uuid.uuid4().hex[:10],
            source_app=source_app.strip() or "Ailand",
            title=title.strip() or "Notificación",
            body=body.strip(),
            timestamp_str=datetime.now().strftime("%H:%M"),
            category=category,
            unread=True,
        )
        self.items.insert(0, item)
        if len(self.items) > self.MAX_ITEMS:
            self.items = self.items[: self.MAX_ITEMS]

        self.notifications_changed.emit(self.unread_count)
        if trigger_toast and not self.dnd_enabled:
            self.notification_arrived.emit(item)
        return item

    def send_test_notification(self) -> NotificationItem:
        return self.push_notification(
            source_app="Ailand Live",
            title="Notificación en tiempo real activa",
            body="Las alertas de Windows, Outlook, música y batería aparecerán aquí.",
            category="app",
            trigger_toast=True,
        )

    def notify_song_change(self, title: str, artist: str, source_label: str) -> None:
        if not self.notify_track_change or not title:
            return
        self.push_notification(
            source_app=source_label or "Música",
            title=title,
            body=artist or "Reproduciendo ahora",
            category="music",
            trigger_toast=True,
        )

    def check_upcoming_events(self, events: list[dict]) -> None:
        """Dispara recordatorios en vivo 15 min y 2 min antes de eventos Outlook/locales."""
        if not self.notify_outlook or not events:
            return
        now = datetime.now()
        for ev in events:
            if ev.get("all_day"):
                continue
            try:
                start_dt = datetime.fromisoformat(ev["start_iso"])
            except Exception:
                continue
            mins = (start_dt - now).total_seconds() / 60.0
            uid = str(ev.get("uid") or ev.get("id") or ev.get("title"))
            if 0.0 <= mins <= 2.2:
                key = f"{uid}::2m"
                if key not in self._alerted_event_keys:
                    self._alerted_event_keys.add(key)
                    self.push_notification(
                        "Outlook",
                        f"¡Empieza ya! {ev.get('title', 'Reunión')}",
                        ev.get("location") or f"Hora: {ev['start_iso'][11:16]}",
                        category="outlook",
                    )
            elif 2.2 < mins <= 15.0:
                key = f"{uid}::15m"
                if key not in self._alerted_event_keys:
                    self._alerted_event_keys.add(key)
                    self.push_notification(
                        "Outlook",
                        f"En {int(round(mins))} min: {ev.get('title', 'Reunión')}",
                        ev.get("location") or f"Inicio: {ev['start_iso'][11:16]}",
                        category="outlook",
                    )

    def _check_power_status(self) -> None:
        try:
            sps = _SYSTEM_POWER_STATUS()
            if not ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(sps)):
                return
            ac = int(sps.ACLineStatus)
            pct = int(sps.BatteryLifePercent)
            if self._last_ac_status is None:
                self._last_ac_status = ac
                return
            if ac != self._last_ac_status and ac in (0, 1):
                self._last_ac_status = ac
                if ac == 1:
                    self._low_battery_alerted = False
                    self.push_notification(
                        "Energía",
                        "Cargador conectado",
                        f"Batería al {pct}%" if pct <= 100 else "Alimentación AC activa",
                        category="power",
                    )
                else:
                    self.push_notification(
                        "Energía",
                        "Usando batería",
                        f"Carga restante: {pct}%" if pct <= 100 else "Modo batería",
                        category="power",
                    )
            if ac == 0 and pct <= 20 and not self._low_battery_alerted:
                self._low_battery_alerted = True
                self.push_notification(
                    "Batería baja",
                    f"Queda {pct}% de batería",
                    "Conecta tu cargador pronto.",
                    category="power",
                )
        except Exception:
            pass

    def _on_system_toast_ui(self, source_app: str, title: str, body: str) -> None:
        self.push_notification(source_app, title, body, category="system", trigger_toast=True)

    def _on_listener_status_ui(self, text: str, connected: bool) -> None:
        self.listener_status_text = text
        self.listener_connected = connected
        self.listener_status_changed.emit(text, connected)

    # ── Hilo secundario WinRT UserNotificationListener ───────────────────────
    def _run_winrt_listener(self) -> None:
        try:
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            loop.run_until_complete(self._winrt_listener_worker())
            loop.close()
        except Exception as exc:
            log.info("Monitor WinRT de notificaciones no disponible: %s", exc)
            self._raw_listener_status.emit(
                "Alertas internas activas (Outlook, Música, Energía y App)", False
            )

    async def _winrt_listener_worker(self) -> None:
        try:
            from winrt.windows.ui.notifications import KnownNotificationBindings, NotificationKinds
            from winrt.windows.ui.notifications.management import (
                UserNotificationListener,
                UserNotificationListenerAccessStatus,
            )
        except Exception as exc:
            log.info("WinRT Notification Management no cargado: %s", exc)
            self._raw_listener_status.emit(
                "Alertas internas activas (Outlook, Música, Energía y App)", False
            )
            return

        listener = UserNotificationListener.current
        try:
            status = await listener.request_access_async()
        except Exception:
            status = listener.get_access_status()

        if status != UserNotificationListenerAccessStatus.ALLOWED:
            self._raw_listener_status.emit(
                "Alertas internas activas • Activa 'Acceso a notificaciones' en Windows para leer apps externas",
                False,
            )
            return

        self._raw_listener_status.emit("Conectado al centro de notificaciones de Windows 11", True)
        seen_ids: set[int] = set()
        initialized = False

        while not self._stop_flag:
            try:
                notifs = await listener.get_notifications_async(NotificationKinds.TOAST)
                current_ids: set[int] = set()
                for n in notifs:
                    nid = int(n.id)
                    current_ids.add(nid)
                    if not initialized:
                        seen_ids.add(nid)
                        continue
                    if nid in seen_ids:
                        continue
                    seen_ids.add(nid)

                    app_name = "Windows"
                    try:
                        if n.app_info and n.app_info.display_info:
                            app_name = n.app_info.display_info.display_name or "Windows"
                    except Exception:
                        pass

                    title = "Nueva notificación"
                    body = ""
                    try:
                        binding = n.notification.visual.get_binding(
                            KnownNotificationBindings.toast_generic
                        )
                        if binding:
                            elems = list(binding.get_text_elements())
                            texts = [e.text.strip() for e in elems if e.text and e.text.strip()]
                            if texts:
                                title = texts[0]
                            if len(texts) > 1:
                                body = " — ".join(texts[1:3])
                    except Exception:
                        pass

                    if app_name.lower() != "ailand":
                        self._raw_system_toast.emit(app_name, title, body)

                if not initialized:
                    initialized = True
                if len(seen_ids) > 400:
                    seen_ids = current_ids
            except Exception as exc:
                log.debug("Iteración UserNotificationListener: %s", exc)

            await asyncio.sleep(1.8)
