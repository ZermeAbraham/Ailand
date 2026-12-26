"""Pestaña del Clima minimalista con búsqueda debounced, °C/°F, ciudades recientes e iconos día/noche."""

from __future__ import annotations

from typing import Optional

from PySide6.QtCore import QTimer, Qt
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from app.icons import get_icon, wmo_to_icon_name
from app.services.weather_service import WeatherService
from app.themes import ThemeSpec
from app.ui.design_widgets import ElidedLabel, make_h_divider, make_hairline_sep, make_v_divider


class WeatherTab(QWidget):
    """Widget detallado de clima actual, selector de ciudad y pronóstico sin bordes duros."""

    def __init__(self, weather_service: WeatherService, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setObjectName("WeatherTabRoot")
        self.setStyleSheet("QWidget#WeatherTabRoot { background: transparent; }")
        self.weather = weather_service
        self._theme: Optional[ThemeSpec] = None

        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(350)
        self._search_timer.timeout.connect(self._do_search)

        root = QVBoxLayout(self)
        root.setContentsMargins(2, 2, 2, 2)
        root.setSpacing(8)

        search_bar = QFrame()
        search_bar.setObjectName("UnifiedInput")
        search_bar.setFixedHeight(40)
        search_row = QHBoxLayout(search_bar)
        search_row.setContentsMargins(12, 4, 6, 4)
        search_row.setSpacing(6)

        self.city_input = QLineEdit()
        self.city_input.setObjectName("InlineField")
        self.city_input.setPlaceholderText("Cambiar ciudad (ej. Guadalajara, Monterrey, Madrid)...")
        self.city_input.textChanged.connect(self._on_city_text_changed)
        self.city_input.returnPressed.connect(self._trigger_search_now)

        btn_search = QPushButton("Buscar")
        btn_search.setObjectName("AccentBtn")
        btn_search.setFixedHeight(28)
        btn_search.setStyleSheet("border-radius: 14px; padding: 0px 14px;")
        btn_search.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_search.clicked.connect(self._trigger_search_now)

        self.btn_unit = QPushButton(f"°{self.weather.get_unit()}")
        self.btn_unit.setObjectName("ChipBtn")
        self.btn_unit.setFixedHeight(28)
        self.btn_unit.setStyleSheet("border-radius: 14px; padding: 0px 10px;")
        self.btn_unit.setToolTip("Alternar °C / °F")
        self.btn_unit.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_unit.clicked.connect(self._toggle_unit)

        btn_refresh = QPushButton("Actualizar")
        btn_refresh.setObjectName("ChipBtn")
        btn_refresh.setFixedHeight(28)
        btn_refresh.setStyleSheet("border-radius: 14px; padding: 0px 12px;")
        btn_refresh.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_refresh.clicked.connect(self.weather.refresh)

        search_row.addWidget(self.city_input, 1)
        search_row.addWidget(btn_search)
        search_row.addWidget(self.btn_unit)
        search_row.addWidget(btn_refresh)
        root.addWidget(search_bar)

        # Accesos rápidos a ciudades recientes
        self.recent_row_widget = QWidget()
        self.recent_row_widget.setStyleSheet("background: transparent;")
        self.recent_layout = QHBoxLayout(self.recent_row_widget)
        self.recent_layout.setContentsMargins(4, 0, 4, 0)
        self.recent_layout.setSpacing(6)
        self.recent_row_widget.setVisible(False)
        root.addWidget(self.recent_row_widget)

        self.search_status_lbl = QLabel("")
        self.search_status_lbl.setObjectName("Muted")
        self.search_status_lbl.setContentsMargins(6, 0, 6, 0)
        self.search_status_lbl.setVisible(False)
        root.addWidget(self.search_status_lbl)

        self.results_list = QListWidget()
        self.results_list.setMaximumHeight(92)
        self.results_list.setVisible(False)
        self.results_list.itemClicked.connect(self._pick_city)
        root.addWidget(self.results_list)

        hero_card = QFrame()
        hero_card.setStyleSheet("background: transparent; border: none;")
        hl = QHBoxLayout(hero_card)
        hl.setContentsMargins(10, 8, 10, 8)
        hl.setSpacing(16)

        self.icon_lbl = QLabel()
        self.icon_lbl.setFixedSize(52, 52)
        self.icon_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        hl.addWidget(self.icon_lbl)

        temp_col = QVBoxLayout()
        temp_col.setSpacing(0)
        self.temp_lbl = QLabel(f"--°{self.weather.get_unit()}")
        self.temp_lbl.setStyleSheet("font-size: 34px; font-weight: 400; background: transparent;")
        self.cond_lbl = ElidedLabel("Cargando clima...")
        self.cond_lbl.setObjectName("Subtitle")
        temp_col.addWidget(self.temp_lbl)
        temp_col.addWidget(self.cond_lbl)
        hl.addLayout(temp_col)

        city_col = QVBoxLayout()
        city_col.setSpacing(2)
        self.city_lbl = ElidedLabel("Mi Ciudad")
        self.city_lbl.setObjectName("TitleLg")
        self.region_lbl = ElidedLabel("")
        self.region_lbl.setObjectName("Muted")
        self.updated_lbl = QLabel("")
        self.updated_lbl.setObjectName("Muted")
        city_col.addWidget(self.city_lbl)
        city_col.addWidget(self.region_lbl)
        city_col.addWidget(self.updated_lbl)
        hl.addLayout(city_col, 1)

        metrics_col = QVBoxLayout()
        metrics_col.setSpacing(4)
        self.feels_lbl = QLabel("Sensación: --°")
        self.humidity_lbl = QLabel("Humedad: --%")
        self.wind_lbl = QLabel("Viento: -- km/h")
        for lbl in (self.feels_lbl, self.humidity_lbl, self.wind_lbl):
            lbl.setObjectName("Subtitle")
            lbl.setAlignment(Qt.AlignmentFlag.AlignRight)
            metrics_col.addWidget(lbl)
        hl.addLayout(metrics_col)

        root.addWidget(hero_card)
        root.addWidget(make_h_divider(margin_x=8))

        bottom_row = QHBoxLayout()
        bottom_row.setSpacing(10)

        hourly_card = QFrame()
        hourly_card.setStyleSheet("background: transparent; border: none;")
        hol = QVBoxLayout(hourly_card)
        hol.setContentsMargins(8, 8, 8, 8)
        hol.setSpacing(8)
        h_hdr = QLabel("Próximas horas")
        h_hdr.setObjectName("TitleMd")
        hol.addWidget(h_hdr)
        self.hourly_row = QHBoxLayout()
        self.hourly_row.setSpacing(4)
        hol.addLayout(self.hourly_row, 1)
        bottom_row.addWidget(hourly_card, 3)

        bottom_row.addWidget(make_v_divider(margin_y=8))

        daily_card = QFrame()
        daily_card.setStyleSheet("background: transparent; border: none;")
        dal = QVBoxLayout(daily_card)
        dal.setContentsMargins(8, 8, 8, 8)
        dal.setSpacing(4)
        d_hdr = QLabel("Próximos días")
        d_hdr.setObjectName("TitleMd")
        dal.addWidget(d_hdr)
        self.daily_layout = QVBoxLayout()
        self.daily_layout.setSpacing(0)
        dal.addLayout(self.daily_layout, 1)
        bottom_row.addWidget(daily_card, 2)

        root.addLayout(bottom_row, 1)

        self._refresh_recent_cities()
        if self.weather.current_weather:
            self.update_weather(self.weather.current_weather)

    def apply_theme(self, theme: ThemeSpec) -> None:
        self._theme = theme
        if self.weather.current_weather:
            self.update_weather(self.weather.current_weather)
        else:
            self._refresh_recent_cities()

    def _on_city_text_changed(self, text: str) -> None:
        clean = text.strip()
        if len(clean) < 2:
            self._search_timer.stop()
            self.results_list.clear()
            self.results_list.setVisible(False)
            self.search_status_lbl.setVisible(False)
            return
        self.search_status_lbl.setText("Buscando...")
        self.search_status_lbl.setVisible(True)
        self._search_timer.start()

    def _trigger_search_now(self) -> None:
        self._search_timer.stop()
        self._do_search()

    def _do_search(self) -> None:
        q = self.city_input.text().strip()
        if len(q) >= 2:
            self.weather.search_cities(q)
        else:
            self.results_list.clear()
            self.results_list.setVisible(False)
            self.search_status_lbl.setVisible(False)

    def _toggle_unit(self) -> None:
        next_unit = "F" if self.weather.get_unit() == "C" else "C"
        self.weather.set_unit(next_unit)
        self.btn_unit.setText(f"°{next_unit}")
        if self.weather.current_weather:
            self.update_weather(self.weather.current_weather)

    def _refresh_recent_cities(self) -> None:
        while self.recent_layout.count():
            it = self.recent_layout.takeAt(0)
            w = it.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()

        recents = self.weather.get_recent_cities()
        if not recents:
            self.recent_row_widget.setVisible(False)
            return

        cur_name = str((self.weather.current_weather or {}).get("city") or "").strip().lower()
        lbl = QLabel("Recientes:")
        lbl.setObjectName("Muted")
        self.recent_layout.addWidget(lbl)

        for city in recents:
            name = str(city["name"])
            chip = QPushButton(name)
            chip.setObjectName("ChipBtn")
            chip.setFixedHeight(22)
            chip.setStyleSheet("border-radius: 11px; padding: 0px 9px; font-size: 11px;")
            chip.setProperty("active", name.lower() == cur_name)
            chip.setCursor(Qt.CursorShape.PointingHandCursor)
            chip.clicked.connect(
                lambda _=False, c=city: self._select_recent_city(c)
            )
            self.recent_layout.addWidget(chip)

        self.recent_layout.addStretch()
        self.recent_row_widget.setVisible(True)

    def _select_recent_city(self, city: dict) -> None:
        self._search_timer.stop()
        self.results_list.setVisible(False)
        self.search_status_lbl.setVisible(False)
        self.city_input.clear()
        self.weather.set_city(
            str(city["name"]),
            str(city.get("region") or ""),
            float(city["latitude"]),
            float(city["longitude"]),
        )
        self._refresh_recent_cities()

    def show_search_results(self, items: list[dict]) -> None:
        self.results_list.clear()
        if not items:
            self.results_list.setVisible(False)
            q = self.city_input.text().strip()
            if len(q) >= 2:
                self.search_status_lbl.setText(f'Sin resultados para "{q}"')
                self.search_status_lbl.setVisible(True)
            else:
                self.search_status_lbl.setVisible(False)
            return
        self.search_status_lbl.setVisible(False)
        for c in items:
            it = QListWidgetItem(f"{c['name']} — {c['region']}")
            it.setData(Qt.ItemDataRole.UserRole, c)
            self.results_list.addItem(it)
        self.results_list.setVisible(True)

    def _pick_city(self, item: QListWidgetItem) -> None:
        self._search_timer.stop()
        c = item.data(Qt.ItemDataRole.UserRole)
        self.results_list.setVisible(False)
        self.search_status_lbl.setVisible(False)
        self.city_input.clear()
        if isinstance(c, dict):
            self.weather.set_city(c["name"], c["region"], c["latitude"], c["longitude"])
            self._refresh_recent_cities()

    def show_error(self, message: str) -> None:
        self.city_lbl.setText("Sin conexión")
        self.cond_lbl.setText(message)
        self.updated_lbl.setText("Reintenta cuando tengas red")

    def update_weather(self, data: dict) -> None:
        if not data:
            return
        unit = str(data.get("unit") or self.weather.get_unit()).upper()
        if unit not in ("C", "F"):
            unit = "C"
        self.btn_unit.setText(f"°{unit}")

        self.temp_lbl.setText(WeatherService.format_temp(data.get("temp"), unit, with_unit=True))
        self.cond_lbl.setText(str(data.get("condition", "")))
        self.city_lbl.setText(str(data.get("city", "Mi Ciudad")))
        self.region_lbl.setText(str(data.get("region", "")))
        offline_tag = " (caché)" if data.get("offline") else ""
        self.updated_lbl.setText(f"Actualizado {data.get('updated_str', '')}{offline_tag}")
        self.feels_lbl.setText(
            f"Sensación: {WeatherService.format_temp(data.get('feels_like'), unit, with_unit=True)}"
        )
        self.humidity_lbl.setText(f"Humedad: {data.get('humidity', '--')}%")
        self.wind_lbl.setText(f"Viento: {data.get('wind_kmh', '--')} km/h")

        icon_col = self._theme.text_primary if self._theme else "#F5F5F7"
        icon_name = wmo_to_icon_name(int(data.get("code", 0)), bool(data.get("is_day", True)))
        self.icon_lbl.setPixmap(get_icon(icon_name, 48, icon_col).pixmap(48, 48))

        while self.hourly_row.count():
            it = self.hourly_row.takeAt(0)
            w = it.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()
        for h in data.get("hourly", [])[:6]:
            col = QFrame()
            col.setObjectName("FlatRow")
            vl = QVBoxLayout(col)
            vl.setContentsMargins(6, 10, 6, 10)
            vl.setSpacing(6)
            hlbl = QLabel(h["hour"])
            hlbl.setObjectName("Muted")
            hlbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            ilbl = QLabel()
            ilbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            h_is_day = bool(h.get("is_day", True))
            ilbl.setPixmap(get_icon(wmo_to_icon_name(h["code"], h_is_day), 20, icon_col).pixmap(20, 20))
            tlbl = QLabel(WeatherService.format_temp(h.get("temp"), unit, with_unit=False))
            tlbl.setObjectName("TitleMd")
            tlbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            vl.addStretch()
            vl.addWidget(hlbl)
            vl.addWidget(ilbl)
            vl.addWidget(tlbl)
            vl.addStretch()
            self.hourly_row.addWidget(col)

        while self.daily_layout.count():
            it = self.daily_layout.takeAt(0)
            w = it.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()
        daily = data.get("daily", [])[:5]
        for idx, d in enumerate(daily):
            if idx > 0:
                self.daily_layout.addWidget(make_hairline_sep())
            row = QWidget()
            rl = QHBoxLayout(row)
            rl.setContentsMargins(2, 5, 2, 5)
            rl.setSpacing(6)
            dl = QLabel(d["day"])
            dl.setFixedWidth(36)
            il = QLabel()
            il.setPixmap(get_icon(wmo_to_icon_name(d["code"], True), 16, icon_col).pixmap(16, 16))
            pl = QLabel(f"{d.get('rain_prob', 0)}%")
            pl.setObjectName("Muted")
            pl.setFixedWidth(34)
            min_s = WeatherService.format_temp(d.get("min"), unit, with_unit=False)
            max_s = WeatherService.format_temp(d.get("max"), unit, with_unit=False)
            tl = QLabel(f"{min_s} / {max_s}")
            tl.setAlignment(Qt.AlignmentFlag.AlignRight)
            rl.addWidget(dl)
            rl.addWidget(il)
            rl.addWidget(pl)
            rl.addStretch()
            rl.addWidget(tl)
            self.daily_layout.addWidget(row)

        self._refresh_recent_cities()

    def cleanup(self) -> None:
        self._search_timer.stop()
