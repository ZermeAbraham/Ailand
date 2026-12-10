"""Pestaña de Calendario: mes completo con puntos de evento a la izquierda y agenda de actividades a la derecha."""

from __future__ import annotations

import calendar
import os
from datetime import date, datetime
from typing import Callable, Optional

from PySide6.QtCore import QDate, QRectF, Qt, QTime, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPen
from PySide6.QtWidgets import (
    QCheckBox,
    QDateEdit,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QTimeEdit,
    QVBoxLayout,
    QWidget,
)

from app.icons import get_icon
from app.services.outlook_service import OutlookCalendarService, extract_meeting_url
from app.themes import ThemeSpec, accent_foreground_color

_MONTH_NAMES_ES = [
    "",
    "Enero",
    "Febrero",
    "Marzo",
    "Abril",
    "Mayo",
    "Junio",
    "Julio",
    "Agosto",
    "Septiembre",
    "Octubre",
    "Noviembre",
    "Diciembre",
]


class MonthCalendarWidget(QWidget):
    """Calendario mensual ligero pintado con QPainter con puntos indicadores de eventos."""

    date_selected = Signal(object)   # datetime.date
    month_changed = Signal(int, int) # year, month

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        today = date.today()
        self._year = today.year
        self._month = today.month
        self._selected: Optional[date] = today
        self._event_counts: dict[str, int] = {}
        self._theme: Optional[ThemeSpec] = None
        self._grid_cells: list[tuple[QRectF, date, bool]] = []
        self.setMinimumSize(272, 238)
        self.setMouseTracking(True)

    def set_theme(self, theme: ThemeSpec) -> None:
        self._theme = theme
        self.update()

    def set_event_counts(self, counts: dict[str, int]) -> None:
        self._event_counts = dict(counts)
        self.update()

    def set_selected_date(self, d: Optional[date]) -> None:
        self._selected = d
        if d is not None and (d.year != self._year or d.month != self._month):
            self._year, self._month = d.year, d.month
            self.month_changed.emit(self._year, self._month)
        self.update()

    def current_year_month(self) -> tuple[int, int]:
        return self._year, self._month

    def step_month(self, delta: int) -> None:
        m = self._month + delta
        y = self._year
        while m < 1:
            m += 12
            y -= 1
        while m > 12:
            m -= 12
            y += 1
        self._year, self._month = y, m
        self.month_changed.emit(y, m)
        self.update()

    def go_today(self) -> None:
        today = date.today()
        changed = (today.year != self._year) or (today.month != self._month)
        self._year, self._month = today.year, today.month
        self._selected = today
        if changed:
            self.month_changed.emit(self._year, self._month)
        self.date_selected.emit(today)
        self.update()

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            pos = event.position()
            for rect, cell_date, _in_month in self._grid_cells:
                if rect.contains(pos):
                    self._selected = cell_date
                    if cell_date.year != self._year or cell_date.month != self._month:
                        self._year, self._month = cell_date.year, cell_date.month
                        self.month_changed.emit(self._year, self._month)
                    self.date_selected.emit(cell_date)
                    self.update()
                    return
        super().mousePressEvent(event)

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        t = self._theme
        text_pri = QColor(t.text_primary if t else "#F8FAFC")
        text_mut = QColor(t.text_muted if t else "#94A3B8")
        accent = QColor(t.accent if t else "#5AC8FA")
        on_accent = QColor(accent_foreground_color(t) if t else "#0B0F19")
        hover_bg = QColor(t.surface_hover if t else "rgba(255,255,255,24)")

        w = float(self.width())
        h = float(self.height())
        header_h = 24.0
        col_w = w / 7.0
        row_h = (h - header_h) / 6.0

        # Cabecera L M X J V S D
        f_hdr = QFont("Segoe UI", 11)
        f_hdr.setPixelSize(11)
        f_hdr.setBold(True)
        p.setFont(f_hdr)
        p.setPen(text_mut)
        for ci, name in enumerate(("L", "M", "X", "J", "V", "S", "D")):
            p.drawText(QRectF(ci * col_w, 0.0, col_w, header_h), Qt.AlignmentFlag.AlignCenter, name)

        cal = calendar.Calendar(firstweekday=0)
        days_list = list(cal.itermonthdates(self._year, self._month))
        while len(days_list) < 42:
            last = days_list[-1]
            days_list.append(date.fromordinal(last.toordinal() + 1))
        days_list = days_list[:42]

        today = date.today()
        self._grid_cells.clear()

        f_day = QFont("Segoe UI", 12)
        f_day.setPixelSize(12)

        for idx, d in enumerate(days_list):
            r = idx // 7
            c = idx % 7
            cell = QRectF(c * col_w, header_h + r * row_h, col_w, row_h)
            in_month = d.month == self._month
            self._grid_cells.append((cell, d, in_month))

            is_sel = self._selected == d
            is_today = d == today

            pill_s = min(cell.width() - 4.0, cell.height() - 6.0, 28.0)
            pill = QRectF(
                cell.center().x() - pill_s / 2.0,
                cell.top() + 2.0,
                pill_s,
                pill_s,
            )

            if is_sel:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(accent)
                p.drawEllipse(pill)
            elif is_today:
                p.setPen(QPen(accent, 1.5))
                p.setBrush(hover_bg)
                p.drawEllipse(pill)

            f_day.setBold(is_sel or is_today)
            p.setFont(f_day)
            if is_sel:
                p.setPen(on_accent)
            elif not in_month:
                mut_fade = QColor(text_mut)
                mut_fade.setAlpha(115)
                p.setPen(mut_fade)
            else:
                p.setPen(text_pri)
            p.drawText(pill, Qt.AlignmentFlag.AlignCenter, str(d.day))

            # Puntos indicadores de eventos bajo el día
            cnt = self._event_counts.get(d.isoformat(), 0)
            if cnt > 0:
                dots = min(3, cnt)
                dot_r = 2.0
                spacing = 5.5
                start_x = cell.center().x() - ((dots - 1) * spacing) / 2.0
                dot_y = min(cell.bottom() - 3.5, pill.bottom() + 3.5)
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(accent if not is_sel else on_accent)
                for k in range(dots):
                    p.drawEllipse(QRectF(start_x + k * spacing - dot_r, dot_y - dot_r, dot_r * 2, dot_r * 2))

        p.end()


class CalendarTab(QWidget):
    """Calendario mensual a la izquierda y lista de actividades + alta rápida a la derecha."""

    def __init__(
        self,
        outlook_service: OutlookCalendarService,
        on_dialog_state: Callable[[bool], None],
        on_open_settings: Optional[Callable[[], None]] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.outlook = outlook_service
        self._on_dialog_state = on_dialog_state
        self._on_open_settings = on_open_settings
        self._theme: Optional[ThemeSpec] = None
        self._selected_day: Optional[str] = None  # None = Próximos 7 días, sino YYYY-MM-DD

        root = QHBoxLayout(self)
        root.setContentsMargins(2, 2, 2, 2)
        root.setSpacing(12)

        # ── Columna Izquierda: Calendario Mensual Completo con Puntos ────────
        cal_card = QFrame()
        cal_card.setObjectName("Card")
        cal_card.setFixedWidth(312)
        cl = QVBoxLayout(cal_card)
        cl.setContentsMargins(12, 10, 12, 10)
        cl.setSpacing(8)

        nav_row = QHBoxLayout()
        nav_row.setSpacing(4)
        self.btn_prev_m = QPushButton()
        self.btn_prev_m.setObjectName("GhostBtn")
        self.btn_prev_m.setFixedSize(26, 26)
        self.btn_prev_m.clicked.connect(lambda: self._step_month(-1))

        self.month_lbl = QLabel("")
        self.month_lbl.setObjectName("TitleMd")
        self.month_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self.btn_next_m = QPushButton()
        self.btn_next_m.setObjectName("GhostBtn")
        self.btn_next_m.setFixedSize(26, 26)
        self.btn_next_m.clicked.connect(lambda: self._step_month(1))

        btn_today = QPushButton("Hoy")
        btn_today.setObjectName("ChipBtn")
        btn_today.clicked.connect(self._go_today)

        nav_row.addWidget(self.btn_prev_m)
        nav_row.addWidget(self.month_lbl, 1)
        nav_row.addWidget(self.btn_next_m)
        nav_row.addWidget(btn_today)
        cl.addLayout(nav_row)

        self.month_cal = MonthCalendarWidget()
        self.month_cal.date_selected.connect(self._on_date_clicked)
        self.month_cal.month_changed.connect(self._on_month_changed)
        cl.addWidget(self.month_cal, 1)

        foot_row = QHBoxLayout()
        foot_row.setSpacing(6)
        self.btn_7days = QPushButton("Próximos 7 días")
        self.btn_7days.setObjectName("AccentBtn")
        self.btn_7days.setProperty("active", True)
        self.btn_7days.clicked.connect(self._show_next_7_days)

        self.btn_sync = QPushButton()
        self.btn_sync.setObjectName("GhostBtn")
        self.btn_sync.setFixedSize(26, 26)
        self.btn_sync.setToolTip("Sincronizar Outlook ahora")
        self.btn_sync.clicked.connect(lambda: self.outlook.sync_all(include_com_if_enabled=True))

        self.btn_cfg = QPushButton("Outlook ⚙")
        self.btn_cfg.setObjectName("ChipBtn")
        self.btn_cfg.setToolTip("Configurar URL ICS u Outlook en Ajustes")
        if self._on_open_settings:
            self.btn_cfg.clicked.connect(self._on_open_settings)

        foot_row.addWidget(self.btn_7days)
        foot_row.addStretch()
        foot_row.addWidget(self.btn_sync)
        foot_row.addWidget(self.btn_cfg)
        cl.addLayout(foot_row)

        self.status_lbl = QLabel("Sincronización automática lista.")
        self.status_lbl.setObjectName("Muted")
        self.status_lbl.setWordWrap(True)
        cl.addWidget(self.status_lbl)

        root.addWidget(cal_card)

        # ── Columna Derecha: Lista de Actividades + Alta Rápida ──────────────
        right_col = QVBoxLayout()
        right_col.setSpacing(8)

        hdr_row = QHBoxLayout()
        self.agenda_hdr_lbl = QLabel("Próximos 7 días")
        self.agenda_hdr_lbl.setObjectName("TitleMd")
        self.agenda_count_lbl = QLabel("0 eventos")
        self.agenda_count_lbl.setObjectName("Badge")
        hdr_row.addWidget(self.agenda_hdr_lbl)
        hdr_row.addStretch()
        hdr_row.addWidget(self.agenda_count_lbl)
        right_col.addLayout(hdr_row)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.events_container = QWidget()
        self.events_layout = QVBoxLayout(self.events_container)
        self.events_layout.setContentsMargins(0, 0, 4, 0)
        self.events_layout.setSpacing(6)
        self.events_layout.addStretch()
        scroll.setWidget(self.events_container)
        right_col.addWidget(scroll, 1)

        # Formulario compacto de nuevo evento
        form_card = QFrame()
        form_card.setObjectName("Card")
        fl = QVBoxLayout(form_card)
        fl.setContentsMargins(10, 8, 10, 8)
        fl.setSpacing(6)

        row1 = QHBoxLayout()
        self.ev_title_in = QLineEdit()
        self.ev_title_in.setPlaceholderText("Nuevo evento o reunión...")
        self.ev_title_in.returnPressed.connect(self._add_event)
        self.ev_date_in = QDateEdit(QDate.currentDate())
        self.ev_date_in.setCalendarPopup(True)
        self.ev_date_in.setDisplayFormat("dd/MM/yy")
        self.ev_date_in.setFixedWidth(104)
        self.ev_time_in = QTimeEdit(QTime.currentTime())
        self.ev_time_in.setDisplayFormat("HH:mm")
        self.ev_time_in.setFixedWidth(74)
        self.ev_dur_in = QSpinBox()
        self.ev_dur_in.setRange(15, 480)
        self.ev_dur_in.setSingleStep(15)
        self.ev_dur_in.setValue(45)
        self.ev_dur_in.setSuffix("m")
        self.ev_dur_in.setFixedWidth(70)
        row1.addWidget(self.ev_title_in, 1)
        row1.addWidget(self.ev_date_in)
        row1.addWidget(self.ev_time_in)
        row1.addWidget(self.ev_dur_in)
        fl.addLayout(row1)

        row2 = QHBoxLayout()
        self.chk_open_outlook = QCheckBox("Abrir en Outlook (.ics)")
        btn_add_ev = QPushButton("Agendar")
        btn_add_ev.setObjectName("AccentBtn")
        btn_add_ev.clicked.connect(self._add_event)
        row2.addWidget(self.chk_open_outlook)
        row2.addStretch()
        row2.addWidget(btn_add_ev)
        fl.addLayout(row2)
        right_col.addWidget(form_card)

        root.addLayout(right_col, 1)

        y, m = self.month_cal.current_year_month()
        self._update_month_header(y, m)
        self.month_cal.set_selected_date(None)
        self.refresh()

    def apply_theme(self, theme: ThemeSpec) -> None:
        self._theme = theme
        self.month_cal.set_theme(theme)
        self.btn_prev_m.setIcon(get_icon("chevron_left", 14, theme.text_secondary))
        self.btn_next_m.setIcon(get_icon("chevron_right", 14, theme.text_secondary))
        self.btn_sync.setIcon(get_icon("refresh", 14, theme.text_secondary))
        self.refresh()

    def set_status(self, message: str, is_error: bool = False) -> None:
        self.status_lbl.setText(message)
        if self._theme:
            col = self._theme.danger if is_error else self._theme.success
            self.status_lbl.setStyleSheet(f"color: {col}; font-size: 11px;")

    def _update_month_header(self, year: int, month: int) -> None:
        self.month_lbl.setText(f"{_MONTH_NAMES_ES[month]} {year}")

    def _step_month(self, delta: int) -> None:
        self.month_cal.step_month(delta)

    def _go_today(self) -> None:
        self.month_cal.go_today()

    def _show_next_7_days(self) -> None:
        self._selected_day = None
        self.month_cal.set_selected_date(None)
        self.btn_7days.setObjectName("AccentBtn")
        self.btn_7days.setProperty("active", True)
        self.btn_7days.style().unpolish(self.btn_7days)
        self.btn_7days.style().polish(self.btn_7days)
        self.refresh()

    def _on_month_changed(self, year: int, month: int) -> None:
        self._update_month_header(year, month)
        self._refresh_month_dots()

    def _on_date_clicked(self, d: date) -> None:
        self._selected_day = d.isoformat()
        self.btn_7days.setObjectName("ChipBtn")
        self.btn_7days.setProperty("active", False)
        self.btn_7days.style().unpolish(self.btn_7days)
        self.btn_7days.style().polish(self.btn_7days)
        self.ev_date_in.setDate(QDate(d.year, d.month, d.day))
        self.refresh()

    def _refresh_month_dots(self) -> None:
        y, m = self.month_cal.current_year_month()
        month_events = self.outlook.get_events_for_month(y, m)
        counts: dict[str, int] = {}
        for ev in month_events:
            day_iso = str(ev.get("start_iso", ""))[:10]
            if day_iso:
                counts[day_iso] = counts.get(day_iso, 0) + 1
        self.month_cal.set_event_counts(counts)

    def _add_event(self) -> None:
        title = self.ev_title_in.text().strip()
        if not title:
            return
        d = self.ev_date_in.date().toPython()
        t = self.ev_time_in.time().toPython()
        dt = datetime.combine(d, t)
        self.outlook.add_quick_event(
            title=title,
            start_dt=dt,
            duration_min=self.ev_dur_in.value(),
            open_in_outlook=self.chk_open_outlook.isChecked(),
        )
        self.ev_title_in.clear()
        self.refresh()

    def _delete_event(self, ev_id: int) -> None:
        self.outlook.storage.delete_event(ev_id)
        self.outlook.events_updated.emit()
        self.refresh()

    @staticmethod
    def _open_url(url: str) -> None:
        try:
            os.startfile(url)
        except Exception:
            pass

    def refresh(self) -> None:
        self._refresh_month_dots()

        while self.events_layout.count() > 1:
            it = self.events_layout.takeAt(0)
            w = it.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()

        if self._selected_day:
            y, m, d_num = (int(x) for x in self._selected_day.split("-"))
            self.agenda_hdr_lbl.setText(f"{d_num} de {_MONTH_NAMES_ES[m]} {y}")
            day_start = f"{self._selected_day}T00:00"
            day_end = f"{self._selected_day}T23:59"
            events = self.outlook.storage.list_events(start_iso=day_start, end_iso=day_end)
        else:
            self.agenda_hdr_lbl.setText("Próximos 7 días")
            events = self.outlook.get_upcoming_events(days=7)

        self.agenda_count_lbl.setText(f"{len(events)} evento{'s' if len(events) != 1 else ''}")

        if not events:
            empty = QLabel("Sin eventos en esta vista. Conecta Outlook en Configuración o agenda uno abajo.")
            empty.setObjectName("Muted")
            empty.setWordWrap(True)
            empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
            empty.setMinimumHeight(110)
            self.events_layout.insertWidget(0, empty)
            return

        src_labels = {
            "outlook_ics": "Outlook ICS",
            "outlook_com": "Outlook PC",
            "ics_file": "ICS",
            "local": "Local",
        }
        del_col = self._theme.text_muted if self._theme else "#9499AD"
        btn_on_accent = accent_foreground_color(self._theme) if self._theme else "#FFFFFF"

        for idx, ev in enumerate(events):
            card = QFrame()
            card.setObjectName("CardAlt")
            hl = QHBoxLayout(card)
            hl.setContentsMargins(10, 8, 10, 8)
            hl.setSpacing(10)

            day_part = ev["start_iso"][:10]
            time_part = "Todo el día" if ev["all_day"] else f"{ev['start_iso'][11:16]}–{ev['end_iso'][11:16]}"
            time_lbl = QLabel(f"{day_part[5:]}\n{time_part}")
            time_lbl.setObjectName("Badge")
            time_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            time_lbl.setFixedWidth(78)
            hl.addWidget(time_lbl)

            info = QVBoxLayout()
            info.setSpacing(1)
            t_lbl = QLabel(ev["title"])
            t_lbl.setObjectName("TitleMd")
            t_lbl.setWordWrap(True)
            sub_parts = [src_labels.get(ev["source"], ev["source"])]
            if ev.get("location"):
                sub_parts.append(ev["location"])
            s_lbl = QLabel(" • ".join(sub_parts))
            s_lbl.setObjectName("Muted")
            info.addWidget(t_lbl)
            info.addWidget(s_lbl)
            hl.addLayout(info, 1)

            join_url = extract_meeting_url(ev)
            if join_url:
                btn_join = QPushButton("Unirse")
                btn_join.setObjectName("AccentBtn")
                btn_join.setIcon(get_icon("video", 13, btn_on_accent))
                btn_join.clicked.connect(lambda _=False, u=join_url: self._open_url(u))
                hl.addWidget(btn_join)

            if ev["source"] == "local":
                btn_del = QPushButton()
                btn_del.setObjectName("GhostBtn")
                btn_del.setFixedSize(26, 26)
                btn_del.setIcon(get_icon("trash", 14, del_col))
                btn_del.clicked.connect(lambda _=False, eid=ev["id"]: self._delete_event(eid))
                hl.addWidget(btn_del)

            self.events_layout.insertWidget(idx, card)
