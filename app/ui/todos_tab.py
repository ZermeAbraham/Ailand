"""Pestaña de Lista de Actividades por Hacer (To-Do) plana, sin cajas y con cromo neutro."""

from __future__ import annotations

from typing import Callable, Optional

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import (
    QAbstractButton,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from app.icons import get_icon
from app.storage import StorageManager
from app.theme_tokens import resolve_tokens
from app.themes import ThemeSpec
from app.ui.motion import SlidingNavCapsule


def _dot_icon(hex_color: str, size: int = 8) -> QIcon:
    px = QPixmap(size * 2, size * 2)
    px.setDevicePixelRatio(2)
    px.fill(Qt.GlobalColor.transparent)
    p = QPainter(px)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(hex_color))
    p.drawEllipse(QRectF(1.0, 1.0, size - 2.0, size - 2.0))
    p.end()
    return QIcon(px)


class _TodoCheckBox(QAbstractButton):
    """Checkbox redondeado con relleno #6BA4C8 y check blanco nítido al completar."""

    def __init__(self, checked: bool = False, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setCheckable(True)
        self.setChecked(bool(checked))
        self.setFixedSize(18, 18)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        r = QRectF(1.0, 1.0, 16.0, 16.0)
        if self.isChecked():
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor("#6BA4C8"))
            p.drawRoundedRect(r, 5.0, 5.0)
            path = QPainterPath()
            path.moveTo(5.0, 9.2)
            path.lineTo(7.8, 12.0)
            path.lineTo(13.0, 6.2)
            p.setPen(QPen(QColor("#FFFFFF"), 1.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawPath(path)
        else:
            alpha = 135 if self.underMouse() else 72
            p.setPen(QPen(QColor(255, 255, 255, alpha), 1.4))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(r, 5.0, 5.0)
        p.end()


class TodosTab(QWidget):
    """Lista de tareas plana con captura unificada, filtros y progreso semántico."""

    def __init__(
        self,
        storage: StorageManager,
        on_changed: Callable[[], None],
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.storage = storage
        self._on_changed = on_changed
        self._filter = "all"
        self._theme: Optional[ThemeSpec] = None

        root = QVBoxLayout(self)
        root.setContentsMargins(2, 2, 2, 2)
        root.setSpacing(10)

        # Barra superior unificada: QLineEdit + selector de prioridad + botón circular blanco '+'
        add_card = QFrame()
        add_card.setObjectName("TodoCaptureBar")
        al = QHBoxLayout(add_card)
        al.setContentsMargins(12, 6, 8, 6)
        al.setSpacing(8)

        self.input_title = QLineEdit()
        self.input_title.setPlaceholderText("Nueva actividad por hacer...")
        self.input_title.setStyleSheet("background: transparent; border: none; padding: 4px 2px;")
        self.input_title.returnPressed.connect(self._add_todo)

        self.combo_prio = QComboBox()
        self.combo_prio.setStyleSheet(
            "QComboBox { background: rgba(255, 255, 255, 16); border: none; border-radius: 999px; padding: 4px 10px; }"
        )
        self.combo_prio.addItem(_dot_icon("#EAB365"), "Media", "media")
        self.combo_prio.addItem(_dot_icon("#E57373"), "Alta", "alta")
        self.combo_prio.addItem(_dot_icon("#6FCF97"), "Baja", "baja")

        self.btn_add = QPushButton()
        self.btn_add.setObjectName("AccentBtn")
        self.btn_add.setFixedSize(28, 28)
        self.btn_add.setStyleSheet("padding: 0px; border-radius: 14px;")
        self.btn_add.setToolTip("Agregar tarea")
        self.btn_add.setIcon(get_icon("plus", 14, "#000000"))
        self.btn_add.clicked.connect(self._add_todo)

        al.addWidget(self.input_title, 1)
        al.addWidget(self.combo_prio)
        al.addWidget(self.btn_add)
        root.addWidget(add_card)

        # Filtros + Progreso
        bar_row = QHBoxLayout()
        bar_row.setSpacing(8)

        self.filter_capsule = SlidingNavCapsule()
        self.filter_capsule.setFixedHeight(30)
        fc_lay = QHBoxLayout(self.filter_capsule)
        fc_lay.setContentsMargins(2, 2, 2, 2)
        fc_lay.setSpacing(2)

        self._filter_btns: dict[str, QPushButton] = {}
        for fid, label in (("all", "Todas"), ("pending", "Pendientes"), ("completed", "Completadas")):
            b = QPushButton(label, self.filter_capsule)
            b.setObjectName("FilterTabBtn")
            b.setProperty("active", fid == "all")
            b.clicked.connect(lambda _=False, f=fid: self._set_filter(f))
            self._filter_btns[fid] = b
            fc_lay.addWidget(b)
        self.filter_capsule.set_active_button(self._filter_btns["all"], animate=False)
        bar_row.addWidget(self.filter_capsule)

        bar_row.addStretch()
        self.progress_lbl = QLabel("0 / 0 hechas")
        self.progress_lbl.setObjectName("Muted")
        self.progress_bar = QProgressBar()
        self.progress_bar.setFixedWidth(120)
        self.progress_bar.setFixedHeight(4)
        self.progress_bar.setTextVisible(False)

        btn_clear = QPushButton("Limpiar hechas")
        btn_clear.setObjectName("GhostBtn")
        btn_clear.setStyleSheet("font-size: 11px; padding: 4px 8px;")
        btn_clear.clicked.connect(self._clear_done)

        bar_row.addWidget(self.progress_lbl)
        bar_row.addWidget(self.progress_bar)
        bar_row.addWidget(btn_clear)
        root.addLayout(bar_row)

        # Lista plana scrolleable sin cajas por fila
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list_container = QWidget()
        self.list_layout = QVBoxLayout(self.list_container)
        self.list_layout.setContentsMargins(0, 0, 4, 12)
        self.list_layout.setSpacing(0)
        self.list_layout.addStretch()
        scroll.setWidget(self.list_container)
        root.addWidget(scroll, 1)

        self.refresh()

    def apply_theme(self, theme: ThemeSpec) -> None:
        self._theme = theme
        tk = resolve_tokens(theme)
        self.btn_add.setIcon(get_icon("plus", 14, str(tk["btn_primary_fg"])))
        self.filter_capsule.set_colors(
            "#FFFFFF",
            is_dark=True,
            radius=999.0,
            indicator_mode=str(tk.get("tab_mode", "dot")),
        )
        self.refresh()

    def _set_filter(self, fid: str) -> None:
        self._filter = fid
        for k, btn in self._filter_btns.items():
            btn.setProperty("active", k == fid)
            btn.style().unpolish(btn)
            btn.style().polish(btn)
        self.filter_capsule.set_active_button(self._filter_btns.get(fid), animate=True)
        self.refresh()

    def _add_todo(self) -> None:
        text = self.input_title.text().strip()
        if not text:
            return
        prio = self.combo_prio.currentData() or "media"
        self.storage.add_todo(text, prio)
        self.input_title.clear()
        self.refresh()
        self._on_changed()

    def _toggle_todo(self, todo_id: int) -> None:
        self.storage.toggle_todo(todo_id)
        self.refresh()
        self._on_changed()

    def _delete_todo(self, todo_id: int) -> None:
        self.storage.delete_todo(todo_id)
        self.refresh()
        self._on_changed()

    def _clear_done(self) -> None:
        self.storage.clear_completed_todos()
        self.refresh()
        self._on_changed()

    def refresh(self) -> None:
        while self.list_layout.count() > 1:
            item = self.list_layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()

        items = self.storage.list_todos(self._filter)
        done, total = self.storage.todo_counts()
        self.progress_lbl.setText(f"{done} / {total} hechas")
        self.progress_bar.setMaximum(max(1, total))
        self.progress_bar.setValue(done if total > 0 else 0)

        if not items:
            empty = QLabel("No hay actividades en esta vista. Agrega una arriba.")
            empty.setObjectName("Muted")
            empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
            empty.setMinimumHeight(96)
            self.list_layout.insertWidget(0, empty)
            return

        tk = resolve_tokens(self._theme) if self._theme else resolve_tokens("dynamic_oled")
        prio_colors = {
            "alta": str(tk["prio_high"]),
            "media": str(tk["prio_med"]),
            "baja": str(tk["prio_low"]),
        }
        del_icon_color = str(tk["text_tertiary"])

        insert_pos = 0
        for idx, row in enumerate(items):
            if idx > 0:
                sep = QFrame()
                sep.setObjectName("Divider")
                sep.setFixedHeight(1)
                self.list_layout.insertWidget(insert_pos, sep)
                insert_pos += 1

            row_frame = QFrame()
            row_frame.setObjectName("FlatRow")
            hl = QHBoxLayout(row_frame)
            hl.setContentsMargins(8, 8, 6, 8)
            hl.setSpacing(10)

            chk = _TodoCheckBox(bool(row["completed"]))
            chk.clicked.connect(lambda _=False, tid=row["id"]: self._toggle_todo(tid))
            hl.addWidget(chk)

            dot_col = "#6BA4C8" if row["completed"] else prio_colors.get(row["priority"], str(tk["text_tertiary"]))
            dot = QLabel()
            dot.setFixedSize(7, 7)
            dot.setStyleSheet(f"background-color: {dot_col}; border-radius: 3.5px;")
            hl.addWidget(dot)

            title_txt = str(row["title"])
            lbl = QLabel()
            lbl.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
            lbl.setToolTip(title_txt)
            elided = lbl.fontMetrics().elidedText(title_txt, Qt.TextElideMode.ElideRight, 580)
            lbl.setText(elided)
            if row["completed"]:
                lbl.setStyleSheet(f"text-decoration: line-through; color: {tk['text_tertiary']}; background: transparent;")
            else:
                lbl.setStyleSheet(f"color: {tk['text_primary']}; background: transparent;")
            hl.addWidget(lbl, 1)

            prio_key = str(row["priority"])
            prio_tag = QLabel(prio_key.capitalize())
            prio_tag.setObjectName("Muted")
            if prio_key == "alta" and not row["completed"]:
                prio_tag.setStyleSheet(f"color: {tk['prio_high']}; font-size: 11px; font-weight: 600; background: transparent;")
            hl.addWidget(prio_tag)

            btn_del = QPushButton()
            btn_del.setObjectName("GhostBtn")
            btn_del.setFixedSize(26, 26)
            btn_del.setIcon(get_icon("trash", 14, del_icon_color))
            btn_del.clicked.connect(lambda _=False, tid=row["id"]: self._delete_todo(tid))
            hl.addWidget(btn_del)

            self.list_layout.insertWidget(insert_pos, row_frame)
            insert_pos += 1
