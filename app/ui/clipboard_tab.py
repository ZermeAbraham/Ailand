"""Pestaña de Portapapeles (texto e imágenes) y Capturas de Pantalla sin bordes anidados."""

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
from app.themes import ThemeSpec, accent_foreground_color
from app.ui.design_widgets import ElidedLabel, make_hairline_sep
from app.ui.motion import SlidingNavCapsule
from app.ui.thumbs import load_thumb


class ClipboardTab(QWidget):
    """Historial de texto/imágenes copiados + botones de captura de pantalla con filas planas."""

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
        self.setObjectName("ClipboardTabRoot")
        self.setStyleSheet("QWidget#ClipboardTabRoot { background: transparent; }")
        self.clip = clipboard_service
        self.screenshot = screenshot_service
        self._on_toast = on_toast
        self._on_dialog_state = on_dialog_state
        self._filter = "all"
        self._theme: Optional[ThemeSpec] = None

        root = QVBoxLayout(self)
        root.setContentsMargins(2, 2, 2, 2)
        root.setSpacing(10)

        cap_card = QFrame()
        cap_card.setObjectName("Card")
        cl = QHBoxLayout(cap_card)
        cl.setContentsMargins(12, 9, 12, 9)
        cl.setSpacing(8)

        self.btn_region = QPushButton("  Capturar Región (Alt+Shift+S)")
        self.btn_region.setObjectName("AccentBtn")
        self.btn_region.setFixedHeight(30)
        self.btn_region.setStyleSheet("border-radius: 15px; padding: 0px 14px;")
        self.btn_region.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_region.clicked.connect(on_snip_region)

        btn_full = QPushButton("Pantalla Completa")
        btn_full.setObjectName("ChipBtn")
        btn_full.setFixedHeight(30)
        btn_full.setStyleSheet("border-radius: 15px; padding: 0px 12px;")
        btn_full.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_full.clicked.connect(on_snip_full)

        btn_delay = QPushButton("Timer 3s")
        btn_delay.setObjectName("ChipBtn")
        btn_delay.setFixedHeight(30)
        btn_delay.setStyleSheet("border-radius: 15px; padding: 0px 12px;")
        btn_delay.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_delay.clicked.connect(self._capture_delayed)

        btn_folder = QPushButton("Carpeta")
        btn_folder.setObjectName("GhostBtn")
        btn_folder.setFixedHeight(28)
        btn_folder.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_folder.clicked.connect(self._open_folder)

        cl.addWidget(self.btn_region)
        cl.addWidget(btn_full)
        cl.addWidget(btn_delay)
        cl.addStretch()
        cl.addWidget(btn_folder)
        root.addWidget(cap_card)

        filt_row = QHBoxLayout()
        filt_row.setContentsMargins(2, 0, 2, 0)
        filt_row.setSpacing(8)

        self.filter_capsule = SlidingNavCapsule()
        self.filter_capsule.setFixedHeight(28)
        fcap = QHBoxLayout(self.filter_capsule)
        fcap.setContentsMargins(0, 0, 0, 0)
        fcap.setSpacing(8)

        self._filter_btns: dict[str, QPushButton] = {}
        for fid, lbl in (
            ("all", "Todo"),
            ("text", "Texto"),
            ("image", "Imágenes"),
            ("pinned", "Fijados"),
        ):
            b = QPushButton(lbl)
            b.setObjectName("NavBtn")
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setProperty("active", fid == "all")
            b.clicked.connect(lambda _=False, f=fid: self._set_filter(f))
            self._filter_btns[fid] = b
            fcap.addWidget(b)
        self.filter_capsule.set_active_button(self._filter_btns["all"], animate=False)
        filt_row.addWidget(self.filter_capsule)

        self.search_in = QLineEdit()
        self.search_in.setPlaceholderText("Buscar en portapapeles...")
        self.search_in.setFixedHeight(30)
        self.search_in.textChanged.connect(lambda _: self.refresh())
        filt_row.addWidget(self.search_in, 1)

        btn_clear = QPushButton("Limpiar")
        btn_clear.setObjectName("GhostBtn")
        btn_clear.setFixedHeight(26)
        btn_clear.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_clear.clicked.connect(self.clip.clear_unpinned)
        filt_row.addWidget(btn_clear)

        self.limit_lbl = QLabel("")
        self.limit_lbl.setObjectName("Muted")
        filt_row.addWidget(self.limit_lbl)
        root.addLayout(filt_row)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.items_container = QWidget()
        self.items_container.setObjectName("ClipboardListBox")
        self.items_container.setStyleSheet("QWidget#ClipboardListBox { background: transparent; }")
        self.items_layout = QVBoxLayout(self.items_container)
        self.items_layout.setContentsMargins(2, 0, 6, 4)
        self.items_layout.setSpacing(0)
        self.items_layout.addStretch()
        scroll.setWidget(self.items_container)
        root.addWidget(scroll, 1)

        self.refresh()

    def apply_theme(self, theme: ThemeSpec) -> None:
        self._theme = theme
        btn_on_accent = accent_foreground_color(theme)
        self.btn_region.setIcon(get_icon("screenshot", 14, btn_on_accent))
        self.filter_capsule.set_indicator_style("pill" if theme.is_translucent else "dot")
        self.filter_capsule.set_colors(
            theme.accent,
            is_dark=theme.is_dark,
            radius=11.0,
            dot_color="#FFFFFF" if theme.is_dark else "#141821",
        )
        pad = "2px 10px 3px 10px" if theme.is_translucent else "2px 4px 8px 4px"
        for b in self._filter_btns.values():
            b.setStyleSheet(f"padding: {pad};")
        self.filter_capsule.set_active_button(self._filter_btns.get(self._filter), animate=False)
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
        self.filter_capsule.set_active_button(self._filter_btns.get(fid), animate=True)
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

        is_dark = self._theme.is_dark if self._theme else True
        icon_col = "rgba(255, 255, 255, 148)" if is_dark else "#4B5563"
        pin_active_col = "#FFFFFF" if is_dark else "#141821"

        ins = 0
        for idx, item in enumerate(items):
            if idx > 0:
                self.items_layout.insertWidget(ins, make_hairline_sep())
                ins += 1

            row = QFrame()
            row.setObjectName("FlatRow")
            hl = QHBoxLayout(row)
            hl.setContentsMargins(8, 8, 6, 8)
            hl.setSpacing(10)

            if item["item_type"] == "image":
                thumb = QLabel()
                thumb.setFixedSize(56, 38)
                thumb.setAlignment(Qt.AlignmentFlag.AlignCenter)
                img_path = item.get("image_path", "")
                if img_path and Path(img_path).exists():
                    thumb.setPixmap(load_thumb(img_path, 56, 38))
                hl.addWidget(thumb)

                info = QVBoxLayout()
                info.setSpacing(1)
                t_lbl = ElidedLabel(item["content_text"])
                t_lbl.setObjectName("TitleMd")
                s_lbl = QLabel(f"Imagen PNG • {item['created_at'][11:16]}")
                s_lbl.setObjectName("Muted")
                info.addWidget(t_lbl)
                info.addWidget(s_lbl)
                hl.addLayout(info, 1)

                btn_view = QPushButton("Ver")
                btn_view.setObjectName("ChipBtn")
                btn_view.setFixedHeight(26)
                btn_view.setStyleSheet("border-radius: 13px; padding: 0px 10px;")
                btn_view.clicked.connect(lambda _=False, p=img_path: self._preview_image(p))
                hl.addWidget(btn_view)
            else:
                raw_txt = item["content_text"]
                preview = " ".join(raw_txt.splitlines())
                txt_lbl = ElidedLabel(preview)
                hl.addWidget(txt_lbl, 1)

            btn_copy = QPushButton(" Copiar")
            btn_copy.setObjectName("ChipBtn")
            btn_copy.setFixedHeight(26)
            btn_copy.setStyleSheet("border-radius: 13px; padding: 0px 10px;")
            btn_copy.setCursor(Qt.CursorShape.PointingHandCursor)
            btn_copy.setIcon(get_icon("copy", 12, "#F5F5F7" if is_dark else "#141821"))
            btn_copy.clicked.connect(lambda _=False, it=item: self._copy_item(it))
            hl.addWidget(btn_copy)

            is_pinned = bool(item.get("pinned"))
            btn_pin = QPushButton()
            btn_pin.setObjectName("GhostBtn")
            btn_pin.setFixedSize(26, 26)
            btn_pin.setStyleSheet("border-radius: 13px; padding: 0px;")
            btn_pin.setCursor(Qt.CursorShape.PointingHandCursor)
            btn_pin.setToolTip("Fijar elemento")
            btn_pin.setIcon(get_icon("pin", 14, pin_active_col if is_pinned else icon_col))
            btn_pin.clicked.connect(lambda _=False, iid=item["id"]: self.clip.toggle_pin(iid))
            hl.addWidget(btn_pin)

            btn_del = QPushButton()
            btn_del.setObjectName("GhostBtn")
            btn_del.setFixedSize(26, 26)
            btn_del.setStyleSheet("border-radius: 13px; padding: 0px;")
            btn_del.setCursor(Qt.CursorShape.PointingHandCursor)
            btn_del.setIcon(get_icon("trash", 14, icon_col))
            btn_del.clicked.connect(lambda _=False, iid=item["id"]: self.clip.delete_item(iid))
            hl.addWidget(btn_del)

            self.items_layout.insertWidget(ins, row)
            ins += 1
