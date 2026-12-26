"""Utilidades compartidas de Qt para pruebas unitarias/integración."""

from __future__ import annotations

import os
import sys
import time
from contextlib import contextmanager
from pathlib import Path
from unittest import mock

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

os.environ.setdefault("AILAND_NO_AUTO_UPDATE", "1")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt, QVariantAnimation, qInstallMessageHandler
from PySide6.QtWidgets import QApplication

qt_warnings: list[str] = []
_handler_installed = False


def _qt_message_handler(mode, _ctx, msg: str) -> None:
    mode_s = str(mode)
    if "Warning" in mode_s or "Critical" in mode_s or "Fatal" in mode_s:
        qt_warnings.append(f"[{mode_s}] {msg}")


def ensure_qapp() -> QApplication:
    global _handler_installed
    app = QApplication.instance()
    if app is None:
        QApplication.setHighDpiScaleFactorRoundingPolicy(
            Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
        )
        app = QApplication([])
    if not _handler_installed:
        qInstallMessageHandler(_qt_message_handler)
        _handler_installed = True
    return app


def clear_qt_warnings() -> None:
    qt_warnings.clear()


def pump_events(sec: float = 0.05, step: float = 0.01) -> None:
    app = ensure_qapp()
    end = time.perf_counter() + max(0.0, sec)
    while True:
        app.processEvents()
        if time.perf_counter() >= end:
            break
        time.sleep(step)


def wait_morph(island, max_iters: int = 50) -> None:
    app = ensure_qapp()
    for _ in range(max_iters):
        app.processEvents()
        if island._morph_anim.state() != QVariantAnimation.State.Running:
            break
        time.sleep(0.015)
    for _ in range(4):
        app.processEvents()
        time.sleep(0.008)


@contextmanager
def isolated_live_monitors():
    """Aísla las pruebas de UI de ventanas/juegos en pantalla completa reales del escritorio."""
    with (
        mock.patch("app.services.app_launch_service.AppLaunchService.start"),
        mock.patch("app.services.system_monitor.SystemMonitorService.configure"),
        mock.patch("app.services.system_monitor.SystemMonitorService.set_foreground_consumer_active"),
        mock.patch("app.services.system_monitor.SystemMonitorService._install_foreground_hook"),
    ):
        yield


@contextmanager
def isolated_network_services():
    """Aísla las pruebas de integración de llamadas HTTP externas (clima y letras)."""
    with (
        mock.patch("app.services.lyrics_service.http_get_json", return_value=(404, {})),
        mock.patch("app.services.weather_service.http_get_json", return_value=(200, {})),
    ):
        yield
