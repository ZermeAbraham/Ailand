"""Servicio del Clima con detección automática de ciudad por IP y Open-Meteo API."""

from __future__ import annotations

import logging
import threading
from datetime import datetime
from typing import Any, Optional

from PySide6.QtCore import QObject, Signal

from app.config import USER_AGENT
from app.http_client import http_get_json
from app.icons import wmo_to_spanish
from app.storage import StorageManager

log = logging.getLogger("ailand.weather")

DEFAULT_CITY = {
    "name": "Ciudad de México",
    "region": "CDMX, México",
    "latitude": 19.4326,
    "longitude": -99.1332,
}


class WeatherService(QObject):
    """Obtiene el clima actual, pronóstico por hora y 5 días sin bloquear la interfaz."""

    weather_updated = Signal(dict)
    search_results_ready = Signal(list)
    error_occurred = Signal(str)

    def __init__(self, storage: StorageManager, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self.storage = storage
        self._current_weather: dict[str, Any] = {}
        cached = self.storage.get_weather_cache("current")
        if cached:
            self._current_weather = cached

    @property
    def current_weather(self) -> dict[str, Any]:
        return self._current_weather

    def refresh(self) -> None:
        threading.Thread(target=self._refresh_worker, daemon=True).start()

    def set_city(self, name: str, region: str, latitude: float, longitude: float) -> None:
        city = {
            "name": name,
            "region": region,
            "latitude": float(latitude),
            "longitude": float(longitude),
        }
        self.storage.set_setting("weather_city", city)
        self.refresh()

    def search_cities(self, query: str) -> None:
        clean = query.strip()
        if len(clean) < 2:
            self.search_results_ready.emit([])
            return
        threading.Thread(target=self._search_worker, args=(clean,), daemon=True).start()

    def _detect_city_by_ip(self) -> dict[str, Any]:
        headers = {"User-Agent": USER_AGENT}
        try:
            status, d = http_get_json("https://ipwho.is/", headers=headers, timeout=5.0)
            if status == 200 and isinstance(d, dict):
                if d.get("success") and d.get("latitude") and d.get("longitude"):
                    return {
                        "name": d.get("city") or "Mi Ciudad",
                        "region": f"{d.get('region', '')}, {d.get('country', '')}".strip(", "),
                        "latitude": float(d["latitude"]),
                        "longitude": float(d["longitude"]),
                    }
        except Exception as exc:
            log.debug("ipwho.is no disponible: %s", exc)

        try:
            status, d = http_get_json("https://ipapi.co/json/", headers=headers, timeout=5.0)
            if status == 200 and isinstance(d, dict):
                if d.get("latitude") and d.get("longitude"):
                    return {
                        "name": d.get("city") or "Mi Ciudad",
                        "region": f"{d.get('region', '')}, {d.get('country_name', '')}".strip(", "),
                        "latitude": float(d["latitude"]),
                        "longitude": float(d["longitude"]),
                    }
        except Exception as exc:
            log.debug("ipapi.co no disponible: %s", exc)

        return dict(DEFAULT_CITY)

    def _refresh_worker(self) -> None:
        city = self.storage.get_setting("weather_city")
        if not isinstance(city, dict) or "latitude" not in city:
            city = self._detect_city_by_ip()
            self.storage.set_setting("weather_city", city)

        try:
            _status, raw = http_get_json(
                "https://api.open-meteo.com/v1/forecast",
                params={
                    "latitude": city["latitude"],
                    "longitude": city["longitude"],
                    "current": "temperature_2m,relative_humidity_2m,apparent_temperature,is_day,precipitation,weather_code,wind_speed_10m",
                    "hourly": "temperature_2m,weather_code",
                    "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max",
                    "timezone": "auto",
                    "forecast_days": 6,
                },
                headers={"User-Agent": USER_AGENT},
                timeout=8.0,
            )
            cur = raw.get("current", {})
            wmo = int(cur.get("weather_code", 0))

            # Próximas 8 horas desde la hora actual
            hourly_list = []
            h_times = raw.get("hourly", {}).get("time", [])
            h_temps = raw.get("hourly", {}).get("temperature_2m", [])
            h_codes = raw.get("hourly", {}).get("weather_code", [])
            now_hour_prefix = datetime.now().strftime("%Y-%m-%dT%H")
            start_idx = 0
            for idx, t_str in enumerate(h_times):
                if t_str[:13] >= now_hour_prefix:
                    start_idx = idx
                    break
            for idx in range(start_idx, min(start_idx + 8, len(h_times))):
                hourly_list.append(
                    {
                        "hour": h_times[idx][11:16],
                        "temp": round(float(h_temps[idx])),
                        "code": int(h_codes[idx]),
                    }
                )

            daily_list = []
            d_dates = raw.get("daily", {}).get("time", [])
            d_codes = raw.get("daily", {}).get("weather_code", [])
            d_max = raw.get("daily", {}).get("temperature_2m_max", [])
            d_min = raw.get("daily", {}).get("temperature_2m_min", [])
            d_prob = raw.get("daily", {}).get("precipitation_probability_max", [])
            day_names = ["Lun", "Mar", "Mié", "Jue", "Vie", "Sáb", "Dom"]
            for i in range(min(5, len(d_dates))):
                dt = datetime.strptime(d_dates[i], "%Y-%m-%d")
                label = "Hoy" if i == 0 else day_names[dt.weekday()]
                daily_list.append(
                    {
                        "day": label,
                        "date": d_dates[i],
                        "code": int(d_codes[i]),
                        "max": round(float(d_max[i])),
                        "min": round(float(d_min[i])),
                        "rain_prob": int(d_prob[i] or 0) if i < len(d_prob) else 0,
                    }
                )

            payload = {
                "city": city["name"],
                "region": city.get("region", ""),
                "latitude": city["latitude"],
                "longitude": city["longitude"],
                "temp": round(float(cur.get("temperature_2m", 0))),
                "feels_like": round(float(cur.get("apparent_temperature", 0))),
                "humidity": int(cur.get("relative_humidity_2m", 0)),
                "wind_kmh": round(float(cur.get("wind_speed_10m", 0))),
                "precipitation": float(cur.get("precipitation", 0.0)),
                "is_day": bool(cur.get("is_day", 1)),
                "code": wmo,
                "condition": wmo_to_spanish(wmo),
                "hourly": hourly_list,
                "daily": daily_list,
                "updated_str": datetime.now().strftime("%H:%M"),
                "offline": False,
            }
            self._current_weather = payload
            self.storage.set_weather_cache("current", payload)
            self.weather_updated.emit(payload)
        except Exception as exc:
            log.info("No se pudo actualizar clima online: %s", exc)
            if self._current_weather:
                stale = dict(self._current_weather)
                stale["offline"] = True
                self.weather_updated.emit(stale)
            else:
                self.error_occurred.emit("Sin conexión para consultar el clima")

    def _search_worker(self, query: str) -> None:
        try:
            _status, data = http_get_json(
                "https://geocoding-api.open-meteo.com/v1/search",
                params={"name": query, "count": 6, "language": "es", "format": "json"},
                headers={"User-Agent": USER_AGENT},
                timeout=6.0,
            )
            results = data.get("results", []) or []
            formatted = []
            for r in results:
                formatted.append(
                    {
                        "name": r.get("name", ""),
                        "region": f"{r.get('admin1', '')}, {r.get('country', '')}".strip(", "),
                        "latitude": float(r["latitude"]),
                        "longitude": float(r["longitude"]),
                    }
                )
            self.search_results_ready.emit(formatted)
        except Exception as exc:
            log.debug("Error buscando ciudad %s: %s", query, exc)
            self.search_results_ready.emit([])
