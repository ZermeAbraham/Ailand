"""Editor rápido y ligero de capturas de pantalla en PySide6 puro (estilo Nectar Obsidian-Wine)."""

from __future__ import annotations

import logging
import math
import subprocess
from datetime import datetime
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QCursor,
    QGuiApplication,
    QImage,
    QKeySequence,
    QPainter,
    QPainterPath,
    QPen,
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

from app.config import get_screenshots_dir
from app.icons import get_icon

log = logging.getLogger("ailand.screenshot_editor")

_PALETTE_COLORS: tuple[tuple[str, str], ...] = (
    ("#E0526D", "Vino"),
    ("#EF4444", "Rojo"),
    ("#F59E0B", "Ámbar"),
    ("#22C55E", "Verde"),
    ("#FFFFFF", "Blanco"),
)


def _pixelate_region(image: QImage, rect: QRectF, block_size: int = 12) -> QImage:
    """Difumina/pixela de forma rápida e irreversible la región indicada en la imagen."""
    if image.isNull():
        return image
    out = image.convertToFormat(QImage.Format.Format_ARGB32)
    r = rect.toAlignedRect().intersected(out.rect())
    if r.isEmpty():
        return out

    bs = max(4, int(block_size))
    for by in range(r.top(), r.bottom() + 1, bs):
        bh = min(bs, r.bottom() - by + 1)
        for bx in range(r.left(), r.right() + 1, bs):
            bw = min(bs, r.right() - bx + 1)
            r_sum = g_sum = b_sum = cnt = 0
            step_y = max(1, bh // 4)
            step_x = max(1, bw // 4)
            for py in range(by, by + bh, step_y):
                for px in range(bx, bx + bw, step_x):
                    qc = out.pixelColor(px, py)
                    r_sum += qc.red()
                    g_sum += qc.green()
                    b_sum += qc.blue()
                    cnt += 1
            if cnt <= 0:
                continue
            avg = QColor(r_sum // cnt, g_sum // cnt, b_sum // cnt, 255)
            p = QPainter(out)
            p.fillRect(bx, by, bw, bh, avg)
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
    """Lienzo escalado con mapeo exacto widget <-> píxeles reales de la imagen."""

    crop_selection_changed = Signal(bool)

    def __init__(self, image: QImage, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setMouseTracking(True)
        self.setMinimumSize(460, 280)
        self._image = image.convertToFormat(QImage.Format.Format_ARGB32) if not image.isNull() else QImage()
        self._undo_stack: list[QImage] = []
        self._tool = "pen"  # "pen" | "arrow" | "rect" | "blur" | "crop"
        self._color = QColor("#E0526D")
        self._stroke_width = 3.5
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
    def has_crop_selection(self) -> bool:
        return not self._crop_rect.isEmpty() and self._crop_rect.width() >= 8.0 and self._crop_rect.height() >= 8.0

    def set_tool(self, tool: str) -> None:
        if tool in ("pen", "arrow", "rect", "blur", "crop"):
            self._tool = tool
            if tool != "crop":
                self._crop_rect = QRectF()
                self.crop_selection_changed.emit(False)
            self.update()

    def set_color(self, hex_color: str) -> None:
        c = QColor(hex_color)
        if c.isValid():
            self._color = c

    def _push_undo(self) -> None:
        if self._image.isNull():
            return
        self._undo_stack.append(self._image.copy())
        if len(self._undo_stack) > 20:
            self._undo_stack.pop(0)

    def undo(self) -> bool:
        if not self._undo_stack:
            return False
        self._image = self._undo_stack.pop()
        self._crop_rect = QRectF()
        self.crop_selection_changed.emit(False)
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

    def _image_display_rect(self) -> QRectF:
        if self._image.isNull() or self.width() <= 4 or self.height() <= 4:
            return QRectF()
        pad = 12.0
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
        if self._tool == "pen":
            self._pen_points = [pt]
        elif self._tool == "crop":
            self._crop_rect = QRectF(pt, pt)
        self.update()

    def mouseMoveEvent(self, event) -> None:
        if not self._dragging or self._image.isNull():
            return
        pt = self._widget_to_image(event.position())
        self._cur_pt = pt
        if self._tool == "pen":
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

        self._push_undo()
        p = QPainter(self._image)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        stroke_w = max(2.0, self._stroke_width * max(1.0, self._image.width() / 900.0))
        if self._tool == "pen" and len(self._pen_points) >= 2:
            path = QPainterPath(self._pen_points[0])
            for q in self._pen_points[1:]:
                path.lineTo(q)
            p.setPen(QPen(self._color, stroke_w, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawPath(path)
        elif self._tool == "arrow":
            _draw_arrow(p, self._start_pt, end_pt, self._color, stroke_w)
        elif self._tool == "rect":
            r = QRectF(self._start_pt, end_pt).normalized()
            if r.width() >= 2.0 and r.height() >= 2.0:
                p.setPen(QPen(self._color, stroke_w, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawRoundedRect(r, 4.0, 4.0)
        p.end()
        self._pen_points.clear()
        self.update()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        p.fillRect(self.rect(), QColor("#090609"))

        disp = self._image_display_rect()
        if disp.isEmpty():
            p.setPen(QColor("#9CA3AF"))
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "No se pudo cargar la imagen.")
            p.end()
            return

        p.drawImage(disp, self._image)
        p.setPen(QPen(QColor(255, 255, 255, 28), 1.0))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRect(disp)

        sx = disp.width() / max(1.0, float(self._image.width()))
        sy = disp.height() / max(1.0, float(self._image.height()))

        def _to_w(pt: QPointF) -> QPointF:
            return QPointF(disp.left() + pt.x() * sx, disp.top() + pt.y() * sy)

        if self._dragging and self._tool == "pen" and len(self._pen_points) >= 2:
            path = QPainterPath(_to_w(self._pen_points[0]))
            for q in self._pen_points[1:]:
                path.lineTo(_to_w(q))
            p.setPen(QPen(self._color, 3.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            p.drawPath(path)
        elif self._dragging and self._tool == "arrow":
            _draw_arrow(p, _to_w(self._start_pt), _to_w(self._cur_pt), self._color, 3.0)
        elif self._dragging and self._tool == "rect":
            r = QRectF(_to_w(self._start_pt), _to_w(self._cur_pt)).normalized()
            p.setPen(QPen(self._color, 2.8))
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
            p.fillPath(shade.subtracted(cut), QColor(0, 0, 0, 145))
            p.setPen(QPen(QColor("#E0526D"), 1.8))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRect(cr)

        p.end()


class ScreenshotEditorDialog(QWidget):
    """Ventana ligera para anotar, difuminar, recortar y compartir capturas al instante."""

    image_saved = Signal(str, QImage)
    image_copied = Signal(QImage)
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
        self._source_path = str(image_path or "").strip()

        loaded = image.copy() if (image is not None and not image.isNull()) else QImage()
        if loaded.isNull() and self._source_path:
            loaded = QImage(self._source_path)

        self.setStyleSheet(
            """
            QWidget {
                background-color: #0D090C;
                color: #F5F5F7;
                font-family: "Segoe UI Variable", "Segoe UI", sans-serif;
                font-size: 12px;
            }
            QFrame#EditorBar {
                background-color: #161015;
                border-bottom: 1px solid rgba(255, 255, 255, 24);
            }
            QPushButton {
                background-color: rgba(255, 255, 255, 16);
                color: #F5F5F7;
                border: none;
                border-radius: 8px;
                padding: 5px 10px;
                font-weight: 600;
            }
            QPushButton:hover {
                background-color: rgba(255, 255, 255, 30);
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
            QPushButton#ColorDot {
                border-radius: 8px;
                padding: 0px;
                border: 2px solid transparent;
            }
            QPushButton#ColorDot[active="true"] {
                border: 2px solid #FFFFFF;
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
        bl.setSpacing(6)

        self._tool_btns: dict[str, QPushButton] = {}
        for tid, label in (
            ("pen", "Lápiz"),
            ("arrow", "Flecha"),
            ("rect", "Rect."),
            ("blur", "Difuminar"),
            ("crop", "Recortar"),
        ):
            btn = QPushButton(label)
            btn.setProperty("active", tid == "pen")
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _=False, t=tid: self._select_tool(t))
            self._tool_btns[tid] = btn
            bl.addWidget(btn)

        self.btn_apply_crop = QPushButton("Aplicar recorte")
        self.btn_apply_crop.setVisible(False)
        self.btn_apply_crop.clicked.connect(self._apply_crop)
        bl.addWidget(self.btn_apply_crop)

        bl.addSpacing(8)
        self._color_btns: dict[str, QPushButton] = {}
        for hex_col, tip in _PALETTE_COLORS:
            cb = QPushButton()
            cb.setObjectName("ColorDot")
            cb.setFixedSize(16, 16)
            cb.setToolTip(tip)
            cb.setCursor(Qt.CursorShape.PointingHandCursor)
            cb.setProperty("active", hex_col == "#E0526D")
            cb.setStyleSheet(f"QPushButton#ColorDot {{ background-color: {hex_col}; border-radius: 8px; }}")
            cb.clicked.connect(lambda _=False, c=hex_col: self._select_color(c))
            self._color_btns[hex_col] = cb
            bl.addWidget(cb)

        bl.addStretch()

        self.btn_undo = QPushButton("Deshacer")
        self.btn_undo.clicked.connect(self._undo)
        bl.addWidget(self.btn_undo)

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
        self.btn_save.clicked.connect(self._save_image)
        bl.addWidget(self.btn_save)

        root.addWidget(bar)

        self.canvas = _AnnotationCanvas(loaded, self)
        self.canvas.crop_selection_changed.connect(self.btn_apply_crop.setVisible)
        root.addWidget(self.canvas, 1)

        self._status = QLabel(
            f" {Path(self._source_path).name if self._source_path else 'Captura'}  •  Ctrl+Z deshacer  •  Ctrl+C copiar  •  Ctrl+S guardar  •  Esc cerrar"
        )
        self._status.setStyleSheet("color: rgba(255,255,255,140); font-size: 11px; padding: 4px 10px; background: #120C11;")
        root.addWidget(self._status)

        QShortcut(QKeySequence.StandardKey.Undo, self, self._undo)
        QShortcut(QKeySequence.StandardKey.Copy, self, self._copy_image)
        QShortcut(QKeySequence.StandardKey.Save, self, self._save_image)
        QShortcut(QKeySequence(Qt.Key.Key_Return), self, self._apply_crop)
        QShortcut(QKeySequence(Qt.Key.Key_Escape), self, self.close)

        scr = QGuiApplication.primaryScreen()
        if scr is not None:
            ag = scr.availableGeometry()
            w = min(980, max(680, ag.width() - 160))
            h = min(660, max(440, ag.height() - 140))
            self.resize(w, h)
            self.move(ag.center().x() - w // 2, ag.center().y() - h // 2)
        else:
            self.resize(860, 560)

    def _select_tool(self, tool: str) -> None:
        self.canvas.set_tool(tool)
        for tid, btn in self._tool_btns.items():
            btn.setProperty("active", tid == tool)
            btn.style().unpolish(btn)
            btn.style().polish(btn)

    def _select_color(self, hex_col: str) -> None:
        self.canvas.set_color(hex_col)
        for col, btn in self._color_btns.items():
            btn.setProperty("active", col == hex_col)
            btn.style().unpolish(btn)
            btn.style().polish(btn)

    def _undo(self) -> None:
        self.canvas.undo()

    def _apply_crop(self) -> None:
        if self.canvas.apply_crop():
            self._status.setText(" Recorte aplicado.")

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
        cb = QGuiApplication.clipboard()
        if cb is not None:
            cb.setImage(img)
        self.image_copied.emit(img)
        self._status.setText(" Copiada al portapapeles.")

    def _save_image(self) -> Optional[Path]:
        img = self.canvas.image
        if img.isNull():
            return None
        out = self._target_save_path()
        try:
            if img.save(str(out), "PNG"):
                self._source_path = str(out)
                cb = QGuiApplication.clipboard()
                if cb is not None:
                    cb.setImage(img)
                self.image_saved.emit(str(out), img)
                self._status.setText(f" Guardada y copiada: {out.name}")
                return out
        except Exception as exc:
            log.warning("Error guardando captura editada: %s", exc)
        self._status.setText(" No se pudo guardar la imagen.")
        return None

    def _send_to_shelf(self) -> None:
        saved = self._save_image()
        if saved is not None:
            self.send_to_shelf.emit(str(saved))

    def _open_in_paint(self) -> None:
        target = self._save_image() if self.canvas.can_undo or not self._source_path else Path(self._source_path)
        if target is None or not target.exists():
            return
        try:
            subprocess.Popen(["mspaint.exe", str(target)])
        except Exception as exc:
            log.warning("No se pudo abrir Paint: %s", exc)

    def closeEvent(self, event) -> None:
        self.closed.emit()
        super().closeEvent(event)
