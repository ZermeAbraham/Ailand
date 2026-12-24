"""Controlador dedicado de actualizaciones (separa coordinación UI del actualizador de IslandWindow)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtCore import QObject

from app.services.updater_service import UpdateInfo

if TYPE_CHECKING:
    from app.ui.island_window import IslandWindow


class UpdaterController(QObject):
    """Gestiona señales de UpdaterService y sincronización con SettingsWindow y notificaciones."""

    def __init__(self, window: IslandWindow) -> None:
        super().__init__(window)
        self._win = window
        self.silent_check = True

    def connect_signals(self) -> None:
        upd = self._win.updater
        upd.check_started.connect(self.on_check_started)
        upd.update_available.connect(self.on_update_available)
        upd.up_to_date.connect(self.on_up_to_date)
        upd.check_failed.connect(self.on_failed)
        upd.download_progress.connect(self.on_progress)
        upd.download_ready.connect(self.on_ready)
        upd.download_failed.connect(self.on_failed)

    def check_for_updates(self, silent: bool = False) -> None:
        w = self._win
        if w._shutdown_done:
            return
        self.silent_check = bool(silent)
        w.updater.check_for_updates(silent=silent)

    def install_pending_update(self) -> None:
        w = self._win
        if w.updater.downloaded_path:
            ok, msg = w.updater.apply_update_and_restart(w.updater.downloaded_path)
            w.show_toast("Actualización", msg, duration_ms=3200, category="info")
            if ok:
                w.request_quit.emit()
            return
        if w.updater.latest_info is not None:
            w.updater.download_latest()

    def on_check_started(self) -> None:
        w = self._win
        if w._settings_window is not None:
            w._settings_window.set_update_status(
                "Buscando actualizaciones en GitHub...",
                has_update=False,
                downloading=False,
            )

    def on_update_available(self, info_obj: object) -> None:
        w = self._win
        info = info_obj if isinstance(info_obj, UpdateInfo) else None
        if info is None:
            return
        if w._settings_window is not None:
            w._settings_window.set_update_status(
                f"Disponible: Ailand v{info.version} ({info.asset_name})",
                has_update=True,
            )
        w.notifications.push_notification(
            "Actualización disponible",
            f"Ailand v{info.version}",
            "Lista para descargar desde Configuración → Sistema",
            category="info",
            trigger_toast=False,
        )
        w.show_toast(
            f"Nueva versión v{info.version}",
            "Abre Configuración → Sistema para actualizar",
            duration_ms=4200,
            category="info",
            badge_text="UPD",
        )

    def on_up_to_date(self, version: str) -> None:
        w = self._win
        if w._settings_window is not None:
            w._settings_window.set_update_status(f"Tienes la última versión (v{version}).", has_update=False)
        if not self.silent_check:
            w.show_toast("Ailand actualizado", f"Ya tienes v{version}", duration_ms=2600, category="info")

    def on_progress(self, pct: int) -> None:
        w = self._win
        if w._settings_window is not None:
            w._settings_window.set_update_status(
                f"Descargando actualización... {pct}%",
                has_update=False,
                downloading=True,
                progress=pct,
            )

    def on_ready(self, path: str) -> None:
        w = self._win
        ok, msg = w.updater.apply_update_and_restart(path)
        if w._settings_window is not None:
            w._settings_window.set_update_status(msg, has_update=not ok, downloading=False)
        w.show_toast("Actualización lista", msg, duration_ms=3400, category="info")
        if ok:
            w.request_quit.emit()

    def on_failed(self, err: str) -> None:
        w = self._win
        if w._settings_window is not None:
            w._settings_window.set_update_status(f"Error: {err}", has_update=bool(w.updater.latest_info))
        if not self.silent_check:
            w.show_toast("Error al actualizar", err, duration_ms=3000, category="info")

    def shutdown(self) -> None:
        upd = self._win.updater
        for sig, slot in (
            (upd.check_started, self.on_check_started),
            (upd.update_available, self.on_update_available),
            (upd.up_to_date, self.on_up_to_date),
            (upd.check_failed, self.on_failed),
            (upd.download_progress, self.on_progress),
            (upd.download_ready, self.on_ready),
            (upd.download_failed, self.on_failed),
        ):
            try:
                sig.disconnect(slot)
            except (RuntimeError, TypeError):
                pass
