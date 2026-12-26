"""Servicio del Clima con detección automática de ciudad por IP y Open-Meteo API."""

from __future__ import annotations

import ctypes
import locale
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

_MAX_RECENT_CITIES = 5

_COUNTRY_DEFAULT_CITIES: dict[str, dict[str, Any]] = {
    "US": {"name": "New York", "region": "NY, United States", "latitude": 40.7128, "longitude": -74.0060},
    "GB": {"name": "London", "region": "England, United Kingdom", "latitude": 51.5074, "longitude": -0.1278},
    "ES": {"name": "Madrid", "region": "Madrid, España", "latitude": 40.4168, "longitude": -3.7038},
    "MX": {"name": "Ciudad de México", "region": "CDMX, México", "latitude": 19.4326, "longitude": -99.1332},
    "AR": {"name": "Buenos Aires", "region": "CABA, Argentina", "latitude": -34.6037, "longitude": -58.3816},
    "CO": {"name": "Bogotá", "region": "Bogotá, Colombia", "latitude": 4.7110, "longitude": -74.0721},
    "CL": {"name": "Santiago", "region": "RM, Chile", "latitude": -33.4489, "longitude": -70.6693},
    "PE": {"name": "Lima", "region": "Lima, Perú", "latitude": -12.0464, "longitude": -77.0428},
    "BR": {"name": "São Paulo", "region": "SP, Brasil", "latitude": -23.5505, "longitude": -46.6333},
    "CA": {"name": "Toronto", "region": "ON, Canada", "latitude": 43.6532, "longitude": -79.3832},
    "FR": {"name": "Paris", "region": "Île-de-France, France", "latitude": 48.8566, "longitude": 2.3522},
    "DE": {"name": "Berlin", "region": "Berlin, Germany", "latitude": 52.5200, "longitude": 13.4050},
    "JP": {"name": "Tokyo", "region": "Tokyo, Japan", "latitude": 35.6762, "longitude": 139.6503},
}


def detect_system_country_code() -> str:
    """Obtiene el código de país ISO-3166-1 alfa-2 desde Windows o la configuración regional."""
    try:
        buf = ctypes.create_unicode_buffer(85)
        if ctypes.windll.kernel32.GetUserDefaultLocaleName(buf, len(buf)) > 0:
            loc_str = buf.value.strip()
            for part in reversed(loc_str.replace("_", "-").split("-")):
                if len(part) == 2 and part.isalpha():
                    return part.upper()
    except Exception:
        pass
    try:
        loc, _enc = locale.getlocale()
        if loc:
            for part in reversed(loc.replace("-", "_").split("_")):
                if len(part) == 2 and part.isalpha():
                    return part.upper()
    except Exception:
        pass
    return ""


def default_city_from_locale() -> dict[str, Any]:
    """Devuelve una ciudad de respaldo basada en la configuración regional del sistema."""
    cc = detect_system_country_code()
    city = _COUNTRY_DEFAULT_CITIES.get(cc) or _COUNTRY_DEFAULT_CITIES["US"]
    return dict(city)


DEFAULT_CITY = default_city_from_locale()


class WeatherService(QObject):
    """Obtiene el clima actual, pronóstico por hora y 5 días sin bloquear la interfaz."""

    weather_updated = Signal(dict)
    search_results_ready = Signal(list)
    error_occurred = Signal(str)
    unit_changed = Signal(str)  # "C" | "F"

    def __init__(self, storage: StorageManager, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self.storage = storage
        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._threads: list[threading.Thread] = []
        self._refresh_gen = 0
        self._search_gen = 0
        self._current_weather: dict[str, Any] = {}
        cached = self.storage.get_weather_cache("current")
        if cached:
            cached = dict(cached)
            cached["unit"] = self.get_unit()
            self._current_weather = cached

    @staticmethod
    def convert_temp_c(temp_c: int | float, unit: str = "C") -> int:
        u = "F" if str(unit or "C").upper() == "F" else "C"
        val = float(temp_c)
        if u == "F":
            return int(round(val * 9.0 / 5.0 + 32.0))
        return int(round(val))

    @classmethod
    def format_temp(
        cls,
        temp_c: int | float | None,
        unit: str = "C",
        with_unit: bool = True,
    ) -> str:
        u = "F" if str(unit or "C").upper() == "F" else "C"
        suffix = f"°{u}" if with_unit else "°"
        if temp_c is None:
            return f"--{suffix}"
        try:
            num = cls.convert_temp_c(temp_c, u)
        except (TypeError, ValueError):
            return f"--{suffix}"
        return f"{num}{suffix}"

    def get_unit(self) -> str:
        if self.storage.is_closed:
            return "C"
        raw = str(self.storage.get_setting("weather_unit", "C") or "C").strip().upper()
        return "F" if raw == "F" else "C"

    def set_unit(self, unit: str) -> str:
        norm = "F" if str(unit or "C").strip().upper() == "F" else "C"
        if not self.storage.is_closed:
            self.storage.set_setting("weather_unit", norm)
        with self._lock:
            payload_copy = dict(self._current_weather) if self._current_weather else None
            if payload_copy is not None:
                payload_copy["unit"] = norm
                self._current_weather = dict(payload_copy)
        self._safe_emit(self.unit_changed, norm)
        if payload_copy is not None:
            self._safe_emit(self.weather_updated, payload_copy)
        return norm

    def get_recent_cities(self) -> list[dict[str, Any]]:
        if self.storage.is_closed:
            return []
        raw = self.storage.get_setting("weather_recent_cities", [])
        if not isinstance(raw, list):
            return []
        out: list[dict[str, Any]] = []
        for entry in raw:
            if not isinstance(entry, dict):
                continue
            name = str(entry.get("name") or "").strip()
            if not name or "latitude" not in entry or "longitude" not in entry:
                continue
            try:
                out.append(
                    {
                        "name": name,
                        "region": str(entry.get("region") or "").strip(),
                        "latitude": float(entry["latitude"]),
                        "longitude": float(entry["longitude"]),
                    }
                )
            except (TypeError, ValueError):
                continue
            if len(out) >= _MAX_RECENT_CITIES:
                break
        return out

    def _record_recent_city(self, city: dict[str, Any]) -> None:
        if self.storage.is_closed:
            return
        name = str(city.get("name") or "").strip()
        if not name or "latitude" not in city or "longitude" not in city:
            return
        try:
            lat = float(city["latitude"])
            lon = float(city["longitude"])
        except (TypeError, ValueError):
            return
        entry = {
            "name": name,
            "region": str(city.get("region") or "").strip(),
            "latitude": lat,
            "longitude": lon,
        }
        key = (name.lower(), round(lat, 2), round(lon, 2))
        existing = self.get_recent_cities()
        dedup = [
            c
            for c in existing
            if (c["name"].lower(), round(c["latitude"], 2), round(c["longitude"], 2)) != key
        ]
        updated = [entry, *dedup][:_MAX_RECENT_CITIES]
        self.storage.set_setting("weather_recent_cities", updated)

    @property
    def current_weather(self) -> dict[str, Any]:
        return self._current_weather

    def _start_worker(self, target, args: tuple, name: str) -> None:
        current_holder: dict[str, threading.Thread] = {}

        def _runner() -> None:
            try:
                target(*args)
            finally:
                me = current_holder.get("thread") or threading.current_thread()
                with self._lock:
                    self._threads = [th for th in self._threads if th is not me and th.is_alive()]

        t = threading.Thread(target=_runner, name=name, daemon=True)
        current_holder["thread"] = t
        with self._lock:
            if self._stop_event.is_set():
                return
            self._threads = [th for th in self._threads if th.is_alive()]
            self._threads.append(t)
        t.start()

    def shutdown(self) -> None:
        self._stop_event.set()
        with self._lock:
            self._refresh_gen += 1
            self._search_gen += 1
            active = list(self._threads)
        cur = threading.current_thread()
        for t in active:
            if t is not cur and t.is_alive():
                t.join(timeout=0.35)
        with self._lock:
            self._threads = [t for t in self._threads if t.is_alive()]

    def _safe_emit(self, sig, *args) -> None:
        if self._stop_event.is_set():
            return
        try:
            sig.emit(*args)
        except RuntimeError:
            pass

    def refresh(self) -> None:
        if self._stop_event.is_set():
            return
        with self._lock:
            self._refresh_gen += 1
            req_gen = self._refresh_gen
        self._start_worker(self._refresh_worker, (req_gen,), "ailand-weather-refresh")

    def set_city(self, name: str, region: str, latitude: float, longitude: float) -> None:
        city = {
            "name": name,
            "region": region,
            "latitude": float(latitude),
            "longitude": float(longitude),
        }
        if not self.storage.is_closed:
            self.storage.set_setting("weather_city", city)
            self._record_recent_city(city)
        self.refresh()

    def search_cities(self, query: str) -> None:
        clean = query.strip()
        if len(clean) < 2:
            self._safe_emit(self.search_results_ready, [])
            return
        if self._stop_event.is_set():
            return
        with self._lock:
            self._search_gen += 1
            req_gen = self._search_gen
        self._start_worker(self._search_worker, (req_gen, clean), "ailand-weather-search")

    def _detect_city_by_ip(self) -> dict[str, Any]:
        if self._stop_event.is_set():
            return default_city_from_locale()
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

        if self._stop_event.is_set():
            return default_city_from_locale()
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

        return default_city_from_locale()

    def _refresh_worker(self, req_gen: Optional[int] = None) -> None:
        if req_gen is None:
            with self._lock:
                req_gen = self._refresh_gen
        if self._stop_event.is_set() or self.storage.is_closed:
            return
        try:
            city = self.storage.get_setting("weather_city")
        except Exception:
            return
        if not isinstance(city, dict) or "latitude" not in city:
            city = self._detect_city_by_ip()
            if self._stop_event.is_set() or self.storage.is_closed:
                return
            with self._lock:
                if req_gen != self._refresh_gen:
                    return
            try:
                self.storage.set_setting("weather_city", city)
                if not self.get_recent_cities():
                    self._record_recent_city(city)
            except Exception:
                return

        if self._stop_event.is_set() or self.storage.is_closed:
            return
        try:
            _status, raw = http_get_json(
                "https://api.open-meteo.com/v1/forecast",
                params={
                    "latitude": city["latitude"],
                    "longitude": city["longitude"],
                    "current": "temperature_2m,relative_humidity_2m,apparent_temperature,is_day,precipitation,weather_code,wind_speed_10m",
                    "hourly": "temperature_2m,weather_code,is_day",
                    "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max",
                    "timezone": "auto",
                    "forecast_days": 6,
                },
                headers={"User-Agent": USER_AGENT},
                timeout=8.0,
            )
            cur = raw.get("current", {})
            wmo = int(cur.get("weather_code", 0))
            cur_is_day = bool(cur.get("is_day", 1))

            # Próximas 8 horas alineadas con current.time de la ciudad devuelta por Open-Meteo
            hourly_list = []
            hourly_raw = raw.get("hourly", {})
            h_times = hourly_raw.get("time", [])
            h_temps = hourly_raw.get("temperature_2m", [])
            h_codes = hourly_raw.get("weather_code", [])
            h_is_day = hourly_raw.get("is_day", [])

            cur_time = str(cur.get("time") or "").strip()
            if len(cur_time) >= 13 and "T" in cur_time:
                now_hour_prefix = cur_time[:13]
            else:
                now_hour_prefix = datetime.now().strftime("%Y-%m-%dT%H")

            start_idx = 0
            for idx, t_str in enumerate(h_times):
                if t_str[:13] >= now_hour_prefix:
                    start_idx = idx
                    break
            for idx in range(start_idx, min(start_idx + 8, len(h_times))):
                hour_day = bool(h_is_day[idx]) if idx < len(h_is_day) else cur_is_day
                hourly_list.append(
                    {
                        "hour": h_times[idx][11:16],
                        "temp": round(float(h_temps[idx])),
                        "code": int(h_codes[idx]),
                        "is_day": hour_day,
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
                "is_day": cur_is_day,
                "code": wmo,
                "condition": wmo_to_spanish(wmo),
                "hourly": hourly_list,
                "daily": daily_list,
                "unit": self.get_unit(),
                "updated_str": datetime.now().strftime("%H:%M"),
                "offline": False,
            }
            with self._lock:
                if self._stop_event.is_set() or req_gen != self._refresh_gen:
                    return
                self._current_weather = payload
            if not self.storage.is_closed:
                try:
                    self.storage.set_weather_cache("current", payload)
                except Exception as exc:
                    log.debug("No se pudo guardar caché de clima: %s", exc)
            self._safe_emit(self.weather_updated, payload)
        except Exception as exc:
            log.info("No se pudo actualizar clima online: %s", exc)
            with self._lock:
                if self._stop_event.is_set() or req_gen != self._refresh_gen:
                    return
                cached_copy = dict(self._current_weather) if self._current_weather else None
            if cached_copy:
                cached_copy["offline"] = True
                cached_copy["unit"] = self.get_unit()
                self._safe_emit(self.weather_updated, cached_copy)
            else:
                self._safe_emit(self.error_occurred, "Sin conexión para consultar el clima")

    def _search_worker(self, req_gen_or_query: Any, query: Optional[str] = None) -> None:
        if query is None:
            clean_query = str(req_gen_or_query)
            with self._lock:
                req_gen = self._search_gen
        else:
            req_gen = int(req_gen_or_query)
            clean_query = str(query)
        if self._stop_event.is_set():
            return
        try:
            _status, data = http_get_json(
                "https://geocoding-api.open-meteo.com/v1/search",
                params={"name": clean_query, "count": 6, "language": "es", "format": "json"},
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
            with self._lock:
                if self._stop_event.is_set() or req_gen != self._search_gen:
                    return
            self._safe_emit(self.search_results_ready, formatted)
        except Exception as exc:
            log.debug("Error buscando ciudad %s: %s", clean_query, exc)
            with self._lock:
                if self._stop_event.is_set() or req_gen != self._search_gen:
                    return
            self._safe_emit(self.search_results_ready, [])
