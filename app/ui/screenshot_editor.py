"""Editor rápido y visor no modal de capturas de pantalla en PySide6 puro (vectorial + ThemeSpec)."""

from __future__ import annotations

import logging
import math
import os
import subprocess
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QCursor,
    QFont,
    QGuiApplication,
    QIcon,
    QImage,
    QImageReader,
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
    QLineEdit,
    QMenu,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from app.config import get_screenshots_dir, resource_path
from app.icons import get_icon
from app.themes import ThemeSpec, get_theme, parse_css_color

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
    ("step", "Pasos", "7"),
    ("text", "Texto", "8"),
)

_STROKE_PRESETS: tuple[tuple[str, float, str], ...] = (
    ("S", 2.2, "Trazo fino"),
    ("M", 3.8, "Trazo medio"),
    ("L", 6.2, "Trazo grueso"),
)

_MAX_VECTOR_UNDO = 60
_MAX_SNAPSHOT_UNDO = 5


@dataclass
class _StrokeCmd:
    points: list[QPointF]
    color: QColor
    width: float


@dataclass
class _ArrowCmd:
    start: QPointF
    end: QPointF
    color: QColor
    width: float


@dataclass
class _RectCmd:
    rect: QRectF
    color: QColor
    width: float


@dataclass
class _BlurCmd:
    rect: QRectF
    block_size: int


@dataclass
class _CropCmd:
    rect: QRectF


@dataclass
class _StepCmd:
    center: QPointF
    number: int
    color: QColor
    radius: float


@dataclass
class _TextCmd:
    pos: QPointF
    text: str
    color: QColor
    font_size: float


@dataclass
class _SnapshotCmd:
    """Respaldo para llamadas directas a _push_undo() heredadas."""

    before: QImage
    after: Optional[QImage] = None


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


def _draw_step_badge(p: QPainter, center: QPointF, number: int, color: QColor, radius: float) -> None:
    r = max(8.0, float(radius))
    p.setPen(QPen(QColor("#FFFFFF"), max(1.5, r * 0.14)))
    p.setBrush(color)
    p.drawEllipse(center, r, r)

    luma = (0.299 * color.red() + 0.587 * color.green() + 0.114 * color.blue()) / 255.0
    txt_col = QColor("#111318") if luma > 0.62 else QColor("#FFFFFF")
    font = QFont("Segoe UI")
    font.setPixelSize(max(9, int(round(r * 1.15))))
    font.setBold(True)
    p.setFont(font)
    p.setPen(txt_col)
    p.drawText(QRectF(center.x() - r, center.y() - r, r * 2.0, r * 2.0), Qt.AlignmentFlag.AlignCenter, str(number))


def _draw_text_annotation(p: QPainter, pos: QPointF, text: str, color: QColor, font_size: float) -> None:
    clean = str(text or "").strip()
    if not clean:
        return
    font = QFont("Segoe UI")
    font.setPixelSize(max(12, int(round(font_size))))
    font.setBold(True)
    p.setFont(font)
    fm = p.fontMetrics()
    pad_x = max(6.0, font_size * 0.35)
    pad_y = max(3.0, font_size * 0.18)
    tw = fm.horizontalAdvance(clean)
    th = fm.height()
    box = QRectF(pos.x(), pos.y(), tw + pad_x * 2.0, th + pad_y * 2.0)

    luma = (0.299 * color.red() + 0.587 * color.green() + 0.114 * color.blue()) / 255.0
    bg = QColor(12, 10, 14, 195) if luma >= 0.45 else QColor(255, 255, 255, 210)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(bg)
    p.drawRoundedRect(box, max(4.0, font_size * 0.28), max(4.0, font_size * 0.28))
    p.setPen(color)
    p.drawText(box, Qt.AlignmentFlag.AlignCenter, clean)


def _snap_arrow_end(start: QPointF, end: QPointF, shift_held: bool) -> QPointF:
    if not shift_held:
        return end
    dx = end.x() - start.x()
    dy = end.y() - start.y()
    dist = math.hypot(dx, dy)
    if dist < 1.0:
        return end
    angle = math.atan2(dy, dx)
    step = math.pi / 4.0
    snapped = round(angle / step) * step
    return QPointF(start.x() + math.cos(snapped) * dist, start.y() + math.sin(snapped) * dist)


def _snap_rect_square(start: QPointF, end: QPointF, shift_held: bool) -> QRectF:
    if not shift_held:
        return QRectF(start, end).normalized()
    dx = end.x() - start.x()
    dy = end.y() - start.y()
    side = max(abs(dx), abs(dy))
    sx = 1.0 if dx >= 0 else -1.0
    sy = 1.0 if dy >= 0 else -1.0
    return QRectF(start, QPointF(start.x() + sx * side, start.y() + sy * side)).normalized()


def _apply_command_to_image(image: QImage, cmd: object) -> QImage:
    if image.isNull():
        return image
    if isinstance(cmd, _BlurCmd):
        return _pixelate_region(image, cmd.rect, block_size=cmd.block_size)
    if isinstance(cmd, _CropCmd):
        r = cmd.rect.toAlignedRect().intersected(image.rect())
        return image.copy(r) if (r.width() >= 8 and r.height() >= 8) else image

    p = QPainter(image)
    try:
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        if isinstance(cmd, _StrokeCmd):
            if len(cmd.points) >= 2:
                path = QPainterPath(cmd.points[0])
                for q in cmd.points[1:]:
                    path.lineTo(q)
                p.setPen(
                    QPen(cmd.color, cmd.width, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
                )
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawPath(path)
            elif cmd.points:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(cmd.color)
                r_dot = cmd.width * 0.5
                p.drawEllipse(cmd.points[0], r_dot, r_dot)
        elif isinstance(cmd, _ArrowCmd):
            _draw_arrow(p, cmd.start, cmd.end, cmd.color, cmd.width)
        elif isinstance(cmd, _RectCmd):
            p.setPen(
                QPen(cmd.color, cmd.width, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
            )
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(cmd.rect, 4.0, 4.0)
        elif isinstance(cmd, _StepCmd):
            _draw_step_badge(p, cmd.center, cmd.number, cmd.color, cmd.radius)
        elif isinstance(cmd, _TextCmd):
            _draw_text_annotation(p, cmd.pos, cmd.text, cmd.color, cmd.font_size)
    finally:
        p.end()
    return image


def _relative_luma(c: QColor) -> float:
    return (0.299 * c.red() + 0.587 * c.green() + 0.114 * c.blue()) / 255.0


def _blend_over(fg: QColor, bg: QColor) -> QColor:
    a = max(0.0, min(1.0, fg.alpha() / 255.0))
    r = int(round(fg.red() * a + bg.red() * (1.0 - a)))
    g = int(round(fg.green() * a + bg.green() * (1.0 - a)))
    b = int(round(fg.blue() * a + bg.blue() * (1.0 - a)))
    return QColor(r, g, b, 255)


def _resolve_editor_palette(theme: ThemeSpec) -> dict[str, str]:
    """Resuelve colores 100% opacos y con contraste verificado para temas translúcidos, oscuros y claros."""
    if theme.is_dark:
        raw_win = parse_css_color(theme.window_bg, "#0E0B10")
        win_q = QColor(raw_win.red(), raw_win.green(), raw_win.blue(), 255)
        if _relative_luma(win_q) > 0.25:
            win_q = QColor("#0E0B10")
        raw_surf = parse_css_color(theme.surface_bg, "#18131B")
        bar_q = _blend_over(raw_surf, win_q)
        if _relative_luma(bar_q) > 0.25:
            bar_q = QColor("#18131B")
        text_q = parse_css_color(theme.text_primary, "#F5F5F7")
        text_q.setAlpha(255)
        if _relative_luma(text_q) < 0.72:
            text_q = QColor("#F5F5F7")
        muted_col = "#B5B9C4"
        btn_bg = "#2A242D"
        btn_hover = "#3B3240"
        btn_dis_bg = "#1D1820"
        btn_dis_fg = "#6D6773"
        border_col = "rgba(255, 255, 255, 28)"
    else:
        raw_win = parse_css_color(theme.window_bg, "#F3F5F9")
        win_q = QColor(raw_win.red(), raw_win.green(), raw_win.blue(), 255)
        if _relative_luma(win_q) < 0.78:
            win_q = QColor("#F3F5F9")
        raw_surf = parse_css_color(theme.surface_bg, "#FFFFFF")
        bar_q = _blend_over(raw_surf, win_q)
        if _relative_luma(bar_q) < 0.85:
            bar_q = QColor("#FFFFFF")
        text_q = parse_css_color(theme.text_primary, "#141821")
        text_q.setAlpha(255)
        if _relative_luma(text_q) > 0.30:
            text_q = QColor("#141821")
        muted_col = "#4B5563"
        btn_bg = "#E5E7EB"
        btn_hover = "#D1D5DB"
        btn_dis_bg = "#F1F3F5"
        btn_dis_fg = "#9CA3AF"
        border_col = "rgba(17, 24, 39, 24)"

    acc_q = parse_css_color(theme.accent or "#E0526D", "#E0526D")
    acc_q.setAlpha(255)
    on_accent = "#111318" if _relative_luma(acc_q) > 0.62 else "#FFFFFF"
    return {
        "win_bg": win_q.name(),
        "bar_bg": bar_q.name(),
        "text_col": text_q.name(),
        "muted_col": muted_col,
        "btn_bg": btn_bg,
        "btn_hover": btn_hover,
        "btn_dis_bg": btn_dis_bg,
        "btn_dis_fg": btn_dis_fg,
        "border_col": border_col,
        "accent": acc_q.name(),
        "accent_hover": acc_q.lighter(115).name(),
        "on_accent": on_accent,
    }


def _build_editor_qss(theme: ThemeSpec, bar_obj: str, primary_obj: str) -> str:
    pal = _resolve_editor_palette(theme)
    return f"""
        QWidget {{
            background-color: {pal['win_bg']};
            color: {pal['text_col']};
            font-family: "Segoe UI Variable", "Segoe UI", sans-serif;
            font-size: 12px;
        }}
        QFrame#{bar_obj} {{
            background-color: {pal['bar_bg']};
            border-bottom: 1px solid {pal['border_col']};
        }}
        QLabel {{
            background-color: transparent;
            color: {pal['text_col']};
        }}
        QLabel#EditorStatus {{
            color: {pal['muted_col']};
            background-color: {pal['bar_bg']};
            border-top: 1px solid {pal['border_col']};
            font-size: 11px;
            padding: 4px 10px;
        }}
        QPushButton {{
            background-color: {pal['btn_bg']};
            color: {pal['text_col']};
            border: 1px solid {pal['border_col']};
            border-radius: 8px;
            padding: 5px 9px;
            font-weight: 600;
        }}
        QPushButton:hover {{
            background-color: {pal['btn_hover']};
        }}
        QPushButton:disabled {{
            color: {pal['btn_dis_fg']};
            background-color: {pal['btn_dis_bg']};
        }}
        QPushButton[active="true"] {{
            background-color: {pal['accent']};
            color: {pal['on_accent']};
            border: 1px solid {pal['accent']};
        }}
        QPushButton#{primary_obj} {{
            background-color: {pal['accent']};
            color: {pal['on_accent']};
            border: 1px solid {pal['accent']};
        }}
        QPushButton#{primary_obj}:hover {{
            background-color: {pal['accent_hover']};
        }}
    """


class _SmoothImageView(QWidget):
    """Dibuja una QImage escalada suavemente en paintEvent sin recrear QPixmap por píxel."""

    def __init__(self, image: QImage, bg_color: QColor, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._image = image
        self._bg_color = bg_color
        self.setMinimumSize(420, 260)

    def set_theme_bg(self, bg_color: QColor) -> None:
        self._bg_color = bg_color
        self.update()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        try:
            p.fillRect(self.rect(), self._bg_color)
            if self._image.isNull():
                p.setPen(QColor("#9CA3AF"))
                p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "No se pudo cargar la imagen.")
                return
            pad = 12.0
            avail_w = max(10.0, self.width() - pad * 2.0)
            avail_h = max(10.0, self.height() - pad * 2.0)
            iw = float(self._image.width())
            ih = float(self._image.height())
            scale = min(avail_w / iw, avail_h / ih)
            dw = iw * scale
            dh = ih * scale
            target = QRectF((self.width() - dw) * 0.5, (self.height() - dh) * 0.5, dw, dh)
            p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
            p.drawImage(target, self._image)
        finally:
            p.end()


class PinnedScreenshotWindow(QWidget):
    """Sticky Screenshot flotante topmost, arrastrable, redimensionable y con opacidad por Ctrl+Rueda."""

    closed = Signal(object)
    about_to_copy = Signal()
    edit_requested = Signal(QImage)
    extract_text_requested = Signal(QImage)

    def __init__(
        self,
        image: QImage,
        theme: Optional[ThemeSpec] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._theme = theme or get_theme("oled_obsidian")
        self._image = image.convertToFormat(QImage.Format.Format_ARGB32) if not image.isNull() else QImage()
        self._aspect = (
            float(self._image.width()) / max(1.0, float(self._image.height()))
            if not self._image.isNull()
            else 1.5
        )
        self._opacity = 1.0
        self._hovered = False
        self._dragging = False
        self._resizing = False
        self._drag_offset = QPointF()
        self._resize_start_size = (0, 0)
        self._resize_start_pos = QPointF()

        self.setWindowTitle("Ailand — Pin")
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        self.setMouseTracking(True)

        scr = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
        if scr is not None:
            ag = scr.availableGeometry()
            max_w = int(ag.width() * 0.70)
            max_h = int(ag.height() * 0.70)
            iw = max(120, self._image.width() if not self._image.isNull() else 280)
            ih = max(90, self._image.height() if not self._image.isNull() else 180)
            scale = min(1.0, max_w / float(iw), max_h / float(ih))
            w = max(120, int(round(iw * scale)))
            h = max(90, int(round(ih * scale)))
            self.resize(w, h)
            self.move(ag.center().x() - w // 2, ag.center().y() - h // 2)
        else:
            self.resize(320, 220)

        QShortcut(QKeySequence(Qt.Key.Key_Escape), self, self.close)
        QShortcut(QKeySequence.StandardKey.Copy, self, self._copy_image)

    def _close_btn_rect(self) -> QRectF:
        return QRectF(self.width() - 28.0, 6.0, 22.0, 22.0)

    def _in_resize_corner(self, pt: QPointF) -> bool:
        return pt.x() >= self.width() - 18.0 and pt.y() >= self.height() - 18.0

    def _set_opacity_clamped(self, val: float) -> None:
        self._opacity = max(0.25, min(1.0, float(val)))
        self.setWindowOpacity(self._opacity)
        self.update()

    def _scale_by(self, factor: float) -> None:
        scr = QGuiApplication.screenAt(self.frameGeometry().center()) or QGuiApplication.primaryScreen()
        max_w = int(scr.availableGeometry().width() * 0.85) if scr is not None else 1600
        max_h = int(scr.availableGeometry().height() * 0.85) if scr is not None else 1000
        new_w = max(120, min(max_w, int(round(self.width() * factor))))
        new_h = max(90, min(max_h, int(round(new_w / max(0.1, self._aspect)))))
        if new_h > max_h:
            new_h = max_h
            new_w = max(120, int(round(new_h * self._aspect)))
        center = self.geometry().center()
        self.resize(new_w, new_h)
        self.move(center.x() - new_w // 2, center.y() - new_h // 2)
        self.update()

    def _copy_image(self) -> None:
        if self._image.isNull():
            return
        self.about_to_copy.emit()
        cb = QGuiApplication.clipboard()
        if cb is not None:
            cb.setImage(self._image)

    def enterEvent(self, event) -> None:
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._hovered = False
        if not self._dragging and not self._resizing:
            self.unsetCursor()
        self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.MiddleButton:
            self.close()
            return
        if event.button() == Qt.MouseButton.LeftButton:
            pt = event.position()
            if self._hovered and self._close_btn_rect().contains(pt):
                self.close()
                return
            if self._in_resize_corner(pt):
                self._resizing = True
                self._resize_start_size = (self.width(), self.height())
                self._resize_start_pos = event.globalPosition()
                return
            self._dragging = True
            self._drag_offset = event.globalPosition() - QPointF(self.pos())

    def mouseMoveEvent(self, event) -> None:
        if self._resizing:
            delta = event.globalPosition() - self._resize_start_pos
            target_w = max(120, int(round(self._resize_start_size[0] + delta.x())))
            target_h = max(90, int(round(target_w / max(0.1, self._aspect))))
            self.resize(target_w, target_h)
            return
        if self._dragging:
            new_pos = event.globalPosition() - self._drag_offset
            self.move(int(new_pos.x()), int(new_pos.y()))
            return
        if self._in_resize_corner(event.position()):
            self.setCursor(QCursor(Qt.CursorShape.SizeFDiagCursor))
        else:
            self.setCursor(QCursor(Qt.CursorShape.OpenHandCursor))

    def mouseReleaseEvent(self, _event) -> None:
        self._dragging = False
        self._resizing = False

    def mouseDoubleClickEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._copy_image()
            event.accept()

    def wheelEvent(self, event) -> None:
        dy = event.angleDelta().y()
        if dy == 0:
            return
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            step = 0.08 if dy > 0 else -0.08
            self._set_opacity_clamped(self._opacity + step)
        else:
            self._scale_by(1.10 if dy > 0 else (1.0 / 1.10))
        event.accept()

    def contextMenuEvent(self, event) -> None:
        menu = QMenu(self)
        act_copy = menu.addAction("Copiar imagen")
        act_edit = menu.addAction("Editar")
        act_ocr = menu.addAction("Extraer texto (OCR)")
        act_op = menu.addAction("Opacidad 100%")
        menu.addSeparator()
        act_close = menu.addAction("Cerrar pin")
        chosen = menu.exec(event.globalPos())
        if chosen is act_copy:
            self._copy_image()
        elif chosen is act_edit:
            self.edit_requested.emit(self._image.copy())
        elif chosen is act_ocr:
            self.extract_text_requested.emit(self._image.copy())
        elif chosen is act_op:
            self._set_opacity_clamped(1.0)
        elif chosen is act_close:
            self.close()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        try:
            p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
            p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            p.fillRect(self.rect(), QColor("#000000"))
            if not self._image.isNull():
                p.drawImage(QRectF(self.rect()), self._image)
            border_col = (
                QColor(self._theme.accent or "#E0526D")
                if self._hovered
                else QColor(255, 255, 255, 85)
            )
            p.setPen(QPen(border_col, 2.0))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRect(QRectF(self.rect()).adjusted(0.75, 0.75, -0.75, -0.75))

            if self._hovered:
                cbr = self._close_btn_rect()
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor(12, 10, 14, 215))
                p.drawEllipse(cbr)
                p.setPen(QColor("#FFFFFF"))
                font = QFont("Segoe UI")
                font.setPixelSize(13)
                font.setBold(True)
                p.setFont(font)
                p.drawText(cbr, Qt.AlignmentFlag.AlignCenter, "×")

                pct_txt = f"{int(round(self._opacity * 100))}%"
                badge = QRectF(6.0, 6.0, 42.0, 20.0)
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor(12, 10, 14, 200))
                p.drawRoundedRect(badge, 6.0, 6.0)
                f_sm = QFont("Segoe UI")
                f_sm.setPixelSize(10)
                f_sm.setBold(True)
                p.setFont(f_sm)
                p.setPen(QColor("#FFFFFF"))
                p.drawText(badge, Qt.AlignmentFlag.AlignCenter, pct_txt)

                # Guía esquina redimensionar
                w, h = float(self.width()), float(self.height())
                p.setPen(QPen(QColor(255, 255, 255, 190), 1.6))
                p.drawLine(QPointF(w - 11, h - 4), QPointF(w - 4, h - 11))
                p.drawLine(QPointF(w - 7, h - 4), QPointF(w - 4, h - 7))
        finally:
            p.end()

    def closeEvent(self, event) -> None:
        self.closed.emit(self)
        super().closeEvent(event)


class _AnnotationCanvas(QWidget):
    """Lienzo vectorial ligero con mapeo exacto widget <-> píxeles reales, zoom/pan, undo/redo, Shift, pasos y texto."""

    crop_selection_changed = Signal(bool)
    history_changed = Signal(bool, bool)  # can_undo, can_redo
    text_input_active_changed = Signal(bool)
    zoom_changed = Signal(float)

    def __init__(
        self,
        image: QImage,
        bg_color: Optional[QColor] = None,
        accent_color: Optional[QColor] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.setMouseTracking(True)
        self.setMinimumSize(460, 280)
        self._base_image = image.convertToFormat(QImage.Format.Format_ARGB32) if not image.isNull() else QImage()
        self._image = self._base_image.copy() if not self._base_image.isNull() else QImage()
        self._bg_color = bg_color if (bg_color and bg_color.isValid()) else QColor("#060406")
        self._accent = accent_color if (accent_color and accent_color.isValid()) else QColor("#E0526D")
        self._undo_stack: list[object] = []
        self._redo_stack: list[object] = []
        self._tool = "pen"  # "pen" | "highlight" | "arrow" | "rect" | "blur" | "crop" | "step" | "text"
        self._color = QColor("#E0526D")
        self._stroke_width = 3.8
        self._dragging = False
        self._shift_held = False
        self._start_pt = QPointF()
        self._cur_pt = QPointF()
        self._pen_points: list[QPointF] = []
        self._crop_rect = QRectF()
        self._text_edit: Optional[QLineEdit] = None
        self._text_img_pos = QPointF()
        self._zoom: float = 1.0
        self._pan = QPointF(0.0, 0.0)
        self._panning = False
        self._pan_last_pos = QPointF()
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

    def _next_step_number(self) -> int:
        return 1 + sum(1 for c in self._undo_stack if isinstance(c, _StepCmd))

    def _cancel_text_input(self) -> None:
        ed = self._text_edit
        if ed is None:
            return
        self._text_edit = None
        ed.hide()
        ed.deleteLater()
        self.text_input_active_changed.emit(False)

    def _commit_text_input(self) -> None:
        ed = self._text_edit
        if ed is None:
            return
        text = ed.text().strip()
        pos = QPointF(self._text_img_pos)
        self._cancel_text_input()
        if not text or self._image.isNull():
            return
        font_sz = max(14.0, self._effective_stroke_width() * 4.2)
        cmd = _TextCmd(pos=pos, text=text, color=QColor(self._color), font_size=font_sz)
        self._commit_command(cmd)

    def _open_text_input(self, img_pt: QPointF, widget_pt: QPointF) -> None:
        self._cancel_text_input()
        ed = QLineEdit(self)
        ed.setPlaceholderText("Escribe y Enter...")
        ed.setFixedWidth(210)
        ed.setStyleSheet(
            f"QLineEdit {{ background: rgba(12,10,14,230); color: {self._color.name()}; "
            f"border: 1px solid {self._accent.name()}; border-radius: 6px; padding: 3px 6px; font-weight: 600; }}"
        )
        wx = max(8, min(int(widget_pt.x()), max(8, self.width() - 220)))
        wy = max(8, min(int(widget_pt.y()), max(8, self.height() - 32)))
        ed.move(wx, wy)
        self._text_img_pos = img_pt
        self._text_edit = ed

        orig_key = ed.keyPressEvent

        def _on_key(ev) -> None:
            if ev.key() == Qt.Key.Key_Escape:
                ev.accept()
                self._cancel_text_input()
                return
            orig_key(ev)

        ed.keyPressEvent = _on_key
        ed.returnPressed.connect(self._commit_text_input)
        self.text_input_active_changed.emit(True)
        ed.show()
        ed.setFocus(Qt.FocusReason.MouseFocusReason)

    def set_tool(self, tool: str) -> None:
        if tool in ("pen", "highlight", "arrow", "rect", "blur", "crop", "step", "text"):
            if tool != "text":
                self._cancel_text_input()
            self._tool = tool
            if tool != "crop":
                self._crop_rect = QRectF()
                self.crop_selection_changed.emit(False)
            self.setCursor(QCursor(Qt.CursorShape.IBeamCursor if tool == "text" else Qt.CursorShape.CrossCursor))
            self.update()

    def set_color(self, hex_color: str) -> None:
        c = QColor(hex_color)
        if c.isValid():
            self._color = c

    def set_stroke_width(self, width: float) -> None:
        self._stroke_width = max(1.5, min(14.0, float(width)))

    def _trim_undo_stack(self) -> None:
        # Limitar snapshots heredados para acotar RAM y comandos vectoriales a 60
        snaps = [i for i, c in enumerate(self._undo_stack) if isinstance(c, _SnapshotCmd)]
        while len(snaps) > _MAX_SNAPSHOT_UNDO:
            drop_idx = snaps.pop(0)
            dropped = self._undo_stack.pop(drop_idx)
            if isinstance(dropped, _SnapshotCmd) and dropped.after is not None:
                self._base_image = dropped.after.copy()
            snaps = [i for i, c in enumerate(self._undo_stack) if isinstance(c, _SnapshotCmd)]

        while len(self._undo_stack) > _MAX_VECTOR_UNDO:
            oldest = self._undo_stack.pop(0)
            if isinstance(oldest, _SnapshotCmd):
                if oldest.after is not None:
                    self._base_image = oldest.after.copy()
            else:
                self._base_image = _apply_command_to_image(self._base_image, oldest)

    def _commit_command(self, cmd: object) -> None:
        if self._image.isNull():
            return
        self._image = _apply_command_to_image(self._image, cmd)
        self._undo_stack.append(cmd)
        self._redo_stack.clear()
        self._trim_undo_stack()
        self._emit_history()
        self.update()

    def _push_undo(self) -> None:
        """Compatibilidad heredada: guarda snapshot únicamente si se muta _image fuera de comandos."""
        if self._image.isNull():
            return
        self._undo_stack.append(_SnapshotCmd(before=self._image.copy()))
        self._redo_stack.clear()
        self._trim_undo_stack()
        self._emit_history()

    def _recompose_from_history(self) -> None:
        if self._base_image.isNull():
            self._image = QImage()
            return
        start_idx = 0
        img = self._base_image.copy()
        for i in range(len(self._undo_stack) - 1, -1, -1):
            c = self._undo_stack[i]
            if isinstance(c, _SnapshotCmd) and c.after is not None:
                img = c.after.copy()
                start_idx = i + 1
                break
        for c in self._undo_stack[start_idx:]:
            if isinstance(c, _SnapshotCmd):
                if c.after is not None:
                    img = c.after.copy()
                continue
            img = _apply_command_to_image(img, c)
        self._image = img

    def undo(self) -> bool:
        self._cancel_text_input()
        if not self._undo_stack:
            return False
        cmd = self._undo_stack.pop()
        if isinstance(cmd, _SnapshotCmd):
            if cmd.after is None:
                cmd.after = self._image.copy()
            self._image = cmd.before.copy()
            self._redo_stack.append(cmd)
        else:
            self._redo_stack.append(cmd)
            self._recompose_from_history()
        self._crop_rect = QRectF()
        self.crop_selection_changed.emit(False)
        self._emit_history()
        self.update()
        return True

    def redo(self) -> bool:
        self._cancel_text_input()
        if not self._redo_stack:
            return False
        cmd = self._redo_stack.pop()
        if isinstance(cmd, _SnapshotCmd) and cmd.after is not None:
            self._image = cmd.after.copy()
            self._undo_stack.append(cmd)
        else:
            self._image = _apply_command_to_image(self._image, cmd)
            self._undo_stack.append(cmd)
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
        self._crop_rect = QRectF()
        self.crop_selection_changed.emit(False)
        self._commit_command(_CropCmd(rect=QRectF(r)))
        self.reset_zoom()
        return True

    def cropped_selection_image(self) -> Optional[QImage]:
        """Devuelve un recorte temporal de la selección actual sin modificar el lienzo."""
        if not self.has_crop_selection or self._image.isNull():
            return None
        r = self._crop_rect.toAlignedRect().intersected(self._image.rect())
        if r.width() < 8 or r.height() < 8:
            return None
        return self._image.copy(r)

    def _base_image_display_rect(self) -> QRectF:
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
        return QRectF((self.width() - dw) * 0.5, (self.height() - dh) * 0.5, dw, dh)

    def _clamp_pan(self, pan: QPointF, base_rect: QRectF, zoom: float) -> QPointF:
        if zoom <= 1.001 or base_rect.isEmpty():
            return QPointF(0.0, 0.0)
        max_dx = max(0.0, (base_rect.width() * zoom - self.width()) * 0.5 + 48.0)
        max_dy = max(0.0, (base_rect.height() * zoom - self.height()) * 0.5 + 48.0)
        return QPointF(max(-max_dx, min(max_dx, pan.x())), max(-max_dy, min(max_dy, pan.y())))

    def set_zoom(self, zoom: float, anchor: Optional[QPointF] = None) -> None:
        new_z = max(1.0, min(6.0, float(zoom)))
        old_z = self._zoom
        if abs(new_z - old_z) < 1e-4:
            return
        base = self._base_image_display_rect()
        if new_z <= 1.001:
            self._zoom = 1.0
            self._pan = QPointF(0.0, 0.0)
        else:
            if anchor is not None and not base.isEmpty():
                old_disp = self._image_display_rect()
                if not old_disp.isEmpty():
                    nx = (anchor.x() - old_disp.left()) / old_disp.width()
                    ny = (anchor.y() - old_disp.top()) / old_disp.height()
                    new_w = base.width() * new_z
                    new_h = base.height() * new_z
                    cx = self.width() * 0.5
                    cy = self.height() * 0.5
                    desired_left = anchor.x() - nx * new_w
                    desired_top = anchor.y() - ny * new_h
                    raw_pan = QPointF(desired_left + new_w * 0.5 - cx, desired_top + new_h * 0.5 - cy)
                    self._pan = self._clamp_pan(raw_pan, base, new_z)
            else:
                self._pan = self._clamp_pan(self._pan * (new_z / old_z), base, new_z)
            self._zoom = new_z
        self.zoom_changed.emit(self._zoom)
        self.update()

    def reset_zoom(self) -> None:
        if self._zoom != 1.0 or self._pan != QPointF(0.0, 0.0):
            self._zoom = 1.0
            self._pan = QPointF(0.0, 0.0)
            self.zoom_changed.emit(1.0)
            self.update()

    def _effective_stroke_width(self) -> float:
        base = max(2.0, self._stroke_width * max(1.0, self._image.width() / 900.0))
        return base * 3.2 if self._tool == "highlight" else base

    def _effective_color(self) -> QColor:
        c = QColor(self._color)
        if self._tool == "highlight":
            c.setAlpha(96)
        return c

    def _image_display_rect(self) -> QRectF:
        base = self._base_image_display_rect()
        if base.isEmpty():
            return QRectF()
        dw = base.width() * self._zoom
        dh = base.height() * self._zoom
        dx = (self.width() - dw) * 0.5 + self._pan.x()
        dy = (self.height() - dh) * 0.5 + self._pan.y()
        return QRectF(dx, dy, dw, dh)

    def _widget_to_image(self, pt: QPointF) -> QPointF:
        disp = self._image_display_rect()
        if disp.isEmpty() or self._image.isNull():
            return QPointF()
        nx = max(0.0, min(1.0, (pt.x() - disp.left()) / disp.width()))
        ny = max(0.0, min(1.0, (pt.y() - disp.top()) / disp.height()))
        return QPointF(nx * self._image.width(), ny * self._image.height())

    def _blur_block_size(self) -> int:
        min_side = min(self._image.width(), self._image.height())
        return max(8, min(28, int(round(min_side / 60.0))))

    def wheelEvent(self, event) -> None:
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            dy = event.angleDelta().y()
            if dy != 0:
                factor = 1.15 if dy > 0 else (1.0 / 1.15)
                self.set_zoom(self._zoom * factor, anchor=event.position())
                event.accept()
                return
        super().wheelEvent(event)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.MiddleButton and self._zoom > 1.0:
            self._panning = True
            self._pan_last_pos = event.position()
            self.setCursor(QCursor(Qt.CursorShape.ClosedHandCursor))
            event.accept()
            return
        if event.button() != Qt.MouseButton.LeftButton or self._image.isNull():
            return
        pt = self._widget_to_image(event.position())
        if self._tool == "step":
            radius = max(12.0, self._effective_stroke_width() * 3.8)
            cmd = _StepCmd(center=pt, number=self._next_step_number(), color=QColor(self._color), radius=radius)
            self._commit_command(cmd)
            return
        if self._tool == "text":
            self._open_text_input(pt, event.position())
            return

        self._dragging = True
        self._shift_held = bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier)
        self._start_pt = pt
        self._cur_pt = pt
        if self._tool in ("pen", "highlight"):
            self._pen_points = [pt]
        elif self._tool == "crop":
            self._crop_rect = QRectF(pt, pt)
        self.update()

    def mouseMoveEvent(self, event) -> None:
        if self._panning:
            delta = event.position() - self._pan_last_pos
            self._pan_last_pos = event.position()
            self._pan = self._clamp_pan(self._pan + delta, self._base_image_display_rect(), self._zoom)
            self.update()
            return
        if not self._dragging or self._image.isNull():
            return
        self._shift_held = bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier)
        pt = self._widget_to_image(event.position())
        self._cur_pt = pt
        if self._tool in ("pen", "highlight"):
            self._pen_points.append(pt)
        elif self._tool == "crop":
            self._crop_rect = QRectF(self._start_pt, pt).normalized()
        self.update()

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.MiddleButton and self._panning:
            self._panning = False
            self.setCursor(QCursor(Qt.CursorShape.IBeamCursor if self._tool == "text" else Qt.CursorShape.CrossCursor))
            event.accept()
            return
        if event.button() != Qt.MouseButton.LeftButton or not self._dragging or self._image.isNull():
            return
        self._dragging = False
        shift_held = bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier)
        self._shift_held = shift_held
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
                self._commit_command(_BlurCmd(rect=rect, block_size=self._blur_block_size()))
            else:
                self.update()
            return

        stroke_w = self._effective_stroke_width()
        col = self._effective_color()
        if self._tool == "arrow":
            snapped_end = _snap_arrow_end(self._start_pt, end_pt, shift_held)
            if math.hypot(snapped_end.x() - self._start_pt.x(), snapped_end.y() - self._start_pt.y()) < 2.0:
                self.update()
                return
            self._commit_command(_ArrowCmd(start=QPointF(self._start_pt), end=snapped_end, color=col, width=stroke_w))
            return

        if self._tool == "rect":
            r = _snap_rect_square(self._start_pt, end_pt, shift_held)
            if r.width() < 2.0 or r.height() < 2.0:
                self.update()
                return
            self._commit_command(_RectCmd(rect=r, color=col, width=stroke_w))
            return

        if self._tool in ("pen", "highlight"):
            pts = list(self._pen_points) if self._pen_points else [QPointF(self._start_pt)]
            self._pen_points.clear()
            self._commit_command(_StrokeCmd(points=pts, color=col, width=stroke_w))

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        try:
            p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
            p.fillRect(self.rect(), self._bg_color)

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
                end_pt = _snap_arrow_end(self._start_pt, self._cur_pt, self._shift_held)
                _draw_arrow(p, _to_w(self._start_pt), _to_w(end_pt), col, preview_w)
            elif self._dragging and self._tool == "rect":
                r_img = _snap_rect_square(self._start_pt, self._cur_pt, self._shift_held)
                r = QRectF(_to_w(r_img.topLeft()), _to_w(r_img.bottomRight())).normalized()
                p.setPen(
                    QPen(col, preview_w, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
                )
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawRoundedRect(r, 4.0, 4.0)
            elif self._dragging and self._tool == "blur":
                r = QRectF(_to_w(self._start_pt), _to_w(self._cur_pt)).normalized()
                p.setPen(QPen(QColor(255, 255, 255, 190), 1.4, Qt.PenStyle.DashLine))
                fill = QColor(self._accent)
                fill.setAlpha(44)
                p.setBrush(fill)
                p.drawRect(r)
            elif self._tool == "crop" and not self._crop_rect.isEmpty():
                cr = QRectF(_to_w(self._crop_rect.topLeft()), _to_w(self._crop_rect.bottomRight())).normalized()
                shade = QPainterPath()
                shade.addRect(disp)
                cut = QPainterPath()
                cut.addRect(cr)
                p.fillPath(shade.subtracted(cut), QColor(0, 0, 0, 152))
                p.setPen(QPen(self._accent, 1.6))
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawRect(cr)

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

                aligned = self._crop_rect.toAlignedRect().intersected(self._image.rect())
                if aligned.width() >= 4 and aligned.height() >= 4:
                    txt = f"{aligned.width()} × {aligned.height()} px"
                    fm = p.fontMetrics()
                    bw = fm.horizontalAdvance(txt) + 14.0
                    bh = 22.0
                    bx = max(disp.left() + 4.0, min(cr.left(), disp.right() - bw - 4.0))
                    by = (
                        cr.top() - bh - 6.0
                        if cr.top() - disp.top() > bh + 10.0
                        else min(disp.bottom() - bh - 4.0, cr.bottom() + 6.0)
                    )
                    badge = QRectF(bx, by, bw, bh)
                    p.setPen(QPen(QColor(255, 255, 255, 42), 1.0))
                    p.setBrush(QColor(10, 6, 9, 224))
                    p.drawRoundedRect(badge, 6.0, 6.0)
                    p.setPen(QColor("#FFFFFF"))
                    p.drawText(badge, Qt.AlignmentFlag.AlignCenter, txt)
        finally:
            p.end()


class ImagePreviewDialog(QWidget):
    """Visor no modal independiente para imágenes del portapapeles (sin QPixmap recreado por píxel)."""

    closed = Signal()
    edit_requested = Signal(str)
    about_to_copy = Signal()
    pin_requested = Signal(QImage)
    extract_text_requested = Signal(QImage)

    def __init__(
        self,
        image_path: str,
        theme: Optional[ThemeSpec] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._theme = theme or get_theme("oled_obsidian")
        self._image_path = str(image_path or "").strip()
        self._image = _load_image_safe(self._image_path)
        self.setWindowTitle(f"Ailand — {Path(self._image_path).name if self._image_path else 'Vista previa'}")
        self.setWindowFlags(Qt.WindowType.Window | Qt.WindowType.WindowStaysOnTopHint)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        icon = _load_window_icon()
        if icon is not None:
            self.setWindowIcon(icon)

        pal = _resolve_editor_palette(self._theme)
        self.setStyleSheet(_build_editor_qss(self._theme, "PreviewBar", "EditBtn"))
        on_accent = pal["on_accent"]
        btn_fg = pal["text_col"]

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
        muted_css = "rgba(255,255,255,140)" if self._theme.is_dark else "#6B7280"
        title_lbl = QLabel(f"<b>{name}</b>" + (f"  <span style='color:{muted_css}'>{dims}</span>" if dims else ""))
        bl.addWidget(title_lbl, 1)

        btn_ocr = QPushButton("Extraer texto")
        btn_ocr.setToolTip("Extraer texto (OCR) de la imagen")
        btn_ocr.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_ocr.clicked.connect(lambda: self.extract_text_requested.emit(self._image.copy()) if not self._image.isNull() else None)
        bl.addWidget(btn_ocr)

        btn_pin = QPushButton("Fijar")
        btn_pin.setToolTip("Fijar como imagen flotante encima de otras ventanas")
        btn_pin.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_pin.clicked.connect(lambda: self.pin_requested.emit(self._image.copy()) if not self._image.isNull() else None)
        bl.addWidget(btn_pin)

        btn_edit = QPushButton("Editar")
        btn_edit.setObjectName("EditBtn")
        btn_edit.setStyleSheet(f"color: {on_accent};")
        btn_edit.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_edit.clicked.connect(self._on_edit_clicked)
        bl.addWidget(btn_edit)

        btn_copy = QPushButton("Copiar")
        btn_copy.setIcon(get_icon("copy", 13, btn_fg))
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

        bg = QColor(pal["win_bg"])
        self._img_view = _SmoothImageView(self._image, bg, self)
        root.addWidget(self._img_view, 1)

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
    """Ventana ligera vectorial para anotar, difuminar, recortar y guardar capturas."""

    image_saved = Signal(str, QImage)
    image_copied = Signal(QImage)
    about_to_copy = Signal()
    send_to_shelf = Signal(str)
    pin_requested = Signal(QImage)
    extract_text_requested = Signal(QImage)
    closed = Signal()

    def __init__(
        self,
        image_path: str = "",
        image: Optional[QImage] = None,
        theme: Optional[ThemeSpec] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._theme = theme or get_theme("oled_obsidian")
        self.setWindowTitle("Ailand — Editor rápido de capturas")
        self.setWindowFlags(Qt.WindowType.Window | Qt.WindowType.WindowStaysOnTopHint)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        icon = _load_window_icon()
        if icon is not None:
            self.setWindowIcon(icon)

        self._source_path = str(image_path or "").strip()
        self._saved_edit_path: Optional[Path] = None
        self._active_color = self._theme.accent or "#E0526D"
        self._active_stroke = 3.8

        loaded = (
            image.convertToFormat(QImage.Format.Format_ARGB32)
            if (image is not None and not image.isNull())
            else QImage()
        )
        if loaded.isNull() and self._source_path:
            loaded = _load_image_safe(self._source_path)

        pal = _resolve_editor_palette(self._theme)
        self.setStyleSheet(_build_editor_qss(self._theme, "EditorBar", "SaveBtn"))
        btn_fg = pal["text_col"]

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        bar = QFrame()
        bar.setObjectName("EditorBar")
        bar_v = QVBoxLayout(bar)
        bar_v.setContentsMargins(10, 7, 10, 7)
        bar_v.setSpacing(6)

        row1 = QHBoxLayout()
        row1.setContentsMargins(0, 0, 0, 0)
        row1.setSpacing(5)

        self._tool_btns: dict[str, QPushButton] = {}
        for tid, label, key_hint in _TOOL_ORDER:
            btn = QPushButton(label)
            btn.setToolTip(f"{label} ({key_hint})")
            btn.setProperty("active", tid == "pen")
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _=False, t=tid: self._select_tool(t))
            self._tool_btns[tid] = btn
            row1.addWidget(btn)

        self.btn_apply_crop = QPushButton("Aplicar recorte")
        self.btn_apply_crop.setVisible(False)
        self.btn_apply_crop.clicked.connect(self._apply_crop)
        row1.addWidget(self.btn_apply_crop)

        row1.addSpacing(6)
        self._stroke_btns: dict[str, QPushButton] = {}
        for sid, sw, tip in _STROKE_PRESETS:
            sb = QPushButton(sid)
            sb.setFixedWidth(28)
            sb.setStyleSheet("padding: 4px 0px;")
            sb.setToolTip(tip)
            sb.setProperty("active", sid == "M")
            sb.setCursor(Qt.CursorShape.PointingHandCursor)
            sb.clicked.connect(lambda _=False, k=sid, w=sw: self._select_stroke(k, w))
            self._stroke_btns[sid] = sb
            row1.addWidget(sb)

        row1.addSpacing(8)
        self._color_btns: dict[str, QPushButton] = {}
        for hex_col, tip in _PALETTE_COLORS:
            cb = QPushButton()
            cb.setObjectName("ColorDot")
            cb.setFixedSize(18, 18)
            cb.setToolTip(tip)
            cb.setCursor(Qt.CursorShape.PointingHandCursor)
            cb.clicked.connect(lambda _=False, c=hex_col: self._select_color(c))
            self._color_btns[hex_col] = cb
            row1.addWidget(cb)
        self._apply_color_dot_styles()
        row1.addStretch()
        bar_v.addLayout(row1)

        row2 = QHBoxLayout()
        row2.setContentsMargins(0, 0, 0, 0)
        row2.setSpacing(6)

        self.btn_zoom = QPushButton("100%")
        self.btn_zoom.setToolTip("Restablecer zoom (Ctrl+0) • Ctrl+Rueda zoom • Botón medio desplazar")
        self.btn_zoom.clicked.connect(lambda: self.canvas.reset_zoom())
        row2.addWidget(self.btn_zoom)

        self.btn_undo = QPushButton("Deshacer")
        self.btn_undo.setEnabled(False)
        self.btn_undo.clicked.connect(self._undo)
        row2.addWidget(self.btn_undo)

        self.btn_redo = QPushButton("Rehacer")
        self.btn_redo.setEnabled(False)
        self.btn_redo.clicked.connect(self._redo)
        row2.addWidget(self.btn_redo)

        row2.addStretch()

        self.btn_ocr = QPushButton("Extraer texto")
        self.btn_ocr.setToolTip("Extraer texto de la captura o recorte (Ctrl+E)")
        self.btn_ocr.clicked.connect(self._extract_text)
        row2.addWidget(self.btn_ocr)

        self.btn_pin = QPushButton("Fijar")
        self.btn_pin.setToolTip("Fijar en pantalla encima de otras ventanas")
        self.btn_pin.clicked.connect(self._pin_image)
        row2.addWidget(self.btn_pin)

        self.btn_copy = QPushButton("Copiar")
        self.btn_copy.setIcon(get_icon("copy", 13, btn_fg))
        self.btn_copy.clicked.connect(self._copy_image)
        row2.addWidget(self.btn_copy)

        self.btn_shelf = QPushButton("Estante")
        self.btn_shelf.setIcon(get_icon("shelf", 13, btn_fg))
        self.btn_shelf.clicked.connect(self._send_to_shelf)
        row2.addWidget(self.btn_shelf)

        self.btn_paint = QPushButton("Paint")
        self.btn_paint.setToolTip("Abrir en Microsoft Paint")
        self.btn_paint.clicked.connect(self._open_in_paint)
        row2.addWidget(self.btn_paint)

        self.btn_save = QPushButton("Guardar")
        self.btn_save.setObjectName("SaveBtn")
        self.btn_save.clicked.connect(lambda: self._save_image(close_after=True))
        row2.addWidget(self.btn_save)
        bar_v.addLayout(row2)

        root.addWidget(bar)

        canvas_bg = QColor(pal["win_bg"])
        canvas_accent = QColor(pal["accent"])
        self.canvas = _AnnotationCanvas(loaded, bg_color=canvas_bg, accent_color=canvas_accent, parent=self)
        self.canvas.set_color(self._active_color)
        self.canvas.crop_selection_changed.connect(self.btn_apply_crop.setVisible)
        self.canvas.history_changed.connect(self._on_history_changed)
        self.canvas.text_input_active_changed.connect(self._set_single_key_shortcuts_enabled)
        self.canvas.zoom_changed.connect(lambda z: self.btn_zoom.setText(f"{int(round(z * 100))}%"))
        root.addWidget(self.canvas, 1)

        self._status = QLabel(
            f" {Path(self._source_path).name if self._source_path else 'Captura'}"
            "  •  1-8 herramientas  •  Ctrl+Rueda zoom  •  Ctrl+E extraer texto  •  Ctrl+C copiar  •  Ctrl+S guardar  •  Esc cerrar"
        )
        self._status.setObjectName("EditorStatus")
        self._status.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        root.addWidget(self._status)

        QShortcut(QKeySequence.StandardKey.Undo, self, self._undo)
        QShortcut(QKeySequence.StandardKey.Redo, self, self._redo)
        QShortcut(QKeySequence("Ctrl+Shift+Z"), self, self._redo)
        QShortcut(QKeySequence.StandardKey.Copy, self, self._copy_image)
        QShortcut(QKeySequence.StandardKey.Save, self, lambda: self._save_image(close_after=True))
        QShortcut(QKeySequence("Ctrl+E"), self, self._extract_text)
        QShortcut(QKeySequence("Ctrl+0"), self, lambda: self.canvas.reset_zoom())

        self._single_key_shortcuts: list[QShortcut] = []
        self._single_key_shortcuts.append(QShortcut(QKeySequence(Qt.Key.Key_Return), self, self._apply_crop))
        self._single_key_shortcuts.append(QShortcut(QKeySequence(Qt.Key.Key_Enter), self, self._apply_crop))
        self._single_key_shortcuts.append(QShortcut(QKeySequence(Qt.Key.Key_Escape), self, self.close))
        for tid, _lbl, key_hint in _TOOL_ORDER:
            self._single_key_shortcuts.append(QShortcut(QKeySequence(key_hint), self, lambda t=tid: self._select_tool(t)))

        scr = QGuiApplication.primaryScreen()
        if scr is not None:
            ag = scr.availableGeometry()
            w = min(1040, max(760, ag.width() - 140))
            h = min(680, max(460, ag.height() - 140))
            self.resize(w, h)
            self.move(ag.center().x() - w // 2, ag.center().y() - h // 2)
        else:
            self.resize(920, 580)

    def _set_single_key_shortcuts_enabled(self, text_active: bool) -> None:
        enabled = not bool(text_active)
        for sc in self._single_key_shortcuts:
            sc.setEnabled(enabled)

    def _on_history_changed(self, can_undo: bool, can_redo: bool) -> None:
        self.btn_undo.setEnabled(bool(can_undo))
        self.btn_redo.setEnabled(bool(can_redo))

    def _apply_color_dot_styles(self) -> None:
        ring = "#FFFFFF" if self._theme.is_dark else "#111827"
        idle_border = "rgba(255,255,255,48)" if self._theme.is_dark else "rgba(17,24,39,72)"
        for col, btn in self._color_btns.items():
            is_active = col.upper() == self._active_color.upper()
            border = f"2px solid {ring}" if is_active else f"1px solid {idle_border}"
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
        if self._saved_edit_path is not None:
            return self._saved_edit_path

        shots_dir = get_screenshots_dir()
        if self._source_path:
            sp = Path(self._source_path)
            stem = sp.stem
            base_dir = shots_dir
            try:
                if sp.resolve().parent == shots_dir.resolve():
                    base_dir = sp.parent
            except OSError:
                pass
            candidate = base_dir / f"{stem}_edit.png"
            idx = 2
            while candidate.exists():
                candidate = base_dir / f"{stem}_edit_{idx}.png"
                idx += 1
            return candidate

        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        out = shots_dir / f"Captura_Editada_{stamp}.png"
        idx = 1
        while out.exists():
            out = shots_dir / f"Captura_Editada_{stamp}_{idx}.png"
            idx += 1
        return out

    def _extract_text(self) -> None:
        img = self.canvas.cropped_selection_image() or self.canvas.image
        if img.isNull():
            self._status.setText(" No hay imagen válida para extraer texto.")
            return
        self._status.setText(" Enviando imagen para extraer texto (OCR)...")
        self.extract_text_requested.emit(img.copy())

    def _pin_image(self) -> None:
        img = self.canvas.cropped_selection_image() or self.canvas.image
        if img.isNull():
            return
        self.pin_requested.emit(img.copy())
        self._status.setText(" Imagen fijada en pantalla.")

    def _copy_image(self) -> None:
        img = self.canvas.image
        if img.isNull():
            return
        self.about_to_copy.emit()
        cb = QGuiApplication.clipboard()
        if cb is not None:
            cb.setImage(img)
        self.image_copied.emit(img)
        self._status.setText(" Copiada al portapapeles (editor abierto — Esc o Guardar para cerrar).")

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
                self._saved_edit_path = out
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
