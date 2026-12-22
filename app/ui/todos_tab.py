"""Pestaña de Lista de Actividades por Hacer (To-Do) plana, sin cajas individuales ni neón."""

from __future__ import annotations

from typing import Callable, Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from app.icons import get_icon
from app.storage import StorageManager
from app.themes import SEMANTIC_HIGH, SEMANTIC_LOW, SEMANTIC_MEDIUM, SEMANTIC_PROGRESS, ThemeSpec
from app.ui.design_widgets import ElidedLabel, MinimalCheckBox, make_hairline_sep
from app.ui.motion import SlidingNavCapsule


class TodosTab(QWidget):
    """Lista plana minimalista de tareas con filtros, selector de prioridad discreto y progreso unificado."""

    def __init__(
        self,
        storage: StorageManager,
        on_changed: Callable[[], None],
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("TodosTabRoot")
        self.setStyleSheet("QWidget#TodosTabRoot { background: transparent; }")
        self.storage = storage
        self._on_changed = on_changed
        self._filter = "all"
        self._theme: Optional[ThemeSpec] = None

        root = QVBoxLayout(self)
        root.setContentsMargins(4, 2, 4, 2)
        root.setSpacing(10)

        # Barra superior unificada: input + prioridad + botón circular '+'
        add_bar = QFrame()
        add_bar.setObjectName("UnifiedInput")
        add_bar.setFixedHeight(44)
        al = QHBoxLayout(add_bar)
        al.setContentsMargins(14, 5, 7, 5)
        al.setSpacing(8)

        self.input_title = QLineEdit()
        self.input_title.setObjectName("InlineField")
        self.input_title.setPlaceholderText("Nueva actividad por hacer...")
        self.input_title.returnPressed.connect(self._add_todo)

        self.combo_prio = QComboBox()
        self.combo_prio.setFixedHeight(28)
        self.combo_prio.setStyleSheet(
            "QComboBox { background: rgba(255,255,255,14); border: none; border-radius: 14px; padding: 2px 10px; font-size: 11px; }"
        )
        self.combo_prio.addItem("● Media", "media")
        self.combo_prio.addItem("● Alta", "alta")
        self.combo_prio.addItem("● Baja", "baja")

        self.btn_add = QPushButton()
        self.btn_add.setObjectName("AccentBtn")
        self.btn_add.setFixedSize(30, 30)
        self.btn_add.setStyleSheet("border-radius: 15px; padding: 0px;")
        self.btn_add.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_add.setToolTip("Agregar actividad")
        self.btn_add.clicked.connect(self._add_todo)

        al.addWidget(self.input_title, 1)
        al.addWidget(self.combo_prio)
        al.addWidget(self.btn_add)
        root.addWidget(add_bar)

        # Fila de filtros (dot en OLED / pill suave en Glass) + Progreso
        bar_row = QHBoxLayout()
        bar_row.setContentsMargins(2, 0, 2, 0)
        bar_row.setSpacing(8)

        self.filter_capsule = SlidingNavCapsule()
        self.filter_capsule.setFixedHeight(28)
        fcap_lay = QHBoxLayout(self.filter_capsule)
        fcap_lay.setContentsMargins(0, 0, 0, 0)
        fcap_lay.setSpacing(10)

        self._filter_btns: dict[str, QPushButton] = {}
        for fid, label in (("all", "Todas"), ("pending", "Pendientes"), ("completed", "Completadas")):
            b = QPushButton(label)
            b.setObjectName("NavBtn")
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setProperty("active", fid == "all")
            b.clicked.connect(lambda _=False, f=fid: self._set_filter(f))
            self._filter_btns[fid] = b
            fcap_lay.addWidget(b)
        self.filter_capsule.set_active_button(self._filter_btns["all"], animate=False)
        bar_row.addWidget(self.filter_capsule)

        bar_row.addStretch()
        self.progress_lbl = QLabel("0 / 0")
        self.progress_lbl.setObjectName("Muted")
        self.progress_bar = QProgressBar()
        self.progress_bar.setFixedSize(108, 4)
        self.progress_bar.setTextVisible(False)
        self.progress_bar.setStyleSheet(
            f"QProgressBar {{ background: rgba(255,255,255,26); border: none; border-radius: 2px; }}"
            f"QProgressBar::chunk {{ background: {SEMANTIC_PROGRESS}; border-radius: 2px; }}"
        )

        btn_clear = QPushButton("Limpiar hechas")
        btn_clear.setObjectName("GhostBtn")
        btn_clear.setFixedHeight(24)
        btn_clear.setStyleSheet("padding: 2px 8px; border-radius: 8px; font-size: 11px;")
        btn_clear.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_clear.clicked.connect(self._clear_done)

        bar_row.addWidget(self.progress_lbl)
        bar_row.addWidget(self.progress_bar)
        bar_row.addWidget(btn_clear)
        root.addLayout(bar_row)

        # Lista plana scrolleable (sin cajas individuales!)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list_container = QWidget()
        self.list_container.setObjectName("TodosListBox")
        self.list_container.setStyleSheet("QWidget#TodosListBox { background: transparent; }")
        self.list_layout = QVBoxLayout(self.list_container)
        self.list_layout.setContentsMargins(2, 0, 8, 6)
        self.list_layout.setSpacing(0)
        self.list_layout.addStretch()
        scroll.setWidget(self.list_container)
        root.addWidget(scroll, 1)

        self.refresh()

    def apply_theme(self, theme: ThemeSpec) -> None:
        self._theme = theme
        is_dark = theme.is_dark
        fg_btn = "#0A0A0D" if is_dark else "#FFFFFF"
        self.btn_add.setIcon(get_icon("plus", 15, fg_btn))
        self.filter_capsule.set_indicator_style("pill" if theme.is_translucent else "dot")
        self.filter_capsule.set_colors(
            theme.accent,
            is_dark=is_dark,
            radius=11.0,
            dot_color="#FFFFFF" if is_dark else "#141821",
        )
        pad = "2px 10px 3px 10px" if theme.is_translucent else "2px 4px 8px 4px"
        for btn in self._filter_btns.values():
            btn.setStyleSheet(f"padding: {pad};")
        self.combo_prio.setStyleSheet(
            f"QComboBox {{ background: {'rgba(255,255,255,14)' if is_dark else 'rgba(20,24,33,12)'}; "
            f"border: none; border-radius: 14px; padding: 2px 10px; font-size: 11px; }}"
        )
        self.progress_bar.setStyleSheet(
            f"QProgressBar {{ background: {'rgba(255,255,255,26)' if is_dark else 'rgba(20,24,33,24)'}; border: none; border-radius: 2px; }}"
            f"QProgressBar::chunk {{ background: {SEMANTIC_PROGRESS}; border-radius: 2px; }}"
        )
        self.filter_capsule.set_active_button(self._filter_btns.get(self._filter), animate=False)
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
            empty.setMinimumHeight(110)
            self.list_layout.insertWidget(0, empty)
            return

        prio_colors = {
            "alta": SEMANTIC_HIGH,
            "media": SEMANTIC_MEDIUM,
            "baja": SEMANTIC_LOW,
        }
        is_dark = self._theme.is_dark if self._theme else True
        del_icon_color = "rgba(255, 255, 255, 118)" if is_dark else "#6E778B"
        muted_col = "rgba(255, 255, 255, 108)" if is_dark else "#6E778B"

        ins = 0
        for idx, row in enumerate(items):
            if idx > 0:
                self.list_layout.insertWidget(ins, make_hairline_sep())
                ins += 1

            flat = QFrame()
            flat.setObjectName("FlatRow")
            flat.setFixedHeight(40)
            hl = QHBoxLayout(flat)
            hl.setContentsMargins(8, 2, 6, 2)
            hl.setSpacing(10)

            chk = MinimalCheckBox()
            chk.set_theme_mode(is_dark, SEMANTIC_PROGRESS)
            chk.setChecked(bool(row["completed"]))
            chk.clicked.connect(lambda _=False, tid=row["id"]: self._toggle_todo(tid))
            hl.addWidget(chk)

            prio = str(row.get("priority") or "media")
            dot = QLabel("●")
            dot.setFixedWidth(10)
            dot.setAlignment(Qt.AlignmentFlag.AlignCenter)
            p_col = prio_colors.get(prio, muted_col)
            if row["completed"]:
                p_col = muted_col
            dot.setStyleSheet(f"color: {p_col}; font-size: 9px; background: transparent;")
            hl.addWidget(dot)

            lbl = ElidedLabel(str(row["title"]))
            if row["completed"]:
                lbl.setStyleSheet(f"text-decoration: line-through; color: {muted_col}; background: transparent;")
            else:
                lbl.setStyleSheet("background: transparent;")
            hl.addWidget(lbl, 1)

            prio_tag = QLabel(prio.capitalize())
            if prio == "alta" and not row["completed"]:
                prio_tag.setStyleSheet(f"color: {SEMANTIC_HIGH}; font-size: 11px; font-weight: 600; background: transparent;")
            else:
                prio_tag.setObjectName("Muted")
            hl.addWidget(prio_tag)

            btn_del = QPushButton()
            btn_del.setObjectName("GhostBtn")
            btn_del.setFixedSize(26, 26)
            btn_del.setStyleSheet("border-radius: 13px; padding: 0px;")
            btn_del.setCursor(Qt.CursorShape.PointingHandCursor)
            btn_del.setIcon(get_icon("trash", 14, del_icon_color))
            btn_del.clicked.connect(lambda _=False, tid=row["id"]: self._delete_todo(tid))
            hl.addWidget(btn_del)

            self.list_layout.insertWidget(ins, flat)
            ins += 1
