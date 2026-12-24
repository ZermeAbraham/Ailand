"""Helpers visuales y cachés QSS/iconos compartidos del Gamer Hub."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QImage, QPainter, QPainterPath, QPixmap
from PySide6.QtWidgets import QPushButton, QVBoxLayout, QWidget

from app.icons import get_icon

_THERMAL_CARD_QSS = "QFrame#Card { background-color: transparent; border: none; border-radius: 0px; }"
_FLAT_SECTION_QSS = "QFrame { background-color: transparent; border: none; border-radius: 0px; }"


def _round_cover(img: QImage, size: int, radius: int = 10) -> QPixmap:
    dpr = 2
    px_s = size * dpr
    src = QPixmap.fromImage(img).scaled(
        px_s, px_s, Qt.AspectRatioMode.KeepAspectRatioByExpanding, Qt.TransformationMode.SmoothTransformation
    )
    src.setDevicePixelRatio(dpr)
    out = QPixmap(px_s, px_s)
    out.setDevicePixelRatio(dpr)
    out.fill(Qt.GlobalColor.transparent)
    p = QPainter(out)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
    clip = QPainterPath()
    clip.addRoundedRect(0, 0, size, size, radius, radius)
    p.setClipPath(clip)
    sw = src.width() / dpr
    sh = src.height() / dpr
    p.drawPixmap(int(round((size - sw) * 0.5)), int(round((size - sh) * 0.5)), src)
    p.end()
    return out


def _round_cover_rect(img: QImage, w: int, h: int, radius: int = 10) -> QPixmap:
    dpr = 2
    pw, ph = w * dpr, h * dpr
    src = QPixmap.fromImage(img).scaled(
        pw, ph, Qt.AspectRatioMode.KeepAspectRatioByExpanding, Qt.TransformationMode.SmoothTransformation
    )
    src.setDevicePixelRatio(dpr)
    out = QPixmap(pw, ph)
    out.setDevicePixelRatio(dpr)
    out.fill(Qt.GlobalColor.transparent)
    p = QPainter(out)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
    clip = QPainterPath()
    clip.addRoundedRect(0, 0, w, h, radius, radius)
    p.setClipPath(clip)
    sw = src.width() / dpr
    sh = src.height() / dpr
    p.drawPixmap(int(round((w - sw) * 0.5)), int(round((h - sh) * 0.5)), src)
    p.end()
    return out


def _fmt_opt(val: object, suffix: str = "") -> str:
    if val is None:
        return "--"
    if isinstance(val, float):
        return f"{val:.0f}{suffix}"
    return f"{val}{suffix}"


def _fmt_ms(ms: int) -> str:
    sec = max(0, int(ms) // 1000)
    m, s = divmod(sec, 60)
    h, m = divmod(m, 60)
    return f"{h}:{m:02d}:{s:02d}" if h > 0 else f"{m}:{s:02d}"


def _clear_layout_widgets(lay: QVBoxLayout, keep_trailing_stretch: bool = True) -> None:
    limit = 1 if keep_trailing_stretch else 0
    while lay.count() > limit:
        it = lay.takeAt(0)
        w = it.widget()
        if w is not None:
            w.hide()
            w.setParent(None)
            w.deleteLater()


def _apply_cached_style(widget: QWidget, key: object, qss: str) -> None:
    if widget.property("_ailand_style_key") == key:
        return
    widget.setProperty("_ailand_style_key", key)
    widget.setStyleSheet(qss)


def _apply_cached_icon(btn: QPushButton, key: object, icon_name: str, size: int, color: str) -> None:
    if btn.property("_ailand_icon_key") == key:
        return
    btn.setProperty("_ailand_icon_key", key)
    btn.setIcon(get_icon(icon_name, size, color))
