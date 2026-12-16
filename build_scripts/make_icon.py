"""Genera el icono multi-resolución de Ailand (.ico y .png 256px) con QPainter nativo."""

from __future__ import annotations

import os
import struct
from pathlib import Path

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QPointF, QRectF, Qt
from PySide6.QtGui import (
    QColor,
    QGuiApplication,
    QImage,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QRadialGradient,
)

ROOT = Path(__file__).resolve().parent.parent
ASSETS_DIR = ROOT / "assets"


def render_ailand_icon(size: int = 256) -> QImage:
    img = QImage(size, size, QImage.Format.Format_RGBA8888)
    img.fill(Qt.GlobalColor.transparent)

    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

    s = float(size)
    margin = s * 0.06
    card = QRectF(margin, margin, s - 2 * margin, s - 2 * margin)
    radius = s * 0.24

    clip = QPainterPath()
    clip.addRoundedRect(card, radius, radius)
    p.setClipPath(clip)

    # Fondo cristal oscuro con degradado profundo
    bg = QLinearGradient(card.topLeft(), card.bottomRight())
    bg.setColorAt(0.0, QColor("#111629"))
    bg.setColorAt(0.55, QColor("#0B0E1A"))
    bg.setColorAt(1.0, QColor("#070911"))
    p.fillRect(card, bg)

    # Aura púrpura y cian característica
    glow_purple = QRadialGradient(
        QPointF(card.left() + card.width() * 0.28, card.top() + card.height() * 0.26),
        card.width() * 0.72,
    )
    glow_purple.setColorAt(0.0, QColor(168, 85, 247, 155))
    glow_purple.setColorAt(0.55, QColor(124, 58, 237, 45))
    glow_purple.setColorAt(1.0, QColor(0, 0, 0, 0))
    p.fillRect(card, glow_purple)

    glow_cyan = QRadialGradient(
        QPointF(card.right() - card.width() * 0.22, card.bottom() - card.height() * 0.20),
        card.width() * 0.65,
    )
    glow_cyan.setColorAt(0.0, QColor(56, 189, 248, 130))
    glow_cyan.setColorAt(0.55, QColor(14, 165, 233, 35))
    glow_cyan.setColorAt(1.0, QColor(0, 0, 0, 0))
    p.fillRect(card, glow_cyan)

    # Detalle superior estilo Dynamic Island pill
    pill_w = card.width() * 0.44
    pill_h = card.height() * 0.105
    pill_rect = QRectF(
        card.center().x() - pill_w / 2.0,
        card.top() + card.height() * 0.135,
        pill_w,
        pill_h,
    )
    p.setPen(QPen(QColor(255, 255, 255, 55), max(1.0, s * 0.008)))
    p.setBrush(QColor(8, 10, 18, 210))
    p.drawRoundedRect(pill_rect, pill_h / 2.0, pill_h / 2.0)

    # Dos puntitos sutiles de actividad dentro de la píldora superior
    p.setPen(Qt.PenStyle.NoPen)
    dot_r = pill_h * 0.26
    p.setBrush(QColor("#C084FC"))
    p.drawEllipse(QPointF(pill_rect.left() + pill_h * 0.65, pill_rect.center().y()), dot_r, dot_r)
    p.setBrush(QColor("#38BDF8"))
    p.drawEllipse(QPointF(pill_rect.right() - pill_h * 0.65, pill_rect.center().y()), dot_r, dot_r)

    # Anillo luminoso sutil alrededor del emblema central
    cy = card.center().y() + card.height() * 0.06
    cx = card.center().x()
    ring_r = card.width() * 0.27
    ring_grad = QLinearGradient(QPointF(cx - ring_r, cy - ring_r), QPointF(cx + ring_r, cy + ring_r))
    ring_grad.setColorAt(0.0, QColor(192, 132, 252, 165))
    ring_grad.setColorAt(1.0, QColor(56, 189, 248, 165))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.setPen(QPen(ring_grad, max(1.5, s * 0.016)))
    p.drawEllipse(QPointF(cx, cy), ring_r, ring_r)

    # Estrella de 4 puntas Ailand limpia y nítida
    star_r = card.width() * 0.21
    inner_r = star_r * 0.29
    star = QPainterPath()
    star.moveTo(cx, cy - star_r)
    star.quadTo(cx + inner_r * 0.45, cy - inner_r * 0.45, cx + star_r, cy)
    star.quadTo(cx + inner_r * 0.45, cy + inner_r * 0.45, cx, cy + star_r)
    star.quadTo(cx - inner_r * 0.45, cy + inner_r * 0.45, cx - star_r, cy)
    star.quadTo(cx - inner_r * 0.45, cy - inner_r * 0.45, cx, cy - star_r)
    star.closeSubpath()

    star_grad = QLinearGradient(QPointF(cx, cy - star_r), QPointF(cx, cy + star_r))
    star_grad.setColorAt(0.0, QColor("#FFFFFF"))
    star_grad.setColorAt(0.65, QColor("#F3E8FF"))
    star_grad.setColorAt(1.0, QColor("#BAE6FD"))
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(star_grad)
    p.drawPath(star)

    # Borde cristalino exterior
    p.setClipping(False)
    rim = QLinearGradient(card.topLeft(), card.bottomRight())
    rim.setColorAt(0.0, QColor(255, 255, 255, 130))
    rim.setColorAt(0.5, QColor(192, 132, 252, 95))
    rim.setColorAt(1.0, QColor(56, 189, 248, 125))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.setPen(QPen(rim, max(1.5, s * 0.018)))
    p.drawRoundedRect(card.adjusted(1.0, 1.0, -1.0, -1.0), radius, radius)

    p.end()
    return img


def main() -> None:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    _app = QGuiApplication.instance() or QGuiApplication(["make_icon.py"])
    ASSETS_DIR.mkdir(parents=True, exist_ok=True)

    qimg = render_ailand_icon(256)
    png_path = ASSETS_DIR / "ailand_256.png"
    ico_path = ASSETS_DIR / "ailand.ico"

    qimg.save(str(png_path), "PNG")

    ico_sizes = [16, 24, 32, 48, 64, 128, 256]
    png_frames: list[tuple[int, bytes]] = []
    for sz in ico_sizes:
        scaled = qimg if sz == 256 else qimg.scaled(
            sz, sz, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation
        )
        ba = QByteArray()
        buf = QBuffer(ba)
        buf.open(QIODevice.OpenModeFlag.WriteOnly)
        scaled.save(buf, "PNG")
        buf.close()
        png_frames.append((sz, bytes(ba)))

    header = struct.pack("<HHH", 0, 1, len(png_frames))
    offset = 6 + 16 * len(png_frames)
    entries = bytearray()
    payload = bytearray()
    for sz, data in png_frames:
        dim = 0 if sz >= 256 else sz
        entries.extend(struct.pack("<BBBBHHII", dim, dim, 0, 0, 1, 32, len(data), offset))
        payload.extend(data)
        offset += len(data)
    ico_path.write_bytes(header + bytes(entries) + bytes(payload))
    print(f"ICON_READY: {png_path} | {ico_path}")


if __name__ == "__main__":
    main()
