"""Pestaña de Lista de Actividades por Hacer (To-Do) plana, edición inline, Pomodoro y Deshacer."""

from __future__ import annotations

from typing import Callable, Optional

from PySide6.QtCore import QTimer, Qt, Signal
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
from app.themes import (
    SEMANTIC_HIGH,
    SEMANTIC_LOW,
    SEMANTIC_MEDIUM,
    SEMANTIC_PROGRESS,
    ThemeSpec,
    accent_foreground_color,
)
from app.ui.design_widgets import ElidedLabel, MinimalCheckBox, make_hairline_sep
from app.ui.motion import SlidingNavCapsule


class _InlineTodoLineEdit(QLineEdit):
    """Campo de edición inline que cancela con Escape sin cerrar el hub."""

    escape_pressed = Signal()

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_Escape:
            self.escape_pressed.emit()
            event.accept()
            return
        super().keyPressEvent(event)


class TodosTab(QWidget):
    """Lista plana minimalista de tareas con edición inline, foco Pomodoro y deshacer."""

    def __init__(
        self,
        storage: StorageManager,
        on_changed: Callable[[], None],
        parent: Optional[QWidget] = None,
        *,
        on_focus_pomodoro: Optional[Callable[[int, str], None]] = None,
        defer_initial_refresh: bool = False,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("TodosTabRoot")
        self.setStyleSheet("QWidget#TodosTabRoot { background: transparent; }")
        self.storage = storage
        self._on_changed = on_changed
        self._on_focus_pomodoro = on_focus_pomodoro
        self._filter = "all"
        self._theme: Optional[ThemeSpec] = None
        self._editing_todo_id: Optional[int] = None
        self._active_edit_input: Optional[_InlineTodoLineEdit] = None
        self._active_edit_prio: Optional[QComboBox] = None
        self._undo_snapshot: list[dict] = []
        self._has_rendered = False
        self._rendered_is_dark: Optional[bool] = None

        self._undo_timer = QTimer(self)
        self._undo_timer.setSingleShot(True)
        self._undo_timer.setInterval(6000)
        self._undo_timer.timeout.connect(self._hide_undo_bar)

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
        self.combo_prio.addItem("● Media", "media")
        self.combo_prio.addItem("● Alta", "alta")
        self.combo_prio.addItem("● Baja", "baja")

        self.btn_add = QPushButton()
        self.btn_add.setObjectName("AccentBtn")
        self.btn_add.setFixedSize(30, 30)
        self.btn_add.setStyleSheet("border-radius: 15px; padding: 0px;")
        self.btn_add.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_add.setToolTip("Agregar actividad")
        self.btn_add.setIcon(get_icon("plus", 15, "#0A0A0D"))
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

        # Lista plana scrolleable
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

        # Barra discreta de feedback / deshacer
        self.undo_bar = QFrame()
        self.undo_bar.setObjectName("UndoBar")
        self.undo_bar.setFixedHeight(34)
        self.undo_bar.setVisible(False)
        ul = QHBoxLayout(self.undo_bar)
        ul.setContentsMargins(10, 4, 6, 4)
        ul.setSpacing(8)
        self.undo_lbl = ElidedLabel("")
        self.undo_lbl.setObjectName("Muted")
        self.btn_undo = QPushButton("Deshacer")
        self.btn_undo.setObjectName("ChipBtn")
        self.btn_undo.setFixedHeight(24)
        self.btn_undo.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_undo.clicked.connect(self._undo_delete)
        self.btn_undo_close = QPushButton("×")
        self.btn_undo_close.setObjectName("GhostBtn")
        self.btn_undo_close.setFixedSize(22, 22)
        self.btn_undo_close.setStyleSheet("padding: 0px; border-radius: 11px;")
        self.btn_undo_close.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_undo_close.clicked.connect(self._hide_undo_bar)
        ul.addWidget(self.undo_lbl, 1)
        ul.addWidget(self.btn_undo)
        ul.addWidget(self.btn_undo_close)
        root.addWidget(self.undo_bar)

        if not defer_initial_refresh:
            self.refresh()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if not self._has_rendered:
            self.refresh()

    def apply_theme(self, theme: ThemeSpec) -> None:
        self._theme = theme
        is_dark = theme.is_dark
        fg_btn = accent_foreground_color(theme)
        self.btn_add.setIcon(get_icon("plus", 15, fg_btn))
        self.filter_capsule.set_indicator_style("pill" if theme.is_translucent else "dot")
        self.filter_capsule.set_colors(
            theme.accent,
            is_dark=is_dark,
            radius=11.0,
            dot_color=theme.text_primary,
        )
        pad = "2px 10px 3px 10px" if theme.is_translucent else "2px 4px 8px 4px"
        for btn in self._filter_btns.values():
            btn.setStyleSheet(f"padding: {pad};")
        self.combo_prio.setStyleSheet(
            f"QComboBox {{ background: {theme.surface_alt}; border: 1px solid {theme.border_color}; "
            f"border-radius: 14px; padding: 2px 10px; font-size: 11px; color: {theme.text_primary}; }}"
        )
        self.progress_bar.setStyleSheet(
            f"QProgressBar {{ background: {theme.border_color}; border: none; border-radius: 2px; }}"
            f"QProgressBar::chunk {{ background: {SEMANTIC_PROGRESS}; border-radius: 2px; }}"
        )
        self.undo_bar.setStyleSheet(
            f"QFrame#UndoBar {{ background: {theme.surface_alt}; "
            f"border: 1px solid {theme.border_color}; border-radius: 10px; }}"
        )
        self.filter_capsule.set_active_button(self._filter_btns.get(self._filter), animate=False)
        if not self._has_rendered or self._rendered_is_dark != is_dark:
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

    def _start_edit(self, todo_id: int) -> None:
        self._editing_todo_id = int(todo_id)
        self.refresh()
        if self._active_edit_input is not None:
            self._active_edit_input.setFocus()
            self._active_edit_input.selectAll()

    def _cancel_edit(self) -> None:
        self._editing_todo_id = None
        self.refresh()

    def _commit_edit(self, todo_id: int, edit_input: QLineEdit, edit_prio: QComboBox) -> None:
        new_title = edit_input.text().strip()
        new_prio = str(edit_prio.currentData() or "media")
        if new_title:
            self.storage.update_todo(todo_id, new_title, new_prio)
        self._editing_todo_id = None
        self.refresh()
        self._on_changed()

    def _show_undo_feedback(self, message: str, snapshot: list[dict]) -> None:
        self._undo_snapshot = list(snapshot)
        self.undo_lbl.setText(message)
        self.btn_undo.setVisible(bool(self._undo_snapshot))
        self.undo_bar.setVisible(True)
        self._undo_timer.start()

    def _hide_undo_bar(self) -> None:
        self._undo_timer.stop()
        self.undo_bar.setVisible(False)
        self._undo_snapshot = []

    def _undo_delete(self) -> None:
        if not self._undo_snapshot:
            self._hide_undo_bar()
            return
        snap = self._undo_snapshot
        self._hide_undo_bar()
        self.storage.restore_todos(snap)
        self.refresh()
        self._on_changed()

    def _delete_todo(self, todo_id: int) -> None:
        snap = self.storage.get_todo(todo_id)
        self.storage.delete_todo(todo_id)
        if self._editing_todo_id == todo_id:
            self._editing_todo_id = None
        self.refresh()
        self._on_changed()
        if snap is not None:
            short_title = str(snap.get("title") or "")[:36]
            self._show_undo_feedback(f"Tarea eliminada: {short_title}", [snap])

    def _clear_done(self) -> None:
        done_rows = self.storage.list_todos("completed")
        if not done_rows:
            self._show_undo_feedback("No hay tareas completadas para limpiar.", [])
            return
        self.storage.clear_completed_todos()
        if self._editing_todo_id is not None and self.storage.get_todo(self._editing_todo_id) is None:
            self._editing_todo_id = None
        self.refresh()
        self._on_changed()
        n = len(done_rows)
        label = f"{n} tarea completada eliminada" if n == 1 else f"{n} tareas completadas eliminadas"
        self._show_undo_feedback(label, done_rows)

    def refresh(self) -> None:
        self._active_edit_input = None
        self._active_edit_prio = None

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

        is_dark = self._theme.is_dark if self._theme else True
        self._has_rendered = True
        self._rendered_is_dark = is_dark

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
        icon_col = self._theme.text_secondary if self._theme else "rgba(255, 255, 255, 165)"
        muted_col = self._theme.text_muted if self._theme else "rgba(255, 255, 255, 108)"
        btn_fg = accent_foreground_color(self._theme) if self._theme else "#0A0A0D"

        ins = 0
        for idx, row in enumerate(items):
            if idx > 0:
                self.list_layout.insertWidget(ins, make_hairline_sep())
                ins += 1

            tid = int(row["id"])
            title = str(row["title"])
            prio = str(row.get("priority") or "media")

            flat = QFrame()
            flat.setObjectName("FlatRow")
            flat.setFixedHeight(42 if self._editing_todo_id == tid else 40)
            hl = QHBoxLayout(flat)
            hl.setContentsMargins(8, 2, 6, 2)
            hl.setSpacing(8)

            if self._editing_todo_id == tid:
                edit_in = _InlineTodoLineEdit(title)
                edit_in.setFixedHeight(28)
                edit_prio = QComboBox()
                edit_prio.setFixedHeight(28)
                edit_prio.addItem("Alta", "alta")
                edit_prio.addItem("Media", "media")
                edit_prio.addItem("Baja", "baja")
                p_idx = edit_prio.findData(prio)
                edit_prio.setCurrentIndex(p_idx if p_idx >= 0 else 1)

                btn_save = QPushButton()
                btn_save.setObjectName("AccentBtn")
                btn_save.setFixedSize(26, 26)
                btn_save.setStyleSheet("border-radius: 13px; padding: 0px;")
                btn_save.setCursor(Qt.CursorShape.PointingHandCursor)
                btn_save.setToolTip("Guardar cambios")
                btn_save.setIcon(get_icon("check", 13, btn_fg))

                btn_cancel = QPushButton()
                btn_cancel.setObjectName("GhostBtn")
                btn_cancel.setFixedSize(26, 26)
                btn_cancel.setStyleSheet("border-radius: 13px; padding: 0px;")
                btn_cancel.setCursor(Qt.CursorShape.PointingHandCursor)
                btn_cancel.setToolTip("Cancelar edición")
                btn_cancel.setIcon(get_icon("close", 13, icon_col))

                edit_in.returnPressed.connect(
                    lambda t_id=tid, ei=edit_in, ep=edit_prio: self._commit_edit(t_id, ei, ep)
                )
                edit_in.escape_pressed.connect(self._cancel_edit)
                btn_save.clicked.connect(
                    lambda _=False, t_id=tid, ei=edit_in, ep=edit_prio: self._commit_edit(t_id, ei, ep)
                )
                btn_cancel.clicked.connect(self._cancel_edit)

                self._active_edit_input = edit_in
                self._active_edit_prio = edit_prio

                hl.addWidget(edit_in, 1)
                hl.addWidget(edit_prio)
                hl.addWidget(btn_save)
                hl.addWidget(btn_cancel)
            else:
                chk = MinimalCheckBox()
                chk.set_theme_mode(is_dark, SEMANTIC_PROGRESS)
                chk.setChecked(bool(row["completed"]))
                chk.clicked.connect(lambda _=False, t_id=tid: self._toggle_todo(t_id))
                hl.addWidget(chk)

                dot = QLabel("●")
                dot.setFixedWidth(10)
                dot.setAlignment(Qt.AlignmentFlag.AlignCenter)
                p_col = prio_colors.get(prio, muted_col)
                if row["completed"]:
                    p_col = muted_col
                dot.setStyleSheet(f"color: {p_col}; font-size: 9px; background: transparent;")
                hl.addWidget(dot)

                lbl = ElidedLabel(title)
                if row["completed"]:
                    lbl.setStyleSheet(
                        f"text-decoration: line-through; color: {muted_col}; background: transparent;"
                    )
                else:
                    lbl.setStyleSheet("background: transparent;")
                hl.addWidget(lbl, 1)

                prio_tag = QLabel(prio.capitalize())
                if prio == "alta" and not row["completed"]:
                    prio_tag.setStyleSheet(
                        f"color: {SEMANTIC_HIGH}; font-size: 11px; font-weight: 600; background: transparent;"
                    )
                else:
                    prio_tag.setObjectName("Muted")
                hl.addWidget(prio_tag)

                if not row["completed"] and self._on_focus_pomodoro is not None:
                    btn_focus = QPushButton()
                    btn_focus.setObjectName("GhostBtn")
                    btn_focus.setFixedSize(26, 26)
                    btn_focus.setStyleSheet("border-radius: 13px; padding: 0px;")
                    btn_focus.setCursor(Qt.CursorShape.PointingHandCursor)
                    btn_focus.setToolTip("Enfocar en Pomodoro")
                    btn_focus.setIcon(get_icon("pomodoro", 14, icon_col))
                    btn_focus.clicked.connect(
                        lambda _=False, t_id=tid, t_txt=title: self._on_focus_pomodoro(t_id, t_txt)
                    )
                    hl.addWidget(btn_focus)

                btn_edit = QPushButton()
                btn_edit.setObjectName("GhostBtn")
                btn_edit.setFixedSize(26, 26)
                btn_edit.setStyleSheet("border-radius: 13px; padding: 0px;")
                btn_edit.setCursor(Qt.CursorShape.PointingHandCursor)
                btn_edit.setToolTip("Editar tarea")
                btn_edit.setIcon(get_icon("edit", 13, icon_col))
                btn_edit.clicked.connect(lambda _=False, t_id=tid: self._start_edit(t_id))
                hl.addWidget(btn_edit)

                btn_del = QPushButton()
                btn_del.setObjectName("GhostBtn")
                btn_del.setFixedSize(26, 26)
                btn_del.setStyleSheet("border-radius: 13px; padding: 0px;")
                btn_del.setCursor(Qt.CursorShape.PointingHandCursor)
                btn_del.setToolTip("Eliminar tarea")
                btn_del.setIcon(get_icon("trash", 14, icon_col))
                btn_del.clicked.connect(lambda _=False, t_id=tid: self._delete_todo(t_id))
                hl.addWidget(btn_del)

            self.list_layout.insertWidget(ins, flat)
            ins += 1

    def cleanup(self) -> None:
        self._undo_timer.stop()
