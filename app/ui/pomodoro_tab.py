"""Pestaña Pomodoro con anillo circular animado, selector de tarea To-Do y ajustes."""

from __future__ import annotations

from typing import Optional

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPen
from PySide6.QtWidgets import (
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
        self._track = QColor(255, 255, 255, 26) if theme.is_dark else QColor(20, 24, 33, 26)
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
        ll.setContentsMargins(10, 10, 10, 10)
        ll.setSpacing(10)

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

        root.addWidget(left_card, 1)
        root.addWidget(make_v_divider(margin_y=12))

        # Panel derecho: Tarea vinculada, racha y duraciones (plano OLED)
        right_card = QFrame()
        right_card.setStyleSheet("background: transparent; border: none;")
        rl = QVBoxLayout(right_card)
        rl.setContentsMargins(10, 12, 10, 12)
        rl.setSpacing(10)

        t_lbl = QLabel("Enfoque actual")
        t_lbl.setObjectName("TitleMd")
        rl.addWidget(t_lbl)

        self.task_combo = QComboBox()
        self.task_combo.currentTextChanged.connect(self._on_task_selected)
        rl.addWidget(self.task_combo)

        self.sessions_lbl = QLabel(f"Sesiones completadas: {self.pomo.sessions_today}")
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

        rl.addStretch()
        tip = QLabel("Cuando el temporizador corre, la Dynamic Island muestra tu progreso en la barra superior.")
        tip.setObjectName("Muted")
        tip.setWordWrap(True)
        rl.addWidget(tip)

        root.addWidget(right_card, 1)
        self.refresh_tasks()
        self.update_state(
            self.pomo.remaining_sec, self.pomo.total_sec, self.pomo.mode, self.pomo.is_running
        )

    def apply_theme(self, theme: ThemeSpec) -> None:
        self.ring.set_theme(theme)

    def refresh_tasks(self) -> None:
        cur = self.task_combo.currentText()
        self.task_combo.blockSignals(True)
        self.task_combo.clear()
        self.task_combo.addItem("Sesión de enfoque libre")
        for row in self.storage.list_todos("pending"):
            self.task_combo.addItem(row["title"])
        idx = self.task_combo.findText(cur)
        if idx >= 0:
            self.task_combo.setCurrentIndex(idx)
        self.task_combo.blockSignals(False)

    def _on_task_selected(self, text: str) -> None:
        self.pomo.set_linked_task("" if text == "Sesión de enfoque libre" else text)

    def update_state(self, rem_sec: int, total_sec: int, mode: str, is_running: bool) -> None:
        for k, b in self._mode_btns.items():
            b.setProperty("active", k == mode)
            b.style().unpolish(b)
            b.style().polish(b)
        self.ring.set_state(rem_sec, total_sec, PomodoroService.MODE_LABELS.get(mode, "Enfoque"))
        self.btn_toggle.setText("Pausar" if is_running else "Iniciar")
        self.sessions_lbl.setText(f"Sesiones completadas: {self.pomo.sessions_today}")

    def cleanup(self) -> None:
        """Limpia estado visual al destruir PomodoroTab."""
        if hasattr(self, "ring") and self.ring is not None:
            self.ring.update()
