"""Pestaña Estante Flotante (Drop Shelf) para archivos, carpetas, imágenes y notas temporales."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path
from typing import Callable, Optional

from PySide6.QtCore import QMimeData, QPoint, QRectF, QUrl, Qt
from PySide6.QtGui import QColor, QDrag, QFont, QGuiApplication, QImage, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from app.icons import draw_file_type_pixmap, get_icon
from app.services.shelf_ocr_service import ShelfItem, ShelfOcrService
from app.themes import ThemeSpec, build_stylesheet
from app.ui.design_widgets import ElidedLabel, make_h_divider, make_hairline_sep
from app.ui.thumbs import load_thumb

_MAX_NOTE_DRAG_BYTES = 64 * 1024


def _fmt_size(n_bytes: int) -> str:
    if n_bytes < 1024:
        return f"{n_bytes} B"
    if n_bytes < 1024 * 1024:
        return f"{n_bytes / 1024.0:.1f} KB"
    return f"{n_bytes / (1024.0 * 1024.0):.1f} MB"


def _reveal_in_explorer(path: str) -> None:
    if not path or not Path(path).exists():
        return
    try:
        subprocess.Popen(["explorer.exe", f"/select,{os.path.normpath(path)}"])
    except Exception:
        pass


class _DragAllChip(QPushButton):
    """Botón arrastrable que empaqueta todos los archivos del Estante en un solo QDrag."""

    def __init__(
        self,
        shelf: ShelfOcrService,
        on_drag_state: Optional[Callable[[bool], None]] = None,
        on_consumed: Optional[Callable[[], None]] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__("Arrastrar todo", parent)
        self._shelf = shelf
        self._on_drag_state = on_drag_state
        self._on_consumed = on_consumed
        self._drag_start: Optional[QPoint] = None
        self.setObjectName("ChipBtn")
        self.setCursor(Qt.CursorShape.OpenHandCursor)
        self.setToolTip("Arrastra para llevar todos los elementos del Estante a la vez")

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
            and (event.position().toPoint() - self._drag_start).manhattanLength() > 8
        ):
            paths = self._shelf.existing_paths()
            if not paths:
                self._drag_start = None
                return
            if self._on_drag_state:
                self._on_drag_state(True)
            try:
                drag = QDrag(self)
                mime = QMimeData()
                mime.setUrls([QUrl.fromLocalFile(p) for p in paths])
                drag.setMimeData(mime)

                w, h = 190, 38
                px = QPixmap(w, h)
                px.fill(Qt.GlobalColor.transparent)
                p = QPainter(px)
                p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
                p.setPen(QPen(QColor(255, 255, 255, 50), 1.0))
                p.setBrush(QColor(16, 16, 22, 240))
                p.drawRoundedRect(QRectF(1, 1, w - 2, h - 2), 11, 11)
                f = QFont("Segoe UI", 11)
                f.setPixelSize(11)
                f.setBold(True)
                p.setFont(f)
                p.setPen(QColor("#F8FAFC"))
                p.drawText(QRectF(0, 0, w, h), Qt.AlignmentFlag.AlignCenter, f"{len(paths)} elemento(s)")
                p.end()

                drag.setPixmap(px)
                drag.setHotSpot(QPoint(w // 2, h // 2))
                res = drag.exec(Qt.DropAction.CopyAction)
                if res != Qt.DropAction.IgnoreAction and self._on_consumed is not None:
                    self._on_consumed()
            finally:
                if self._on_drag_state:
                    self._on_drag_state(False)
                self._drag_start = None
            return
        super().mouseMoveEvent(event)


class _DraggableShelfCard(QFrame):
    """Tarjeta del Estante arrastrable hacia fuera con soporte URL + texto en notas + imagen."""

    def __init__(
        self,
        item: ShelfItem,
        on_drag_state: Optional[Callable[[bool], None]] = None,
        on_consumed: Optional[Callable[[str], None]] = None,
        on_missing: Optional[Callable[[str], None]] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._item = item
        self._item_path = item.path
        self._on_drag_state = on_drag_state
        self._on_consumed = on_consumed
        self._on_missing = on_missing
        self._drag_start: Optional[QPoint] = None
        self.setObjectName("FlatRow")
        self.setCursor(Qt.CursorShape.OpenHandCursor)

    def build_mime_data(self) -> QMimeData:
        mime = QMimeData()
        p_obj = Path(self._item_path)
        if p_obj.exists():
            mime.setUrls([QUrl.fromLocalFile(self._item_path)])
            if self._item.kind == "text":
                try:
                    raw = p_obj.read_bytes()[:_MAX_NOTE_DRAG_BYTES]
                    mime.setText(raw.decode("utf-8", errors="replace"))
                except OSError:
                    if self._item.preview_text:
                        mime.setText(self._item.preview_text)
            elif self._item.kind == "image":
                img = QImage(self._item_path)
                if not img.isNull():
                    mime.setImageData(img)
        return mime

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

        p_obj = Path(self._item_path)
        if self._item.kind == "folder":
            icon_px = draw_file_type_pixmap("folder", 28)
        elif self._item.kind == "image" and p_obj.exists():
            icon_px = load_thumb(self._item_path, 28, 28)
        else:
            icon_px = draw_file_type_pixmap(p_obj.suffix, 28)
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
            if not Path(self._item_path).exists():
                self._drag_start = None
                if self._on_missing is not None:
                    self._on_missing(self._item.id)
                return
            if self._on_drag_state:
                self._on_drag_state(True)
            try:
                drag = QDrag(self)
                drag.setMimeData(self.build_mime_data())
                drag.setPixmap(self._build_drag_pixmap())
                drag.setHotSpot(QPoint(22, 21))
                res = drag.exec(Qt.DropAction.CopyAction)
                if res != Qt.DropAction.IgnoreAction and self._on_consumed is not None:
                    self._on_consumed(self._item.id)
            finally:
                if self._on_drag_state:
                    self._on_drag_state(False)
                self._drag_start = None
            return
        super().mouseMoveEvent(event)


class ShelfTab(QWidget):
    """Zona de intercambio Drag & Drop con arrastrar todo, ZIP async y acciones rápidas."""

    def __init__(
        self,
        shelf_ocr: ShelfOcrService,
        on_toast: Optional[Callable[[str, str], None]] = None,
        on_drag_state: Optional[Callable[[bool], None]] = None,
        on_edit_image: Optional[Callable[[str], None]] = None,
        on_stamp_copy: Optional[Callable[[], None]] = None,
        on_extract_text_path: Optional[Callable[[str], None]] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.shelf = shelf_ocr
        self._on_toast = on_toast
        self._on_drag_state = on_drag_state
        self._on_edit_image = on_edit_image
        self._on_stamp_copy = on_stamp_copy
        self._on_extract_text_path = on_extract_text_path
        self._theme: Optional[ThemeSpec] = None
        self.setAcceptDrops(False)  # Centralizado en IslandWindow para evitar dragLeave prematuro

        root = QVBoxLayout(self)
        root.setContentsMargins(2, 2, 2, 2)
        root.setSpacing(8)

        drop_card = QFrame()
        drop_card.setStyleSheet("background: transparent; border: none;")
        dl = QHBoxLayout(drop_card)
        dl.setContentsMargins(4, 4, 4, 4)
        dl.setSpacing(6)

        drop_hint = QLabel("Suelta archivos, carpetas o imágenes y arrástralos fuera cuando los necesites.")
        drop_hint.setObjectName("Subtitle")
        drop_hint.setWordWrap(True)
        dl.addWidget(drop_hint, 1)

        self.btn_drag_all = _DragAllChip(
            self.shelf,
            on_drag_state=self._on_drag_state,
            on_consumed=self._on_all_consumed,
        )
        dl.addWidget(self.btn_drag_all)

        self.btn_zip = QPushButton("ZIP")
        self.btn_zip.setObjectName("ChipBtn")
        self.btn_zip.setToolTip("Comprimir todos los elementos en un archivo ZIP")
        self.btn_zip.clicked.connect(self._on_zip_clicked)
        dl.addWidget(self.btn_zip)

        self.btn_consume = QPushButton("Consumir")
        self.btn_consume.setObjectName("GhostBtn")
        self.btn_consume.setCheckable(True)
        self.btn_consume.setChecked(self.shelf.consume_on_drag)
        self.btn_consume.setToolTip("Quitar automáticamente del Estante tras arrastrar a otra app")
        self.btn_consume.clicked.connect(self._on_toggle_consume)
        dl.addWidget(self.btn_consume)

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

    def _toast(self, title: str, subtitle: str) -> None:
        if self._on_toast is not None:
            self._on_toast(title, subtitle)

    def _on_toggle_consume(self, checked: bool) -> None:
        self.shelf.set_consume_on_drag(checked)
        self.btn_consume.setProperty("active", bool(checked))
        self.btn_consume.style().unpolish(self.btn_consume)
        self.btn_consume.style().polish(self.btn_consume)
        self._toast(
            "Estante Flotante",
            "Se quitarán al arrastrar" if checked else "Permanecerán tras arrastrar",
        )

    def _on_all_consumed(self) -> None:
        if self.shelf.consume_on_drag:
            self.shelf.clear_all()

    def _on_item_consumed(self, item_id: str) -> None:
        if self.shelf.consume_on_drag:
            self.shelf.remove_item(item_id)

    def _on_item_missing(self, item_id: str) -> None:
        self.shelf.remove_item(item_id)
        self._toast("Archivo no disponible", "Se quitó del Estante porque ya no existe en disco")

    def _on_zip_clicked(self) -> None:
        if self.shelf.compress_all_to_zip_async():
            self._toast("Estante Flotante", "Comprimiendo elementos en ZIP...")
        else:
            self._toast("Estante vacío", "No hay archivos válidos para comprimir")

    def _copy_item(self, item: ShelfItem) -> None:
        cb = QGuiApplication.clipboard()
        if cb is None:
            return
        p_obj = Path(item.path)
        if not p_obj.exists():
            self._on_item_missing(item.id)
            return
        if self._on_stamp_copy is not None:
            self._on_stamp_copy()
        if item.kind == "image":
            img = QImage(item.path)
            if not img.isNull():
                cb.setImage(img)
                self._toast("Imagen copiada", item.name)
        elif item.kind == "text":
            try:
                txt = p_obj.read_text(encoding="utf-8", errors="replace")
            except OSError:
                txt = item.preview_text
            cb.setText(txt)
            self._toast("Nota copiada", item.name)
        else:
            cb.setText(item.path)
            self._toast("Ruta copiada", item.name)

    def _show_card_menu(self, card: QWidget, item: ShelfItem, pos: QPoint) -> None:
        menu = QMenu(card)
        if self._theme is not None:
            menu.setStyleSheet(build_stylesheet(self._theme))
        act_open = menu.addAction("Abrir")
        act_exp = menu.addAction("Mostrar en Explorer")
        act_copy = menu.addAction("Copiar imagen" if item.kind == "image" else ("Copiar texto" if item.kind == "text" else "Copiar ruta"))
        act_edit = menu.addAction("Editar imagen") if (item.kind == "image" and self._on_edit_image is not None) else None
        act_ocr = menu.addAction("Extraer texto (OCR)") if (item.kind == "image" and self._on_extract_text_path is not None) else None
        menu.addSeparator()
        act_rm = menu.addAction("Quitar del Estante")

        chosen = menu.exec(card.mapToGlobal(pos))
        if chosen is act_open:
            self._open_file(item.path)
        elif chosen is act_exp:
            _reveal_in_explorer(item.path)
        elif chosen is act_copy:
            self._copy_item(item)
        elif act_edit is not None and chosen is act_edit and self._on_edit_image is not None:
            self._on_edit_image(item.path)
        elif act_ocr is not None and chosen is act_ocr and self._on_extract_text_path is not None:
            self._on_extract_text_path(item.path)
        elif chosen is act_rm:
            self.shelf.remove_item(item.id)

    def refresh(self) -> None:
        self.shelf.prune_missing(emit=False)
        while self.items_layout.count() > 1:
            it = self.items_layout.takeAt(0)
            w = it.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()

        count = len(self.shelf.items)
        self.btn_drag_all.setText(f"Arrastrar todo ({count})" if count else "Arrastrar todo")
        self.btn_drag_all.setEnabled(count > 0)
        self.btn_zip.setEnabled(count > 0)
        self.btn_consume.setChecked(self.shelf.consume_on_drag)

        if not self.shelf.items:
            empty = QLabel("Arrastra archivos, carpetas o imágenes sobre la Dynamic Island para guardarlos aquí.")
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
            card = _DraggableShelfCard(
                item,
                on_drag_state=self._on_drag_state,
                on_consumed=self._on_item_consumed,
                on_missing=self._on_item_missing,
            )
            card.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
            card.customContextMenuRequested.connect(lambda p, c=card, it=item: self._show_card_menu(c, it, p))
            hl = QHBoxLayout(card)
            hl.setContentsMargins(8, 8, 8, 8)
            hl.setSpacing(8)

            p_obj = Path(item.path)
            if item.kind == "folder":
                ico = QLabel()
                ico.setFixedSize(34, 34)
                ico.setPixmap(draw_file_type_pixmap("folder", 34))
                hl.addWidget(ico)
            elif item.kind == "image" and p_obj.exists():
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
            n_lbl = ElidedLabel(item.name)
            n_lbl.setObjectName("TitleMd")
            n_lbl.setToolTip(item.path)

            if item.kind == "folder":
                sub_txt = "Carpeta • Arrastra fuera"
            elif item.preview_text:
                sub_txt = item.preview_text
            else:
                size_part = ""
                if p_obj.exists():
                    try:
                        size_part = _fmt_size(p_obj.stat().st_size)
                    except OSError:
                        size_part = ""
                sub_txt = f"{size_part} • Arrastra fuera" if size_part else "Arrastra fuera para usar"
            sub_lbl = ElidedLabel(sub_txt)
            sub_lbl.setObjectName("Muted")
            info.addWidget(n_lbl)
            info.addWidget(sub_lbl)
            hl.addLayout(info, 1)

            if item.kind == "image" and self._on_edit_image is not None:
                btn_edit = QPushButton("Editar")
                btn_edit.setObjectName("ChipBtn")
                btn_edit.setFixedHeight(26)
                btn_edit.setStyleSheet("border-radius: 13px; padding: 0px 9px;")
                btn_edit.clicked.connect(lambda _=False, p=item.path: self._on_edit_image(p))
                hl.addWidget(btn_edit)

            btn_copy = QPushButton()
            btn_copy.setObjectName("GhostBtn")
            btn_copy.setFixedSize(26, 26)
            btn_copy.setToolTip("Copiar")
            btn_copy.setIcon(get_icon("copy", 13, icon_col))
            btn_copy.clicked.connect(lambda _=False, it=item: self._copy_item(it))
            hl.addWidget(btn_copy)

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
