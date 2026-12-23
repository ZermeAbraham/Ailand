"""Servicio de Capturas de Pantalla High-DPI multi-monitor con selector interactivo de región."""

from __future__ import annotations

import ctypes
import logging
from datetime import datetime
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QObject, QPoint, QRect, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (
    QColor,
    QCursor,
    QFont,
    QGuiApplication,
    QImage,
    QPainter,
    QPen,
    QPixmap,
)
from PySide6.QtWidgets import QWidget

from app.config import get_screenshots_dir

log = logging.getLogger("ailand.screenshot")


def capture_virtual_desktop() -> tuple[QPixmap, QRect]:
    """Captura todo el escritorio virtual preservando el DPR real para nitidez High-DPI."""
    screens = QGuiApplication.screens()
    if not screens:
        return QPixmap(), QRect()

    virtual_rect = QRect()
    max_dpr = 1.0
    for sc in screens:
        virtual_rect = virtual_rect.united(sc.geometry())
        try:
            max_dpr = max(max_dpr, float(sc.devicePixelRatio() or 1.0))
        except Exception:
            pass

    phys_w = max(1, int(round(virtual_rect.width() * max_dpr)))
    phys_h = max(1, int(round(virtual_rect.height() * max_dpr)))
    canvas = QPixmap(phys_w, phys_h)
    canvas.setDevicePixelRatio(max_dpr)
    canvas.fill(Qt.GlobalColor.black)

    painter = QPainter(canvas)
    try:
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        for sc in screens:
            g = sc.geometry()
            shot = sc.grabWindow(0)
            target = QRect(g.x() - virtual_rect.x(), g.y() - virtual_rect.y(), g.width(), g.height())
            painter.drawPixmap(target, shot)
    finally:
        painter.end()
    return canvas, virtual_rect


class RegionSnipOverlay(QWidget):
    """Overlay fullscreen transparente sobre captura congelada para recortar una región."""

    region_captured = Signal(QImage)
    cancelled = Signal()

    def __init__(self, desktop_pixmap: QPixmap, virtual_rect: QRect, accent_hex: str = "#E0526D") -> None:
        super().__init__(None)
        self._desktop = desktop_pixmap
        self._virtual_rect = virtual_rect
        self._accent = QColor(accent_hex)
        self._origin: Optional[QPoint] = None
        self._current: Optional[QPoint] = None
        self._dragging = False
        self._finished = False

        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(QCursor(Qt.CursorShape.CrossCursor))
        self.setGeometry(virtual_rect)

    def _selection_rect(self) -> QRect:
        if self._origin is None or self._current is None:
            return QRect()
        return QRect(self._origin, self._current).normalized()

    def _finish_cancelled(self) -> None:
        if self._finished:
            return
        self._finished = True
        self.close()
        self.cancelled.emit()

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.RightButton:
            self._finish_cancelled()
            return
        if event.button() == Qt.MouseButton.LeftButton:
            self._origin = event.position().toPoint()
            self._current = self._origin
            self._dragging = True
            self.update()

    def mouseMoveEvent(self, event) -> None:
        if self._dragging:
            self._current = event.position().toPoint()
            self.update()

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self._dragging:
            self._dragging = False
            self._current = event.position().toPoint()
            sel = self._selection_rect()
            if sel.width() >= 10 and sel.height() >= 10 and not self._finished:
                self._finished = True
                dpr = float(self._desktop.devicePixelRatio() or 1.0)
                phys_sel = QRect(
                    int(round(sel.x() * dpr)),
                    int(round(sel.y() * dpr)),
                    max(1, int(round(sel.width() * dpr))),
                    max(1, int(round(sel.height() * dpr))),
                ).intersected(QRect(0, 0, self._desktop.width(), self._desktop.height()))
                cropped = self._desktop.copy(phys_sel).toImage()
                cropped.setDevicePixelRatio(1.0)
                self.close()
                self.region_captured.emit(cropped)
            else:
                self._finish_cancelled()

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_Escape:
            self._finish_cancelled()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        try:
            p.drawPixmap(0, 0, self._desktop)
            p.fillRect(self.rect(), QColor(0, 0, 0, 125))

            sel = self._selection_rect()
            if not sel.isEmpty():
                dpr = float(self._desktop.devicePixelRatio() or 1.0)
                src = QRectF(sel.x() * dpr, sel.y() * dpr, sel.width() * dpr, sel.height() * dpr)
                p.drawPixmap(QRectF(sel), self._desktop, src)
                p.setPen(QPen(self._accent, 2))
                p.drawRect(sel)

                pw = int(round(sel.width() * dpr))
                ph = int(round(sel.height() * dpr))
                label = f"{pw} × {ph} px"
                font = QFont("Segoe UI", 11)
                font.setPixelSize(12)
                font.setBold(True)
                p.setFont(font)
                fm = p.fontMetrics()
                tw = fm.horizontalAdvance(label) + 16
                th = 24
                lx = max(6, min(sel.left(), self.width() - tw - 6))
                ly = sel.top() - th - 6 if sel.top() > th + 10 else sel.bottom() + 6
                badge_rect = QRectF(lx, ly, tw, th)
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor(12, 8, 10, 226))
                p.drawRoundedRect(badge_rect, 6, 6)
                p.setPen(QColor("#FFFFFF"))
                p.drawText(badge_rect, Qt.AlignmentFlag.AlignCenter, label)
            else:
                hint = "Arrastra para capturar una región  •  Clic derecho o Esc para cancelar"
                font = QFont("Segoe UI", 12)
                font.setPixelSize(13)
                font.setBold(True)
                p.setFont(font)
                fm = p.fontMetrics()
                tw = fm.horizontalAdvance(hint) + 28
                rx = (self.width() - tw) // 2
                box = QRectF(rx, 28, tw, 36)
                p.setPen(QPen(QColor(255, 255, 255, 65), 1))
                p.setBrush(QColor(10, 6, 9, 226))
                p.drawRoundedRect(box, 18, 18)
                p.setPen(QColor("#FFFFFF"))
                p.drawText(box, Qt.AlignmentFlag.AlignCenter, hint)
        finally:
            p.end()


class ScreenshotService(QObject):
    """Coordina ocultación de isla, captura de pantalla completa o región, guardado PNG y portapapeles."""

    prepare_capture = Signal()  # Pide ocultar temporalmente IslandWindow
    about_to_copy = Signal()    # Permite marcar marca temporal antes de copiar al portapapeles
    capture_finished = Signal(str, QImage)  # saved_path, QImage
    capture_cancelled = Signal()

    def __init__(self, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self._overlay: Optional[RegionSnipOverlay] = None
        self._pending_region = False
        self._accent_hex = "#E0526D"

    def set_accent_color(self, hex_color: str) -> None:
        self._accent_hex = hex_color

    def shutdown(self) -> None:
        self._pending_region = False
        ov = self._overlay
        self._overlay = None
        if ov is not None:
            for sig, slot in (
                (ov.region_captured, self._on_region_captured),
                (ov.cancelled, self._on_region_cancelled),
            ):
                try:
                    sig.disconnect(slot)
                except (RuntimeError, TypeError):
                    pass
            try:
                ov.close()
                ov.deleteLater()
            except RuntimeError:
                pass

    def capture_fullscreen(self, delay_ms: int = 180) -> None:
        self.prepare_capture.emit()
        QTimer.singleShot(max(150, delay_ms), self._do_fullscreen)

    def _do_fullscreen(self) -> None:
        pixmap, _ = capture_virtual_desktop()
        if pixmap.isNull():
            self.capture_cancelled.emit()
            return
        img = pixmap.toImage()
        img.setDevicePixelRatio(1.0)
        self._save_and_emit(img)

    def capture_region(self) -> None:
        if self._overlay is not None or self._pending_region:
            return
        self._pending_region = True
        self.prepare_capture.emit()
        QTimer.singleShot(170, self._open_region_overlay)

    def _open_region_overlay(self) -> None:
        self._pending_region = False
        if self._overlay is not None:
            return
        pixmap, vrect = capture_virtual_desktop()
        if pixmap.isNull():
            self.capture_cancelled.emit()
            return
        ov = RegionSnipOverlay(pixmap, vrect, accent_hex=self._accent_hex)
        ov.region_captured.connect(self._on_region_captured)
        ov.cancelled.connect(self._on_region_cancelled)
        self._overlay = ov
        ov.show()
        ov.raise_()
        ov.activateWindow()
        ov.setFocus(Qt.FocusReason.ActiveWindowFocusReason)
        try:
            ctypes.windll.user32.SetForegroundWindow(int(ov.winId()))
        except Exception:
            pass

    def _on_region_captured(self, img: QImage) -> None:
        self._overlay = None
        self._save_and_emit(img)

    def _on_region_cancelled(self) -> None:
        self._overlay = None
        self.capture_cancelled.emit()

    def _save_and_emit(self, img: QImage) -> None:
        out_dir = get_screenshots_dir()
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        out_path = out_dir / f"Captura_{stamp}.png"
        idx = 1
        while out_path.exists():
            out_path = out_dir / f"Captura_{stamp}_{idx}.png"
            idx += 1

        try:
            img.save(str(out_path), "PNG")
        except Exception as exc:
            log.warning("Error guardando captura PNG: %s", exc)

        cb = QGuiApplication.clipboard()
        if cb is not None and not img.isNull():
            self.about_to_copy.emit()
            cb.setImage(img)

        self.capture_finished.emit(str(out_path), img)

    @staticmethod
    def screenshots_folder() -> Path:
        return get_screenshots_dir()
