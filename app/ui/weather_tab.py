"""Pestaña del Clima de tu ciudad con búsqueda Open-Meteo, pronóstico por horas y 5 días."""

from __future__ import annotations

from typing import Optional

from PySide6.QtCore import Qt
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
from app.theme_tokens import resolve_tokens
from app.themes import ThemeSpec


class WeatherTab(QWidget):
    """Widget detallado de clima actual, selector de ciudad y pronóstico."""

    def __init__(self, weather_service: WeatherService, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.weather = weather_service
        self._theme: Optional[ThemeSpec] = None

        root = QVBoxLayout(self)
        root.setContentsMargins(2, 2, 2, 2)
        root.setSpacing(10)

        # Buscador de ciudad
        search_row = QHBoxLayout()
        search_row.setSpacing(8)
        self.city_input = QLineEdit()
        self.city_input.setPlaceholderText("Cambiar ciudad (ej. Guadalajara, Monterrey, Madrid)...")
        self.city_input.returnPressed.connect(self._do_search)
        btn_search = QPushButton("Buscar")
        btn_search.setObjectName("AccentBtn")
        btn_search.clicked.connect(self._do_search)
        btn_refresh = QPushButton("Actualizar")
        btn_refresh.clicked.connect(self.weather.refresh)
        search_row.addWidget(self.city_input, 1)
        search_row.addWidget(btn_search)
        search_row.addWidget(btn_refresh)
        root.addLayout(search_row)

        # Lista desplegable de resultados de búsqueda (oculta hasta buscar)
        self.results_list = QListWidget()
        self.results_list.setMaximumHeight(92)
        self.results_list.setVisible(False)
        self.results_list.itemClicked.connect(self._pick_city)
        root.addWidget(self.results_list)

        # Tarjeta principal clima actual
        hero_card = QFrame()
        hero_card.setObjectName("Card")
        hl = QHBoxLayout(hero_card)
        hl.setContentsMargins(16, 12, 16, 12)
        hl.setSpacing(16)

        self.icon_lbl = QLabel()
        self.icon_lbl.setFixedSize(56, 56)
        hl.addWidget(self.icon_lbl)

        temp_col = QVBoxLayout()
        temp_col.setSpacing(0)
        self.temp_lbl = QLabel("--°C")
        self.temp_lbl.setStyleSheet("font-size: 32px; font-weight: 700;")
        self.cond_lbl = QLabel("Cargando clima...")
        self.cond_lbl.setObjectName("Subtitle")
        temp_col.addWidget(self.temp_lbl)
        temp_col.addWidget(self.cond_lbl)
        hl.addLayout(temp_col)

        city_col = QVBoxLayout()
        city_col.setSpacing(2)
        self.city_lbl = QLabel("Mi Ciudad")
        self.city_lbl.setObjectName("TitleLg")
        self.region_lbl = QLabel("")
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

        # Fila inferior: Pronóstico por horas + Pronóstico 5 días
        bottom_row = QHBoxLayout()
        bottom_row.setSpacing(10)

        hourly_card = QFrame()
        hourly_card.setObjectName("Card")
        hol = QVBoxLayout(hourly_card)
        hol.setContentsMargins(12, 10, 12, 10)
        hol.setSpacing(6)
        h_hdr = QLabel("Próximas horas")
        h_hdr.setObjectName("TitleMd")
        hol.addWidget(h_hdr)
        self.hourly_row = QHBoxLayout()
        self.hourly_row.setSpacing(6)
        hol.addLayout(self.hourly_row)
        bottom_row.addWidget(hourly_card, 3)

        daily_card = QFrame()
        daily_card.setObjectName("Card")
        dal = QVBoxLayout(daily_card)
        dal.setContentsMargins(12, 10, 12, 10)
        dal.setSpacing(4)
        d_hdr = QLabel("Próximos días")
        d_hdr.setObjectName("TitleMd")
        dal.addWidget(d_hdr)
        self.daily_layout = QVBoxLayout()
        self.daily_layout.setSpacing(4)
        dal.addLayout(self.daily_layout)
        bottom_row.addWidget(daily_card, 2)

        root.addLayout(bottom_row, 1)

        if self.weather.current_weather:
            self.update_weather(self.weather.current_weather)

    def apply_theme(self, theme: ThemeSpec) -> None:
        self._theme = theme
        if self.weather.current_weather:
            self.update_weather(self.weather.current_weather)

    def _do_search(self) -> None:
        q = self.city_input.text().strip()
        if q:
            self.weather.search_cities(q)

    def show_search_results(self, items: list[dict]) -> None:
        self.results_list.clear()
        if not items:
            self.results_list.setVisible(False)
            return
        for c in items:
            it = QListWidgetItem(f"{c['name']} — {c['region']}")
            it.setData(Qt.ItemDataRole.UserRole, c)
            self.results_list.addItem(it)
        self.results_list.setVisible(True)

    def _pick_city(self, item: QListWidgetItem) -> None:
        c = item.data(Qt.ItemDataRole.UserRole)
        self.results_list.setVisible(False)
        self.city_input.clear()
        if isinstance(c, dict):
            self.weather.set_city(c["name"], c["region"], c["latitude"], c["longitude"])

    def show_error(self, message: str) -> None:
        self.city_lbl.setText("Sin conexión")
        self.cond_lbl.setText(message)
        self.updated_lbl.setText("Reintenta cuando tengas red")

    def update_weather(self, data: dict) -> None:
        if not data:
            return
        self.temp_lbl.setText(f"{data.get('temp', '--')}°C")
        self.cond_lbl.setText(str(data.get("condition", "")))
        self.city_lbl.setText(str(data.get("city", "Mi Ciudad")))
        self.region_lbl.setText(str(data.get("region", "")))
        offline_tag = " (caché)" if data.get("offline") else ""
        self.updated_lbl.setText(f"Actualizado {data.get('updated_str', '')}{offline_tag}")
        self.feels_lbl.setText(f"Sensación: {data.get('feels_like', '--')}°C")
        self.humidity_lbl.setText(f"Humedad: {data.get('humidity', '--')}%")
        self.wind_lbl.setText(f"Viento: {data.get('wind_kmh', '--')} km/h")

        icon_col = resolve_tokens(self._theme)["text_primary"] if self._theme else "#F5F5F7"
        icon_name = wmo_to_icon_name(int(data.get("code", 0)), bool(data.get("is_day", True)))
        self.icon_lbl.setPixmap(get_icon(icon_name, 52, icon_col).pixmap(52, 52))

        # Reconstruir pronóstico por horas
        while self.hourly_row.count():
            it = self.hourly_row.takeAt(0)
            w = it.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()
        for h in data.get("hourly", [])[:6]:
            col = QFrame()
            col.setObjectName("CardAlt")
            vl = QVBoxLayout(col)
            vl.setContentsMargins(6, 6, 6, 6)
            vl.setSpacing(4)
            hlbl = QLabel(h["hour"])
            hlbl.setObjectName("Muted")
            hlbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            ilbl = QLabel()
            ilbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            ilbl.setPixmap(get_icon(wmo_to_icon_name(h["code"], True), 20, icon_col).pixmap(20, 20))
            tlbl = QLabel(f"{h['temp']}°")
            tlbl.setObjectName("TitleMd")
            tlbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            vl.addWidget(hlbl)
            vl.addWidget(ilbl)
            vl.addWidget(tlbl)
            self.hourly_row.addWidget(col)

        # Reconstruir pronóstico 5 días
        while self.daily_layout.count():
            it = self.daily_layout.takeAt(0)
            w = it.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()
        for idx_d, d in enumerate(data.get("daily", [])[:5]):
            if idx_d > 0:
                sep = QFrame()
                sep.setObjectName("Divider")
                sep.setFixedHeight(1)
                self.daily_layout.addWidget(sep)
            row = QWidget()
            rl = QHBoxLayout(row)
            rl.setContentsMargins(2, 2, 2, 2)
            rl.setSpacing(6)
            dl = QLabel(d["day"])
            dl.setFixedWidth(36)
            il = QLabel()
            il.setPixmap(get_icon(wmo_to_icon_name(d["code"], True), 16, icon_col).pixmap(16, 16))
            pl = QLabel(f"{d.get('rain_prob', 0)}%")
            pl.setObjectName("Muted")
            pl.setFixedWidth(34)
            tl = QLabel(f"{d['min']}° / {d['max']}°")
            tl.setAlignment(Qt.AlignmentFlag.AlignRight)
            rl.addWidget(dl)
            rl.addWidget(il)
            rl.addWidget(pl)
            rl.addStretch()
            rl.addWidget(tl)
            self.daily_layout.addWidget(row)
