"""Pestaña de Portapapeles (texto e imágenes) y Capturas de Pantalla."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Callable, Optional

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from app.icons import get_icon
from app.services.clipboard_service import ClipboardService
from app.services.screenshot_service import ScreenshotService
from app.theme_tokens import resolve_tokens
from app.themes import ThemeSpec
from app.ui.thumbs import load_thumb


class ClipboardTab(QWidget):
    """Historial de texto/imágenes copiados + botones de captura de pantalla."""

    def __init__(
        self,
        clipboard_service: ClipboardService,
        screenshot_service: ScreenshotService,
        on_snip_region: Callable[[], None],
        on_snip_full: Callable[[], None],
        on_toast: Callable[[str, str], None],
        on_dialog_state: Callable[[bool], None],
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.clip = clipboard_service
        self.screenshot = screenshot_service
        self._on_toast = on_toast
        self._on_dialog_state = on_dialog_state
        self._filter = "all"
        self._theme: Optional[ThemeSpec] = None

        root = QVBoxLayout(self)
        root.setContentsMargins(2, 2, 2, 2)
        root.setSpacing(8)

        # Barra de herramientas de captura de pantalla
        cap_card = QFrame()
        cap_card.setObjectName("Card")
        cl = QHBoxLayout(cap_card)
        cl.setContentsMargins(10, 8, 10, 8)
        cl.setSpacing(8)

        self.btn_region = QPushButton("Capturar Región (Alt+Shift+S)")
        self.btn_region.setObjectName("AccentBtn")
        self.btn_region.clicked.connect(on_snip_region)

        btn_full = QPushButton("Pantalla Completa")
        btn_full.clicked.connect(on_snip_full)

        btn_delay = QPushButton("Timer 3s")
        btn_delay.clicked.connect(self._capture_delayed)

        btn_folder = QPushButton("Carpeta")
        btn_folder.setObjectName("ChipBtn")
        btn_folder.clicked.connect(self._open_folder)

        cl.addWidget(self.btn_region)
        cl.addWidget(btn_full)
        cl.addWidget(btn_delay)
        cl.addStretch()
        cl.addWidget(btn_folder)
        root.addWidget(cap_card)

        # Barra de filtros + búsqueda del portapapeles
        filt_row = QHBoxLayout()
        filt_row.setSpacing(5)
        self._filter_btns: dict[str, QPushButton] = {}
        for fid, lbl in (
            ("all", "Todo"),
            ("text", "Texto"),
            ("image", "Imágenes"),
            ("pinned", "Fijados"),
        ):
            b = QPushButton(lbl)
            b.setObjectName("ChipBtn")
            b.setProperty("active", fid == "all")
            b.clicked.connect(lambda _=False, f=fid: self._set_filter(f))
            self._filter_btns[fid] = b
            filt_row.addWidget(b)

        self.search_in = QLineEdit()
        self.search_in.setPlaceholderText("Buscar en portapapeles...")
        self.search_in.textChanged.connect(lambda _: self.refresh())
        filt_row.addWidget(self.search_in, 1)

        btn_clear = QPushButton("Limpiar")
        btn_clear.setObjectName("ChipBtn")
        btn_clear.clicked.connect(self.clip.clear_unpinned)
        filt_row.addWidget(btn_clear)

        self.limit_lbl = QLabel("")
        self.limit_lbl.setObjectName("Badge")
        filt_row.addWidget(self.limit_lbl)
        root.addLayout(filt_row)

        # Lista de elementos
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        self.items_container = QWidget()
        self.items_layout = QVBoxLayout(self.items_container)
        self.items_layout.setContentsMargins(0, 0, 4, 8)
        self.items_layout.setSpacing(2)
        self.items_layout.addStretch()
        scroll.setWidget(self.items_container)
        root.addWidget(scroll, 1)

        self.refresh()

    def apply_theme(self, theme: ThemeSpec) -> None:
        self._theme = theme
        tk = resolve_tokens(theme)
        self.btn_region.setIcon(get_icon("screenshot", 15, tk["btn_primary_fg"]))
        self.refresh()

    def _capture_delayed(self) -> None:
        self._on_toast("Captura en 3 segundos...", "Prepárate para capturar toda la pantalla")
        QTimer.singleShot(3000, lambda: self.screenshot.capture_fullscreen(delay_ms=160))

    def _open_folder(self) -> None:
        folder = self.screenshot.screenshots_folder()
        try:
            os.startfile(str(folder))
        except Exception:
            pass

    def _set_filter(self, fid: str) -> None:
        self._filter = fid
        for k, b in self._filter_btns.items():
            b.setProperty("active", k == fid)
            b.style().unpolish(b)
            b.style().polish(b)
        self.refresh()

    def _copy_item(self, item: dict) -> None:
        if self.clip.copy_item_to_clipboard(item):
            self._on_toast("Copiado al portapapeles", item.get("content_text", "")[:50])

    def _preview_image(self, img_path: str) -> None:
        if not img_path or not Path(img_path).exists():
            return
        self._on_dialog_state(True)
        try:
            dlg = QDialog(self)
            dlg.setWindowTitle("Vista previa de imagen")
            dlg.setStyleSheet(
                "QDialog { background-color: #000000; border: 1px solid rgba(255,255,255,24); color: #F5F5F7; }"
            )
            dlg.resize(560, 400)
            vl = QVBoxLayout(dlg)
            lbl = QLabel()
            lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            px = load_thumb(img_path, 520, 350)
            lbl.setPixmap(px)
            vl.addWidget(lbl)
            dlg.exec()
        finally:
            self._on_dialog_state(False)

    def refresh(self) -> None:
        while self.items_layout.count() > 1:
            it = self.items_layout.takeAt(0)
            w = it.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()

        txt_cnt, img_cnt = self.clip.counts()
        max_t, max_i = self.clip.get_limits()
        self.limit_lbl.setText(f"{txt_cnt}/{max_t} txt • {img_cnt}/{max_i} fotos")

        items = self.clip.list_items(self._filter, self.search_in.text())
        if not items:
            empty = QLabel("Tu historial del portapapeles aparecerá aquí automáticamente al copiar texto o imágenes.")
            empty.setObjectName("Muted")
            empty.setWordWrap(True)
            empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
            empty.setMinimumHeight(90)
            self.items_layout.insertWidget(0, empty)
            return

        tk = resolve_tokens(self._theme) if self._theme else resolve_tokens("dynamic_oled")
        icon_col = tk["text_secondary"]
        pin_active_col = tk["text_primary"]

        for idx, item in enumerate(items):
            if idx > 0:
                sep = QFrame()
                sep.setObjectName("Divider")
                sep.setFixedHeight(1)
                self.items_layout.insertWidget(self.items_layout.count() - 1, sep)
            card = QFrame()
            card.setObjectName("FlatRow")
            hl = QHBoxLayout(card)
            hl.setContentsMargins(10, 8, 10, 8)
            hl.setSpacing(10)

            if item["item_type"] == "image":
                thumb = QLabel()
                thumb.setFixedSize(56, 40)
                thumb.setAlignment(Qt.AlignmentFlag.AlignCenter)
                img_path = item.get("image_path", "")
                if img_path and Path(img_path).exists():
                    thumb.setPixmap(load_thumb(img_path, 56, 40))
                hl.addWidget(thumb)

                info = QVBoxLayout()
                info.setSpacing(1)
                t_lbl = QLabel(item["content_text"])
                t_lbl.setObjectName("TitleMd")
                s_lbl = QLabel(f"Imagen PNG • {item['created_at'][11:16]}")
                s_lbl.setObjectName("Muted")
                info.addWidget(t_lbl)
                info.addWidget(s_lbl)
                hl.addLayout(info, 1)

                btn_view = QPushButton("Ver")
                btn_view.setObjectName("ChipBtn")
                btn_view.clicked.connect(lambda _=False, p=img_path: self._preview_image(p))
                hl.addWidget(btn_view)
            else:
                raw_txt = item["content_text"]
                preview = " ".join(raw_txt.splitlines())
                if len(preview) > 130:
                    preview = preview[:127] + "..."
                txt_lbl = QLabel(preview)
                txt_lbl.setWordWrap(True)
                hl.addWidget(txt_lbl, 1)

            btn_copy = QPushButton("Copiar")
            btn_copy.setObjectName("ChipBtn")
            btn_copy.setIcon(get_icon("copy", 13, icon_col))
            btn_copy.clicked.connect(lambda _=False, it=item: self._copy_item(it))
            hl.addWidget(btn_copy)

            is_pinned = bool(item.get("pinned"))
            btn_pin = QPushButton()
            btn_pin.setObjectName("GhostBtn")
            btn_pin.setFixedSize(28, 28)
            btn_pin.setToolTip("Fijar elemento")
            btn_pin.setIcon(get_icon("pin", 14, pin_active_col if is_pinned else icon_col))
            btn_pin.clicked.connect(lambda _=False, iid=item["id"]: self.clip.toggle_pin(iid))
            hl.addWidget(btn_pin)

            btn_del = QPushButton()
            btn_del.setObjectName("GhostBtn")
            btn_del.setFixedSize(28, 28)
            btn_del.setIcon(get_icon("trash", 14, icon_col))
            btn_del.clicked.connect(lambda _=False, iid=item["id"]: self.clip.delete_item(iid))
            hl.addWidget(btn_del)

            self.items_layout.insertWidget(self.items_layout.count() - 1, card)
