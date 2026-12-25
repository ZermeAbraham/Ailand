"""Servicio de Capturas de Pantalla High-DPI multi-monitor con overlay por pantalla, lupa HEX y detección de ventanas."""

from __future__ import annotations

import ctypes
import logging
import os
import threading
from ctypes import wintypes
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

_DWMWA_EXTENDED_FRAME_BOUNDS = 9
_DWMWA_CLOAKED = 14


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


def capture_screen_under_cursor() -> tuple[QPixmap, QRect]:
    """Captura únicamente el monitor donde se encuentra el cursor con su DPR nativo."""
    sc = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
    if sc is None:
        return QPixmap(), QRect()
    shot = sc.grabWindow(0)
    return shot, sc.geometry()


def _enumerate_visible_windows_for_screen(
    screen_geom: QRect,
    dpr: float,
    exclude_hwnds: Optional[set[int]] = None,
) -> list[QRect]:
    """Enumera ventanas visibles en orden Z dentro de screen_geom (coordenadas lógicas relativas al monitor)."""
    if os.name != "nt" or screen_geom.isEmpty():
        return []

    excluded = set(exclude_hwnds or ())
    rects: list[QRect] = []
    safe_dpr = max(0.5, float(dpr or 1.0))
    own_pid = os.getpid()

    try:
        user32 = ctypes.windll.user32
        dwmapi = ctypes.windll.dwmapi

        # Determinar límites físicos del monitor (aproximando desde geometría lógica y DPR)
        scr_phys = QRect(
            int(round(screen_geom.x() * safe_dpr)),
            int(round(screen_geom.y() * safe_dpr)),
            int(round(screen_geom.width() * safe_dpr)),
            int(round(screen_geom.height() * safe_dpr)),
        )

        # Intentar leer límites exactos vía MonitorFromPoint para mayor precisión en DPI mixto
        class _POINT(ctypes.Structure):
            _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]

        class _MONITORINFO(ctypes.Structure):
            _fields_ = [
                ("cbSize", wintypes.DWORD),
                ("rcMonitor", wintypes.RECT),
                ("rcWork", wintypes.RECT),
                ("dwFlags", wintypes.DWORD),
            ]

        user32.MonitorFromPoint.argtypes = [_POINT, wintypes.DWORD]
        user32.MonitorFromPoint.restype = wintypes.HANDLE
        user32.GetMonitorInfoW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_MONITORINFO)]
        user32.GetMonitorInfoW.restype = wintypes.BOOL

        cx = int(round((screen_geom.x() + screen_geom.width() * 0.5) * safe_dpr))
        cy = int(round((screen_geom.y() + screen_geom.height() * 0.5) * safe_dpr))
        hmon = user32.MonitorFromPoint(_POINT(cx, cy), 0)
        if hmon:
            mi = _MONITORINFO()
            mi.cbSize = ctypes.sizeof(_MONITORINFO)
            if user32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
                scr_phys = QRect(
                    mi.rcMonitor.left,
                    mi.rcMonitor.top,
                    mi.rcMonitor.right - mi.rcMonitor.left,
                    mi.rcMonitor.bottom - mi.rcMonitor.top,
                )

        enum_proc_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

        def _enum_cb(hwnd: int, _lparam: int) -> bool:
            try:
                h_int = int(hwnd)
                if not h_int or h_int in excluded:
                    return True
                if not user32.IsWindowVisible(hwnd) or user32.IsIconic(hwnd):
                    return True
                pid = wintypes.DWORD(0)
                user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                if int(pid.value) == own_pid:
                    return True

                # Descartar shell desktop (Progman / WorkerW) y ventanas cloaked (UWP en segundo plano)
                cls_buf = ctypes.create_unicode_buffer(64)
                user32.GetClassNameW(hwnd, cls_buf, 64)
                if cls_buf.value in ("Progman", "WorkerW", "Shell_TrayWnd"):
                    return True

                cloaked = wintypes.DWORD(0)
                if dwmapi.DwmGetWindowAttribute(
                    hwnd,
                    _DWMWA_CLOAKED,
                    ctypes.byref(cloaked),
                    ctypes.sizeof(cloaked),
                ) == 0 and int(cloaked.value) != 0:
                    return True

                rc = wintypes.RECT()
                if dwmapi.DwmGetWindowAttribute(
                    hwnd,
                    _DWMWA_EXTENDED_FRAME_BOUNDS,
                    ctypes.byref(rc),
                    ctypes.sizeof(rc),
                ) != 0:
                    if not user32.GetWindowRect(hwnd, ctypes.byref(rc)):
                        return True

                phys_r = QRect(rc.left, rc.top, rc.right - rc.left, rc.bottom - rc.top)
                inter = phys_r.intersected(scr_phys)
                if inter.width() < int(40 * safe_dpr) or inter.height() < int(40 * safe_dpr):
                    return True

                lx = int(round((inter.x() - scr_phys.x()) / safe_dpr))
                ly = int(round((inter.y() - scr_phys.y()) / safe_dpr))
                lw = int(round(inter.width() / safe_dpr))
                lh = int(round(inter.height() / safe_dpr))
                local_r = QRect(lx, ly, lw, lh).intersected(QRect(0, 0, screen_geom.width(), screen_geom.height()))
                if local_r.width() >= 40 and local_r.height() >= 40:
                    rects.append(local_r)
            except Exception:
                pass
            return True

        user32.EnumWindows(enum_proc_type(_enum_cb), 0)
    except Exception as exc:
        log.debug("No se pudieron enumerar ventanas para captura: %s", exc)
    return rects


class RegionSnipOverlay(QWidget):
    """Overlay fullscreen por monitor con DPR nativo, detección de ventana, lupa y cuentagotas #HEX."""

    region_captured = Signal(QImage)
    ocr_region_captured = Signal(QImage)
    color_picked = Signal(str)
    cancelled = Signal()

    def __init__(
        self,
        screen_pixmap: QPixmap,
        screen_geom: QRect,
        accent_hex: str = "#E0526D",
        window_rects: Optional[list[QRect]] = None,
        ocr_mode: bool = False,
    ) -> None:
        super().__init__(None)
        self._desktop = screen_pixmap
        self._screen_image = screen_pixmap.toImage() if not screen_pixmap.isNull() else QImage()
        self._screen_geom = screen_geom
        self._virtual_rect = screen_geom  # alias de compatibilidad
        self._accent = QColor(accent_hex)
        self._ocr_mode = bool(ocr_mode)
        self._window_rects: list[QRect] = list(window_rects or [])
        self._hovered_win_rect = QRect()
        self._origin: Optional[QPoint] = None
        self._current: Optional[QPoint] = None
        self._cursor_pos = QPoint(-1, -1)
        self._dragging = False
        self._finished = False

        self.setMouseTracking(True)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(QCursor(Qt.CursorShape.CrossCursor))
        self.setGeometry(screen_geom)

    def _selection_rect(self) -> QRect:
        if self._origin is None or self._current is None:
            return QRect()
        return QRect(self._origin, self._current).normalized()

    def _find_window_at(self, pt: QPoint) -> QRect:
        for r in self._window_rects:
            if r.contains(pt):
                return r
        return QRect()

    def _sample_color_at(self, logical_pt: QPoint) -> QColor:
        if self._screen_image.isNull():
            return QColor("#000000")
        dpr = float(self._desktop.devicePixelRatio() or 1.0)
        px = max(0, min(self._screen_image.width() - 1, int(round(logical_pt.x() * dpr))))
        py = max(0, min(self._screen_image.height() - 1, int(round(logical_pt.y() * dpr))))
        return self._screen_image.pixelColor(px, py)

    def _crop_logical_rect(self, sel: QRect) -> QImage:
        dpr = float(self._desktop.devicePixelRatio() or 1.0)
        phys_sel = QRect(
            int(round(sel.x() * dpr)),
            int(round(sel.y() * dpr)),
            max(1, int(round(sel.width() * dpr))),
            max(1, int(round(sel.height() * dpr))),
        ).intersected(QRect(0, 0, self._desktop.width(), self._desktop.height()))
        if phys_sel.isEmpty():
            return QImage()
        cropped = self._desktop.copy(phys_sel).toImage()
        cropped.setDevicePixelRatio(1.0)
        return cropped

    def _finish_cancelled(self) -> None:
        if self._finished:
            return
        self._finished = True
        self.close()
        self.cancelled.emit()

    def force_dismiss(self) -> None:
        """Cierra el overlay de forma silenciosa cuando otro monitor completó o canceló."""
        if self._finished:
            return
        self._finished = True
        self.close()

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.RightButton:
            self._finish_cancelled()
            return
        if event.button() == Qt.MouseButton.LeftButton:
            pt = event.position().toPoint()
            self._cursor_pos = pt
            self._origin = pt
            self._current = pt
            self._dragging = True
            self.update()

    def mouseMoveEvent(self, event) -> None:
        pt = event.position().toPoint()
        self._cursor_pos = pt
        if self._dragging:
            self._current = pt
        else:
            self._hovered_win_rect = self._find_window_at(pt)
        self.update()

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self._dragging:
            self._dragging = False
            self._current = event.position().toPoint()
            sel = self._selection_rect()
            if sel.width() >= 10 and sel.height() >= 10 and not self._finished:
                self._finished = True
                cropped = self._crop_logical_rect(sel)
                self.close()
                if not cropped.isNull():
                    if self._ocr_mode:
                        self.ocr_region_captured.emit(cropped)
                    else:
                        self.region_captured.emit(cropped)
                else:
                    self.cancelled.emit()
                return

            # Clic simple sin arrastrar sobre una ventana detectada -> captura la ventana exacta
            win_r = self._hovered_win_rect if not self._hovered_win_rect.isEmpty() else self._find_window_at(self._current)
            if not win_r.isEmpty() and win_r.width() >= 10 and win_r.height() >= 10 and not self._finished:
                self._finished = True
                cropped = self._crop_logical_rect(win_r)
                self.close()
                if not cropped.isNull():
                    if self._ocr_mode:
                        self.ocr_region_captured.emit(cropped)
                    else:
                        self.region_captured.emit(cropped)
                else:
                    self.cancelled.emit()
                return

            self._finish_cancelled()

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_Escape:
            self._finish_cancelled()
            return
        if event.key() == Qt.Key.Key_T and not self._finished:
            self._ocr_mode = not self._ocr_mode
            self.update()
            return
        if event.key() == Qt.Key.Key_C and not self._finished:
            sample_pt = self._cursor_pos if self._cursor_pos.x() >= 0 else self.mapFromGlobal(QCursor.pos())
            if self.rect().contains(sample_pt):
                hex_col = self._sample_color_at(sample_pt).name().upper()
                self._finished = True
                self.close()
                self.color_picked.emit(hex_col)

    def leaveEvent(self, _event) -> None:
        if not self._dragging:
            self._cursor_pos = QPoint(-1, -1)
            self._hovered_win_rect = QRect()
            self.update()

    def _draw_magnifier(self, p: QPainter, cur: QPoint, sel: QRect) -> None:
        if self._screen_image.isNull() or not self.rect().contains(cur):
            return
        dpr = float(self._desktop.devicePixelRatio() or 1.0)
        grid = 11  # 11x11 píxeles físicos
        half = grid // 2
        cell = 9
        box_w = grid * cell
        box_h = grid * cell
        panel_h = 26
        total_w = box_w + 2
        total_h = box_h + panel_h + 2

        ox = cur.x() + 20
        oy = cur.y() + 20
        if ox + total_w + 8 > self.width():
            ox = cur.x() - total_w - 20
        if oy + total_h + 8 > self.height():
            oy = cur.y() - total_h - 20
        ox = max(6, ox)
        oy = max(6, oy)

        cpx = max(0, min(self._screen_image.width() - 1, int(round(cur.x() * dpr))))
        cpy = max(0, min(self._screen_image.height() - 1, int(round(cur.y() * dpr))))
        center_col = self._screen_image.pixelColor(cpx, cpy)
        hex_str = center_col.name().upper()

        panel_rect = QRectF(ox, oy, total_w, total_h)
        p.setPen(QPen(QColor(255, 255, 255, 75), 1.0))
        p.setBrush(QColor(10, 6, 9, 238))
        p.drawRoundedRect(panel_rect, 8.0, 8.0)

        src_x0 = cpx - half
        src_y0 = cpy - half
        img_rect = QRect(0, 0, self._screen_image.width(), self._screen_image.height())
        src_rect = QRect(src_x0, src_y0, grid, grid)
        dst_rect = QRect(ox + 1, oy + 1, box_w, box_h)

        # Fondo negro por si la lupa roza el borde del monitor
        p.fillRect(dst_rect, QColor("#000000"))
        valid_src = src_rect.intersected(img_rect)
        if not valid_src.isEmpty():
            vx = dst_rect.x() + (valid_src.x() - src_x0) * cell
            vy = dst_rect.y() + (valid_src.y() - src_y0) * cell
            vdst = QRect(vx, vy, valid_src.width() * cell, valid_src.height() * cell)
            p.save()
            p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, False)
            p.drawImage(vdst, self._screen_image, valid_src)
            p.restore()

        # Mira central
        mid_x = ox + 1 + half * cell
        mid_y = oy + 1 + half * cell
        p.setPen(QPen(self._accent, 1.4))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRect(mid_x, mid_y, cell, cell)

        # Pie con muestra de color, #HEX y dimensiones si está arrastrando
        foot_y = oy + 1 + box_h
        swatch = QRectF(ox + 7, foot_y + 7, 12, 12)
        p.setPen(QPen(QColor(255, 255, 255, 110), 1.0))
        p.setBrush(center_col)
        p.drawRoundedRect(swatch, 3.0, 3.0)

        info_txt = hex_str
        if self._dragging and not sel.isEmpty():
            pw = int(round(sel.width() * dpr))
            ph = int(round(sel.height() * dpr))
            info_txt = f"{pw}×{ph}"

        font = QFont("Consolas", 10)
        font.setPixelSize(11)
        font.setBold(True)
        p.setFont(font)
        p.setPen(QColor("#FFFFFF"))
        p.drawText(
            QRectF(ox + 24, foot_y, total_w - 28, panel_h),
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
            info_txt,
        )

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        try:
            p.drawPixmap(0, 0, self._desktop)
            p.fillRect(self.rect(), QColor(0, 0, 0, 125))

            sel = self._selection_rect()
            dpr = float(self._desktop.devicePixelRatio() or 1.0)
            active_accent = QColor("#38BDF8") if self._ocr_mode else self._accent
            if not sel.isEmpty():
                src = QRectF(sel.x() * dpr, sel.y() * dpr, sel.width() * dpr, sel.height() * dpr)
                p.drawPixmap(QRectF(sel), self._desktop, src)
                p.setPen(QPen(active_accent, 2))
                p.drawRect(sel)

                pw = int(round(sel.width() * dpr))
                ph = int(round(sel.height() * dpr))
                label = f"OCR  {pw} × {ph} px" if self._ocr_mode else f"{pw} × {ph} px"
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
                p.setPen(QColor("#38BDF8" if self._ocr_mode else "#FFFFFF"))
                p.drawText(badge_rect, Qt.AlignmentFlag.AlignCenter, label)
            else:
                if not self._hovered_win_rect.isEmpty():
                    wr = self._hovered_win_rect
                    src = QRectF(wr.x() * dpr, wr.y() * dpr, wr.width() * dpr, wr.height() * dpr)
                    p.drawPixmap(QRectF(wr), self._desktop, src)
                    p.setPen(QPen(active_accent, 2.2))
                    p.drawRect(wr)

                hint = (
                    "MODO EXTRAER TEXTO (OCR): arrastra sobre el texto  •  T volver a captura  •  Esc cancelar"
                    if self._ocr_mode
                    else "Arrastra región o clic en ventana  •  T modo texto (OCR)  •  C copiar #HEX  •  Esc cancelar"
                )
                font = QFont("Segoe UI", 12)
                font.setPixelSize(13)
                font.setBold(True)
                p.setFont(font)
                fm = p.fontMetrics()
                tw = fm.horizontalAdvance(hint) + 28
                rx = max(8, (self.width() - tw) // 2)
                box = QRectF(rx, 28, tw, 36)
                p.setPen(QPen(QColor("#38BDF8") if self._ocr_mode else QColor(255, 255, 255, 65), 1.4 if self._ocr_mode else 1))
                p.setBrush(QColor(10, 18, 28, 232) if self._ocr_mode else QColor(10, 6, 9, 226))
                p.drawRoundedRect(box, 18, 18)
                p.setPen(QColor("#E0F2FE" if self._ocr_mode else "#FFFFFF"))
                p.drawText(box, Qt.AlignmentFlag.AlignCenter, hint)

            if self._cursor_pos.x() >= 0:
                self._draw_magnifier(p, self._cursor_pos, sel)
        finally:
            p.end()


class ScreenshotService(QObject):
    """Coordina ocultación de isla, captura multi-monitor con DPR nativo, guardado PNG y portapapeles."""

    prepare_capture = Signal()  # Pide ocultar temporalmente IslandWindow
    about_to_copy = Signal()    # Permite marcar marca temporal antes de copiar al portapapeles
    capture_finished = Signal(str, QImage)  # saved_path, QImage
    ocr_region_captured = Signal(QImage)    # recorte efímero para OCR
    capture_cancelled = Signal()
    color_picked = Signal(str)  # #RRGGBB
    capture_save_failed = Signal(str)  # error message

    def __init__(self, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self._overlays: list[RegionSnipOverlay] = []
        self._pending_mode: str = ""  # "" | "region" | "fullscreen" | "fullscreen_all"
        self._accent_hex = "#E0526D"
        self._shutdown_event = threading.Event()
        self._save_threads_lock = threading.Lock()
        self._save_threads: list[threading.Thread] = []

        self._delay_timer = QTimer(self)
        self._delay_timer.setSingleShot(True)
        self._delay_timer.timeout.connect(self._on_delay_elapsed)

        self._hide_timer = QTimer(self)
        self._hide_timer.setSingleShot(True)
        self._hide_timer.timeout.connect(self._on_hide_elapsed)

    @property
    def _overlay(self) -> Optional[RegionSnipOverlay]:
        return self._overlays[0] if self._overlays else None

    @property
    def _pending_region(self) -> bool:
        return self._pending_mode == "region"

    def set_accent_color(self, hex_color: str) -> None:
        self._accent_hex = hex_color

    def cancel_pending_capture(self) -> bool:
        """Cancela cualquier captura con temporizador antes de abrir el overlay."""
        had_pending = bool(self._pending_mode) or self._delay_timer.isActive() or self._hide_timer.isActive()
        self._delay_timer.stop()
        self._hide_timer.stop()
        was_hidden = bool(self._hide_timer.property("prepared"))
        self._hide_timer.setProperty("prepared", False)
        self._pending_mode = ""
        if had_pending:
            if was_hidden:
                self.capture_cancelled.emit()
            return True
        return False

    def _dismiss_all_overlays(self) -> None:
        overlays = list(self._overlays)
        self._overlays.clear()
        for ov in overlays:
            for sig, slot in (
                (ov.region_captured, self._on_region_captured),
                (ov.ocr_region_captured, self._on_ocr_region_captured),
                (ov.color_picked, self._on_color_picked),
                (ov.cancelled, self._on_region_cancelled),
            ):
                try:
                    sig.disconnect(slot)
                except (RuntimeError, TypeError):
                    pass
            try:
                ov.force_dismiss()
                ov.deleteLater()
            except RuntimeError:
                pass

    def shutdown(self) -> None:
        self._shutdown_event.set()
        self._delay_timer.stop()
        self._hide_timer.stop()
        self._hide_timer.setProperty("prepared", False)
        self._pending_mode = ""
        self._dismiss_all_overlays()
        with self._save_threads_lock:
            threads = list(self._save_threads)
            self._save_threads.clear()
        for t in threads:
            if t.is_alive():
                t.join(timeout=1.5)

    def _schedule_capture(self, mode: str, delay_ms: int) -> None:
        if self._overlays or self._pending_mode:
            return
        self._pending_mode = mode
        total = max(150, int(delay_ms))
        if total > 400:
            self._delay_timer.start(total - 170)
        else:
            self._begin_prepare_capture(total)

    def _on_delay_elapsed(self) -> None:
        if not self._pending_mode:
            return
        self._begin_prepare_capture(170)

    def _begin_prepare_capture(self, hide_wait_ms: int) -> None:
        self._hide_timer.setProperty("prepared", True)
        self.prepare_capture.emit()
        self._hide_timer.start(max(150, int(hide_wait_ms)))

    def _on_hide_elapsed(self) -> None:
        mode = self._pending_mode
        self._pending_mode = ""
        self._hide_timer.setProperty("prepared", False)
        if mode == "region":
            self._open_region_overlay(ocr_mode=False)
        elif mode == "region_ocr":
            self._open_region_overlay(ocr_mode=True)
        elif mode == "fullscreen":
            self._do_fullscreen(all_monitors=False)
        elif mode == "fullscreen_all":
            self._do_fullscreen(all_monitors=True)

    def capture_fullscreen(self, delay_ms: int = 180, all_monitors: bool = False) -> None:
        mode = "fullscreen_all" if all_monitors else "fullscreen"
        self._schedule_capture(mode, delay_ms)

    def _do_fullscreen(self, all_monitors: bool = False) -> None:
        pixmap, _ = capture_virtual_desktop() if all_monitors else capture_screen_under_cursor()
        if pixmap.isNull():
            self.capture_cancelled.emit()
            return
        img = pixmap.toImage()
        img.setDevicePixelRatio(1.0)
        self._save_and_emit(img)

    def capture_region(self, delay_ms: int = 170) -> None:
        self._schedule_capture("region", delay_ms)

    def capture_region_for_ocr(self, delay_ms: int = 170) -> None:
        """Abre el selector directamente en modo extracción de texto (OCR)."""
        self._schedule_capture("region_ocr", delay_ms)

    def _open_region_overlay(self, ocr_mode: bool = False) -> None:
        if self._overlays:
            return
        screens = QGuiApplication.screens()
        if not screens:
            self.capture_cancelled.emit()
            return

        created: list[RegionSnipOverlay] = []
        for sc in screens:
            shot = sc.grabWindow(0)
            if shot.isNull():
                continue
            geom = sc.geometry()
            dpr = float(shot.devicePixelRatio() or sc.devicePixelRatio() or 1.0)
            win_rects = _enumerate_visible_windows_for_screen(geom, dpr)
            ov = RegionSnipOverlay(
                shot,
                geom,
                accent_hex=self._accent_hex,
                window_rects=win_rects,
                ocr_mode=ocr_mode,
            )
            ov.region_captured.connect(self._on_region_captured)
            ov.ocr_region_captured.connect(self._on_ocr_region_captured)
            ov.color_picked.connect(self._on_color_picked)
            ov.cancelled.connect(self._on_region_cancelled)
            created.append(ov)

        if not created:
            self.capture_cancelled.emit()
            return

        self._overlays = created
        for ov in created:
            ov.show()
            ov.raise_()

        # Activar el overlay del monitor donde está el cursor para recibir Escape/C de inmediato
        cur_pos = QCursor.pos()
        focus_ov = next((ov for ov in created if ov.geometry().contains(cur_pos)), created[0])
        focus_ov.activateWindow()
        focus_ov.setFocus(Qt.FocusReason.ActiveWindowFocusReason)
        try:
            ctypes.windll.user32.SetForegroundWindow(int(focus_ov.winId()))
        except Exception:
            pass

    def _on_region_captured(self, img: QImage) -> None:
        self._dismiss_all_overlays()
        self._save_and_emit(img)

    def _on_ocr_region_captured(self, img: QImage) -> None:
        self._dismiss_all_overlays()
        self.ocr_region_captured.emit(img)

    def _on_color_picked(self, hex_color: str) -> None:
        self._dismiss_all_overlays()
        cb = QGuiApplication.clipboard()
        if cb is not None and hex_color:
            self.about_to_copy.emit()
            cb.setText(hex_color)
        self.color_picked.emit(hex_color)

    def _on_region_cancelled(self) -> None:
        self._dismiss_all_overlays()
        self.capture_cancelled.emit()

    def _save_and_emit(self, img: QImage) -> None:
        if img.isNull():
            self.capture_cancelled.emit()
            return

        out_dir = get_screenshots_dir()
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        out_path = out_dir / f"Captura_{stamp}.png"
        idx = 1
        while out_path.exists():
            out_path = out_dir / f"Captura_{stamp}_{idx}.png"
            idx += 1

        # Copiar al portapapeles de inmediato para disponibilidad instantánea
        cb = QGuiApplication.clipboard()
        if cb is not None:
            self.about_to_copy.emit()
            cb.setImage(img)

        # Guardar PNG en segundo plano sin bloquear el hilo de UI ni la apertura del editor
        save_copy = img.copy()
        path_str = str(out_path)

        def _write_png() -> None:
            try:
                ok = bool(save_copy.save(path_str, "PNG"))
                if not ok:
                    raise OSError(f"QImage.save devolvió False para {out_path.name}")
            except Exception as exc:
                log.warning("Error guardando captura PNG: %s", exc)
                if not self._shutdown_event.is_set():
                    try:
                        self.capture_save_failed.emit(f"No se pudo guardar {out_path.name}: {exc}")
                    except RuntimeError:
                        pass
            finally:
                with self._save_threads_lock:
                    cur = threading.current_thread()
                    self._save_threads = [t for t in self._save_threads if t is not cur and t.is_alive()]

        t = threading.Thread(target=_write_png, name="ailand-screenshot-save", daemon=True)
        with self._save_threads_lock:
            self._save_threads = [th for th in self._save_threads if th.is_alive()]
            self._save_threads.append(t)
        t.start()

        self.capture_finished.emit(path_str, img)

    @staticmethod
    def screenshots_folder() -> Path:
        return get_screenshots_dir()
