"""Servicio de Notificaciones en Tiempo Real (Windows Toast Listener WinRT + Bluetooth + Música + Batería)."""

from __future__ import annotations

import asyncio
import ctypes
import hashlib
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
    category: str = "system"  # "system" | "bluetooth" | "gamepad" | "display" | "alert" | "music" | "power" | "app"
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
    access_status_changed = Signal(str)  # "Desactivado" | "Concedido" | "Denegado" | "No disponible" | "Verificando..."

    MAX_ITEMS = 40

    def __init__(self, storage: StorageManager, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self.storage = storage
        self.items: list[NotificationItem] = []
        self.dnd_enabled = bool(storage.get_setting("notif_dnd", False))
        self.notify_track_change = bool(storage.get_setting("notif_track_change", True))
        self.listener_enabled = bool(storage.get_setting("notif_listener_enabled", False))
        self.listener_status_text = (
            "Iniciando monitor de notificaciones..."
            if self.listener_enabled
            else "Lector de notificaciones desactivado (actívalo en Configuración → Integraciones)"
        )
        self.listener_connected = False
        self.access_status_label = "Verificando..." if self.listener_enabled else "Desactivado"

        self._last_ac_status: Optional[int] = None
        self._low_battery_alerted = False
        self._stop_flag = False
        self._game_suspended = False
        self._fast_poll = False
        self._listener_loop: Optional[asyncio.AbstractEventLoop] = None
        self._listener_wake: Optional[asyncio.Event] = None
        self._listener_thread: Optional[threading.Thread] = None

        # Señal interna para cruzar del hilo WinRT al hilo principal Qt de forma segura
        self._raw_system_toast.connect(self._on_system_toast_ui)
        self._raw_listener_status.connect(self._on_listener_status_ui)
        self._raw_access_status.connect(self._on_access_status_ui)

        # Monitor de energía / batería cada 20s (se auto-desactiva en PC de escritorio sin batería)
        self._power_timer = QTimer(self)
        self._power_timer.setInterval(20000)
        self._power_timer.timeout.connect(self._check_power_status)
        if self._has_system_battery():
            self._power_timer.start()

        if self.listener_enabled:
            self._start_listener_thread()

    _raw_system_toast = Signal(str, str, str)  # source_app, title, body
    _raw_listener_status = Signal(str, bool)
    _raw_access_status = Signal(str)
    raw_toast_with_aumid = Signal(str, str, str, str)  # aumid, app_name, title, body

    def _start_listener_thread(self) -> None:
        if self._listener_thread is not None and self._listener_thread.is_alive():
            self._listener_thread.join(timeout=0.35)
            if self._listener_thread.is_alive():
                self._stop_flag = False
                return
        self._stop_flag = False
        self._listener_thread = threading.Thread(target=self._run_winrt_listener, daemon=True)
        self._listener_thread.start()

    def set_listener_enabled(self, enabled: bool) -> None:
        enabled = bool(enabled)
        self.listener_enabled = enabled
        self.storage.set_setting("notif_listener_enabled", enabled)
        if enabled:
            self._on_access_status_ui("Verificando...")
            self._on_listener_status_ui("Iniciando monitor de notificaciones...", False)
            self._start_listener_thread()
        else:
            self._stop_flag = True
            self._wake_listener()
            self._on_access_status_ui("Desactivado")
            self._on_listener_status_ui(
                "Lector de notificaciones desactivado (actívalo en Configuración → Integraciones)",
                False,
            )

    def shutdown(self) -> None:
        self._stop_flag = True
        self._power_timer.stop()
        self._wake_listener()

    def set_fast_poll(self, enabled: bool) -> None:
        enabled = bool(enabled)
        if enabled != self._fast_poll:
            self._fast_poll = enabled
            self._wake_listener()

    def recheck_listener(self) -> None:
        if not self.listener_enabled:
            self.set_listener_enabled(True)
            return
        self._stop_flag = True
        self._wake_listener()
        self._on_access_status_ui("Verificando...")
        self._on_listener_status_ui("Reverificando permiso de notificaciones...", False)
        self._start_listener_thread()

    def set_game_suspended(self, suspended: bool) -> None:
        self._game_suspended = bool(suspended)
        self._wake_listener()

    def _wake_listener(self) -> None:
        loop = self._listener_loop
        ev = self._listener_wake
        if loop is not None and ev is not None:
            try:
                loop.call_soon_threadsafe(ev.set)
            except RuntimeError:
                pass

    @staticmethod
    def _has_system_battery() -> bool:
        try:
            sps = _SYSTEM_POWER_STATUS()
            if ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(sps)):
                return int(sps.BatteryFlag) != 128 and int(sps.BatteryLifePercent) != 255
        except Exception:
            pass
        return True

    def set_dnd(self, enabled: bool) -> None:
        self.dnd_enabled = bool(enabled)
        self.storage.set_setting("notif_dnd", self.dnd_enabled)

    def set_notify_track_change(self, enabled: bool) -> None:
        self.notify_track_change = bool(enabled)
        self.storage.set_setting("notif_track_change", self.notify_track_change)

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
            body="Las alertas de Windows, Bluetooth, música y sistema aparecerán aquí.",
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

    def _check_power_status(self) -> None:
        try:
            sps = _SYSTEM_POWER_STATUS()
            if not ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(sps)):
                return
            if int(sps.BatteryFlag) == 128 or int(sps.BatteryLifePercent) == 255:
                self._power_timer.stop()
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

    def _on_access_status_ui(self, label: str) -> None:
        clean = str(label or "").strip() or "Desactivado"
        if clean != self.access_status_label:
            self.access_status_label = clean
            self.access_status_changed.emit(clean)

    def _safe_emit_status(self, access: Optional[str] = None, listener: Optional[tuple[str, bool]] = None) -> None:
        try:
            if access is not None:
                self._raw_access_status.emit(access)
            if listener is not None:
                self._raw_listener_status.emit(listener[0], listener[1])
        except RuntimeError:
            pass

    # ── Hilo secundario WinRT UserNotificationListener ───────────────────────
    def _run_winrt_listener(self) -> None:
        loop = asyncio.new_event_loop()
        try:
            asyncio.set_event_loop(loop)
            self._listener_loop = loop
            self._listener_wake = asyncio.Event()
            loop.run_until_complete(self._winrt_listener_worker())
        except Exception as exc:
            log.info("Monitor WinRT de notificaciones no disponible: %s", exc)
            self._safe_emit_status(
                access="No disponible",
                listener=("Alertas internas activas (Bluetooth, Música y Sistema)", False),
            )
        finally:
            self._listener_loop = None
            self._listener_wake = None
            try:
                loop.close()
            except Exception:
                pass

    async def _winrt_listener_worker(self) -> None:
        try:
            from winrt.windows.ui.notifications import (
                KnownNotificationBindings,
                NotificationKinds,
                UserNotificationChangedKind,
            )
            from winrt.windows.ui.notifications.management import (
                UserNotificationListener,
                UserNotificationListenerAccessStatus,
            )
        except Exception as exc:
            log.info("WinRT Notification Management no cargado: %s", exc)
            self._safe_emit_status(
                access="No disponible",
                listener=("Alertas internas activas (Bluetooth, Música y Sistema)", False),
            )
            return

        listener = UserNotificationListener.current
        try:
            status = await listener.request_access_async()
        except Exception:
            status = listener.get_access_status()

        if status != UserNotificationListenerAccessStatus.ALLOWED:
            self._safe_emit_status(
                access="Denegado",
                listener=("Alertas internas activas • Activa 'Acceso a notificaciones' en Windows para leer apps externas", False),
            )
            return

        self._safe_emit_status(
            access="Concedido",
            listener=("Conectado al centro de notificaciones de Windows 11", True),
        )
        loop = asyncio.get_running_loop()
        wake_ev = self._listener_wake or asyncio.Event()
        self._listener_wake = wake_ev
        pending_ids: asyncio.Queue[int] = asyncio.Queue()
        seen_sigs: dict[int, str] = {}

        def _extract_notification_fields(n) -> tuple[str, str, str, str, str, str]:
            app_name = "Windows"
            aumid = ""
            try:
                if n.app_info:
                    aumid = str(getattr(n.app_info, "app_user_model_id", "") or "")
                    if n.app_info.display_info:
                        app_name = n.app_info.display_info.display_name or "Windows"
            except Exception as exc:
                log.debug("No se pudo leer app_info de notificación WinRT: %s", exc)

            texts: list[str] = []
            try:
                visual = getattr(getattr(n, "notification", None), "visual", None)
                if visual is not None:
                    bindings = []
                    try:
                        generic = visual.get_binding(KnownNotificationBindings.toast_generic)
                        if generic is not None:
                            bindings.append(generic)
                    except Exception as exc:
                        log.debug("Fallback bindings WinRT tras error toast_generic: %s", exc)
                    try:
                        for b in list(getattr(visual, "bindings", ()) or ()):
                            if b is not None and b not in bindings:
                                bindings.append(b)
                    except Exception as exc:
                        log.debug("No se pudieron iterar bindings WinRT: %s", exc)

                    for binding in bindings:
                        try:
                            elems = list(binding.get_text_elements())
                        except Exception as exc:
                            log.debug("Error leyendo elementos de texto WinRT: %s", exc)
                            continue
                        for e in elems:
                            raw_t = getattr(e, "text", None)
                            clean_t = raw_t.strip() if isinstance(raw_t, str) else ""
                            if clean_t and (not texts or texts[-1] != clean_t):
                                texts.append(clean_t)
                        if texts:
                            break
            except Exception as exc:
                log.debug("Error extrayendo texto visual WinRT: %s", exc)

            title = texts[0] if texts else "Nueva notificación"
            ui_body = " — ".join(texts[1:3]) if len(texts) > 1 else ""
            full_body = "\n".join(texts[1:]) if len(texts) > 1 else ""
            created_raw = str(getattr(n, "creation_time", "") or "")
            sig_src = f"{aumid}\0{app_name}\0{title}\0{full_body}\0{created_raw}".encode("utf-8", errors="ignore")
            sig = hashlib.blake2b(sig_src, digest_size=8).hexdigest()
            return aumid, app_name, title, ui_body, full_body, sig

        def _emit_extracted(aumid: str, app_name: str, title: str, ui_body: str, full_body: str) -> None:
            if app_name.lower() != "ailand":
                # Emitir OTP PRIMERO para que tenga prioridad sobre el toast normal
                if not self._game_suspended:
                    self.raw_toast_with_aumid.emit(aumid, app_name, title, full_body)
                self._raw_system_toast.emit(app_name, title, ui_body)

        # Sembrar notificaciones previas una sola vez (sin re-emitirlas)
        try:
            initial = await listener.get_notifications_async(NotificationKinds.TOAST)
            for n in initial:
                nid = int(n.id)
                _aumid, _app, _t, _ub, _fb, sig = _extract_notification_fields(n)
                seen_sigs[nid] = sig
        except Exception as exc:
            log.debug("No se pudieron sembrar notificaciones iniciales: %s", exc)

        # Intentar modo nativo por eventos (MSIX / Windows con identidad)
        notif_token = None
        try:
            def _on_notif_changed(_sender, args) -> None:
                try:
                    if args.change_kind == UserNotificationChangedKind.ADDED:
                        nid = int(args.user_notification_id)
                        loop.call_soon_threadsafe(pending_ids.put_nowait, nid)
                        loop.call_soon_threadsafe(wake_ev.set)
                except Exception as exc:
                    log.debug("Error callback add_notification_changed: %s", exc)

            notif_token = listener.add_notification_changed(_on_notif_changed)
        except Exception as exc:
            log.debug("Modo eventos WinRT no disponible, usando sondeo adaptable: %s", exc)
            notif_token = None

        try:
            if notif_token is not None:
                # Orientado a eventos (detecta nuevas y reemplazos in-place por firma de contenido)
                while not self._stop_flag and self.listener_enabled:
                    wake_ev.clear()
                    while not pending_ids.empty():
                        nid = pending_ids.get_nowait()
                        try:
                            n = listener.get_notification(nid)
                            if n is None:
                                continue
                            aumid, app_name, title, ui_body, full_body, sig = _extract_notification_fields(n)
                            if seen_sigs.get(nid) == sig:
                                continue
                            seen_sigs[nid] = sig
                            if len(seen_sigs) > 400:
                                for old_k in list(seen_sigs.keys())[:-200]:
                                    seen_sigs.pop(old_k, None)
                            _emit_extracted(aumid, app_name, title, ui_body, full_body)
                        except Exception as exc:
                            log.debug("Error procesando notificación WinRT id=%s: %s", nid, exc)
                    if self._stop_flag or not self.listener_enabled:
                        break
                    await wake_ev.wait()
            else:
                # Fallback para proceso Win32 sin identidad MSIX: sondeo ligero adaptable
                while not self._stop_flag and self.listener_enabled:
                    wake_ev.clear()
                    if not self._game_suspended:
                        try:
                            notifs = await listener.get_notifications_async(NotificationKinds.TOAST)
                            current_sigs: dict[int, str] = {}
                            for n in notifs:
                                nid = int(n.id)
                                aumid, app_name, title, ui_body, full_body, sig = _extract_notification_fields(n)
                                current_sigs[nid] = sig
                                if seen_sigs.get(nid) == sig:
                                    continue
                                seen_sigs[nid] = sig
                                _emit_extracted(aumid, app_name, title, ui_body, full_body)
                            if len(seen_sigs) > 400:
                                seen_sigs = current_sigs
                            del notifs
                        except Exception as exc:
                            log.debug("Iteración UserNotificationListener: %s", exc)
                    if self._stop_flag or not self.listener_enabled:
                        break
                    interval = 8.0 if self._game_suspended else (0.35 if self._fast_poll else 2.0)
                    try:
                        await asyncio.wait_for(wake_ev.wait(), timeout=interval)
                    except asyncio.TimeoutError:
                        pass
        finally:
            if notif_token is not None:
                try:
                    listener.remove_notification_changed(notif_token)
                except Exception:
                    pass
