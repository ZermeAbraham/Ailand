"""Carga escalada de miniaturas sin decodificar imágenes completas en memoria."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QImageReader, QPixmap


def load_thumb(path: str, w: int, h: int, expand: bool = False) -> QPixmap:
    """Decodifica una imagen directamente al tamaño objetivo usando QImageReader."""
    reader = QImageReader(path)
    reader.setAutoTransform(True)
    orig = reader.size()
    if orig.isValid():
        mode = Qt.AspectRatioMode.KeepAspectRatioByExpanding if expand else Qt.AspectRatioMode.KeepAspectRatio
        reader.setScaledSize(orig.scaled(w, h, mode))
    img = reader.read()
    if img.isNull():
        return QPixmap()
    px = QPixmap.fromImage(img)
    if px.width() > w or px.height() > h:
        px = px.scaled(w, h, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
    return px
