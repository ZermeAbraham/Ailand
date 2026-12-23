"""Pestaña Estante Flotante (Drop Shelf) para archivos e imágenes temporales."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Callable, Optional

from PySide6.QtCore import QMimeData, QPoint, QRectF, QUrl, Qt
from PySide6.QtGui import QColor, QDrag, QFont, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from app.icons import draw_file_type_pixmap, get_icon
from app.services.shelf_ocr_service import ShelfItem, ShelfOcrService
from app.themes import ThemeSpec
from app.ui.design_widgets import make_h_divider, make_hairline_sep
from app.ui.thumbs import load_thumb


def _fmt_size(n_bytes: int) -> str:
    if n_bytes < 1024:
        return f"{n_bytes} B"
    if n_bytes < 1024 * 1024:
        return f"{n_bytes / 1024.0:.1f} KB"
    return f"{n_bytes / (1024.0 * 1024.0):.1f} MB"


class _DraggableShelfCard(QFrame):
    """Tarjeta de archivo del Estante que puede arrastrarse hacia fuera con vista previa estilo Nusa."""

    def __init__(
        self,
        item: ShelfItem,
        on_drag_state: Optional[Callable[[bool], None]] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._item = item
        self._item_path = item.path
        self._on_drag_state = on_drag_state
        self._drag_start = None
        self.setObjectName("FlatRow")
        self.setCursor(Qt.CursorShape.OpenHandCursor)

    def _build_drag_pixmap(self) -> QPixmap:
        w, h = 210, 42
        px = QPixmap(w, h)
        px.fill(Qt.GlobalColor.transparent)
        p = QPainter(px)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = QRectF(1.0, 1.0, w - 2.0, h - 2.0)
        p.setPen(QPen(QColor(255, 255, 255, 34), 1.0))
        p.setBrush(QColor(14, 14, 18, 240))
        p.drawRoundedRect(rect, 12.0, 12.0)

        if self._item.kind == "image" and Path(self._item_path).exists():
            icon_px = load_thumb(self._item_path, 28, 28)
        else:
            icon_px = draw_file_type_pixmap(Path(self._item_path).suffix, 28)
        p.drawPixmap(8, 7, icon_px)

        f = QFont("Segoe UI", 12)
        f.setPixelSize(12)
        f.setBold(True)
        p.setFont(f)
        p.setPen(QColor("#F8FAFC"))
        txt_r = QRectF(42, 0, w - 52, h)
        elided = p.fontMetrics().elidedText(self._item.name, Qt.TextElideMode.ElideRight, int(txt_r.width()))
        p.drawText(txt_r, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, elided)
        p.end()
        return px

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_start = event.position().toPoint()
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        self._drag_start = None
        super().mouseReleaseEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if (
            self._drag_start is not None
            and (event.buttons() & Qt.MouseButton.LeftButton)
            and (event.position().toPoint() - self._drag_start).manhattanLength() > 10
        ):
            if Path(self._item_path).exists():
                if self._on_drag_state:
                    self._on_drag_state(True)
                try:
                    drag = QDrag(self)
                    mime = QMimeData()
                    mime.setUrls([QUrl.fromLocalFile(self._item_path)])
                    drag.setMimeData(mime)
                    drag.setPixmap(self._build_drag_pixmap())
                    drag.setHotSpot(QPoint(22, 21))
                    drag.exec(Qt.DropAction.CopyAction)
                finally:
                    if self._on_drag_state:
                        self._on_drag_state(False)
                    self._drag_start = None
                return
        super().mouseMoveEvent(event)


class ShelfTab(QWidget):
    """Zona de intercambio Drag & Drop limpia sin módulo OCR."""

    def __init__(
        self,
        shelf_ocr: ShelfOcrService,
        on_toast: Optional[Callable[[str, str], None]] = None,
        on_drag_state: Optional[Callable[[bool], None]] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.shelf = shelf_ocr
        self._on_toast = on_toast
        self._on_drag_state = on_drag_state
        self._theme: Optional[ThemeSpec] = None
        self.setAcceptDrops(False)  # Centralizado en IslandWindow para evitar dragLeave prematuro

        root = QVBoxLayout(self)
        root.setContentsMargins(2, 2, 2, 2)
        root.setSpacing(8)

        drop_card = QFrame()
        drop_card.setStyleSheet("background: transparent; border: none;")
        dl = QHBoxLayout(drop_card)
        dl.setContentsMargins(4, 4, 4, 4)
        dl.setSpacing(10)

        drop_hint = QLabel(
            "Estante Flotante: suelta archivos o imágenes aquí y arrástralos luego a Discord, carpetas o cualquier app."
        )
        drop_hint.setObjectName("Subtitle")
        drop_hint.setWordWrap(True)
        dl.addWidget(drop_hint, 1)

        btn_clear = QPushButton("Vaciar")
        btn_clear.setObjectName("ChipBtn")
        btn_clear.clicked.connect(self.shelf.clear_all)
        dl.addWidget(btn_clear)
        root.addWidget(drop_card)
        root.addWidget(make_h_divider(margin_x=2))

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.items_container = QWidget()
        self.items_container.setStyleSheet("background: transparent;")
        self.items_layout = QVBoxLayout(self.items_container)
        self.items_layout.setContentsMargins(0, 0, 4, 0)
        self.items_layout.setSpacing(0)
        self.items_layout.addStretch()
        scroll.setWidget(self.items_container)
        root.addWidget(scroll, 1)

        self.refresh()

    def apply_theme(self, theme: ThemeSpec) -> None:
        self._theme = theme
        self.refresh()

    def dragEnterEvent(self, event) -> None:
        if event.mimeData().hasUrls() or event.mimeData().hasText() or event.mimeData().hasImage():
            event.acceptProposedAction()

    def dropEvent(self, event) -> None:
        mime = event.mimeData()
        if mime.hasUrls():
            paths = [u.toLocalFile() for u in mime.urls() if u.isLocalFile()]
            if paths:
                self.shelf.add_files(paths)
                event.acceptProposedAction()
                return
        if mime.hasImage():
            img = event.mimeData().imageData()
            if img is not None:
                self.shelf.add_image(img)
                event.acceptProposedAction()
                return
        if mime.hasText():
            self.shelf.add_text_snippet(mime.text())
            event.acceptProposedAction()

    def refresh(self) -> None:
        while self.items_layout.count() > 1:
            it = self.items_layout.takeAt(0)
            w = it.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()

        if not self.shelf.items:
            empty = QLabel("Arrastra archivos o imágenes sobre la Dynamic Island para guardarlos aquí.")
            empty.setObjectName("Muted")
            empty.setWordWrap(True)
            empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
            empty.setMinimumHeight(140)
            self.items_layout.insertWidget(0, empty)
            return

        is_dark = self._theme.is_dark if self._theme else True
        icon_col = "rgba(255,255,255,135)" if is_dark else "#4B5563"
        ins = 0
        for idx, item in enumerate(self.shelf.items):
            if idx > 0:
                self.items_layout.insertWidget(ins, make_hairline_sep())
                ins += 1
            card = _DraggableShelfCard(item, on_drag_state=self._on_drag_state)
            hl = QHBoxLayout(card)
            hl.setContentsMargins(8, 8, 8, 8)
            hl.setSpacing(10)

            p_obj = Path(item.path)
            if item.kind == "image" and p_obj.exists():
                thumb = QLabel()
                thumb.setFixedSize(48, 36)
                thumb.setPixmap(load_thumb(item.path, 48, 36))
                hl.addWidget(thumb)
            else:
                ico = QLabel()
                ico.setFixedSize(34, 34)
                ico.setPixmap(draw_file_type_pixmap(p_obj.suffix, 34))
                hl.addWidget(ico)

            info = QVBoxLayout()
            info.setSpacing(1)
            short_name = item.name if len(item.name) <= 42 else (item.name[:39] + "...")
            n_lbl = QLabel(short_name)
            n_lbl.setObjectName("TitleMd")
            n_lbl.setToolTip(item.name)
            n_lbl.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
            size_part = ""
            if p_obj.exists():
                try:
                    size_part = _fmt_size(p_obj.stat().st_size)
                except OSError:
                    size_part = ""
            sub_txt = item.preview_text or (f"{size_part} • Arrastra fuera" if size_part else "Arrastra fuera para usar")
            if len(sub_txt) > 54:
                sub_txt = sub_txt[:51] + "..."
            sub_lbl = QLabel(sub_txt)
            sub_lbl.setObjectName("Muted")
            sub_lbl.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
            info.addWidget(n_lbl)
            info.addWidget(sub_lbl)
            hl.addLayout(info, 1)

            btn_open = QPushButton("Abrir")
            btn_open.setObjectName("ChipBtn")
            btn_open.clicked.connect(lambda _=False, p=item.path: self._open_file(p))
            hl.addWidget(btn_open)

            btn_del = QPushButton()
            btn_del.setObjectName("GhostBtn")
            btn_del.setFixedSize(26, 26)
            btn_del.setIcon(get_icon("trash", 14, icon_col))
            btn_del.clicked.connect(lambda _=False, iid=item.id: self.shelf.remove_item(iid))
            hl.addWidget(btn_del)

            self.items_layout.insertWidget(ins, card)
            ins += 1

    @staticmethod
    def _open_file(path: str) -> None:
        try:
            os.startfile(path)
        except Exception:
            pass
