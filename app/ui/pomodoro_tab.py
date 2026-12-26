"""Pestaña Pomodoro con anillo circular animado, selector de tarea To-Do y ajustes."""

from __future__ import annotations

from typing import Optional

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPen
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from app.services.pomodoro_service import PomodoroService
from app.storage import StorageManager
from app.themes import SEMANTIC_HIGH, ThemeSpec, parse_css_color
from app.ui.design_widgets import make_v_divider


class PomodoroRingWidget(QWidget):
    """Anillo circular de progreso dibujado con QPainter antialias."""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setFixedSize(196, 196)
        self._progress = 1.0
        self._time_text = "25:00"
        self._mode_text = "Enfoque"
        self._accent = QColor("#5AC8FA")
        self._track = QColor(255, 255, 255, 45)
        self._text_col = QColor("#FFFFFF")
        self._sub_col = QColor("#B8C0CF")

    def set_theme(self, theme: ThemeSpec) -> None:
        self._accent = QColor(SEMANTIC_HIGH if theme.is_dark else theme.accent)
        self._track = parse_css_color(theme.border_color, "rgba(255,255,255,26)")
        self._text_col = parse_css_color(theme.text_primary, "#FFFFFF")
        self._sub_col = parse_css_color(theme.text_secondary, "#CBD5E1")
        self.update()

    def set_state(self, remaining_sec: int, total_sec: int, mode_label: str) -> None:
        m, s = divmod(max(0, remaining_sec), 60)
        self._time_text = f"{m:02d}:{s:02d}"
        self._mode_text = mode_label
        self._progress = (remaining_sec / total_sec) if total_sec > 0 else 0.0
        self.update()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = QRectF(14, 14, self.width() - 28, self.height() - 28)

        p.setPen(QPen(self._track, 5.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawEllipse(rect)

        p.setPen(QPen(self._accent, 5.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        span = int(-360 * 16 * max(0.0, min(1.0, self._progress)))
        p.drawArc(rect, 90 * 16, span)

        f_time = QFont("Segoe UI", 28)
        f_time.setPixelSize(34)
        f_time.setBold(True)
        p.setFont(f_time)
        p.setPen(self._text_col)
        p.drawText(rect.adjusted(0, -10, 0, -10), Qt.AlignmentFlag.AlignCenter, self._time_text)

        f_mode = QFont("Segoe UI", 12)
        f_mode.setPixelSize(12)
        p.setFont(f_mode)
        p.setPen(self._sub_col)
        p.drawText(rect.adjusted(0, 34, 0, 34), Qt.AlignmentFlag.AlignCenter, self._mode_text)
        p.end()


class PomodoroTab(QWidget):
    """Vista completa del temporizador Pomodoro con modos, tarea vinculada y racha."""

    def __init__(
        self,
        pomodoro: PomodoroService,
        storage: StorageManager,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.pomo = pomodoro
        self.storage = storage

        root = QHBoxLayout(self)
        root.setContentsMargins(2, 2, 2, 2)
        root.setSpacing(12)

        # Panel izquierdo: Anillo + botones (plano OLED)
        left_card = QFrame()
        left_card.setStyleSheet("background: transparent; border: none;")
        ll = QVBoxLayout(left_card)
        ll.setContentsMargins(10, 8, 10, 8)
        ll.setSpacing(8)

        mode_row = QHBoxLayout()
        mode_row.setSpacing(6)
        self._mode_btns: dict[str, QPushButton] = {}
        for mid, lbl in (
            ("focus", "Enfoque"),
            ("short_break", "Descanso"),
            ("long_break", "Largo"),
        ):
            b = QPushButton(lbl)
            b.setObjectName("ChipBtn")
            b.setProperty("active", mid == self.pomo.mode)
            b.clicked.connect(lambda _=False, m=mid: self.pomo.set_mode(m))
            self._mode_btns[mid] = b
            mode_row.addWidget(b)
        ll.addLayout(mode_row)

        ring_wrap = QHBoxLayout()
        ring_wrap.addStretch()
        self.ring = PomodoroRingWidget()
        ring_wrap.addWidget(self.ring)
        ring_wrap.addStretch()
        ll.addLayout(ring_wrap)

        ctrl_row = QHBoxLayout()
        ctrl_row.setSpacing(8)
        self.btn_toggle = QPushButton("Iniciar")
        self.btn_toggle.setObjectName("AccentBtn")
        self.btn_toggle.setFixedHeight(34)
        self.btn_toggle.setStyleSheet("border-radius: 17px;")
        self.btn_toggle.clicked.connect(self.pomo.toggle_start_pause)
        btn_reset = QPushButton("Reiniciar")
        btn_reset.clicked.connect(self.pomo.reset)
        ctrl_row.addWidget(self.btn_toggle, 1)
        ctrl_row.addWidget(btn_reset)
        ll.addLayout(ctrl_row)

        quick_row = QHBoxLayout()
        quick_row.setSpacing(6)
        self.btn_add_5 = QPushButton("+5 min")
        self.btn_add_5.setObjectName("ChipBtn")
        self.btn_add_5.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_add_5.clicked.connect(lambda: self.pomo.add_minutes(5))

        self.btn_skip = QPushButton("Saltar fase")
        self.btn_skip.setObjectName("ChipBtn")
        self.btn_skip.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_skip.clicked.connect(self.pomo.skip_phase)

        quick_row.addStretch()
        quick_row.addWidget(self.btn_add_5)
        quick_row.addWidget(self.btn_skip)
        quick_row.addStretch()
        ll.addLayout(quick_row)

        root.addWidget(left_card, 1)
        root.addWidget(make_v_divider(margin_y=12))

        # Panel derecho: Tarea vinculada, racha, duraciones y toggles
        right_card = QFrame()
        right_card.setStyleSheet("background: transparent; border: none;")
        rl = QVBoxLayout(right_card)
        rl.setContentsMargins(10, 8, 10, 8)
        rl.setSpacing(7)

        t_lbl = QLabel("Enfoque actual")
        t_lbl.setObjectName("TitleMd")
        rl.addWidget(t_lbl)

        self.task_combo = QComboBox()
        self.task_combo.currentIndexChanged.connect(self._on_task_index_changed)
        rl.addWidget(self.task_combo)

        self.sessions_lbl = QLabel(f"Sesiones hoy: {self.pomo.sessions_today}")
        self.sessions_lbl.setObjectName("Badge")
        self.sessions_lbl.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        rl.addWidget(self.sessions_lbl)

        dur_title = QLabel("Duración de intervalos (min)")
        dur_title.setObjectName("TitleMd")
        rl.addWidget(dur_title)

        self._spins: dict[str, QSpinBox] = {}
        for mid, lbl in (
            ("focus", "Enfoque"),
            ("short_break", "Descanso corto"),
            ("long_break", "Descanso largo"),
        ):
            r = QHBoxLayout()
            lab = QLabel(lbl)
            lab.setObjectName("Subtitle")
            sp = QSpinBox()
            sp.setRange(1, 90)
            sp.setValue(self.pomo.durations_min[mid])
            sp.setSuffix(" min")
            sp.valueChanged.connect(lambda val, m=mid: self.pomo.update_duration(m, val))
            self._spins[mid] = sp
            r.addWidget(lab, 1)
            r.addWidget(sp)
            rl.addLayout(r)

        opts_title = QLabel("Opciones")
        opts_title.setObjectName("TitleMd")
        rl.addWidget(opts_title)

        self.chk_mute = QCheckBox("Silenciar campana")
        self.chk_mute.setChecked(self.pomo.mute_chime)
        self.chk_mute.toggled.connect(self.pomo.set_mute_chime)

        self.chk_auto_break = QCheckBox("Auto-iniciar descanso")
        self.chk_auto_break.setChecked(self.pomo.auto_start_break)
        self.chk_auto_break.toggled.connect(self.pomo.set_auto_start_break)

        self.chk_complete_task = QCheckBox("Completar tarea al terminar enfoque")
        self.chk_complete_task.setChecked(self.pomo.complete_task_on_finish)
        self.chk_complete_task.toggled.connect(self.pomo.set_complete_task_on_finish)

        for chk in (self.chk_mute, self.chk_auto_break, self.chk_complete_task):
            rl.addWidget(chk)

        rl.addStretch()

        root.addWidget(right_card, 1)
        self.refresh_tasks()
        self.update_state(
            self.pomo.remaining_sec, self.pomo.total_sec, self.pomo.mode, self.pomo.is_running
        )

    def apply_theme(self, theme: ThemeSpec) -> None:
        self.ring.set_theme(theme)

    def refresh_tasks(self) -> None:
        cur_id = self.pomo.linked_task_id
        if cur_id is None:
            cur_data = self.task_combo.currentData()
            cur_id = int(cur_data) if cur_data is not None else None
        cur_text = self.pomo.linked_task or self.task_combo.currentText()

        self.task_combo.blockSignals(True)
        self.task_combo.clear()
        self.task_combo.addItem("Sesión de enfoque libre", None)
        for row in self.storage.list_todos("pending"):
            self.task_combo.addItem(str(row["title"]), int(row["id"]))

        target_idx = 0
        if cur_id is not None:
            idx_by_id = self.task_combo.findData(cur_id)
            if idx_by_id >= 0:
                target_idx = idx_by_id
        elif cur_text and cur_text != "Sesión de enfoque libre":
            idx_by_txt = self.task_combo.findText(cur_text)
            if idx_by_txt >= 0:
                target_idx = idx_by_txt

        self.task_combo.setCurrentIndex(target_idx)
        self.task_combo.blockSignals(False)

        if target_idx == 0:
            self.pomo.set_linked_task("", None)
        else:
            sel_data = self.task_combo.currentData()
            sel_id = int(sel_data) if sel_data is not None else None
            self.pomo.set_linked_task(self.task_combo.currentText(), sel_id)

    def select_task(self, todo_id: Optional[int], title: str = "") -> None:
        target_idx = -1
        if todo_id is not None:
            target_idx = self.task_combo.findData(int(todo_id))
        if target_idx < 0 and title:
            target_idx = self.task_combo.findText(title)
        self.task_combo.blockSignals(True)
        if target_idx >= 0:
            self.task_combo.setCurrentIndex(target_idx)
            sel_data = self.task_combo.currentData()
            sel_id = int(sel_data) if sel_data is not None else todo_id
            self.pomo.set_linked_task(self.task_combo.currentText(), sel_id)
        else:
            self.task_combo.setCurrentIndex(0)
            self.pomo.set_linked_task(title, todo_id)
        self.task_combo.blockSignals(False)

    def _on_task_index_changed(self, index: int) -> None:
        if index <= 0:
            self.pomo.set_linked_task("", None)
            return
        data = self.task_combo.itemData(index)
        task_id = int(data) if data is not None else None
        self.pomo.set_linked_task(self.task_combo.itemText(index), task_id)

    def update_state(self, rem_sec: int, total_sec: int, mode: str, is_running: bool) -> None:
        for k, b in self._mode_btns.items():
            b.setProperty("active", k == mode)
            b.style().unpolish(b)
            b.style().polish(b)
        self.ring.set_state(rem_sec, total_sec, PomodoroService.MODE_LABELS.get(mode, "Enfoque"))
        self.btn_toggle.setText("Pausar" if is_running else "Iniciar")
        self.sessions_lbl.setText(f"Sesiones hoy: {self.pomo.sessions_today}")

    def cleanup(self) -> None:
        """Limpia estado visual al destruir PomodoroTab."""
        if hasattr(self, "ring") and self.ring is not None:
            self.ring.update()
