"""Editor rápido y visor no modal de capturas de pantalla en PySide6 puro (estilo Nectar OLED-Wine)."""

from __future__ import annotations

import logging
import math
import os
import subprocess
from datetime import datetime
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QCursor,
    QGuiApplication,
    QIcon,
    QImage,
    QImageReader,
    QKeySequence,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QPolygonF,
    QShortcut,
)
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from app.config import get_screenshots_dir, resource_path
from app.icons import get_icon

log = logging.getLogger("ailand.screenshot_editor")

_PALETTE_COLORS: tuple[tuple[str, str], ...] = (
    ("#E0526D", "Vino"),
    ("#EF4444", "Rojo"),
    ("#F59E0B", "Ámbar"),
    ("#22C55E", "Verde"),
    ("#38BDF8", "Cian"),
    ("#FFFFFF", "Blanco"),
)

_TOOL_ORDER: tuple[tuple[str, str, str], ...] = (
    ("pen", "Lápiz", "1"),
    ("highlight", "Marcador", "2"),
    ("arrow", "Flecha", "3"),
    ("rect", "Rect.", "4"),
    ("blur", "Difuminar", "5"),
    ("crop", "Recortar", "6"),
)

_STROKE_PRESETS: tuple[tuple[str, float, str], ...] = (
    ("S", 2.2, "Trazo fino"),
    ("M", 3.8, "Trazo medio"),
    ("L", 6.2, "Trazo grueso"),
)


def _load_window_icon() -> Optional[QIcon]:
    try:
        ico = resource_path("assets/ailand.ico")
        if ico.exists():
            icon = QIcon(str(ico))
            if not icon.isNull():
                return icon
    except Exception:
        pass
    return None


def _load_image_safe(image_path: str) -> QImage:
    """Carga imágenes con orientación EXIF aplicada de forma segura sin crashear."""
    clean = str(image_path or "").strip()
    if not clean or not Path(clean).exists():
        return QImage()
    try:
        reader = QImageReader(clean)
        reader.setAutoTransform(True)
        img = reader.read()
        if not img.isNull():
            return img.convertToFormat(QImage.Format.Format_ARGB32)
    except Exception as exc:
        log.warning("QImageReader falló cargando %s: %s", clean, exc)
    fallback = QImage(clean)
    return fallback.convertToFormat(QImage.Format.Format_ARGB32) if not fallback.isNull() else QImage()


def _pixelate_region(image: QImage, rect: QRectF, block_size: int = 12) -> QImage:
    """Pixela de forma ultrarrápida (C++ QImage.scaled + un solo QPainter) la región indicada."""
    if image.isNull():
        return image
    out = image.convertToFormat(QImage.Format.Format_ARGB32)
    r = rect.toAlignedRect().intersected(out.rect())
    if r.isEmpty():
        return out

    bs = max(4, int(block_size))
    sub = out.copy(r)
    if sub.isNull():
        return out

    small_w = max(1, (sub.width() + bs - 1) // bs)
    small_h = max(1, (sub.height() + bs - 1) // bs)
    down = sub.scaled(
        small_w,
        small_h,
        Qt.AspectRatioMode.IgnoreAspectRatio,
        Qt.TransformationMode.SmoothTransformation,
    )
    pix = down.scaled(
        sub.width(),
        sub.height(),
        Qt.AspectRatioMode.IgnoreAspectRatio,
        Qt.TransformationMode.FastTransformation,
    )
    p = QPainter(out)
    try:
        p.drawImage(r.topLeft(), pix)
    finally:
        p.end()
    return out


def _draw_arrow(p: QPainter, start: QPointF, end: QPointF, color: QColor, width: float = 3.5) -> None:
    dx = end.x() - start.x()
    dy = end.y() - start.y()
    dist = math.hypot(dx, dy)
    if dist < 2.0:
        return
    pen = QPen(color, width, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
    p.setPen(pen)
    p.drawLine(start, end)

    angle = math.atan2(dy, dx)
    head_len = max(10.0, width * 3.8)
    head_ang = math.pi / 6.5
    p1 = QPointF(end.x() - head_len * math.cos(angle - head_ang), end.y() - head_len * math.sin(angle - head_ang))
    p2 = QPointF(end.x() - head_len * math.cos(angle + head_ang), end.y() - head_len * math.sin(angle + head_ang))
    p.setBrush(color)
    p.setPen(Qt.PenStyle.NoPen)
    p.drawPolygon(QPolygonF([end, p1, p2]))


class _AnnotationCanvas(QWidget):
    """Lienzo escalado con mapeo exacto widget <-> píxeles reales, undo/redo y marcador."""

    crop_selection_changed = Signal(bool)
    history_changed = Signal(bool, bool)  # can_undo, can_redo

    def __init__(self, image: QImage, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setMouseTracking(True)
        self.setMinimumSize(460, 280)
        self._image = image.convertToFormat(QImage.Format.Format_ARGB32) if not image.isNull() else QImage()
        self._undo_stack: list[QImage] = []
        self._redo_stack: list[QImage] = []
        self._tool = "pen"  # "pen" | "highlight" | "arrow" | "rect" | "blur" | "crop"
        self._color = QColor("#E0526D")
        self._stroke_width = 3.8
        self._dragging = False
        self._start_pt = QPointF()
        self._cur_pt = QPointF()
        self._pen_points: list[QPointF] = []
        self._crop_rect = QRectF()
        self.setCursor(QCursor(Qt.CursorShape.CrossCursor))

    @property
    def image(self) -> QImage:
        return self._image

    @property
    def can_undo(self) -> bool:
        return bool(self._undo_stack)

    @property
    def can_redo(self) -> bool:
        return bool(self._redo_stack)

    @property
    def has_crop_selection(self) -> bool:
        return not self._crop_rect.isEmpty() and self._crop_rect.width() >= 8.0 and self._crop_rect.height() >= 8.0

    def _emit_history(self) -> None:
        self.history_changed.emit(bool(self._undo_stack), bool(self._redo_stack))

    def set_tool(self, tool: str) -> None:
        if tool in ("pen", "highlight", "arrow", "rect", "blur", "crop"):
            self._tool = tool
            if tool != "crop":
                self._crop_rect = QRectF()
                self.crop_selection_changed.emit(False)
            self.update()

    def set_color(self, hex_color: str) -> None:
        c = QColor(hex_color)
        if c.isValid():
            self._color = c

    def set_stroke_width(self, width: float) -> None:
        self._stroke_width = max(1.5, min(14.0, float(width)))

    def _push_undo(self) -> None:
        if self._image.isNull():
            return
        self._undo_stack.append(self._image.copy())
        if len(self._undo_stack) > 20:
            self._undo_stack.pop(0)
        self._redo_stack.clear()
        self._emit_history()

    def undo(self) -> bool:
        if not self._undo_stack:
            return False
        self._redo_stack.append(self._image.copy())
        self._image = self._undo_stack.pop()
        self._crop_rect = QRectF()
        self.crop_selection_changed.emit(False)
        self._emit_history()
        self.update()
        return True

    def redo(self) -> bool:
        if not self._redo_stack:
            return False
        self._undo_stack.append(self._image.copy())
        self._image = self._redo_stack.pop()
        self._crop_rect = QRectF()
        self.crop_selection_changed.emit(False)
        self._emit_history()
        self.update()
        return True

    def apply_crop(self) -> bool:
        if not self.has_crop_selection or self._image.isNull():
            return False
        r = self._crop_rect.toAlignedRect().intersected(self._image.rect())
        if r.width() < 8 or r.height() < 8:
            return False
        self._push_undo()
        self._image = self._image.copy(r)
        self._crop_rect = QRectF()
        self.crop_selection_changed.emit(False)
        self.update()
        return True

    def _effective_stroke_width(self) -> float:
        base = max(2.0, self._stroke_width * max(1.0, self._image.width() / 900.0))
        return base * 3.2 if self._tool == "highlight" else base

    def _effective_color(self) -> QColor:
        c = QColor(self._color)
        if self._tool == "highlight":
            c.setAlpha(96)
        return c

    def _image_display_rect(self) -> QRectF:
        if self._image.isNull() or self.width() <= 4 or self.height() <= 4:
            return QRectF()
        pad = 14.0
        avail_w = max(10.0, self.width() - pad * 2.0)
        avail_h = max(10.0, self.height() - pad * 2.0)
        iw = float(self._image.width())
        ih = float(self._image.height())
        scale = min(avail_w / iw, avail_h / ih)
        dw = iw * scale
        dh = ih * scale
        dx = (self.width() - dw) * 0.5
        dy = (self.height() - dh) * 0.5
        return QRectF(dx, dy, dw, dh)

    def _widget_to_image(self, pt: QPointF) -> QPointF:
        disp = self._image_display_rect()
        if disp.isEmpty() or self._image.isNull():
            return QPointF()
        nx = max(0.0, min(1.0, (pt.x() - disp.left()) / disp.width()))
        ny = max(0.0, min(1.0, (pt.y() - disp.top()) / disp.height()))
        return QPointF(nx * self._image.width(), ny * self._image.height())

    def mousePressEvent(self, event) -> None:
        if event.button() != Qt.MouseButton.LeftButton or self._image.isNull():
            return
        pt = self._widget_to_image(event.position())
        self._dragging = True
        self._start_pt = pt
        self._cur_pt = pt
        if self._tool in ("pen", "highlight"):
            self._pen_points = [pt]
        elif self._tool == "crop":
            self._crop_rect = QRectF(pt, pt)
        self.update()

    def mouseMoveEvent(self, event) -> None:
        if not self._dragging or self._image.isNull():
            return
        pt = self._widget_to_image(event.position())
        self._cur_pt = pt
        if self._tool in ("pen", "highlight"):
            self._pen_points.append(pt)
        elif self._tool == "crop":
            self._crop_rect = QRectF(self._start_pt, pt).normalized()
        self.update()

    def mouseReleaseEvent(self, event) -> None:
        if event.button() != Qt.MouseButton.LeftButton or not self._dragging or self._image.isNull():
            return
        self._dragging = False
        end_pt = self._widget_to_image(event.position())
        self._cur_pt = end_pt

        if self._tool == "crop":
            self._crop_rect = QRectF(self._start_pt, end_pt).normalized()
            self.crop_selection_changed.emit(self.has_crop_selection)
            self.update()
            return

        if self._tool == "blur":
            rect = QRectF(self._start_pt, end_pt).normalized()
            if rect.width() >= 4.0 and rect.height() >= 4.0:
                self._push_undo()
                self._image = _pixelate_region(self._image, rect, block_size=max(8, self._image.width() // 70))
            self.update()
            return

        if self._tool == "arrow":
            if math.hypot(end_pt.x() - self._start_pt.x(), end_pt.y() - self._start_pt.y()) < 2.0:
                self.update()
                return
        elif self._tool == "rect":
            r = QRectF(self._start_pt, end_pt).normalized()
            if r.width() < 2.0 or r.height() < 2.0:
                self.update()
                return

        self._push_undo()
        p = QPainter(self._image)
        try:
            p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            stroke_w = self._effective_stroke_width()
            col = self._effective_color()
            if self._tool in ("pen", "highlight"):
                if len(self._pen_points) >= 2:
                    path = QPainterPath(self._pen_points[0])
                    for q in self._pen_points[1:]:
                        path.lineTo(q)
                    p.setPen(
                        QPen(col, stroke_w, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
                    )
                    p.setBrush(Qt.BrushStyle.NoBrush)
                    p.drawPath(path)
                else:
                    # Punto limpio al hacer clic simple
                    p.setPen(Qt.PenStyle.NoPen)
                    p.setBrush(col)
                    r_dot = stroke_w * 0.5
                    p.drawEllipse(self._start_pt, r_dot, r_dot)
            elif self._tool == "arrow":
                _draw_arrow(p, self._start_pt, end_pt, col, stroke_w)
            elif self._tool == "rect":
                r = QRectF(self._start_pt, end_pt).normalized()
                p.setPen(
                    QPen(col, stroke_w, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
                )
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawRoundedRect(r, 4.0, 4.0)
        finally:
            p.end()
        self._pen_points.clear()
        self.update()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        try:
            p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
            p.fillRect(self.rect(), QColor("#060406"))

            disp = self._image_display_rect()
            if disp.isEmpty():
                p.setPen(QColor("#9CA3AF"))
                p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "No se pudo cargar la imagen.")
                return

            p.drawImage(disp, self._image)
            p.setPen(QPen(QColor(255, 255, 255, 28), 1.0))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRect(disp)

            sx = disp.width() / max(1.0, float(self._image.width()))
            sy = disp.height() / max(1.0, float(self._image.height()))
            preview_w = max(1.2, self._effective_stroke_width() * sx)
            col = self._effective_color()

            def _to_w(pt: QPointF) -> QPointF:
                return QPointF(disp.left() + pt.x() * sx, disp.top() + pt.y() * sy)

            if self._dragging and self._tool in ("pen", "highlight"):
                if len(self._pen_points) >= 2:
                    path = QPainterPath(_to_w(self._pen_points[0]))
                    for q in self._pen_points[1:]:
                        path.lineTo(_to_w(q))
                    p.setPen(
                        QPen(col, preview_w, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
                    )
                    p.setBrush(Qt.BrushStyle.NoBrush)
                    p.drawPath(path)
                elif self._pen_points:
                    p.setPen(Qt.PenStyle.NoPen)
                    p.setBrush(col)
                    r_dot = preview_w * 0.5
                    p.drawEllipse(_to_w(self._pen_points[0]), r_dot, r_dot)
            elif self._dragging and self._tool == "arrow":
                _draw_arrow(p, _to_w(self._start_pt), _to_w(self._cur_pt), col, preview_w)
            elif self._dragging and self._tool == "rect":
                r = QRectF(_to_w(self._start_pt), _to_w(self._cur_pt)).normalized()
                p.setPen(
                    QPen(col, preview_w, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
                )
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawRoundedRect(r, 4.0, 4.0)
            elif self._dragging and self._tool == "blur":
                r = QRectF(_to_w(self._start_pt), _to_w(self._cur_pt)).normalized()
                p.setPen(QPen(QColor(255, 255, 255, 190), 1.4, Qt.PenStyle.DashLine))
                p.setBrush(QColor(224, 82, 109, 44))
                p.drawRect(r)
            elif self._tool == "crop" and not self._crop_rect.isEmpty():
                cr = QRectF(_to_w(self._crop_rect.topLeft()), _to_w(self._crop_rect.bottomRight())).normalized()
                shade = QPainterPath()
                shade.addRect(disp)
                cut = QPainterPath()
                cut.addRect(cr)
                p.fillPath(shade.subtracted(cut), QColor(0, 0, 0, 152))
                p.setPen(QPen(QColor("#E0526D"), 1.6))
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawRect(cr)

                # Guías de esquina
                gl = min(14.0, cr.width() * 0.25, cr.height() * 0.25)
                if gl >= 4.0:
                    p.setPen(QPen(QColor("#FFFFFF"), 2.4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.SquareCap))
                    for (cx, cy, dx, dy) in (
                        (cr.left(), cr.top(), gl, gl),
                        (cr.right(), cr.top(), -gl, gl),
                        (cr.left(), cr.bottom(), gl, -gl),
                        (cr.right(), cr.bottom(), -gl, -gl),
                    ):
                        p.drawLine(QPointF(cx, cy), QPointF(cx + dx, cy))
                        p.drawLine(QPointF(cx, cy), QPointF(cx, cy + dy))

                # Badge de dimensiones reales
                aligned = self._crop_rect.toAlignedRect().intersected(self._image.rect())
                if aligned.width() >= 4 and aligned.height() >= 4:
                    txt = f"{aligned.width()} × {aligned.height()} px"
                    fm = p.fontMetrics()
                    bw = fm.horizontalAdvance(txt) + 14.0
                    bh = 22.0
                    bx = max(disp.left() + 4.0, min(cr.left(), disp.right() - bw - 4.0))
                    by = cr.top() - bh - 6.0 if cr.top() - disp.top() > bh + 10.0 else min(disp.bottom() - bh - 4.0, cr.bottom() + 6.0)
                    badge = QRectF(bx, by, bw, bh)
                    p.setPen(QPen(QColor(255, 255, 255, 42), 1.0))
                    p.setBrush(QColor(10, 6, 9, 224))
                    p.drawRoundedRect(badge, 6.0, 6.0)
                    p.setPen(QColor("#FFFFFF"))
                    p.drawText(badge, Qt.AlignmentFlag.AlignCenter, txt)
        finally:
            p.end()


class ImagePreviewDialog(QWidget):
    """Visor no modal independiente para imágenes del portapapeles (sin dlg.exec() peligroso)."""

    closed = Signal()
    edit_requested = Signal(str)
    about_to_copy = Signal()

    def __init__(self, image_path: str, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._image_path = str(image_path or "").strip()
        self._image = _load_image_safe(self._image_path)
        self.setWindowTitle(f"Ailand — {Path(self._image_path).name if self._image_path else 'Vista previa'}")
        self.setWindowFlags(Qt.WindowType.Window | Qt.WindowType.WindowStaysOnTopHint)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        icon = _load_window_icon()
        if icon is not None:
            self.setWindowIcon(icon)

        self.setStyleSheet(
            """
            QWidget {
                background-color: #060506;
                color: #F5F5F7;
                font-family: "Segoe UI Variable", "Segoe UI", sans-serif;
                font-size: 12px;
            }
            QFrame#PreviewBar {
                background-color: #0C070A;
                border-bottom: 1px solid rgba(255, 255, 255, 20);
            }
            QPushButton {
                background-color: rgba(255, 255, 255, 14);
                color: #F5F5F7;
                border: none;
                border-radius: 8px;
                padding: 5px 10px;
                font-weight: 600;
            }
            QPushButton:hover {
                background-color: rgba(255, 255, 255, 28);
            }
            QPushButton#EditBtn {
                background-color: #E0526D;
                color: #FFFFFF;
            }
            QPushButton#EditBtn:hover {
                background-color: #F0758C;
            }
            """
        )

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        bar = QFrame()
        bar.setObjectName("PreviewBar")
        bl = QHBoxLayout(bar)
        bl.setContentsMargins(12, 8, 12, 8)
        bl.setSpacing(8)

        name = Path(self._image_path).name if self._image_path else "Imagen"
        dims = f"{self._image.width()} × {self._image.height()} px" if not self._image.isNull() else ""
        title_lbl = QLabel(f"<b>{name}</b>" + (f"  <span style='color:rgba(255,255,255,140)'>{dims}</span>" if dims else ""))
        bl.addWidget(title_lbl, 1)

        btn_edit = QPushButton("Editar")
        btn_edit.setObjectName("EditBtn")
        btn_edit.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_edit.clicked.connect(self._on_edit_clicked)
        bl.addWidget(btn_edit)

        btn_copy = QPushButton("Copiar")
        btn_copy.setIcon(get_icon("copy", 13, "#FFFFFF"))
        btn_copy.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_copy.clicked.connect(self._on_copy_clicked)
        bl.addWidget(btn_copy)

        btn_folder = QPushButton("Carpeta")
        btn_folder.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_folder.clicked.connect(self._on_folder_clicked)
        bl.addWidget(btn_folder)

        btn_close = QPushButton("Cerrar")
        btn_close.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_close.clicked.connect(self.close)
        bl.addWidget(btn_close)
        root.addWidget(bar)

        self._img_lbl = QLabel()
        self._img_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._img_lbl.setStyleSheet("padding: 12px; background: #060506;")
        self._img_lbl.setMinimumSize(420, 260)
        root.addWidget(self._img_lbl, 1)

        QShortcut(QKeySequence(Qt.Key.Key_Escape), self, self.close)
        QShortcut(QKeySequence.StandardKey.Copy, self, self._on_copy_clicked)

        scr = QGuiApplication.primaryScreen()
        if scr is not None:
            ag = scr.availableGeometry()
            w = min(920, max(560, ag.width() - 220))
            h = min(640, max(400, ag.height() - 180))
            self.resize(w, h)
            self.move(ag.center().x() - w // 2, ag.center().y() - h // 2)
        else:
            self.resize(720, 480)
        self._refresh_pixmap()

    def _refresh_pixmap(self) -> None:
        if self._image.isNull():
            self._img_lbl.setText("No se pudo cargar la imagen.")
            return
        avail_w = max(120, self._img_lbl.width() - 24)
        avail_h = max(120, self._img_lbl.height() - 24)
        px = QPixmap.fromImage(self._image).scaled(
            avail_w,
            avail_h,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        self._img_lbl.setPixmap(px)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._refresh_pixmap()

    def _on_edit_clicked(self) -> None:
        path = self._image_path
        self.close()
        if path:
            self.edit_requested.emit(path)

    def _on_copy_clicked(self) -> None:
        if self._image.isNull():
            return
        self.about_to_copy.emit()
        cb = QGuiApplication.clipboard()
        if cb is not None:
            cb.setImage(self._image)

    def _on_folder_clicked(self) -> None:
        if not self._image_path or not Path(self._image_path).exists():
            return
        try:
            subprocess.Popen(["explorer.exe", f"/select,{os.path.normpath(self._image_path)}"])
        except Exception:
            pass

    def closeEvent(self, event) -> None:
        self.closed.emit()
        super().closeEvent(event)


class ScreenshotEditorDialog(QWidget):
    """Ventana ligera para anotar, difuminar, recortar y guardar capturas cerrándose al instante."""

    image_saved = Signal(str, QImage)
    image_copied = Signal(QImage)
    about_to_copy = Signal()
    send_to_shelf = Signal(str)
    closed = Signal()

    def __init__(
        self,
        image_path: str = "",
        image: Optional[QImage] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Ailand — Editor rápido de capturas")
        self.setWindowFlags(Qt.WindowType.Window | Qt.WindowType.WindowStaysOnTopHint)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        icon = _load_window_icon()
        if icon is not None:
            self.setWindowIcon(icon)

        self._source_path = str(image_path or "").strip()
        self._active_color = "#E0526D"
        self._active_stroke = 3.8

        loaded = (
            image.convertToFormat(QImage.Format.Format_ARGB32)
            if (image is not None and not image.isNull())
            else QImage()
        )
        if loaded.isNull() and self._source_path:
            loaded = _load_image_safe(self._source_path)

        self.setStyleSheet(
            """
            QWidget {
                background-color: #060406;
                color: #F5F5F7;
                font-family: "Segoe UI Variable", "Segoe UI", sans-serif;
                font-size: 12px;
            }
            QFrame#EditorBar {
                background-color: #0C070A;
                border-bottom: 1px solid rgba(255, 255, 255, 20);
            }
            QPushButton {
                background-color: rgba(255, 255, 255, 14);
                color: #F5F5F7;
                border: none;
                border-radius: 8px;
                padding: 5px 9px;
                font-weight: 600;
            }
            QPushButton:hover {
                background-color: rgba(255, 255, 255, 28);
            }
            QPushButton:disabled {
                color: rgba(255, 255, 255, 70);
                background-color: rgba(255, 255, 255, 7);
            }
            QPushButton[active="true"] {
                background-color: #E0526D;
                color: #FFFFFF;
            }
            QPushButton#SaveBtn {
                background-color: #E0526D;
                color: #FFFFFF;
            }
            QPushButton#SaveBtn:hover {
                background-color: #F0758C;
            }
            """
        )

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        bar = QFrame()
        bar.setObjectName("EditorBar")
        bl = QHBoxLayout(bar)
        bl.setContentsMargins(10, 8, 10, 8)
        bl.setSpacing(5)

        self._tool_btns: dict[str, QPushButton] = {}
        for tid, label, key_hint in _TOOL_ORDER:
            btn = QPushButton(label)
            btn.setToolTip(f"{label} ({key_hint})")
            btn.setProperty("active", tid == "pen")
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _=False, t=tid: self._select_tool(t))
            self._tool_btns[tid] = btn
            bl.addWidget(btn)

        self.btn_apply_crop = QPushButton("Aplicar recorte")
        self.btn_apply_crop.setVisible(False)
        self.btn_apply_crop.clicked.connect(self._apply_crop)
        bl.addWidget(self.btn_apply_crop)

        bl.addSpacing(4)
        self._stroke_btns: dict[str, QPushButton] = {}
        for sid, sw, tip in _STROKE_PRESETS:
            sb = QPushButton(sid)
            sb.setFixedWidth(28)
            sb.setToolTip(tip)
            sb.setProperty("active", sid == "M")
            sb.setCursor(Qt.CursorShape.PointingHandCursor)
            sb.clicked.connect(lambda _=False, k=sid, w=sw: self._select_stroke(k, w))
            self._stroke_btns[sid] = sb
            bl.addWidget(sb)

        bl.addSpacing(6)
        self._color_btns: dict[str, QPushButton] = {}
        for hex_col, tip in _PALETTE_COLORS:
            cb = QPushButton()
            cb.setObjectName("ColorDot")
            cb.setFixedSize(18, 18)
            cb.setToolTip(tip)
            cb.setCursor(Qt.CursorShape.PointingHandCursor)
            cb.clicked.connect(lambda _=False, c=hex_col: self._select_color(c))
            self._color_btns[hex_col] = cb
            bl.addWidget(cb)
        self._apply_color_dot_styles()

        bl.addStretch()

        self.btn_undo = QPushButton("Deshacer")
        self.btn_undo.setEnabled(False)
        self.btn_undo.clicked.connect(self._undo)
        bl.addWidget(self.btn_undo)

        self.btn_redo = QPushButton("Rehacer")
        self.btn_redo.setEnabled(False)
        self.btn_redo.clicked.connect(self._redo)
        bl.addWidget(self.btn_redo)

        self.btn_copy = QPushButton("Copiar")
        self.btn_copy.setIcon(get_icon("copy", 13, "#FFFFFF"))
        self.btn_copy.clicked.connect(self._copy_image)
        bl.addWidget(self.btn_copy)

        self.btn_shelf = QPushButton("Estante")
        self.btn_shelf.setIcon(get_icon("shelf", 13, "#FFFFFF"))
        self.btn_shelf.clicked.connect(self._send_to_shelf)
        bl.addWidget(self.btn_shelf)

        self.btn_paint = QPushButton("Paint")
        self.btn_paint.setToolTip("Abrir en Microsoft Paint")
        self.btn_paint.clicked.connect(self._open_in_paint)
        bl.addWidget(self.btn_paint)

        self.btn_save = QPushButton("Guardar")
        self.btn_save.setObjectName("SaveBtn")
        self.btn_save.clicked.connect(lambda: self._save_image(close_after=True))
        bl.addWidget(self.btn_save)

        root.addWidget(bar)

        self.canvas = _AnnotationCanvas(loaded, self)
        self.canvas.crop_selection_changed.connect(self.btn_apply_crop.setVisible)
        self.canvas.history_changed.connect(self._on_history_changed)
        root.addWidget(self.canvas, 1)

        self._status = QLabel(
            f" {Path(self._source_path).name if self._source_path else 'Captura'}"
            "  •  1-6 herramientas  •  Ctrl+Z/Y deshacer/rehacer  •  Ctrl+S guardar y cerrar  •  Esc cerrar"
        )
        self._status.setStyleSheet(
            "color: rgba(255,255,255,140); font-size: 11px; padding: 4px 10px; background: #0B0609;"
        )
        root.addWidget(self._status)

        QShortcut(QKeySequence.StandardKey.Undo, self, self._undo)
        QShortcut(QKeySequence.StandardKey.Redo, self, self._redo)
        QShortcut(QKeySequence("Ctrl+Shift+Z"), self, self._redo)
        QShortcut(QKeySequence.StandardKey.Copy, self, self._copy_image)
        QShortcut(QKeySequence.StandardKey.Save, self, lambda: self._save_image(close_after=True))
        QShortcut(QKeySequence(Qt.Key.Key_Return), self, self._apply_crop)
        QShortcut(QKeySequence(Qt.Key.Key_Enter), self, self._apply_crop)
        QShortcut(QKeySequence(Qt.Key.Key_Escape), self, self.close)
        for tid, _lbl, key_hint in _TOOL_ORDER:
            QShortcut(QKeySequence(key_hint), self, lambda t=tid: self._select_tool(t))

        scr = QGuiApplication.primaryScreen()
        if scr is not None:
            ag = scr.availableGeometry()
            w = min(1040, max(760, ag.width() - 140))
            h = min(680, max(460, ag.height() - 140))
            self.resize(w, h)
            self.move(ag.center().x() - w // 2, ag.center().y() - h // 2)
        else:
            self.resize(920, 580)

    def _on_history_changed(self, can_undo: bool, can_redo: bool) -> None:
        self.btn_undo.setEnabled(bool(can_undo))
        self.btn_redo.setEnabled(bool(can_redo))

    def _apply_color_dot_styles(self) -> None:
        for col, btn in self._color_btns.items():
            is_active = col.upper() == self._active_color.upper()
            border = "2px solid #FFFFFF" if is_active else "2px solid transparent"
            btn.setProperty("active", is_active)
            btn.setStyleSheet(
                f"QPushButton#ColorDot {{ background-color: {col}; border-radius: 9px; padding: 0px; border: {border}; }}"
            )

    def _select_tool(self, tool: str) -> None:
        self.canvas.set_tool(tool)
        for tid, btn in self._tool_btns.items():
            btn.setProperty("active", tid == tool)
            btn.style().unpolish(btn)
            btn.style().polish(btn)

    def _select_stroke(self, key: str, width: float) -> None:
        self._active_stroke = float(width)
        self.canvas.set_stroke_width(self._active_stroke)
        for sid, btn in self._stroke_btns.items():
            btn.setProperty("active", sid == key)
            btn.style().unpolish(btn)
            btn.style().polish(btn)

    def _select_color(self, hex_col: str) -> None:
        self._active_color = hex_col
        self.canvas.set_color(hex_col)
        self._apply_color_dot_styles()

    def _undo(self) -> None:
        self.canvas.undo()

    def _redo(self) -> None:
        self.canvas.redo()

    def _apply_crop(self) -> None:
        if self.canvas.apply_crop():
            img = self.canvas.image
            self._status.setText(f" Recorte aplicado ({img.width()} × {img.height()} px).")

    def _target_save_path(self) -> Path:
        shots_dir = get_screenshots_dir()
        if self._source_path:
            sp = Path(self._source_path)
            try:
                if sp.resolve().parent == shots_dir.resolve():
                    return sp
            except OSError:
                pass
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        out = shots_dir / f"Captura_Editada_{stamp}.png"
        idx = 1
        while out.exists():
            out = shots_dir / f"Captura_Editada_{stamp}_{idx}.png"
            idx += 1
        return out

    def _copy_image(self) -> None:
        img = self.canvas.image
        if img.isNull():
            return
        self.about_to_copy.emit()
        cb = QGuiApplication.clipboard()
        if cb is not None:
            cb.setImage(img)
        self.image_copied.emit(img)
        self._status.setText(" Copiada al portapapeles.")
        self.close()

    def _save_image(self, close_after: bool = True) -> Optional[Path]:
        if self.canvas.has_crop_selection:
            self.canvas.apply_crop()
        img = self.canvas.image
        if img.isNull():
            self._status.setText(" No hay imagen válida para guardar.")
            return None
        out = self._target_save_path()
        try:
            if img.save(str(out), "PNG"):
                self._source_path = str(out)
                self.about_to_copy.emit()
                cb = QGuiApplication.clipboard()
                if cb is not None:
                    cb.setImage(img)
                self.image_saved.emit(str(out), img)
                self._status.setText(f" Guardada y copiada: {out.name}")
                if close_after:
                    self.close()
                return out
        except Exception as exc:
            log.warning("Error guardando captura editada: %s", exc)
        self._status.setText(" No se pudo guardar la imagen.")
        return None

    def _send_to_shelf(self) -> None:
        saved = self._save_image(close_after=False)
        if saved is not None:
            self.send_to_shelf.emit(str(saved))
            self.close()

    def _open_in_paint(self) -> None:
        if self.canvas.can_undo or not self._source_path:
            target = self._save_image(close_after=False)
        else:
            target = Path(self._source_path)
        if target is None or not target.exists():
            return
        try:
            subprocess.Popen(["mspaint.exe", str(target)])
            self.close()
        except Exception as exc:
            log.warning("No se pudo abrir Paint: %s", exc)

    def closeEvent(self, event) -> None:
        self.closed.emit()
        super().closeEvent(event)
