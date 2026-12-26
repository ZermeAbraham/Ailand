"""Pestaña de Portapapeles (texto e imágenes) y Capturas de Pantalla con búsqueda con debounce y acciones inteligentes."""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Callable, Optional

from PySide6.QtCore import QMimeData, QPoint, QRectF, QTimer, QUrl, Qt
from PySide6.QtGui import QColor, QDesktopServices, QDrag, QFont, QImage, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from app.icons import get_icon
from app.services.clipboard_service import ClipboardService
from app.services.screenshot_service import ScreenshotService
from app.themes import ThemeSpec, accent_foreground_color, build_stylesheet
from app.ui.design_widgets import ElidedLabel, make_h_divider, make_hairline_sep
from app.ui.motion import SlidingNavCapsule
from app.ui.thumbs import load_thumb

_HEX_COLOR_RE = re.compile(r"^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})$")
_URL_RE = re.compile(r"^https?://\S+$", re.IGNORECASE)


class _ClickableClipboardTextRow(QFrame):
    """Fila de texto del Portapapeles que se copia al hacer clic izquierdo en ella."""

    def __init__(self, on_click: Callable[[], None], parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._on_click = on_click
        self.setObjectName("FlatRow")
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            child = self.childAt(event.position().toPoint())
            if not isinstance(child, QPushButton):
                self._on_click()
                event.accept()
                return
        super().mousePressEvent(event)


class _DraggableClipboardImageRow(QFrame):
    """Fila de imagen del Portapapeles arrastrable hacia Discord, navegador o carpetas."""

    def __init__(
        self,
        item: dict,
        on_drag_state: Optional[Callable[[bool], None]] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._item = item
        self._image_path = str(item.get("image_path") or "")
        self._on_drag_state = on_drag_state
        self._drag_start: Optional[QPoint] = None
        self.setObjectName("FlatRow")
        if self._image_path and Path(self._image_path).exists():
            self.setCursor(Qt.CursorShape.OpenHandCursor)
            self.setToolTip("Arrastra para enviar a Discord, carpetas o cualquier app")

    def _build_mime_data(self) -> QMimeData:
        mime = QMimeData()
        if self._image_path and Path(self._image_path).exists():
            mime.setUrls([QUrl.fromLocalFile(self._image_path)])
            img = QImage(self._image_path)
            if not img.isNull():
                mime.setImageData(img)
        return mime

    def _build_drag_pixmap(self) -> QPixmap:
        w, h = 210, 42
        px = QPixmap(w, h)
        px.fill(Qt.GlobalColor.transparent)
        p = QPainter(px)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setPen(QPen(QColor(224, 82, 109, 110), 1.0))
        p.setBrush(QColor(18, 12, 16, 242))
        p.drawRoundedRect(QRectF(1.0, 1.0, w - 2.0, h - 2.0), 12.0, 12.0)
        if self._image_path and Path(self._image_path).exists():
            p.drawPixmap(8, 7, load_thumb(self._image_path, 36, 28))
        f = QFont("Segoe UI", 11)
        f.setPixelSize(11)
        f.setBold(True)
        p.setFont(f)
        p.setPen(QColor("#F8FAFC"))
        txt_r = QRectF(52, 0, w - 62, h)
        label = str(self._item.get("content_text") or "Imagen PNG")
        p.drawText(
            txt_r,
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
            p.fontMetrics().elidedText(label, Qt.TextElideMode.ElideRight, int(txt_r.width())),
        )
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
            and self._image_path
            and Path(self._image_path).exists()
        ):
            if self._on_drag_state:
                self._on_drag_state(True)
            try:
                drag = QDrag(self)
                drag.setMimeData(self._build_mime_data())
                drag.setPixmap(self._build_drag_pixmap())
                drag.setHotSpot(QPoint(22, 21))
                drag.exec(Qt.DropAction.CopyAction)
            finally:
                if self._on_drag_state:
                    self._on_drag_state(False)
                self._drag_start = None
            return
        super().mouseMoveEvent(event)


class ClipboardTab(QWidget):
    """Historial de texto/imágenes copiados + botones de captura de pantalla con filas planas."""

    def __init__(
        self,
        clipboard_service: ClipboardService,
        screenshot_service: ScreenshotService,
        on_snip_region: Callable[[], None],
        on_snip_full: Callable[[], None],
        on_toast: Callable[[str, str], None],
        on_dialog_state: Optional[Callable[[bool], None]] = None,
        on_drag_state: Optional[Callable[[bool], None]] = None,
        on_edit_image: Optional[Callable[[str], None]] = None,
        on_preview_image: Optional[Callable[[str], None]] = None,
        on_snip_full_all: Optional[Callable[[], None]] = None,
        on_send_to_shelf: Optional[Callable[[dict], None]] = None,
        on_send_to_gemini: Optional[Callable[[dict], None]] = None,
        on_snip_ocr: Optional[Callable[[], None]] = None,
        on_extract_text_path: Optional[Callable[[str], None]] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("ClipboardTabRoot")
        self.setStyleSheet("QWidget#ClipboardTabRoot { background: transparent; }")
        self.clip = clipboard_service
        self.screenshot = screenshot_service
        self._on_toast = on_toast
        self._on_dialog_state = on_dialog_state
        self._on_drag_state = on_drag_state
        self._on_edit_image = on_edit_image
        self._on_preview_image = on_preview_image
        self._on_snip_full_all = on_snip_full_all
        self._on_send_to_shelf = on_send_to_shelf
        self._on_send_to_gemini = on_send_to_gemini
        self._on_snip_ocr = on_snip_ocr
        self._on_extract_text_path = on_extract_text_path
        self._preview_win: Optional[QWidget] = None
        self._filter = "all"
        self._theme: Optional[ThemeSpec] = None
        self._needs_initial_refresh = True

        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(150)
        self._search_timer.timeout.connect(self.refresh)

        root = QVBoxLayout(self)
        root.setContentsMargins(2, 2, 2, 2)
        root.setSpacing(10)

        cap_card = QFrame()
        cap_card.setStyleSheet("background: transparent; border: none;")
        cl = QHBoxLayout(cap_card)
        cl.setContentsMargins(2, 4, 2, 4)
        cl.setSpacing(8)

        self.btn_region = QPushButton("  Capturar Región (Alt+Shift+S)")
        self.btn_region.setObjectName("AccentBtn")
        self.btn_region.setFixedHeight(30)
        self.btn_region.setStyleSheet("border-radius: 15px; padding: 0px 14px;")
        self.btn_region.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_region.clicked.connect(on_snip_region)

        btn_full = QPushButton("Pantalla")
        btn_full.setObjectName("ChipBtn")
        btn_full.setToolTip("Capturar el monitor bajo el cursor")
        btn_full.setFixedHeight(30)
        btn_full.setStyleSheet("border-radius: 15px; padding: 0px 12px;")
        btn_full.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_full.clicked.connect(on_snip_full)

        self.btn_delay = QPushButton("Timer ▼")
        self.btn_delay.setObjectName("ChipBtn")
        self.btn_delay.setFixedHeight(30)
        self.btn_delay.setStyleSheet("border-radius: 15px; padding: 0px 12px;")
        self.btn_delay.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_delay.clicked.connect(self._on_delay_clicked)

        btn_folder = QPushButton("Carpeta")
        btn_folder.setObjectName("GhostBtn")
        btn_folder.setFixedHeight(28)
        btn_folder.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_folder.clicked.connect(self._open_folder)

        cl.addWidget(self.btn_region)
        cl.addWidget(btn_full)
        if self._on_snip_ocr is not None:
            btn_ocr_cap = QPushButton("Extraer texto")
            btn_ocr_cap.setObjectName("ChipBtn")
            btn_ocr_cap.setToolTip("Seleccionar una región y copiar el texto que contiene (OCR)")
            btn_ocr_cap.setFixedHeight(30)
            btn_ocr_cap.setStyleSheet("border-radius: 15px; padding: 0px 12px;")
            btn_ocr_cap.setCursor(Qt.CursorShape.PointingHandCursor)
            btn_ocr_cap.clicked.connect(self._on_snip_ocr)
            cl.addWidget(btn_ocr_cap)
        cl.addWidget(self.btn_delay)
        cl.addStretch()
        cl.addWidget(btn_folder)
        root.addWidget(cap_card)
        root.addWidget(make_h_divider(margin_x=2))

        filt_row = QHBoxLayout()
        filt_row.setContentsMargins(2, 0, 2, 0)
        filt_row.setSpacing(6)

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
        self.search_in.setPlaceholderText("Buscar...")
        self.search_in.setFixedHeight(30)
        self.search_in.textChanged.connect(lambda _t: self._search_timer.start())
        filt_row.addWidget(self.search_in, 1)

        self.btn_pause = QPushButton("Pausar")
        self.btn_pause.setObjectName("GhostBtn")
        self.btn_pause.setFixedHeight(26)
        self.btn_pause.setToolTip("Pausar captura del portapapeles (clic derecho para modo incógnito temporal)")
        self.btn_pause.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_pause.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.btn_pause.clicked.connect(self._toggle_pause)
        self.btn_pause.customContextMenuRequested.connect(self._open_pause_menu)
        filt_row.addWidget(self.btn_pause)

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

        self.set_paused_state(self.clip.is_suspended)

    def cleanup(self) -> None:
        self._search_timer.stop()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if self._needs_initial_refresh:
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

    def set_paused_state(self, paused: bool) -> None:
        self.btn_pause.setText("Reanudar" if paused else "Pausar")
        self.btn_pause.setProperty("active", bool(paused))
        self.btn_pause.style().unpolish(self.btn_pause)
        self.btn_pause.style().polish(self.btn_pause)

    def _toggle_pause(self) -> None:
        next_state = not self.clip.is_suspended
        self.clip.set_suspended(next_state)
        self._on_toast(
            "Portapapeles en pausa" if next_state else "Portapapeles activo",
            "No se registrarán nuevas copias hasta reanudar" if next_state else "Capturando copias nuevamente",
            duration_ms=2200,
        )

    def _open_pause_menu(self, pos: QPoint) -> None:
        menu = QMenu(self)
        if self._theme is not None:
            menu.setStyleSheet(build_stylesheet(self._theme))
        act_15 = menu.addAction("Incógnito 15 min")
        act_30 = menu.addAction("Incógnito 30 min")
        act_resume = menu.addAction("Reanudar ahora")
        act_resume.setEnabled(self.clip.is_suspended)
        chosen = menu.exec(self.btn_pause.mapToGlobal(pos))
        if chosen is act_15:
            self.clip.set_suspended(True, auto_resume_minutes=15)
            self._on_toast("Modo incógnito", "Portapapeles pausado por 15 minutos", duration_ms=2600)
        elif chosen is act_30:
            self.clip.set_suspended(True, auto_resume_minutes=30)
            self._on_toast("Modo incógnito", "Portapapeles pausado por 30 minutos", duration_ms=2600)
        elif chosen is act_resume:
            self.clip.set_suspended(False)
            self._on_toast("Portapapeles activo", "Capturando copias nuevamente", duration_ms=2000)

    def _on_delay_clicked(self) -> None:
        if self.screenshot.cancel_pending_capture():
            self.btn_delay.setText("Timer ▼")
            self._on_toast("Captura cancelada", "Se canceló el temporizador de captura", duration_ms=2000)
            return

        menu = QMenu(self)
        if self._theme is not None:
            menu.setStyleSheet(build_stylesheet(self._theme))
        act_r3 = menu.addAction("Región en 3s")
        act_r5 = menu.addAction("Región en 5s")
        act_f3 = menu.addAction("Pantalla en 3s")
        act_all = menu.addAction("Todos los monitores") if self._on_snip_full_all is not None else None
        chosen = menu.exec(self.btn_delay.mapToGlobal(QPoint(0, self.btn_delay.height() + 4)))
        if chosen is None:
            return
        if chosen is act_r3:
            self._on_toast("Región en 3 segundos...", "Pulsa Timer para cancelar", duration_ms=2600)
            self.btn_delay.setText("Cancelar")
            self.screenshot.capture_region(delay_ms=3000)
        elif chosen is act_r5:
            self._on_toast("Región en 5 segundos...", "Pulsa Timer para cancelar", duration_ms=3200)
            self.btn_delay.setText("Cancelar")
            self.screenshot.capture_region(delay_ms=5000)
        elif chosen is act_f3:
            self._on_toast("Pantalla en 3 segundos...", "Pulsa Timer para cancelar", duration_ms=2600)
            self.btn_delay.setText("Cancelar")
            self.screenshot.capture_fullscreen(delay_ms=3000, all_monitors=False)
        elif act_all is not None and chosen is act_all:
            self._on_snip_full_all()
        QTimer.singleShot(3500, self, self._sync_delay_button_label)

    def _sync_delay_button_label(self) -> None:
        if not self.screenshot._delay_timer.isActive() and not self.screenshot._hide_timer.isActive():
            self.btn_delay.setText("Timer ▼")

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
        if self._on_preview_image is not None:
            cb = self._on_preview_image
            QTimer.singleShot(0, lambda fn=cb, p=img_path: fn(p))
            return
        from app.ui.screenshot_editor import ImagePreviewDialog

        if self._preview_win is not None:
            try:
                self._preview_win.close()
            except RuntimeError:
                pass
            self._preview_win = None
        dlg = ImagePreviewDialog(img_path, theme=self._theme)
        if self._on_edit_image is not None:
            edit_cb = self._on_edit_image
            dlg.edit_requested.connect(lambda p, fn=edit_cb: QTimer.singleShot(0, lambda: fn(p)))
        dlg.closed.connect(lambda d=dlg: setattr(self, "_preview_win", None) if self._preview_win is d else None)
        self._preview_win = dlg
        dlg.show()
        dlg.raise_()
        dlg.activateWindow()

    def _edit_image_deferred(self, img_path: str) -> None:
        if self._on_edit_image is None or not img_path:
            return
        cb = self._on_edit_image
        QTimer.singleShot(0, lambda fn=cb, p=img_path: fn(p))

    def refresh(self) -> None:
        self._needs_initial_refresh = False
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
        swatch_border = "rgba(255,255,255,110)" if is_dark else "rgba(17,24,39,90)"

        ins = 0
        for idx, item in enumerate(items):
            if idx > 0:
                self.items_layout.insertWidget(ins, make_hairline_sep())
                ins += 1

            is_image = item["item_type"] == "image"
            if is_image:
                row = _DraggableClipboardImageRow(item, on_drag_state=self._on_drag_state)
            else:
                row = _ClickableClipboardTextRow(on_click=lambda it=item: self._copy_item(it))
            hl = QHBoxLayout(row)
            hl.setContentsMargins(8, 8, 6, 8)
            hl.setSpacing(6)

            if is_image:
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
                s_lbl = QLabel(f"Imagen PNG • {item['created_at'][11:16]} • Arrastrable")
                s_lbl.setObjectName("Muted")
                info.addWidget(t_lbl)
                info.addWidget(s_lbl)
                hl.addLayout(info, 1)

                if self._on_extract_text_path is not None and img_path:
                    btn_ocr_row = QPushButton("OCR")
                    btn_ocr_row.setObjectName("ChipBtn")
                    btn_ocr_row.setToolTip("Extraer texto de esta imagen")
                    btn_ocr_row.setFixedHeight(26)
                    btn_ocr_row.setStyleSheet("border-radius: 13px; padding: 0px 8px;")
                    btn_ocr_row.setCursor(Qt.CursorShape.PointingHandCursor)
                    btn_ocr_row.clicked.connect(lambda _=False, p=img_path: self._on_extract_text_path(p))
                    hl.addWidget(btn_ocr_row)

                if self._on_edit_image is not None and img_path:
                    btn_edit = QPushButton("Editar")
                    btn_edit.setObjectName("ChipBtn")
                    btn_edit.setFixedHeight(26)
                    btn_edit.setStyleSheet("border-radius: 13px; padding: 0px 9px;")
                    btn_edit.setCursor(Qt.CursorShape.PointingHandCursor)
                    btn_edit.clicked.connect(lambda _=False, p=img_path: self._edit_image_deferred(p))
                    hl.addWidget(btn_edit)

                btn_view = QPushButton("Ver")
                btn_view.setObjectName("ChipBtn")
                btn_view.setFixedHeight(26)
                btn_view.setStyleSheet("border-radius: 13px; padding: 0px 9px;")
                btn_view.clicked.connect(lambda _=False, p=img_path: self._preview_image(p))
                hl.addWidget(btn_view)
            else:
                raw_txt = str(item.get("content_text") or "")
                stripped = raw_txt.strip()
                preview = " ".join(raw_txt.splitlines())
                row.setToolTip(raw_txt[:600])

                if _HEX_COLOR_RE.match(stripped):
                    swatch = QLabel()
                    swatch.setFixedSize(14, 14)
                    swatch.setStyleSheet(
                        f"background-color: {stripped}; border: 1px solid {swatch_border}; border-radius: 4px;"
                    )
                    hl.addWidget(swatch)

                txt_lbl = ElidedLabel(preview)
                hl.addWidget(txt_lbl, 1)

                if _URL_RE.match(stripped):
                    btn_url = QPushButton("Abrir")
                    btn_url.setObjectName("ChipBtn")
                    btn_url.setFixedHeight(24)
                    btn_url.setStyleSheet("border-radius: 12px; padding: 0px 8px;")
                    btn_url.setCursor(Qt.CursorShape.PointingHandCursor)
                    btn_url.clicked.connect(lambda _=False, u=stripped: QDesktopServices.openUrl(QUrl(u)))
                    hl.addWidget(btn_url)

                if self._on_send_to_gemini is not None:
                    btn_ai = QPushButton("+IA")
                    btn_ai.setObjectName("GhostBtn")
                    btn_ai.setFixedHeight(24)
                    btn_ai.setToolTip("Enviar a Gemini")
                    btn_ai.setStyleSheet("border-radius: 12px; padding: 0px 6px;")
                    btn_ai.setCursor(Qt.CursorShape.PointingHandCursor)
                    btn_ai.clicked.connect(lambda _=False, it=item: self._on_send_to_gemini(it))
                    hl.addWidget(btn_ai)

            if self._on_send_to_shelf is not None:
                btn_shelf = QPushButton("+Est")
                btn_shelf.setObjectName("GhostBtn")
                btn_shelf.setFixedHeight(24)
                btn_shelf.setToolTip("Enviar al Estante Flotante")
                btn_shelf.setStyleSheet("border-radius: 12px; padding: 0px 6px;")
                btn_shelf.setCursor(Qt.CursorShape.PointingHandCursor)
                btn_shelf.clicked.connect(lambda _=False, it=item: self._on_send_to_shelf(it))
                hl.addWidget(btn_shelf)

            btn_copy = QPushButton(" Copiar")
            btn_copy.setObjectName("ChipBtn")
            btn_copy.setFixedHeight(26)
            btn_copy.setStyleSheet("border-radius: 13px; padding: 0px 9px;")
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
