"""Pestaña de Lista de Actividades por Hacer (To-Do) con prioridades y progreso."""

from __future__ import annotations

from typing import Callable, Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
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
from app.themes import ThemeSpec


class TodosTab(QWidget):
    """Lista de tareas con filtros, prioridad y barra de progreso."""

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

        # Barra superior: entrada + prioridad + añadir
        add_card = QFrame()
        add_card.setObjectName("Card")
        al = QHBoxLayout(add_card)
        al.setContentsMargins(10, 8, 10, 8)
        al.setSpacing(8)

        self.input_title = QLineEdit()
        self.input_title.setPlaceholderText("Nueva actividad por hacer...")
        self.input_title.returnPressed.connect(self._add_todo)

        self.combo_prio = QComboBox()
        self.combo_prio.addItem("Prioridad Media", "media")
        self.combo_prio.addItem("Prioridad Alta", "alta")
        self.combo_prio.addItem("Prioridad Baja", "baja")

        btn_add = QPushButton("Agregar")
        btn_add.setObjectName("AccentBtn")
        btn_add.clicked.connect(self._add_todo)

        al.addWidget(self.input_title, 1)
        al.addWidget(self.combo_prio)
        al.addWidget(btn_add)
        root.addWidget(add_card)

        # Filtros + Progreso
        bar_row = QHBoxLayout()
        bar_row.setSpacing(6)
        self._filter_btns: dict[str, QPushButton] = {}
        for fid, label in (("all", "Todas"), ("pending", "Pendientes"), ("completed", "Completadas")):
            b = QPushButton(label)
            b.setObjectName("ChipBtn")
            b.setProperty("active", fid == "all")
            b.clicked.connect(lambda _=False, f=fid: self._set_filter(f))
            self._filter_btns[fid] = b
            bar_row.addWidget(b)

        bar_row.addStretch()
        self.progress_lbl = QLabel("0 / 0")
        self.progress_lbl.setObjectName("Muted")
        self.progress_bar = QProgressBar()
        self.progress_bar.setFixedWidth(130)
        self.progress_bar.setTextVisible(False)

        btn_clear = QPushButton("Limpiar hechas")
        btn_clear.setObjectName("ChipBtn")
        btn_clear.clicked.connect(self._clear_done)

        bar_row.addWidget(self.progress_lbl)
        bar_row.addWidget(self.progress_bar)
        bar_row.addWidget(btn_clear)
        root.addLayout(bar_row)

        # Lista scrolleable
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        self.list_container = QWidget()
        self.list_layout = QVBoxLayout(self.list_container)
        self.list_layout.setContentsMargins(0, 0, 4, 0)
        self.list_layout.setSpacing(6)
        self.list_layout.addStretch()
        scroll.setWidget(self.list_container)
        root.addWidget(scroll, 1)

        self.refresh()

    def apply_theme(self, theme: ThemeSpec) -> None:
        self._theme = theme
        self.refresh()

    def _set_filter(self, fid: str) -> None:
        self._filter = fid
        for k, btn in self._filter_btns.items():
            btn.setProperty("active", k == fid)
            btn.style().unpolish(btn)
            btn.style().polish(btn)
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
            empty = QLabel("No hay actividades en esta vista. ¡Agrega una arriba!")
            empty.setObjectName("Muted")
            empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
            empty.setMinimumHeight(90)
            self.list_layout.insertWidget(0, empty)
            return

        prio_colors = {
            "alta": "#FB7185",
            "media": "#FBBF24",
            "baja": "#34D399",
        }
        del_icon_color = self._theme.text_muted if self._theme else "#9499AD"

        for idx, row in enumerate(items):
            card = QFrame()
            card.setObjectName("CardAlt")
            hl = QHBoxLayout(card)
            hl.setContentsMargins(10, 7, 10, 7)
            hl.setSpacing(8)

            chk = QCheckBox()
            chk.setChecked(bool(row["completed"]))
            chk.clicked.connect(lambda _=False, tid=row["id"]: self._toggle_todo(tid))
            hl.addWidget(chk)

            dot = QLabel("●")
            dot.setStyleSheet(
                f"color: {prio_colors.get(row['priority'], '#9499AD')}; font-size: 11px;"
            )
            hl.addWidget(dot)

            lbl = QLabel(row["title"])
            lbl.setWordWrap(True)
            if row["completed"]:
                muted = self._theme.text_muted if self._theme else "#7E8499"
                lbl.setStyleSheet(f"text-decoration: line-through; color: {muted};")
            hl.addWidget(lbl, 1)

            prio_tag = QLabel(row["priority"].capitalize())
            prio_tag.setObjectName("Muted")
            hl.addWidget(prio_tag)

            btn_del = QPushButton()
            btn_del.setObjectName("GhostBtn")
            btn_del.setFixedSize(26, 26)
            btn_del.setIcon(get_icon("trash", 14, del_icon_color))
            btn_del.clicked.connect(lambda _=False, tid=row["id"]: self._delete_todo(tid))
            hl.addWidget(btn_del)

            self.list_layout.insertWidget(idx, card)
