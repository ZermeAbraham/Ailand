"""Iconografía vectorial dibujada con QPainter (sin depender de fuentes externas o emojis rotos)."""

from __future__ import annotations

import functools
import math

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPainterPath, QPen, QPixmap

from app.themes import parse_css_color


def _normalize_dpr(dpr: float) -> float:
    """Normaliza DPR en [1.0, 4.0] en pasos de 0.5 para evitar thrashing en LRU."""
    try:
        val = float(dpr)
    except (TypeError, ValueError):
        val = 2.0
    if not math.isfinite(val):
        val = 2.0
    clamped = max(1.0, min(4.0, val))
    return math.floor(clamped * 2.0 + 0.5) / 2.0


@functools.lru_cache(maxsize=256)
def _draw_icon_pixmap_cached(name: str, size: int, color: str, dpr: float) -> QPixmap:
    """Dibuja y cachea un icono vectorial nítido HiDPI con QPainter."""
    pw = max(1, int(round(size * dpr)))
    px = QPixmap(pw, pw)
    px.setDevicePixelRatio(dpr)
    px.fill(Qt.GlobalColor.transparent)

    p = QPainter(px)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    col = parse_css_color(color, "#FFFFFF")
    pen = QPen(col, 1.55, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
    p.setPen(pen)
    p.setBrush(Qt.BrushStyle.NoBrush)

    s = float(size)
    m = s * 0.18

    if name == "play":
        p.setBrush(col)
        p.setPen(Qt.PenStyle.NoPen)
        path = QPainterPath()
        path.moveTo(s * 0.30, s * 0.22)
        path.lineTo(s * 0.80, s * 0.50)
        path.lineTo(s * 0.30, s * 0.78)
        path.closeSubpath()
        p.drawPath(path)

    elif name == "pause":
        p.setBrush(col)
        p.setPen(Qt.PenStyle.NoPen)
        w = s * 0.18
        h = s * 0.54
        p.drawRoundedRect(QRectF(s * 0.26, s * 0.23, w, h), 2.0, 2.0)
        p.drawRoundedRect(QRectF(s * 0.56, s * 0.23, w, h), 2.0, 2.0)

    elif name == "next":
        p.setBrush(col)
        p.setPen(Qt.PenStyle.NoPen)
        path = QPainterPath()
        path.moveTo(s * 0.22, s * 0.24)
        path.lineTo(s * 0.62, s * 0.50)
        path.lineTo(s * 0.22, s * 0.76)
        path.closeSubpath()
        p.drawPath(path)
        p.drawRoundedRect(QRectF(s * 0.68, s * 0.25, s * 0.11, s * 0.50), 1.5, 1.5)

    elif name == "prev":
        p.setBrush(col)
        p.setPen(Qt.PenStyle.NoPen)
        p.drawRoundedRect(QRectF(s * 0.21, s * 0.25, s * 0.11, s * 0.50), 1.5, 1.5)
        path = QPainterPath()
        path.moveTo(s * 0.78, s * 0.24)
        path.lineTo(s * 0.38, s * 0.50)
        path.lineTo(s * 0.78, s * 0.76)
        path.closeSubpath()
        p.drawPath(path)

    elif name == "home":
        path = QPainterPath()
        path.moveTo(s * 0.16, s * 0.48)
        path.lineTo(s * 0.50, s * 0.18)
        path.lineTo(s * 0.84, s * 0.48)
        p.drawPath(path)
        p.drawRoundedRect(QRectF(s * 0.26, s * 0.45, s * 0.48, s * 0.36), 2.5, 2.5)

    elif name == "music":
        p.drawLine(QPointF(s * 0.38, s * 0.68), QPointF(s * 0.38, s * 0.24))
        p.drawLine(QPointF(s * 0.38, s * 0.24), QPointF(s * 0.76, s * 0.18))
        p.drawLine(QPointF(s * 0.76, s * 0.18), QPointF(s * 0.76, s * 0.60))
        p.setBrush(col)
        p.drawEllipse(QPointF(s * 0.30, s * 0.71), s * 0.10, s * 0.08)
        p.drawEllipse(QPointF(s * 0.68, s * 0.63), s * 0.10, s * 0.08)

    elif name == "todos":
        p.drawRoundedRect(QRectF(m, m, s - 2 * m, s - 2 * m), 3.5, 3.5)
        path = QPainterPath()
        path.moveTo(s * 0.31, s * 0.51)
        path.lineTo(s * 0.44, s * 0.64)
        path.lineTo(s * 0.69, s * 0.37)
        p.drawPath(path)

    elif name == "calendar":
        p.drawRoundedRect(QRectF(m, s * 0.24, s - 2 * m, s * 0.58), 3.0, 3.0)
        p.drawLine(QPointF(m, s * 0.41), QPointF(s - m, s * 0.41))
        p.drawLine(QPointF(s * 0.35, s * 0.16), QPointF(s * 0.35, s * 0.29))
        p.drawLine(QPointF(s * 0.65, s * 0.16), QPointF(s * 0.65, s * 0.29))

    elif name == "weather_sun":
        c = QPointF(s * 0.5, s * 0.5)
        r = s * 0.18
        p.setBrush(col)
        p.drawEllipse(c, r, r)
        for deg in range(0, 360, 45):
            rad = math.radians(deg)
            p1 = QPointF(c.x() + math.cos(rad) * (s * 0.27), c.y() + math.sin(rad) * (s * 0.27))
            p2 = QPointF(c.x() + math.cos(rad) * (s * 0.38), c.y() + math.sin(rad) * (s * 0.38))
            p.drawLine(p1, p2)

    elif name == "weather_moon":
        path = QPainterPath()
        path.addEllipse(QRectF(s * 0.22, s * 0.20, s * 0.56, s * 0.56))
        cut = QPainterPath()
        cut.addEllipse(QRectF(s * 0.36, s * 0.15, s * 0.48, s * 0.48))
        crescent = path.subtracted(cut)
        p.setBrush(col)
        p.drawPath(crescent)

    elif name in ("weather_cloud", "weather_partly", "weather_rain", "weather_storm"):
        if name == "weather_partly":
            p.setBrush(QColor("#FBBF24"))
            p.setPen(QPen(QColor("#FBBF24"), 1.5))
            p.drawEllipse(QPointF(s * 0.36, s * 0.36), s * 0.13, s * 0.13)
            p.setPen(pen)
        cloud = QPainterPath()
        cloud.addRoundedRect(QRectF(s * 0.20, s * 0.44, s * 0.60, s * 0.24), s * 0.12, s * 0.12)
        cloud.addEllipse(QPointF(s * 0.40, s * 0.43), s * 0.15, s * 0.15)
        cloud.addEllipse(QPointF(s * 0.58, s * 0.46), s * 0.12, s * 0.12)
        p.setBrush(col)
        p.setPen(Qt.PenStyle.NoPen)
        p.drawPath(cloud)
        p.setPen(pen)
        if name == "weather_rain":
            p.drawLine(QPointF(s * 0.35, s * 0.74), QPointF(s * 0.31, s * 0.86))
            p.drawLine(QPointF(s * 0.51, s * 0.74), QPointF(s * 0.47, s * 0.86))
            p.drawLine(QPointF(s * 0.66, s * 0.74), QPointF(s * 0.62, s * 0.86))
        elif name == "weather_storm":
            p.setPen(QPen(QColor("#FBBF24"), 1.8))
            bolt = QPainterPath()
            bolt.moveTo(s * 0.52, s * 0.68)
            bolt.lineTo(s * 0.42, s * 0.80)
            bolt.lineTo(s * 0.52, s * 0.80)
            bolt.lineTo(s * 0.45, s * 0.92)
            p.drawPath(bolt)

    elif name == "pomodoro":
        p.drawEllipse(QRectF(s * 0.20, s * 0.24, s * 0.60, s * 0.60))
        p.drawLine(QPointF(s * 0.50, s * 0.54), QPointF(s * 0.50, s * 0.36))
        p.drawLine(QPointF(s * 0.50, s * 0.54), QPointF(s * 0.64, s * 0.54))
        p.drawLine(QPointF(s * 0.42, s * 0.16), QPointF(s * 0.58, s * 0.16))

    elif name == "clipboard":
        p.drawRoundedRect(QRectF(s * 0.24, s * 0.24, s * 0.52, s * 0.60), 3.0, 3.0)
        p.drawRoundedRect(QRectF(s * 0.37, s * 0.16, s * 0.26, s * 0.14), 2.0, 2.0)
        p.drawLine(QPointF(s * 0.35, s * 0.48), QPointF(s * 0.65, s * 0.48))
        p.drawLine(QPointF(s * 0.35, s * 0.63), QPointF(s * 0.58, s * 0.63))

    elif name == "screenshot":
        p.drawRoundedRect(QRectF(s * 0.16, s * 0.28, s * 0.68, s * 0.52), 3.5, 3.5)
        p.drawEllipse(QPointF(s * 0.50, s * 0.54), s * 0.13, s * 0.13)
        p.drawLine(QPointF(s * 0.36, s * 0.28), QPointF(s * 0.42, s * 0.20))
        p.drawLine(QPointF(s * 0.42, s * 0.20), QPointF(s * 0.58, s * 0.20))
        p.drawLine(QPointF(s * 0.58, s * 0.20), QPointF(s * 0.64, s * 0.28))

    elif name == "palette":
        p.drawEllipse(QRectF(s * 0.18, s * 0.18, s * 0.64, s * 0.64))
        p.setBrush(col)
        p.setPen(Qt.PenStyle.NoPen)
        p.drawEllipse(QPointF(s * 0.38, s * 0.38), s * 0.06, s * 0.06)
        p.drawEllipse(QPointF(s * 0.58, s * 0.36), s * 0.06, s * 0.06)
        p.drawEllipse(QPointF(s * 0.36, s * 0.58), s * 0.06, s * 0.06)
        p.drawEllipse(QPointF(s * 0.60, s * 0.58), s * 0.08, s * 0.08)

    elif name == "gemini":
        # Estrella de 4 puntas estilo Gemini
        p.setBrush(col)
        p.setPen(Qt.PenStyle.NoPen)
        cx, cy = s * 0.5, s * 0.5
        r_out = s * 0.36
        r_in = s * 0.11
        star = QPainterPath()
        star.moveTo(cx, cy - r_out)
        star.quadTo(cx + r_in * 0.4, cy - r_in * 0.4, cx + r_out, cy)
        star.quadTo(cx + r_in * 0.4, cy + r_in * 0.4, cx, cy + r_out)
        star.quadTo(cx - r_in * 0.4, cy + r_in * 0.4, cx - r_out, cy)
        star.quadTo(cx - r_in * 0.4, cy - r_in * 0.4, cx, cy - r_out)
        p.drawPath(star)

    elif name == "shelf":
        # Estante / bandeja de archivos + OCR
        p.drawRoundedRect(QRectF(s * 0.18, s * 0.24, s * 0.64, s * 0.54), 3.5, 3.5)
        p.drawLine(QPointF(s * 0.18, s * 0.56), QPointF(s * 0.36, s * 0.56))
        p.drawLine(QPointF(s * 0.36, s * 0.56), QPointF(s * 0.42, s * 0.65))
        p.drawLine(QPointF(s * 0.42, s * 0.65), QPointF(s * 0.58, s * 0.65))
        p.drawLine(QPointF(s * 0.58, s * 0.65), QPointF(s * 0.64, s * 0.56))
        p.drawLine(QPointF(s * 0.64, s * 0.56), QPointF(s * 0.82, s * 0.56))

    elif name == "ocr":
        # Esquinas de escaneo + líneas de texto
        p.drawLine(QPointF(s * 0.18, s * 0.32), QPointF(s * 0.18, s * 0.18))
        p.drawLine(QPointF(s * 0.18, s * 0.18), QPointF(s * 0.32, s * 0.18))
        p.drawLine(QPointF(s * 0.68, s * 0.18), QPointF(s * 0.82, s * 0.18))
        p.drawLine(QPointF(s * 0.82, s * 0.18), QPointF(s * 0.82, s * 0.32))
        p.drawLine(QPointF(s * 0.18, s * 0.68), QPointF(s * 0.18, s * 0.82))
        p.drawLine(QPointF(s * 0.18, s * 0.82), QPointF(s * 0.32, s * 0.82))
        p.drawLine(QPointF(s * 0.68, s * 0.82), QPointF(s * 0.82, s * 0.82))
        p.drawLine(QPointF(s * 0.82, s * 0.82), QPointF(s * 0.82, s * 0.68))
        p.drawLine(QPointF(s * 0.32, s * 0.40), QPointF(s * 0.68, s * 0.40))
        p.drawLine(QPointF(s * 0.32, s * 0.52), QPointF(s * 0.68, s * 0.52))
        p.drawLine(QPointF(s * 0.32, s * 0.64), QPointF(s * 0.56, s * 0.64))

    elif name == "bell":
        # Campana de notificaciones en tiempo real
        path = QPainterPath()
        path.moveTo(s * 0.24, s * 0.68)
        path.lineTo(s * 0.29, s * 0.45)
        path.quadTo(s * 0.32, s * 0.22, s * 0.50, s * 0.22)
        path.quadTo(s * 0.68, s * 0.22, s * 0.71, s * 0.45)
        path.lineTo(s * 0.76, s * 0.68)
        path.closeSubpath()
        p.drawPath(path)
        p.drawLine(QPointF(s * 0.50, s * 0.15), QPointF(s * 0.50, s * 0.22))
        p.drawArc(QRectF(s * 0.40, s * 0.66, s * 0.20, s * 0.16), 0, -180 * 16)

    elif name == "pin":
        p.drawLine(QPointF(s * 0.36, s * 0.24), QPointF(s * 0.64, s * 0.24))
        p.drawLine(QPointF(s * 0.40, s * 0.24), QPointF(s * 0.34, s * 0.54))
        p.drawLine(QPointF(s * 0.60, s * 0.24), QPointF(s * 0.66, s * 0.54))
        p.drawLine(QPointF(s * 0.28, s * 0.54), QPointF(s * 0.72, s * 0.54))
        p.drawLine(QPointF(s * 0.50, s * 0.54), QPointF(s * 0.50, s * 0.82))

    elif name == "collapse":
        path = QPainterPath()
        path.moveTo(s * 0.26, s * 0.60)
        path.lineTo(s * 0.50, s * 0.36)
        path.lineTo(s * 0.74, s * 0.60)
        p.drawPath(path)

    elif name == "trash":
        p.drawLine(QPointF(s * 0.24, s * 0.30), QPointF(s * 0.76, s * 0.30))
        p.drawLine(QPointF(s * 0.40, s * 0.22), QPointF(s * 0.60, s * 0.22))
        p.drawRoundedRect(QRectF(s * 0.30, s * 0.30, s * 0.40, s * 0.48), 2.0, 2.0)
        p.drawLine(QPointF(s * 0.43, s * 0.41), QPointF(s * 0.43, s * 0.67))
        p.drawLine(QPointF(s * 0.57, s * 0.41), QPointF(s * 0.57, s * 0.67))

    elif name == "copy":
        p.drawRoundedRect(QRectF(s * 0.34, s * 0.34, s * 0.46, s * 0.46), 2.5, 2.5)
        path = QPainterPath()
        path.moveTo(s * 0.26, s * 0.62)
        path.lineTo(s * 0.22, s * 0.62)
        path.lineTo(s * 0.22, s * 0.22)
        path.lineTo(s * 0.62, s * 0.22)
        path.lineTo(s * 0.62, s * 0.28)
        p.drawPath(path)

    elif name == "gear":
        c = QPointF(s * 0.5, s * 0.5)
        p.drawEllipse(c, s * 0.14, s * 0.14)
        p.drawEllipse(c, s * 0.27, s * 0.27)
        for k in range(8):
            a = math.radians(k * 45.0)
            p.drawLine(
                QPointF(c.x() + math.cos(a) * s * 0.30, c.y() + math.sin(a) * s * 0.30),
                QPointF(c.x() + math.cos(a) * s * 0.40, c.y() + math.sin(a) * s * 0.40),
            )

    elif name == "lyrics":
        for yy, ww in ((0.30, 0.56), (0.50, 0.40), (0.70, 0.50)):
            p.drawLine(QPointF(s * (0.5 - ww / 2), s * yy), QPointF(s * (0.5 + ww / 2), s * yy))

    elif name in ("vol_down", "vol_up", "vol_mute"):
        spk = QPainterPath()
        spk.moveTo(s * 0.18, s * 0.42)
        spk.lineTo(s * 0.32, s * 0.42)
        spk.lineTo(s * 0.48, s * 0.28)
        spk.lineTo(s * 0.48, s * 0.72)
        spk.lineTo(s * 0.32, s * 0.58)
        spk.lineTo(s * 0.18, s * 0.58)
        spk.closeSubpath()
        p.drawPath(spk)
        if name == "vol_down":
            p.drawLine(QPointF(s * 0.62, s * 0.5), QPointF(s * 0.82, s * 0.5))
        elif name == "vol_up":
            p.drawLine(QPointF(s * 0.62, s * 0.5), QPointF(s * 0.82, s * 0.5))
            p.drawLine(QPointF(s * 0.72, s * 0.40), QPointF(s * 0.72, s * 0.60))
        else:
            p.drawLine(QPointF(s * 0.62, s * 0.40), QPointF(s * 0.82, s * 0.60))
            p.drawLine(QPointF(s * 0.82, s * 0.40), QPointF(s * 0.62, s * 0.60))

    elif name == "orb":
        c = QPointF(s * 0.5, s * 0.5)
        p.drawEllipse(c, s * 0.30, s * 0.30)
        p.setBrush(col)
        p.setPen(Qt.PenStyle.NoPen)
        p.drawEllipse(c, s * 0.12, s * 0.12)

    elif name == "minimal":
        p.drawRoundedRect(QRectF(s * 0.16, s * 0.28, s * 0.68, s * 0.44), 4.0, 4.0)
        p.drawLine(QPointF(s * 0.30, s * 0.50), QPointF(s * 0.70, s * 0.50))

    elif name == "expand_out":
        p.drawLine(QPointF(s * 0.28, s * 0.72), QPointF(s * 0.74, s * 0.26))
        p.drawLine(QPointF(s * 0.46, s * 0.26), QPointF(s * 0.74, s * 0.26))
        p.drawLine(QPointF(s * 0.74, s * 0.26), QPointF(s * 0.74, s * 0.54))

    elif name == "snow":
        c = QPointF(s * 0.5, s * 0.5)
        for deg in (0, 60, 120):
            rad = math.radians(deg)
            dx, dy = math.cos(rad) * s * 0.34, math.sin(rad) * s * 0.34
            p.drawLine(QPointF(c.x() - dx, c.y() - dy), QPointF(c.x() + dx, c.y() + dy))
        p.setBrush(col)
        p.setPen(Qt.PenStyle.NoPen)
        p.drawEllipse(c, s * 0.08, s * 0.08)

    elif name == "chevron_down":
        path = QPainterPath()
        path.moveTo(s * 0.26, s * 0.38)
        path.lineTo(s * 0.50, s * 0.64)
        path.lineTo(s * 0.74, s * 0.38)
        p.drawPath(path)

    elif name == "chevron_right":
        path = QPainterPath()
        path.moveTo(s * 0.38, s * 0.26)
        path.lineTo(s * 0.64, s * 0.50)
        path.lineTo(s * 0.38, s * 0.74)
        p.drawPath(path)

    elif name == "chevron_left":
        path = QPainterPath()
        path.moveTo(s * 0.62, s * 0.26)
        path.lineTo(s * 0.36, s * 0.50)
        path.lineTo(s * 0.62, s * 0.74)
        p.drawPath(path)

    elif name == "refresh":
        p.drawArc(QRectF(s * 0.20, s * 0.20, s * 0.60, s * 0.60), 35 * 16, 285 * 16)
        p.drawLine(QPointF(s * 0.66, s * 0.20), QPointF(s * 0.78, s * 0.32))
        p.drawLine(QPointF(s * 0.66, s * 0.36), QPointF(s * 0.78, s * 0.32))

    elif name == "video":
        p.drawRoundedRect(QRectF(s * 0.14, s * 0.30, s * 0.48, s * 0.40), 3.0, 3.0)
        cam = QPainterPath()
        cam.moveTo(s * 0.64, s * 0.42)
        cam.lineTo(s * 0.84, s * 0.31)
        cam.lineTo(s * 0.84, s * 0.69)
        cam.lineTo(s * 0.64, s * 0.58)
        cam.closeSubpath()
        p.drawPath(cam)

    elif name == "eye":
        eye = QPainterPath()
        eye.moveTo(s * 0.14, s * 0.50)
        eye.quadTo(s * 0.50, s * 0.20, s * 0.86, s * 0.50)
        eye.quadTo(s * 0.50, s * 0.80, s * 0.14, s * 0.50)
        p.drawPath(eye)
        p.setBrush(col)
        p.drawEllipse(QPointF(s * 0.50, s * 0.50), s * 0.10, s * 0.10)

    elif name == "upload_drop":
        p.drawLine(QPointF(s * 0.50, s * 0.20), QPointF(s * 0.50, s * 0.62))
        p.drawLine(QPointF(s * 0.34, s * 0.48), QPointF(s * 0.50, s * 0.64))
        p.drawLine(QPointF(s * 0.66, s * 0.48), QPointF(s * 0.50, s * 0.64))
        p.drawLine(QPointF(s * 0.22, s * 0.78), QPointF(s * 0.78, s * 0.78))

    elif name == "bluetooth":
        p.drawLine(QPointF(s * 0.50, s * 0.16), QPointF(s * 0.50, s * 0.84))
        p.drawLine(QPointF(s * 0.50, s * 0.16), QPointF(s * 0.74, s * 0.34))
        p.drawLine(QPointF(s * 0.74, s * 0.34), QPointF(s * 0.30, s * 0.66))
        p.drawLine(QPointF(s * 0.50, s * 0.84), QPointF(s * 0.74, s * 0.66))
        p.drawLine(QPointF(s * 0.74, s * 0.66), QPointF(s * 0.30, s * 0.34))

    elif name == "gamepad":
        p.drawRoundedRect(QRectF(s * 0.14, s * 0.30, s * 0.72, s * 0.42), s * 0.18, s * 0.18)
        p.drawLine(QPointF(s * 0.28, s * 0.51), QPointF(s * 0.40, s * 0.51))
        p.drawLine(QPointF(s * 0.34, s * 0.45), QPointF(s * 0.34, s * 0.57))
        p.setBrush(col)
        p.drawEllipse(QPointF(s * 0.63, s * 0.47), s * 0.04, s * 0.04)
        p.drawEllipse(QPointF(s * 0.71, s * 0.54), s * 0.04, s * 0.04)

    elif name == "monitor":
        p.drawRoundedRect(QRectF(s * 0.14, s * 0.20, s * 0.72, s * 0.48), 2.5, 2.5)
        p.drawLine(QPointF(s * 0.50, s * 0.68), QPointF(s * 0.50, s * 0.80))
        p.drawLine(QPointF(s * 0.32, s * 0.80), QPointF(s * 0.68, s * 0.80))

    elif name == "tv":
        p.drawRoundedRect(QRectF(s * 0.12, s * 0.22, s * 0.76, s * 0.48), 2.5, 2.5)
        p.drawLine(QPointF(s * 0.34, s * 0.78), QPointF(s * 0.66, s * 0.78))
        p.drawLine(QPointF(s * 0.42, s * 0.70), QPointF(s * 0.38, s * 0.78))
        p.drawLine(QPointF(s * 0.58, s * 0.70), QPointF(s * 0.62, s * 0.78))

    elif name == "cpu":
        p.drawRoundedRect(QRectF(s * 0.28, s * 0.28, s * 0.44, s * 0.44), 2.5, 2.5)
        for pos in (0.38, 0.50, 0.62):
            p.drawLine(QPointF(s * pos, s * 0.16), QPointF(s * pos, s * 0.28))
            p.drawLine(QPointF(s * pos, s * 0.72), QPointF(s * pos, s * 0.84))
            p.drawLine(QPointF(s * 0.16, s * pos), QPointF(s * 0.28, s * pos))
            p.drawLine(QPointF(s * 0.72, s * pos), QPointF(s * 0.84, s * pos))

    elif name == "alert":
        tri = QPainterPath()
        tri.moveTo(s * 0.50, s * 0.16)
        tri.lineTo(s * 0.86, s * 0.82)
        tri.lineTo(s * 0.14, s * 0.82)
        tri.closeSubpath()
        p.drawPath(tri)
        p.drawLine(QPointF(s * 0.50, s * 0.40), QPointF(s * 0.50, s * 0.58))
        p.setBrush(col)
        p.drawEllipse(QPointF(s * 0.50, s * 0.70), s * 0.035, s * 0.035)

    elif name == "headphones":
        arc = QPainterPath()
        arc.moveTo(s * 0.22, s * 0.56)
        arc.cubicTo(s * 0.22, s * 0.20, s * 0.78, s * 0.20, s * 0.78, s * 0.56)
        p.drawPath(arc)
        p.drawRoundedRect(QRectF(s * 0.16, s * 0.54, s * 0.14, s * 0.24), 3.0, 3.0)
        p.drawRoundedRect(QRectF(s * 0.70, s * 0.54, s * 0.14, s * 0.24), 3.0, 3.0)

    elif name == "playnite":
        p.drawRoundedRect(QRectF(s * 0.16, s * 0.18, s * 0.68, s * 0.64), 4.0, 4.0)
        tri = QPainterPath()
        tri.moveTo(s * 0.40, s * 0.34)
        tri.lineTo(s * 0.68, s * 0.50)
        tri.lineTo(s * 0.40, s * 0.66)
        tri.closeSubpath()
        p.setBrush(col)
        p.drawPath(tri)

    elif name == "download":
        p.drawLine(QPointF(s * 0.50, s * 0.18), QPointF(s * 0.50, s * 0.64))
        p.drawLine(QPointF(s * 0.33, s * 0.48), QPointF(s * 0.50, s * 0.65))
        p.drawLine(QPointF(s * 0.67, s * 0.48), QPointF(s * 0.50, s * 0.65))
        p.drawLine(QPointF(s * 0.22, s * 0.80), QPointF(s * 0.78, s * 0.80))


    elif name == "plus":
        p.drawLine(QPointF(s * 0.50, s * 0.22), QPointF(s * 0.50, s * 0.78))
        p.drawLine(QPointF(s * 0.22, s * 0.50), QPointF(s * 0.78, s * 0.50))

    elif name == "check":
        chk = QPainterPath()
        chk.moveTo(s * 0.22, s * 0.52)
        chk.lineTo(s * 0.42, s * 0.72)
        chk.lineTo(s * 0.78, s * 0.30)
        p.drawPath(chk)

    elif name == "close":
        p.drawLine(QPointF(s * 0.26, s * 0.26), QPointF(s * 0.74, s * 0.74))
        p.drawLine(QPointF(s * 0.74, s * 0.26), QPointF(s * 0.26, s * 0.74))

    elif name == "minimize":
        p.drawLine(QPointF(s * 0.22, s * 0.52), QPointF(s * 0.78, s * 0.52))

    elif name == "target":
        c = QPointF(s * 0.50, s * 0.50)
        p.drawEllipse(c, s * 0.30, s * 0.30)
        p.setBrush(col)
        p.setPen(Qt.PenStyle.NoPen)
        p.drawEllipse(c, s * 0.11, s * 0.11)

    elif name == "thermometer":
        p.drawRoundedRect(QRectF(s * 0.40, s * 0.16, s * 0.20, s * 0.46), s * 0.10, s * 0.10)
        p.drawEllipse(QPointF(s * 0.50, s * 0.70), s * 0.15, s * 0.15)
        p.drawLine(QPointF(s * 0.50, s * 0.36), QPointF(s * 0.50, s * 0.68))
        p.setBrush(col)
        p.setPen(Qt.PenStyle.NoPen)
        p.drawEllipse(QPointF(s * 0.50, s * 0.70), s * 0.08, s * 0.08)

    elif name == "external_link":
        p.drawLine(QPointF(s * 0.30, s * 0.70), QPointF(s * 0.72, s * 0.28))
        p.drawLine(QPointF(s * 0.44, s * 0.28), QPointF(s * 0.72, s * 0.28))
        p.drawLine(QPointF(s * 0.72, s * 0.28), QPointF(s * 0.72, s * 0.56))

    elif name == "book":
        p.drawLine(QPointF(s * 0.50, s * 0.28), QPointF(s * 0.50, s * 0.78))
        left_p = QPainterPath()
        left_p.moveTo(s * 0.50, s * 0.28)
        left_p.quadTo(s * 0.34, s * 0.20, s * 0.16, s * 0.26)
        left_p.lineTo(s * 0.16, s * 0.74)
        left_p.quadTo(s * 0.34, s * 0.68, s * 0.50, s * 0.78)
        p.drawPath(left_p)
        right_p = QPainterPath()
        right_p.moveTo(s * 0.50, s * 0.28)
        right_p.quadTo(s * 0.66, s * 0.20, s * 0.84, s * 0.26)
        right_p.lineTo(s * 0.84, s * 0.74)
        right_p.quadTo(s * 0.66, s * 0.68, s * 0.50, s * 0.78)
        p.drawPath(right_p)

    elif name == "code":
        left_b = QPainterPath()
        left_b.moveTo(s * 0.34, s * 0.30)
        left_b.lineTo(s * 0.16, s * 0.50)
        left_b.lineTo(s * 0.34, s * 0.70)
        p.drawPath(left_b)
        right_b = QPainterPath()
        right_b.moveTo(s * 0.66, s * 0.30)
        right_b.lineTo(s * 0.84, s * 0.50)
        right_b.lineTo(s * 0.66, s * 0.70)
        p.drawPath(right_b)
        p.drawLine(QPointF(s * 0.55, s * 0.24), QPointF(s * 0.45, s * 0.76))

    elif name == "edit":
        body = QPainterPath()
        body.moveTo(s * 0.22, s * 0.78)
        body.lineTo(s * 0.28, s * 0.58)
        body.lineTo(s * 0.66, s * 0.20)
        body.lineTo(s * 0.80, s * 0.34)
        body.lineTo(s * 0.42, s * 0.72)
        body.closeSubpath()
        p.drawPath(body)
        p.drawLine(QPointF(s * 0.58, s * 0.28), QPointF(s * 0.72, s * 0.42))

    elif name == "folder":
        fld = QPainterPath()
        fld.moveTo(s * 0.16, s * 0.30)
        fld.lineTo(s * 0.42, s * 0.30)
        fld.lineTo(s * 0.50, s * 0.38)
        fld.lineTo(s * 0.84, s * 0.38)
        fld.lineTo(s * 0.84, s * 0.76)
        fld.lineTo(s * 0.16, s * 0.76)
        fld.closeSubpath()
        p.drawPath(fld)

    elif name == "extract":
        p.drawRoundedRect(QRectF(s * 0.18, s * 0.42, s * 0.64, s * 0.38), 2.5, 2.5)
        p.drawLine(QPointF(s * 0.50, s * 0.62), QPointF(s * 0.50, s * 0.18))
        p.drawLine(QPointF(s * 0.34, s * 0.34), QPointF(s * 0.50, s * 0.18))
        p.drawLine(QPointF(s * 0.66, s * 0.34), QPointF(s * 0.50, s * 0.18))

    elif name == "coffee":
        p.drawRoundedRect(QRectF(s * 0.20, s * 0.40, s * 0.48, s * 0.38), 3.0, 3.0)
        handle = QPainterPath()
        handle.moveTo(s * 0.68, s * 0.46)
        handle.quadTo(s * 0.84, s * 0.54, s * 0.68, s * 0.66)
        p.drawPath(handle)
        p.drawLine(QPointF(s * 0.34, s * 0.28), QPointF(s * 0.34, s * 0.18))
        p.drawLine(QPointF(s * 0.50, s * 0.30), QPointF(s * 0.50, s * 0.18))
        p.drawLine(QPointF(s * 0.18, s * 0.82), QPointF(s * 0.72, s * 0.82))

    elif name == "mic":
        p.drawRoundedRect(QRectF(s * 0.36, s * 0.18, s * 0.28, s * 0.40), s * 0.14, s * 0.14)
        arc = QPainterPath()
        arc.moveTo(s * 0.24, s * 0.48)
        arc.cubicTo(s * 0.24, s * 0.74, s * 0.76, s * 0.74, s * 0.76, s * 0.48)
        p.drawPath(arc)
        p.drawLine(QPointF(s * 0.50, s * 0.68), QPointF(s * 0.50, s * 0.84))
        p.drawLine(QPointF(s * 0.36, s * 0.84), QPointF(s * 0.64, s * 0.84))

    elif name == "mic_off":
        p.drawRoundedRect(QRectF(s * 0.36, s * 0.18, s * 0.28, s * 0.40), s * 0.14, s * 0.14)
        arc = QPainterPath()
        arc.moveTo(s * 0.24, s * 0.48)
        arc.cubicTo(s * 0.24, s * 0.74, s * 0.76, s * 0.74, s * 0.76, s * 0.48)
        p.drawPath(arc)
        p.drawLine(QPointF(s * 0.50, s * 0.68), QPointF(s * 0.50, s * 0.84))
        p.drawLine(QPointF(s * 0.18, s * 0.20), QPointF(s * 0.82, s * 0.82))

    elif name == "phone_off":
        handset = QPainterPath()
        handset.moveTo(s * 0.16, s * 0.56)
        handset.cubicTo(s * 0.34, s * 0.38, s * 0.66, s * 0.38, s * 0.84, s * 0.56)
        p.drawPath(handset)
        p.drawLine(QPointF(s * 0.16, s * 0.56), QPointF(s * 0.26, s * 0.66))
        p.drawLine(QPointF(s * 0.84, s * 0.56), QPointF(s * 0.74, s * 0.66))
        p.drawLine(QPointF(s * 0.20, s * 0.22), QPointF(s * 0.80, s * 0.80))

    elif name == "discord":
        p.setPen(Qt.PenStyle.NoPen)
        body = QPainterPath()
        body.moveTo(s * 0.28, s * 0.24)
        body.quadTo(s * 0.50, s * 0.20, s * 0.72, s * 0.24)
        body.cubicTo(s * 0.82, s * 0.36, s * 0.86, s * 0.56, s * 0.82, s * 0.74)
        body.quadTo(s * 0.72, s * 0.82, s * 0.62, s * 0.80)
        body.lineTo(s * 0.57, s * 0.73)
        body.quadTo(s * 0.50, s * 0.75, s * 0.43, s * 0.73)
        body.lineTo(s * 0.38, s * 0.80)
        body.quadTo(s * 0.28, s * 0.82, s * 0.18, s * 0.74)
        body.cubicTo(s * 0.14, s * 0.56, s * 0.18, s * 0.36, s * 0.28, s * 0.24)
        body.closeSubpath()
        eyes = QPainterPath()
        eyes.addEllipse(QPointF(s * 0.38, s * 0.53), s * 0.085, s * 0.095)
        eyes.addEllipse(QPointF(s * 0.62, s * 0.53), s * 0.085, s * 0.095)
        p.setBrush(col)
        p.drawPath(body.subtracted(eyes))

    elif name == "steam":
        p.setPen(QPen(col, max(1.4, s * 0.085), Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawEllipse(QRectF(s * 0.12, s * 0.12, s * 0.76, s * 0.76))
        p.drawEllipse(QPointF(s * 0.62, s * 0.40), s * 0.14, s * 0.14)
        p.drawEllipse(QPointF(s * 0.38, s * 0.65), s * 0.10, s * 0.10)
        p.drawLine(QPointF(s * 0.16, s * 0.54), QPointF(s * 0.31, s * 0.62))
        p.drawLine(QPointF(s * 0.46, s * 0.59), QPointF(s * 0.55, s * 0.50))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(col)
        p.drawEllipse(QPointF(s * 0.62, s * 0.40), s * 0.06, s * 0.06)

    elif name == "epic":
        shield = QPainterPath()
        shield.moveTo(s * 0.22, s * 0.16)
        shield.lineTo(s * 0.78, s * 0.16)
        shield.lineTo(s * 0.78, s * 0.64)
        shield.lineTo(s * 0.50, s * 0.86)
        shield.lineTo(s * 0.22, s * 0.64)
        shield.closeSubpath()
        p.drawPath(shield)
        p.drawLine(QPointF(s * 0.36, s * 0.34), QPointF(s * 0.64, s * 0.34))
        p.drawLine(QPointF(s * 0.36, s * 0.34), QPointF(s * 0.36, s * 0.60))
        p.drawLine(QPointF(s * 0.36, s * 0.47), QPointF(s * 0.58, s * 0.47))
        p.drawLine(QPointF(s * 0.36, s * 0.60), QPointF(s * 0.64, s * 0.60))

    elif name == "youtube":
        p.setPen(Qt.PenStyle.NoPen)
        pill = QPainterPath()
        pill.addRoundedRect(QRectF(s * 0.12, s * 0.24, s * 0.76, s * 0.52), s * 0.16, s * 0.16)
        tri = QPainterPath()
        tri.moveTo(s * 0.43, s * 0.38)
        tri.lineTo(s * 0.65, s * 0.50)
        tri.lineTo(s * 0.43, s * 0.62)
        tri.closeSubpath()
        p.setBrush(col)
        p.drawPath(pill.subtracted(tri))

    elif name == "obs":
        p.drawEllipse(QRectF(s * 0.16, s * 0.16, s * 0.68, s * 0.68))
        p.setBrush(col)
        p.setPen(Qt.PenStyle.NoPen)
        for deg in (90, 210, 330):
            rad = math.radians(deg)
            p.drawEllipse(
                QPointF(s * 0.50 + math.cos(rad) * s * 0.15, s * 0.50 - math.sin(rad) * s * 0.15),
                s * 0.11,
                s * 0.11,
            )

    p.end()
    return px


def draw_icon_pixmap(name: str, size: int = 20, color: str = "#FFFFFF", dpr: float = 2.0) -> QPixmap:
    """Dibuja un icono vectorial nítido HiDPI usando caché LRU acotada."""
    return _draw_icon_pixmap_cached(name, max(1, int(size)), color, _normalize_dpr(dpr))


draw_icon_pixmap.cache_info = _draw_icon_pixmap_cached.cache_info  # type: ignore[attr-defined]
draw_icon_pixmap.cache_clear = _draw_icon_pixmap_cached.cache_clear  # type: ignore[attr-defined]


@functools.lru_cache(maxsize=96)
def _draw_battery_pixmap_cached(
    percent: int | None,
    color: str,
    width: int,
    height: int,
    dpr: float,
) -> QPixmap:
    """Dibuja y cachea un indicador minimalista monocromático de batería HiDPI."""
    pw = max(1, int(round(width * dpr)))
    ph = max(1, int(round(height * dpr)))
    px = QPixmap(pw, ph)
    px.setDevicePixelRatio(dpr)
    px.fill(Qt.GlobalColor.transparent)
    p = QPainter(px)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    col = parse_css_color(color, "#F5F5F7")
    outline = QColor(col.red(), col.green(), col.blue(), 175)
    body = QRectF(0.8, 0.8, width - 4.0, height - 1.6)
    p.setPen(QPen(outline, 1.0))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawRoundedRect(body, 2.5, 2.5)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(outline)
    p.drawRoundedRect(QRectF(body.right() + 0.8, height * 0.30, 1.8, height * 0.40), 0.8, 0.8)
    if percent is not None:
        pct = max(0, min(100, int(percent)))
        inner = body.adjusted(1.7, 1.7, -1.7, -1.7)
        fill_w = max(1.5 if pct > 0 else 0.0, inner.width() * (pct / 100.0))
        if fill_w > 0.0:
            fill_col = QColor("#E57373") if pct <= 15 else (QColor("#EAB365") if pct <= 30 else col)
            p.setBrush(fill_col)
            p.drawRoundedRect(QRectF(inner.left(), inner.top(), fill_w, inner.height()), 1.2, 1.2)
    p.end()
    return px


def draw_battery_pixmap(
    percent: int | None,
    color: str = "#F5F5F7",
    width: int = 22,
    height: int = 11,
    dpr: float = 2.0,
) -> QPixmap:
    """Dibuja un indicador minimalista monocromático de batería HiDPI."""
    pct_key = None if percent is None else max(0, min(100, int(percent)))
    return _draw_battery_pixmap_cached(pct_key, color, max(1, int(width)), max(1, int(height)), _normalize_dpr(dpr))


draw_battery_pixmap.cache_info = _draw_battery_pixmap_cached.cache_info  # type: ignore[attr-defined]
draw_battery_pixmap.cache_clear = _draw_battery_pixmap_cached.cache_clear  # type: ignore[attr-defined]


_FILE_TYPE_COLORS: dict[str, tuple[str, str]] = {
    "pdf": ("#EF4444", "PDF"),
    "doc": ("#3B82F6", "DOC"),
    "docx": ("#3B82F6", "DOC"),
    "xls": ("#22C55E", "XLS"),
    "xlsx": ("#22C55E", "XLS"),
    "csv": ("#10B981", "CSV"),
    "ppt": ("#F97316", "PPT"),
    "pptx": ("#F97316", "PPT"),
    "zip": ("#EAB308", "ZIP"),
    "rar": ("#EAB308", "RAR"),
    "7z": ("#EAB308", "7Z"),
    "py": ("#06B6D4", "PY"),
    "js": ("#FACC15", "JS"),
    "ts": ("#38BDF8", "TS"),
    "json": ("#22D3EE", "JSON"),
    "html": ("#FB923C", "HTML"),
    "css": ("#60A5FA", "CSS"),
    "rs": ("#F97316", "RS"),
    "mp3": ("#A855F7", "MP3"),
    "wav": ("#A855F7", "WAV"),
    "flac": ("#A855F7", "FLAC"),
    "mp4": ("#EC4899", "MP4"),
    "mkv": ("#EC4899", "MKV"),
    "mov": ("#EC4899", "MOV"),
    "txt": ("#94A3B8", "TXT"),
    "md": ("#94A3B8", "MD"),
    "ics": ("#0EA5E9", "ICS"),
}


@functools.lru_cache(maxsize=96)
def _draw_file_type_pixmap_cached(ext: str, size: int, dpr: float) -> QPixmap:
    """Dibuja y cachea un icono vectorial pulido estilo Nusa según la extensión."""
    clean = ext.lstrip(".").lower()
    bg_hex, tag = _FILE_TYPE_COLORS.get(clean, ("#6366F1", (clean[:4].upper() or "FILE")))
    pw = max(1, int(round(size * dpr)))
    px = QPixmap(pw, pw)
    px.setDevicePixelRatio(dpr)
    px.fill(Qt.GlobalColor.transparent)

    p = QPainter(px)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    s = float(size)
    accent = QColor(bg_hex)

    if clean == "folder":
        # Icono vectorial de carpeta (#F59E0B)
        tab_p = QPainterPath()
        tab_p.moveTo(s * 0.12, s * 0.34)
        tab_p.lineTo(s * 0.12, s * 0.24)
        tab_p.quadTo(s * 0.12, s * 0.18, s * 0.19, s * 0.18)
        tab_p.lineTo(s * 0.40, s * 0.18)
        tab_p.lineTo(s * 0.48, s * 0.28)
        tab_p.lineTo(s * 0.81, s * 0.28)
        tab_p.quadTo(s * 0.88, s * 0.28, s * 0.88, s * 0.35)
        tab_p.lineTo(s * 0.88, s * 0.40)
        tab_p.lineTo(s * 0.12, s * 0.40)
        tab_p.closeSubpath()
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#D97706"))
        p.drawPath(tab_p)

        body = QRectF(s * 0.10, s * 0.32, s * 0.80, s * 0.52)
        p.setPen(QPen(QColor(255, 255, 255, 55), 1.0))
        p.setBrush(QColor("#F59E0B"))
        p.drawRoundedRect(body, max(3.0, s * 0.10), max(3.0, s * 0.10))
        p.end()
        return px

    # Hoja con esquina doblada
    doc = QPainterPath()
    left, top, right, bot = s * 0.16, s * 0.08, s * 0.84, s * 0.92
    fold = s * 0.22
    doc.moveTo(left + 3, top)
    doc.lineTo(right - fold, top)
    doc.lineTo(right, top + fold)
    doc.lineTo(right, bot - 3)
    doc.quadTo(right, bot, right - 3, bot)
    doc.lineTo(left + 3, bot)
    doc.quadTo(left, bot, left, bot - 3)
    doc.lineTo(left, top + 3)
    doc.quadTo(left, top, left + 3, top)
    doc.closeSubpath()

    p.setPen(QPen(QColor(255, 255, 255, 48), 1.0))
    p.setBrush(QColor(24, 30, 44, 235))
    p.drawPath(doc)

    # Triángulo esquina doblada
    fold_p = QPainterPath()
    fold_p.moveTo(right - fold, top)
    fold_p.lineTo(right - fold, top + fold)
    fold_p.lineTo(right, top + fold)
    fold_p.closeSubpath()
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(255, 255, 255, 55))
    p.drawPath(fold_p)

    # Pastilla de color con extensión
    badge_rect = QRectF(s * 0.12, s * 0.52, s * 0.76, s * 0.30)
    p.setBrush(accent)
    p.drawRoundedRect(badge_rect, 4.0, 4.0)

    f = QFont("Segoe UI", 8)
    f.setPixelSize(max(7, int(s * 0.22)))
    f.setBold(True)
    p.setFont(f)
    p.setPen(QColor("#FFFFFF"))
    p.drawText(badge_rect, Qt.AlignmentFlag.AlignCenter, tag[:4])
    p.end()
    return px


def draw_file_type_pixmap(ext: str, size: int = 32, dpr: float = 2.0) -> QPixmap:
    """Dibuja un icono vectorial pulido estilo Nusa usando caché LRU HiDPI."""
    return _draw_file_type_pixmap_cached(ext.lstrip(".").lower(), max(1, int(size)), _normalize_dpr(dpr))


draw_file_type_pixmap.cache_info = _draw_file_type_pixmap_cached.cache_info  # type: ignore[attr-defined]
draw_file_type_pixmap.cache_clear = _draw_file_type_pixmap_cached.cache_clear  # type: ignore[attr-defined]


@functools.lru_cache(maxsize=160)
def _get_icon_cached(name: str, size: int, color: str, dpr: float) -> QIcon:
    return QIcon(_draw_icon_pixmap_cached(name, size, color, dpr))


def get_icon(name: str, size: int = 18, color: str = "#FFFFFF", dpr: float = 2.0) -> QIcon:
    """Devuelve un QIcon cacheado HiDPI sobre el pixmap LRU."""
    return _get_icon_cached(name, max(1, int(size)), color, _normalize_dpr(dpr))


get_icon.cache_info = _get_icon_cached.cache_info  # type: ignore[attr-defined]
get_icon.cache_clear = _get_icon_cached.cache_clear  # type: ignore[attr-defined]


def wmo_to_icon_name(code: int, is_day: bool = True) -> str:
    """Convierte código WMO de Open-Meteo a nombre de icono."""
    if code in (0, 1):
        return "weather_sun" if is_day else "weather_moon"
    if code == 2:
        return "weather_partly"
    if code in (3, 45, 48):
        return "weather_cloud"
    if code in (51, 53, 55, 56, 57, 61, 63, 65, 66, 67, 71, 73, 75, 77, 80, 81, 82, 85, 86):
        return "weather_rain"
    if code in (95, 96, 99):
        return "weather_storm"
    return "weather_cloud"


def wmo_to_spanish(code: int) -> str:
    mapping = {
        0: "Despejado",
        1: "Mayormente despejado",
        2: "Parcialmente nublado",
        3: "Nublado",
        45: "Niebla",
        48: "Niebla densa",
        51: "Llovizna ligera",
        53: "Llovizna moderada",
        55: "Llovizna intensa",
        61: "Lluvia ligera",
        63: "Lluvia moderada",
        65: "Lluvia fuerte",
        71: "Nieve ligera",
        80: "Chubascos ligeros",
        81: "Chubascos",
        82: "Chubascos intensos",
        95: "Tormenta eléctrica",
        96: "Tormenta con granizo",
        99: "Tormenta fuerte",
    }
    return mapping.get(code, "Variable")


_EXE_ICON_PROVIDER = None


@functools.lru_cache(maxsize=24)
def extract_exe_icon_pixmap(exe_path: str, size: int = 24) -> QPixmap:
    """Extrae y cachea el icono nativo de un ejecutable (máx 24 entradas en RAM, sin fugas GDI)."""
    clean = (exe_path or "").strip()
    if not clean:
        return QPixmap()
    try:
        from pathlib import Path
        from PySide6.QtCore import QFileInfo
        from PySide6.QtWidgets import QFileIconProvider

        if not Path(clean).exists():
            return QPixmap()
        global _EXE_ICON_PROVIDER
        if _EXE_ICON_PROVIDER is None:
            _EXE_ICON_PROVIDER = QFileIconProvider()
        icon = _EXE_ICON_PROVIDER.icon(QFileInfo(clean))
        if icon.isNull():
            return QPixmap()
        dpr = 2
        px = icon.pixmap(size * dpr, size * dpr)
        if px.isNull():
            return QPixmap()
        px = px.scaled(
            size * dpr,
            size * dpr,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        px.setDevicePixelRatio(dpr)
        return px
    except Exception:
        return QPixmap()


def clear_icon_caches() -> None:
    """Limpia todas las cachés LRU de iconos y pixmaps HiDPI."""
    _draw_icon_pixmap_cached.cache_clear()
    _draw_battery_pixmap_cached.cache_clear()
    _draw_file_type_pixmap_cached.cache_clear()
    _get_icon_cached.cache_clear()
    extract_exe_icon_pixmap.cache_clear()


def icon_cache_stats() -> dict[str, dict[str, int]]:
    """Devuelve estadísticas hits/misses/currsize/maxsize de las cachés LRU."""
    caches = {
        "icon_pixmap": _draw_icon_pixmap_cached,
        "battery_pixmap": _draw_battery_pixmap_cached,
        "file_type_pixmap": _draw_file_type_pixmap_cached,
        "icon": _get_icon_cached,
        "exe_icon": extract_exe_icon_pixmap,
    }
    stats: dict[str, dict[str, int]] = {}
    for key, fn in caches.items():
        info = fn.cache_info()
        stats[key] = {
            "hits": int(info.hits),
            "misses": int(info.misses),
            "currsize": int(info.currsize),
            "maxsize": int(info.maxsize or 0),
        }
    return stats
