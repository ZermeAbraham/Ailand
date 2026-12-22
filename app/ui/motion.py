"""Motor ligero de física de resorte (Spring Physics), clamping de geometría y fades seguros."""

from __future__ import annotations

import math
from typing import Callable, Optional

from PySide6.QtCore import QEasingCurve, QObject, QPointF, QRectF, Qt, QTimer, QVariantAnimation
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QFrame, QGraphicsOpacityEffect, QPushButton, QWidget

try:
    from shiboken6 import isValid as _qt_is_valid
except Exception:
    def _qt_is_valid(_obj: object) -> bool:
        return True


def eval_spring(t: float, stiffness: float = 260.0, damping: float = 20.0) -> float:
    """Evalúa un resorte subamortiguado normalizado con fronteras exactas f(0)=0 y f(1)=1."""
    if t <= 0.0:
        return 0.0
    if t >= 1.0:
        return 1.0

    omega0 = math.sqrt(max(1.0, stiffness))
    zeta = max(0.05, damping / (2.0 * omega0))

    def _raw(u: float) -> float:
        if zeta < 1.0:
            omega_d = omega0 * math.sqrt(1.0 - zeta * zeta)
            decay = math.exp(-zeta * omega0 * u)
            return 1.0 - decay * (
                math.cos(omega_d * u) + (zeta * omega0 / omega_d) * math.sin(omega_d * u)
            )
        if abs(zeta - 1.0) < 1e-4:
            decay = math.exp(-omega0 * u)
            return 1.0 - decay * (1.0 + omega0 * u)
        root = math.sqrt(zeta * zeta - 1.0)
        r1 = -omega0 * (zeta - root)
        r2 = -omega0 * (zeta + root)
        c2 = r1 / (r1 - r2)
        c1 = 1.0 - c2
        return 1.0 - (c1 * math.exp(r1 * u) + c2 * math.exp(r2 * u))

    # Escalamos la ventana temporal para que el asentamiento ocurra en u = 1.0
    span = max(0.55, 6.2 / max(1.0, zeta * omega0))
    end_val = _raw(span)
    if abs(end_val) < 1e-6:
        return t
    return _raw(t * span) / end_val


def spring_expand(t: float) -> float:
    """Rebote suave estilo Dynamic Island (~2% asentamiento orgánico sin golpes bruscos)."""
    return eval_spring(t, stiffness=250.0, damping=26.5)


def spring_collapse(t: float) -> float:
    """Cierre ágil con asentamiento suave (~1-2% overshoot)."""
    return eval_spring(t, stiffness=330.0, damping=31.0)


def spring_orb_bounce(t: float) -> float:
    """Rebote elástico vivo (~9-11% overshoot) para entrar a Modo Bolita."""
    return eval_spring(t, stiffness=245.0, damping=18.0)


def spring_game_open(t: float) -> float:
    """Rebote fluido y táctil (~7% overshoot) al abrir la isla con control o Hub Gamer."""
    return eval_spring(t, stiffness=255.0, damping=18.5)


def spring_micro(t: float) -> float:
    """Deslizamiento exponencial sedoso sin rebotes bruscos para micro-barra y ajustes de píldora."""
    if t <= 0.0:
        return 0.0
    if t >= 1.0:
        return 1.0
    end_val = 1.0 - math.exp(-6.2)
    return (1.0 - math.exp(-6.2 * t)) / end_val


def spring_drop_pop(t: float) -> float:
    """Pulso elástico para confirmación al soltar archivo."""
    return eval_spring(t, stiffness=290.0, damping=17.5)


def lerp_rect_clamped(
    start: QRectF,
    target: QRectF,
    k: float,
    bounds: QRectF,
    margin: float = 2.0,
) -> QRectF:
    """Interpola centro y tamaño con factor spring k asegurando permanencia estricta dentro de bounds."""
    sc = start.center()
    tc = target.center()
    cx = sc.x() + (tc.x() - sc.x()) * k
    cy = sc.y() + (tc.y() - sc.y()) * k

    w = max(4.0, start.width() + (target.width() - start.width()) * k)
    h = max(4.0, start.height() + (target.height() - start.height()) * k)

    max_w = max(4.0, bounds.width() - margin * 2.0)
    max_h = max(4.0, bounds.height() - margin)
    w = min(w, max_w)
    h = min(h, max_h)

    left = cx - w / 2.0
    top = cy - h / 2.0

    min_left = bounds.left() + margin
    max_left = bounds.right() - margin - w
    if max_left < min_left:
        left = min_left
    else:
        left = max(min_left, min(max_left, left))

    min_top = bounds.top()
    max_top = bounds.bottom() - margin - h
    if max_top < min_top:
        top = min_top
    else:
        top = max(min_top, min(max_top, top))

    return QRectF(left, top, w, h)


def fade_widget(
    owner: QObject,
    target: QWidget,
    start: float,
    end: float,
    duration_ms: int,
    on_finished: Optional[Callable[[], None]] = None,
) -> QVariantAnimation:
    """Anima la opacidad de un QWidget y limpia su QGraphicsOpacityEffect con protección RuntimeError."""
    effect = QGraphicsOpacityEffect(target)
    effect.setOpacity(max(0.0, min(1.0, float(start))))
    target.setGraphicsEffect(effect)
    if end > 0.01 and not target.isVisible():
        target.setVisible(True)

    anim = QVariantAnimation(owner)
    anim.setDuration(max(1, int(duration_ms)))
    anim.setStartValue(float(start))
    anim.setEndValue(float(end))
    anim.setEasingCurve(QEasingCurve.Type.OutCubic)

    def _on_val(v: float) -> None:
        try:
            if target.graphicsEffect() is effect:
                effect.setOpacity(max(0.0, min(1.0, float(v))))
        except RuntimeError:
            pass

    def _cleanup() -> None:
        try:
            if target.graphicsEffect() is effect:
                target.setGraphicsEffect(None)
        except RuntimeError:
            pass
        if on_finished is not None:
            try:
                on_finished()
            except RuntimeError:
                pass
        try:
            anim.deleteLater()
        except RuntimeError:
            pass

    anim.valueChanged.connect(_on_val)
    anim.finished.connect(_cleanup)
    anim.start()
    return anim


class SlidingNavCapsule(QFrame):
    """Cápsula de navegación con dongle deslizante animado entre pestañas (0% CPU en reposo)."""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setObjectName("NavCapsule")
        self._accent_color = QColor("#5AC8FA")
        self._soft_fill = QColor(90, 200, 250, 54)
        self._is_dark = True
        self._radius = 10.0
        self._pill_rect = QRectF()
        self._start_rect = QRectF()
        self._target_rect = QRectF()
        self._dot_x = 0.0
        self._start_dot_x = 0.0
        self._target_dot_x = 0.0
        self._active_btn: Optional[QPushButton] = None
        self._pill_opacity = 1.0
        self._indicator_style = "pill"
        self._dot_color = QColor("#FFFFFF")

        self._slide_anim = QVariantAnimation(self)
        self._slide_anim.setDuration(230)
        self._slide_anim.setEasingCurve(QEasingCurve.Type.Linear)
        self._slide_anim.setStartValue(0.0)
        self._slide_anim.setEndValue(1.0)
        self._slide_anim.valueChanged.connect(self._on_slide_tick)
        self._slide_anim.finished.connect(self._on_slide_finished)

    def set_indicator_style(self, style: str = "pill") -> None:
        self._indicator_style = "dot" if style == "dot" else "pill"
        self.update()

    def set_colors(
        self,
        accent_hex: str,
        is_dark: bool = True,
        radius: float = 10.0,
        dot_color: Optional[str] = None,
    ) -> None:
        col = QColor(accent_hex)
        if col.isValid():
            self._accent_color = col
            self._soft_fill = QColor(col.red(), col.green(), col.blue(), 54 if is_dark else 48)
        self._is_dark = bool(is_dark)
        self._radius = max(4.0, float(radius))
        if dot_color:
            dc = QColor(dot_color)
            if dc.isValid():
                self._dot_color = dc
        else:
            self._dot_color = QColor("#FFFFFF" if is_dark else "#141821")
        self.update()

    @staticmethod
    def _dot_x_for_button(btn: Optional[QPushButton], rect: QRectF) -> float:
        """Calcula el centro horizontal real del texto del botón (compensando icono izquierdo)."""
        if btn is not None and btn.text() and not btn.icon().isNull():
            txt_w = float(btn.fontMetrics().horizontalAdvance(btn.text()))
            ico_w = float(btn.iconSize().width()) if btn.iconSize().width() > 0 else 13.0
            gap = 5.0
            total_w = ico_w + gap + txt_w
            content_left = rect.center().x() - total_w * 0.5
            return content_left + ico_w + gap + txt_w * 0.5
        return rect.center().x()

    def set_active_button(self, btn: Optional[QPushButton], animate: bool = True) -> None:
        self._active_btn = btn
        if btn is None or not btn.isVisible():
            self._slide_anim.stop()
            self._pill_opacity = 0.0
            self._pill_rect = QRectF()
            self.update()
            return

        self._pill_opacity = 1.0
        g = btn.geometry()
        if g.width() <= 4 or g.height() <= 4 or not self.isVisible():
            if g.width() > 4 and g.height() > 4:
                self._pill_rect = QRectF(g)
                self._dot_x = self._dot_x_for_button(btn, self._pill_rect)
            QTimer.singleShot(0, self, self.sync_to_active)
            return

        target = QRectF(g)
        target_dx = self._dot_x_for_button(btn, target)
        if not animate or self._pill_rect.width() <= 4.0:
            self._slide_anim.stop()
            self._pill_rect = target
            self._dot_x = target_dx
            self.update()
            return

        if (
            abs(target.x() - self._pill_rect.x()) < 0.8
            and abs(target.width() - self._pill_rect.width()) < 0.8
            and abs(target_dx - self._dot_x) < 0.8
        ):
            self._slide_anim.stop()
            self._pill_rect = target
            self._dot_x = target_dx
            self.update()
            return

        self._start_rect = QRectF(self._pill_rect)
        self._target_rect = target
        self._start_dot_x = self._dot_x if self._dot_x > 0.0 else self._start_rect.center().x()
        self._target_dot_x = target_dx
        self._slide_anim.stop()
        self._slide_anim.start()

    def sync_to_active(self) -> None:
        if not _qt_is_valid(self):
            return
        btn = self._active_btn
        if btn is None:
            return
        try:
            if not _qt_is_valid(btn) or not btn.isVisible():
                if not _qt_is_valid(btn):
                    self._active_btn = None
                return
            g = btn.geometry()
        except RuntimeError:
            self._active_btn = None
            return
        if g.width() <= 4 or g.height() <= 4:
            return
        target = QRectF(g)
        target_dx = self._dot_x_for_button(btn, target)
        if self._slide_anim.state() == QVariantAnimation.State.Running:
            self._target_rect = target
            self._target_dot_x = target_dx
            return
        self._pill_opacity = 1.0
        self._pill_rect = target
        self._dot_x = target_dx
        self.update()

    def _on_slide_tick(self, value: float) -> None:
        k = spring_expand(float(value))
        bounds = QRectF(2.0, 2.0, max(4.0, float(self.width()) - 4.0), max(4.0, float(self.height()) - 4.0))
        self._pill_rect = lerp_rect_clamped(self._start_rect, self._target_rect, k, bounds, margin=0.5)
        self._dot_x = self._start_dot_x + (self._target_dot_x - self._start_dot_x) * k
        self.update()

    def _on_slide_finished(self) -> None:
        if not _qt_is_valid(self):
            return
        btn = self._active_btn
        if btn is not None:
            try:
                if _qt_is_valid(btn) and btn.isVisible():
                    g = btn.geometry()
                    if g.width() > 4 and g.height() > 4:
                        self._pill_rect = QRectF(g)
                        self._dot_x = self._dot_x_for_button(btn, self._pill_rect)
                elif not _qt_is_valid(btn):
                    self._active_btn = None
            except RuntimeError:
                self._active_btn = None
        self.update()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self.sync_to_active()
        QTimer.singleShot(0, self, self.sync_to_active)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self.sync_to_active()

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        if self._pill_opacity <= 0.01 or self._pill_rect.width() <= 4.0 or self._pill_rect.height() <= 4.0:
            return

        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setOpacity(max(0.0, min(1.0, self._pill_opacity)))

        if self._indicator_style == "dot":
            cx = self._dot_x if self._dot_x > 0.0 else self._pill_rect.center().x()
            cy = float(self.height()) - 2.6
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(self._dot_color)
            p.drawEllipse(QPointF(cx, cy), 2.0, 2.0)
            p.end()
            return

        # Baño translúcido suave sin contorno de color (estilo Glass Adaptado)
        r = self._pill_rect.adjusted(0.5, 1.5, -0.5, -2.5)
        rad = min(self._radius, r.height() / 2.0)

        path = QPainterPath()
        path.addRoundedRect(r, rad, rad)
        wash = QColor(255, 255, 255, 30) if self._is_dark else QColor(20, 24, 33, 22)
        p.fillPath(path, wash)

        sheen = QLinearGradient(r.topLeft(), QPointF(r.left(), r.top() + r.height() * 0.55))
        sheen.setColorAt(0.0, QColor(255, 255, 255, 24 if self._is_dark else 42))
        sheen.setColorAt(1.0, QColor(255, 255, 255, 0))
        p.fillPath(path, sheen)

        rim_col = QColor(255, 255, 255, 22) if self._is_dark else QColor(20, 24, 33, 18)
        p.setPen(QPen(rim_col, 0.8))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(r, rad, rad)
        p.end()

