"""Widgets compartidos minimalistas (elisión limpia, checkbox vectorial y portada con aura)."""

from __future__ import annotations

from typing import Optional

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen, QPixmap, QRadialGradient
from PySide6.QtWidgets import QCheckBox, QFrame, QLabel, QSizePolicy, QWidget

from app.icons import draw_icon_pixmap
from app.themes import SEMANTIC_PROGRESS


class ElidedLabel(QLabel):
    """QLabel de una sola línea que trunca siempre por la derecha con '...' (sin recortes laterales)."""

    def __init__(
        self,
        text: str = "",
        elide_mode: Qt.TextElideMode = Qt.TextElideMode.ElideRight,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._full_text = str(text or "")
        self._elide_mode = elide_mode
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.setMinimumWidth(0)
        self._apply_elide()

    def full_text(self) -> str:
        return self._full_text

    def setText(self, text: str) -> None:  # type: ignore[override]
        self._full_text = str(text or "")
        self._apply_elide()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._apply_elide()

    def _apply_elide(self) -> None:
        cr = self.contentsRect()
        avail = max(12, cr.width())
        elided = self.fontMetrics().elidedText(self._full_text, self._elide_mode, avail)
        super().setText(elided)
        if elided != self._full_text and self._full_text:
            self.setToolTip(self._full_text)
        elif self.toolTip() == self._full_text:
            self.setToolTip("")


class MinimalCheckBox(QCheckBox):
    """Checkbox redondeado (16x16) con relleno azul pizarra suave (#6BA4C8) y palomita vectorial nítida."""

    def __init__(self, text: str = "", parent: Optional[QWidget] = None) -> None:
        super().__init__(text, parent)
        self._is_dark = True
        self._checked_color = QColor(SEMANTIC_PROGRESS)
        self._hover = False
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        if not text:
            self.setFixedSize(20, 20)

    def set_theme_mode(self, is_dark: bool, checked_hex: str = SEMANTIC_PROGRESS) -> None:
        self._is_dark = bool(is_dark)
        c = QColor(checked_hex)
        if c.isValid():
            self._checked_color = c
        self.update()

    def enterEvent(self, event) -> None:
        self._hover = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._hover = False
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, event) -> None:
        if self.text():
            # Con texto: dibujamos todo limpio con elipsis
            p = QPainter(self)
            p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            box = QRectF(0.5, (self.height() - 16.0) * 0.5, 16.0, 16.0)
            self._draw_box(p, box)
            txt_col = QColor(245, 245, 247, 130 if self.isChecked() else 245) if self._is_dark else QColor(20, 24, 33, 130 if self.isChecked() else 245)
            f = self.font()
            if self.isChecked():
                f.setStrikeOut(True)
            p.setFont(f)
            p.setPen(txt_col)
            tr = QRectF(24.0, 0.0, max(10.0, self.width() - 26.0), float(self.height()))
            elided = p.fontMetrics().elidedText(self.text(), Qt.TextElideMode.ElideRight, int(tr.width()))
            p.drawText(tr, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, elided)
            p.end()
            return

        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        box = QRectF((self.width() - 16.0) * 0.5, (self.height() - 16.0) * 0.5, 16.0, 16.0)
        self._draw_box(p, box)
        p.end()

    def _draw_box(self, p: QPainter, box: QRectF) -> None:
        if self.isChecked():
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(self._checked_color)
            p.drawRoundedRect(box, 4.5, 4.5)
            pen = QPen(QColor("#FFFFFF"), 1.85, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
            p.setPen(pen)
            p.setBrush(Qt.BrushStyle.NoBrush)
            chk = QPainterPath()
            chk.moveTo(box.left() + 3.8, box.top() + 8.3)
            chk.lineTo(box.left() + 6.9, box.top() + 11.4)
            chk.lineTo(box.left() + 12.2, box.top() + 5.0)
            p.drawPath(chk)
        else:
            if self._is_dark:
                border_col = QColor(255, 255, 255, 155 if self._hover else 76)
                fill_col = QColor(255, 255, 255, 14 if self._hover else 0)
            else:
                border_col = QColor(20, 24, 33, 155 if self._hover else 88)
                fill_col = QColor(20, 24, 33, 12 if self._hover else 0)
            p.setPen(QPen(border_col, 1.35))
            p.setBrush(fill_col if fill_col.alpha() > 0 else Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(box, 4.5, 4.5)


class AuraCoverWidget(QWidget):
    """Portada redondeada con resplandor radial difuso del color dominante del álbum."""

    def __init__(
        self,
        cover_size: int = 80,
        glow_pad: int = 12,
        radius: int = 12,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._cover_size = int(cover_size)
        self._glow_pad = int(glow_pad)
        self._radius = int(radius)
        total = self._cover_size + self._glow_pad * 2
        self.setFixedSize(total, total)
        self._pixmap: Optional[QPixmap] = None
        self._primary = QColor("#E0526D")
        self._secondary = QColor("#661026")
        self._is_dark = True
        self._glow_strength = 1.0

    def set_cover_size(self, cover_size: int, glow_pad: Optional[int] = None) -> None:
        self._cover_size = int(cover_size)
        if glow_pad is not None:
            self._glow_pad = int(glow_pad)
        total = self._cover_size + self._glow_pad * 2
        self.setFixedSize(total, total)
        self.update()

    def setPixmap(self, px: Optional[QPixmap]) -> None:
        self._pixmap = px if (px is not None and not px.isNull()) else None
        self.update()

    def set_aura_colors(
        self,
        primary: QColor,
        secondary: Optional[QColor] = None,
        is_dark: Optional[bool] = None,
        glow_strength: float = 1.0,
    ) -> None:
        if primary.isValid():
            self._primary = QColor(primary)
        if secondary is not None and secondary.isValid():
            self._secondary = QColor(secondary)
        else:
            self._secondary = QColor(self._primary).darker(125)
        if is_dark is not None:
            self._is_dark = bool(is_dark)
        self._glow_strength = max(0.0, min(1.5, float(glow_strength)))
        self.update()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        pad = float(self._glow_pad)
        sz = float(self._cover_size)
        cover_rect = QRectF(pad, pad, sz, sz)
        center = cover_rect.center()

        c1 = self._primary
        c2 = self._secondary
        gs = self._glow_strength
        if gs > 0.01:
            outer_alpha = min(140, int((112 if self._is_dark else 52) * gs))
            mid_alpha = min(90, int((48 if self._is_dark else 20) * gs))
            glow1 = QRadialGradient(center, sz * 0.5 + pad * 0.98)
            glow1.setColorAt(0.0, QColor(c1.red(), c1.green(), c1.blue(), outer_alpha))
            glow1.setColorAt(0.56, QColor(c1.red(), c1.green(), c1.blue(), mid_alpha))
            glow1.setColorAt(1.0, QColor(c1.red(), c1.green(), c1.blue(), 0))
            p.setPen(Qt.PenStyle.NoPen)
            p.fillRect(self.rect(), glow1)

            sec_center = QPointF(center.x() + sz * 0.14, center.y() + sz * 0.16)
            glow2 = QRadialGradient(sec_center, sz * 0.48 + pad * 0.78)
            glow2.setColorAt(0.0, QColor(c2.red(), c2.green(), c2.blue(), min(86, int((52 if self._is_dark else 22) * gs))))
            glow2.setColorAt(1.0, QColor(c2.red(), c2.green(), c2.blue(), 0))
            p.fillRect(self.rect(), glow2)

        clip = QPainterPath()
        clip.addRoundedRect(cover_rect, float(self._radius), float(self._radius))
        p.save()
        p.setClipPath(clip)
        if self._pixmap is not None and not self._pixmap.isNull():
            px_w = self._pixmap.width() / max(1.0, self._pixmap.devicePixelRatio())
            px_h = self._pixmap.height() / max(1.0, self._pixmap.devicePixelRatio())
            dx = cover_rect.left() + (sz - px_w) * 0.5
            dy = cover_rect.top() + (sz - px_h) * 0.5
            p.drawPixmap(QPointF(dx, dy), self._pixmap)
        else:
            bg = QColor(255, 255, 255, 16) if self._is_dark else QColor(20, 24, 33, 18)
            p.fillRect(cover_rect, bg)
            ico_sz = max(24, int(sz * 0.34))
            ico = draw_icon_pixmap("music", size=ico_sz, color=c1.name())
            p.drawPixmap(int(center.x() - ico_sz / 2), int(center.y() - ico_sz / 2), ico)
        p.restore()

        rim = QColor(255, 255, 255, 24) if self._is_dark else QColor(20, 24, 33, 24)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(rim, 0.9))
        p.drawRoundedRect(cover_rect.adjusted(0.5, 0.5, -0.5, -0.5), float(self._radius), float(self._radius))
        p.end()


def make_hairline_sep(parent: Optional[QWidget] = None) -> QFrame:
    """Línea divisoria horizontal minimalista de 1px."""
    sep = QFrame(parent)
    sep.setObjectName("HairlineSep")
    sep.setFixedHeight(1)
    return sep


def make_h_divider(parent: Optional[QWidget] = None, margin_x: int = 0) -> QWidget:
    """Divisor horizontal de 1 px (HairlineSep) opcionalmente sangrado para estilo plano OLED."""
    if margin_x <= 0:
        return make_hairline_sep(parent)
    wrap = QWidget(parent)
    wrap.setStyleSheet("background: transparent;")
    from PySide6.QtWidgets import QHBoxLayout

    hl = QHBoxLayout(wrap)
    hl.setContentsMargins(int(margin_x), 0, int(margin_x), 0)
    hl.setSpacing(0)
    hl.addWidget(make_hairline_sep(wrap))
    return wrap


def make_v_divider(parent: Optional[QWidget] = None, margin_y: int = 10) -> QWidget:
    """Divisor vertical sutil de 1 px (HairlineSep) para separar columnas sin cajas."""
    wrap = QWidget(parent)
    wrap.setFixedWidth(1)
    wrap.setStyleSheet("background: transparent;")
    from PySide6.QtWidgets import QVBoxLayout

    vl = QVBoxLayout(wrap)
    vl.setContentsMargins(0, int(margin_y), 0, int(margin_y))
    vl.setSpacing(0)
    line = QFrame(wrap)
    line.setObjectName("HairlineSep")
    line.setFixedWidth(1)
    vl.addWidget(line, 1)
    return wrap
