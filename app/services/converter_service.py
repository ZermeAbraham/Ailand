"""Conversor instantáneo estilo Nusa: divisas, unidades, porcentajes, zonas horarias y calculadora AST segura."""

from __future__ import annotations

import ast
import ctypes
import locale
import logging
import math
import operator
import re
import threading
import time
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Optional
from zoneinfo import ZoneInfo

from PySide6.QtCore import QObject, Signal

from app.http_client import http_get_json
from app.storage import StorageManager

log = logging.getLogger("ailand.converter")

_FX_TTL_SEC = 12 * 3600

# Tasas fallback respecto a 1 USD (se actualizan automáticamente en segundo plano desde open.er-api.com)
_FALLBACK_USD_RATES: dict[str, float] = {
    "USD": 1.0,
    "MXN": 20.15,
    "EUR": 0.92,
    "GBP": 0.79,
    "CAD": 1.39,
    "JPY": 151.0,
    "BRL": 5.80,
    "COP": 4380.0,
    "ARS": 1005.0,
    "CLP": 970.0,
    "PEN": 3.77,
    "CHF": 0.88,
    "CNY": 7.24,
    "INR": 84.4,
    "AUD": 1.54,
    "KRW": 1395.0,
    "UYU": 42.5,
    "DOP": 60.2,
    "GTQ": 7.72,
    "CRC": 512.0,
    "BTC": 0.0000105,
}

_CURRENCY_ALIASES: dict[str, str] = {
    "usd": "USD",
    "dolar": "USD",
    "dolares": "USD",
    "dólar": "USD",
    "dólares": "USD",
    "$": "USD",
    "mxn": "MXN",
    "peso": "MXN",
    "pesos": "MXN",
    "eur": "EUR",
    "euro": "EUR",
    "euros": "EUR",
    "€": "EUR",
    "gbp": "GBP",
    "libra": "GBP",
    "libras": "GBP",
    "£": "GBP",
    "jpy": "JPY",
    "yen": "JPY",
    "yenes": "JPY",
    "cad": "CAD",
    "brl": "BRL",
    "real": "BRL",
    "reales": "BRL",
    "cop": "COP",
    "ars": "ARS",
    "clp": "CLP",
    "pen": "PEN",
    "sol": "PEN",
    "soles": "PEN",
    "chf": "CHF",
    "cny": "CNY",
    "yuan": "CNY",
    "inr": "INR",
    "aud": "AUD",
    "krw": "KRW",
    "uyu": "UYU",
    "dop": "DOP",
    "gtq": "GTQ",
    "crc": "CRC",
    "btc": "BTC",
}

_CURRENCY_SYMBOLS: dict[str, str] = {
    "USD": "$",
    "MXN": "$",
    "EUR": "€",
    "GBP": "£",
    "JPY": "¥",
    "CAD": "CA$",
    "BRL": "R$",
    "COP": "COL$",
    "ARS": "AR$",
    "CLP": "CLP$",
    "PEN": "S/",
    "BTC": "₿",
}

SUPPORTED_CURRENCIES: tuple[str, ...] = tuple(_FALLBACK_USD_RATES.keys())

_COUNTRY_TO_CURRENCY: dict[str, str] = {
    "US": "USD",
    "MX": "MXN",
    "ES": "EUR",
    "FR": "EUR",
    "DE": "EUR",
    "IT": "EUR",
    "PT": "EUR",
    "NL": "EUR",
    "BE": "EUR",
    "AT": "EUR",
    "IE": "EUR",
    "GB": "GBP",
    "CA": "CAD",
    "JP": "JPY",
    "BR": "BRL",
    "CO": "COP",
    "AR": "ARS",
    "CL": "CLP",
    "PE": "PEN",
    "CH": "CHF",
    "CN": "CNY",
    "IN": "INR",
    "AU": "AUD",
    "KR": "KRW",
    "UY": "UYU",
    "DO": "DOP",
    "GT": "GTQ",
    "CR": "CRC",
}


def detect_system_currency() -> str:
    """Detecta la moneda predeterminada a partir de la configuración regional de Windows."""
    cc = ""
    try:
        buf = ctypes.create_unicode_buffer(85)
        if ctypes.windll.kernel32.GetUserDefaultLocaleName(buf, len(buf)) > 0:
            for part in reversed(buf.value.strip().replace("_", "-").split("-")):
                if len(part) == 2 and part.isalpha():
                    cc = part.upper()
                    break
    except Exception:
        pass
    if not cc:
        try:
            loc, _enc = locale.getlocale()
            if loc:
                for part in reversed(loc.replace("-", "_").split("_")):
                    if len(part) == 2 and part.isalpha():
                        cc = part.upper()
                        break
        except Exception:
            pass
    cur = _COUNTRY_TO_CURRENCY.get(cc, "USD")
    return cur if cur in _FALLBACK_USD_RATES else "USD"

# (grupo, factor_a_base, etiqueta)
_UNIT_DEFS: dict[str, tuple[str, float, str]] = {
    # Longitud (base = m)
    "mm": ("len", 0.001, "mm"),
    "cm": ("len", 0.01, "cm"),
    "m": ("len", 1.0, "m"),
    "metro": ("len", 1.0, "m"),
    "metros": ("len", 1.0, "m"),
    "km": ("len", 1000.0, "km"),
    "in": ("len", 0.0254, "in"),
    "pulg": ("len", 0.0254, "in"),
    "pulgada": ("len", 0.0254, "in"),
    "pulgadas": ("len", 0.0254, "in"),
    "ft": ("len", 0.3048, "ft"),
    "pie": ("len", 0.3048, "ft"),
    "pies": ("len", 0.3048, "ft"),
    "yd": ("len", 0.9144, "yd"),
    "yarda": ("len", 0.9144, "yd"),
    "yardas": ("len", 0.9144, "yd"),
    "mi": ("len", 1609.344, "mi"),
    "milla": ("len", 1609.344, "mi"),
    "millas": ("len", 1609.344, "mi"),
    # Peso (base = kg)
    "mg": ("mass", 1e-6, "mg"),
    "g": ("mass", 0.001, "g"),
    "gr": ("mass", 0.001, "g"),
    "kg": ("mass", 1.0, "kg"),
    "oz": ("mass", 0.028349523125, "oz"),
    "onza": ("mass", 0.028349523125, "oz"),
    "onzas": ("mass", 0.028349523125, "oz"),
    "lb": ("mass", 0.45359237, "lb"),
    "lbs": ("mass", 0.45359237, "lb"),
    "libra": ("mass", 0.45359237, "lb"),
    "libras": ("mass", 0.45359237, "lb"),
    "ton": ("mass", 1000.0, "t"),
    "t": ("mass", 1000.0, "t"),
    # Temperatura
    "c": ("temp", 1.0, "°C"),
    "°c": ("temp", 1.0, "°C"),
    "celsius": ("temp", 1.0, "°C"),
    "f": ("temp", 1.0, "°F"),
    "°f": ("temp", 1.0, "°F"),
    "fahrenheit": ("temp", 1.0, "°F"),
    "k": ("temp", 1.0, "K"),
    "kelvin": ("temp", 1.0, "K"),
    # Volumen (base = l)
    "ml": ("vol", 0.001, "ml"),
    "l": ("vol", 1.0, "L"),
    "lt": ("vol", 1.0, "L"),
    "litro": ("vol", 1.0, "L"),
    "litros": ("vol", 1.0, "L"),
    "gal": ("vol", 3.785411784, "gal"),
    "galon": ("vol", 3.785411784, "gal"),
    "galones": ("vol", 3.785411784, "gal"),
    "cup": ("vol", 0.2365882365, "cup"),
    "taza": ("vol", 0.2365882365, "cup"),
    "tazas": ("vol", 0.2365882365, "cup"),
    "floz": ("vol", 0.0295735296, "fl oz"),
    # Datos (base = B; SI decimal 1000 y binario IEC 1024)
    "bit": ("data", 0.125, "bit"),
    "bits": ("data", 0.125, "bit"),
    "b": ("data", 1.0, "B"),
    "byte": ("data", 1.0, "B"),
    "bytes": ("data", 1.0, "B"),
    "kb": ("data", 1000.0, "KB"),
    "mb": ("data", 1000.0 ** 2, "MB"),
    "gb": ("data", 1000.0 ** 3, "GB"),
    "tb": ("data", 1000.0 ** 4, "TB"),
    "pb": ("data", 1000.0 ** 5, "PB"),
    "kib": ("data", 1024.0, "KiB"),
    "mib": ("data", 1024.0 ** 2, "MiB"),
    "gib": ("data", 1024.0 ** 3, "GiB"),
    "tib": ("data", 1024.0 ** 4, "TiB"),
    "pib": ("data", 1024.0 ** 5, "PiB"),
    # Velocidad (base = m/s)
    "ms": ("spd", 1.0, "m/s"),
    "m/s": ("spd", 1.0, "m/s"),
    "kmh": ("spd", 1.0 / 3.6, "km/h"),
    "km/h": ("spd", 1.0 / 3.6, "km/h"),
    "kph": ("spd", 1.0 / 3.6, "km/h"),
    "mph": ("spd", 0.44704, "mph"),
    "knots": ("spd", 0.514444, "kt"),
    "kt": ("spd", 0.514444, "kt"),
    "nudos": ("spd", 0.514444, "kt"),
    # Tiempo (base = s)
    "s": ("time", 1.0, "s"),
    "sec": ("time", 1.0, "s"),
    "seg": ("time", 1.0, "s"),
    "min": ("time", 60.0, "min"),
    "h": ("time", 3600.0, "h"),
    "hr": ("time", 3600.0, "h"),
    "hrs": ("time", 3600.0, "h"),
    "hora": ("time", 3600.0, "h"),
    "horas": ("time", 3600.0, "h"),
    "d": ("time", 86400.0, "d"),
    "dia": ("time", 86400.0, "d"),
    "dias": ("time", 86400.0, "d"),
    # Área (base = m2)
    "m2": ("area", 1.0, "m²"),
    "km2": ("area", 1_000_000.0, "km²"),
    "ft2": ("area", 0.09290304, "ft²"),
    "acre": ("area", 4046.8564224, "acre"),
    "acres": ("area", 4046.8564224, "acre"),
    "ha": ("area", 10_000.0, "ha"),
}

_TZ_ALIASES: dict[str, tuple[str, str]] = {
    "cdmx": ("America/Mexico_City", "CDMX"),
    "mx": ("America/Mexico_City", "México"),
    "mexico": ("America/Mexico_City", "México"),
    "cst": ("America/Chicago", "CST"),
    "est": ("America/New_York", "EST"),
    "edt": ("America/New_York", "EDT"),
    "ny": ("America/New_York", "Nueva York"),
    "nyc": ("America/New_York", "Nueva York"),
    "pst": ("America/Los_Angeles", "PST"),
    "pdt": ("America/Los_Angeles", "PDT"),
    "la": ("America/Los_Angeles", "Los Ángeles"),
    "utc": ("UTC", "UTC"),
    "gmt": ("UTC", "GMT"),
    "madrid": ("Europe/Madrid", "Madrid"),
    "es": ("Europe/Madrid", "España"),
    "london": ("Europe/London", "Londres"),
    "uk": ("Europe/London", "Londres"),
    "bogota": ("America/Bogota", "Bogotá"),
    "lima": ("America/Lima", "Lima"),
    "buenosaires": ("America/Argentina/Buenos_Aires", "Buenos Aires"),
    "bsas": ("America/Argentina/Buenos_Aires", "Buenos Aires"),
    "santiago": ("America/Santiago", "Santiago"),
    "tokyo": ("Asia/Tokyo", "Tokio"),
    "tokio": ("Asia/Tokyo", "Tokio"),
}

_AST_BINOPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
}
_AST_UNARY = {
    ast.UAdd: operator.pos,
    ast.USub: operator.neg,
}
_AST_FUNCS = {
    "sqrt": math.sqrt,
    "sin": math.sin,
    "cos": math.cos,
    "tan": math.tan,
    "log": math.log10,
    "ln": math.log,
    "abs": abs,
    "round": round,
}
_AST_CONSTS = {"pi": math.pi, "e": math.e}


@dataclass(frozen=True)
class ConversionResult:
    query: str
    result_text: str
    detail: str
    kind: str  # "currency" | "unit" | "math" | "percent" | "timezone" | "color" | "datetime"


def _fmt_num(val: float, max_dec: int = 4) -> str:
    if abs(val - round(val)) < 1e-9:
        return f"{int(round(val)):,}"
    if abs(val) >= 1000:
        return f"{val:,.2f}".rstrip("0").rstrip(".")
    if abs(val) >= 1:
        s = f"{val:,.{min(2, max_dec)}f}"
        return s.rstrip("0").rstrip(".") if "." in s else s
    s = f"{val:.{max_dec}f}".rstrip("0").rstrip(".")
    return s or "0"


def _safe_eval_math(expr: str) -> Optional[float]:
    clean = expr.strip().replace("^", "**").replace("×", "*").replace("÷", "/")
    if not clean or len(clean) > 80:
        return None
    try:
        tree = ast.parse(clean, mode="eval")
    except SyntaxError:
        return None

    has_op_or_call = False

    def _eval(node: ast.AST) -> float:
        nonlocal has_op_or_call
        if isinstance(node, ast.Expression):
            return _eval(node.body)
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
            return float(node.value)
        if isinstance(node, ast.Name) and node.id.lower() in _AST_CONSTS:
            return _AST_CONSTS[node.id.lower()]
        if isinstance(node, ast.BinOp) and type(node.op) in _AST_BINOPS:
            has_op_or_call = True
            left = _eval(node.left)
            right = _eval(node.right)
            if isinstance(node.op, ast.Pow) and abs(right) > 100:
                raise ValueError("Exponente demasiado grande")
            return float(_AST_BINOPS[type(node.op)](left, right))
        if isinstance(node, ast.UnaryOp) and type(node.op) in _AST_UNARY:
            return float(_AST_UNARY[type(node.op)](_eval(node.operand)))
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            fn_name = node.func.id.lower()
            if fn_name in _AST_FUNCS and len(node.args) in (1, 2):
                has_op_or_call = True
                args = [_eval(a) for a in node.args]
                return float(_AST_FUNCS[fn_name](*args))
        raise ValueError("Expresión no permitida")

    try:
        val = _eval(tree)
        if not has_op_or_call or math.isnan(val) or math.isinf(val):
            return None
        return val
    except Exception:
        return None


_CONV_RE = re.compile(
    r"^\s*([$€£]?)\s*([-+]?\d+(?:[.,]\d+)?)\s*([a-zA-Z°/²2€£$]+)\s*(?:to|a|en|in|->|→)\s*([a-zA-Z°/²2€£$]+)\s*=?\s*$",
    re.IGNORECASE,
)
_PCT_OF_RE = re.compile(
    r"^\s*([-+]?\d+(?:[.,]\d+)?)\s*%\s*(?:of|de)\s*([-+]?\d+(?:[.,]\d+)?)\s*=?\s*$",
    re.IGNORECASE,
)
_PCT_MOD_RE = re.compile(
    r"^\s*([-+]?\d+(?:[.,]\d+)?)\s*([+-])\s*([-+]?\d+(?:[.,]\d+)?)\s*%\s*=?\s*$"
)
_TZ_RE = re.compile(
    r"^\s*(\d{1,2})(?::(\d{2}))?\s*(am|pm)?\s+([a-zA-Z]+)\s+(?:to|a|en|in|->)\s+([a-zA-Z]+)\s*=?\s*$",
    re.IGNORECASE,
)
_HEX_COLOR_CONV_RE = re.compile(
    r"^\s*#([0-9a-fA-F]{3}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})(?:\s+(?:to|a|en|in|->|→)\s*rgba?)?\s*$",
    re.IGNORECASE,
)
_RGB_FUNC_CONV_RE = re.compile(
    r"^\s*rgba?\(\s*(\d{1,3})\s*,\s*(\d{1,3})\s*,\s*(\d{1,3})(?:\s*,\s*([0-9]*\.?[0-9]+))?\s*\)"
    r"(?:\s+(?:to|a|en|in|->|→)\s*hex)?\s*$",
    re.IGNORECASE,
)
_RGB_PLAIN_CONV_RE = re.compile(
    r"^\s*(?:rgb\s+)?(\d{1,3})[\s,]+(\d{1,3})[\s,]+(\d{1,3})\s+(?:to|a|en|in|->|→)\s*hex\s*$",
    re.IGNORECASE,
)
_TIME_DIFF_RE = re.compile(
    r"^\s*(\d{1,2}):(\d{2})(?::(\d{2}))?\s*(-|to|a|->|→)\s*(\d{1,2}):(\d{2})(?::(\d{2}))?\s*$",
    re.IGNORECASE,
)
_DATE_TOKEN_PAT = r"(?:\d{4}-\d{2}-\d{2}|\d{1,2}/\d{1,2}/\d{4}|hoy|today)"
_DATE_DIFF_RE = re.compile(
    rf"^\s*({_DATE_TOKEN_PAT})\s*(-|to|a|->|→)\s*({_DATE_TOKEN_PAT})\s*$",
    re.IGNORECASE,
)
_DATE_SHIFT_RE = re.compile(
    rf"^\s*({_DATE_TOKEN_PAT})\s*([+-])\s*(\d+)\s*(d|dia|dias|día|días|sem|semana|semanas|w|week|weeks)\s*$",
    re.IGNORECASE,
)


def _parse_date_token(tok: str) -> Optional[date]:
    low = tok.strip().lower()
    if low in ("hoy", "today"):
        return date.today()
    for fmt in ("%Y-%m-%d", "%d/%m/%Y"):
        try:
            return datetime.strptime(tok.strip(), fmt).date()
        except ValueError:
            continue
    return None


def _fmt_duration_seconds(total_sec: int) -> str:
    sign = "-" if total_sec < 0 else ""
    rem = abs(total_sec)
    hrs, rem = divmod(rem, 3600)
    mins, secs = divmod(rem, 60)
    parts: list[str] = []
    if hrs:
        parts.append(f"{hrs}h")
    if mins:
        parts.append(f"{mins} min")
    if secs and not hrs:
        parts.append(f"{secs}s")
    if not parts:
        return "0 min"
    return sign + " ".join(parts)


class SmartConverterService(QObject):
    """Evalúa al instante divisas, unidades, porcentajes, zonas horarias y matemáticas."""

    rates_updated = Signal()

    def __init__(self, storage: StorageManager, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self.storage = storage
        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._rates: dict[str, float] = dict(_FALLBACK_USD_RATES)
        self._rates_ts: float = 0.0
        self._fetching = False
        self._load_cached_rates()

    def shutdown(self) -> None:
        self._stop_event.set()

    def get_default_currency(self) -> str:
        saved = str(self.storage.get_setting("default_currency", "") or "").strip().upper()
        if saved in _FALLBACK_USD_RATES:
            return saved
        return detect_system_currency()

    def set_default_currency(self, code: str) -> str:
        clean = (code or "").strip().upper()
        if clean not in _FALLBACK_USD_RATES:
            clean = detect_system_currency()
        self.storage.set_setting("default_currency", clean)
        return clean

    def _load_cached_rates(self) -> None:
        cached = self.storage.get_setting("fx_rates_cache", None)
        if isinstance(cached, dict) and isinstance(cached.get("rates"), dict):
            with self._lock:
                for k, v in cached["rates"].items():
                    if isinstance(v, (int, float)) and v > 0:
                        self._rates[str(k).upper()] = float(v)
                self._rates_ts = float(cached.get("ts", 0.0))

    def ensure_fresh_rates(self) -> None:
        if self._stop_event.is_set():
            return
        now = time.time()
        with self._lock:
            if self._fetching or (now - self._rates_ts) < _FX_TTL_SEC:
                return
            self._fetching = True
        threading.Thread(
            target=self._fetch_rates_worker,
            name="ailand-fx-rates",
            daemon=True,
        ).start()

    def _fetch_rates_worker(self) -> None:
        try:
            if self._stop_event.is_set():
                return
            _st, data = http_get_json("https://open.er-api.com/v6/latest/USD", timeout=6.0)
            if self._stop_event.is_set():
                return
            rates = data.get("rates") if isinstance(data, dict) else None
            if isinstance(rates, dict) and "USD" in rates and len(rates) >= 5:
                clean = {str(k).upper(): float(v) for k, v in rates.items() if isinstance(v, (int, float)) and v > 0}
                now = time.time()
                with self._lock:
                    self._rates.update(clean)
                    self._rates_ts = now
                if not self._stop_event.is_set() and not self.storage.is_closed:
                    self.storage.set_setting("fx_rates_cache", {"ts": now, "rates": clean})
                if not self._stop_event.is_set():
                    try:
                        self.rates_updated.emit()
                    except RuntimeError:
                        pass
        except Exception as exc:
            log.debug("No se pudieron actualizar tasas FX (usando respaldo): %s", exc)
        finally:
            with self._lock:
                self._fetching = False

    def evaluate(self, text: str, require_equals: bool = False) -> Optional[ConversionResult]:
        raw = (text or "").strip()
        if not raw:
            return None
        has_eq = raw.endswith("=")
        if require_equals and not has_eq:
            return None
        body = raw[:-1].strip() if has_eq else raw

        # 1) Porcentajes: "15% of 840=" o "840 + 16%="
        m_pct = _PCT_OF_RE.match(raw)
        if m_pct:
            p = float(m_pct.group(1).replace(",", "."))
            base = float(m_pct.group(2).replace(",", "."))
            res = (p / 100.0) * base
            return ConversionResult(raw, _fmt_num(res), f"{_fmt_num(p)}% de {_fmt_num(base)}", "percent")

        m_mod = _PCT_MOD_RE.match(raw)
        if m_mod:
            base = float(m_mod.group(1).replace(",", "."))
            op = m_mod.group(2)
            p = float(m_mod.group(3).replace(",", "."))
            delta = base * (p / 100.0)
            res = base + delta if op == "+" else base - delta
            return ConversionResult(
                raw, _fmt_num(res), f"{_fmt_num(base)} {op} {_fmt_num(p)}% ({op}{_fmt_num(delta)})", "percent"
            )

        # 2) Zonas horarias: "15:00 est to cdmx="
        m_tz = _TZ_RE.match(raw)
        if m_tz:
            src_key = m_tz.group(4).lower()
            dst_key = m_tz.group(5).lower()
            if src_key in _TZ_ALIASES and dst_key in _TZ_ALIASES:
                hr = int(m_tz.group(1))
                mn = int(m_tz.group(2) or 0)
                ampm = (m_tz.group(3) or "").lower()
                if ampm == "pm" and hr < 12:
                    hr += 12
                elif ampm == "am" and hr == 12:
                    hr = 0
                if 0 <= hr <= 23 and 0 <= mn <= 59:
                    tz_s, lbl_s = _TZ_ALIASES[src_key]
                    tz_d, lbl_d = _TZ_ALIASES[dst_key]
                    now_s = datetime.now(ZoneInfo(tz_s)).replace(hour=hr, minute=mn, second=0, microsecond=0)
                    dt_d = now_s.astimezone(ZoneInfo(tz_d))
                    return ConversionResult(
                        raw,
                        f"{dt_d.strftime('%H:%M')} {lbl_d}",
                        f"{now_s.strftime('%H:%M')} {lbl_s} → {dt_d.strftime('%H:%M')} {lbl_d}",
                        "timezone",
                    )

        # 3) Divisas o Unidades: "1usd to mxn=", "10km a mi="
        m_conv = _CONV_RE.match(raw)
        if m_conv:
            prefix_sym = m_conv.group(1)
            amt = float(m_conv.group(2).replace(",", "."))
            src_tok = m_conv.group(3).lower()
            dst_tok = m_conv.group(4).lower()

            # 3a) Divisas
            src_cur = _CURRENCY_ALIASES.get(src_tok) or (_CURRENCY_ALIASES.get(prefix_sym) if prefix_sym else None)
            dst_cur = _CURRENCY_ALIASES.get(dst_tok)
            if src_cur and dst_cur:
                self.ensure_fresh_rates()
                with self._lock:
                    r_src = self._rates.get(src_cur)
                    r_dst = self._rates.get(dst_cur)
                if r_src and r_dst:
                    converted = (amt / r_src) * r_dst
                    sym = _CURRENCY_SYMBOLS.get(dst_cur, "")
                    unit_rate = r_dst / r_src
                    out_txt = f"{sym}{_fmt_num(converted, 2)} {dst_cur}".strip()
                    detail = f"1 {src_cur} = {_fmt_num(unit_rate, 4)} {dst_cur}"
                    return ConversionResult(raw, out_txt, detail, "currency")

            # 3b) Unidades
            src_u = _UNIT_DEFS.get(src_tok)
            dst_u = _UNIT_DEFS.get(dst_tok)
            if src_u and dst_u and src_u[0] == dst_u[0]:
                grp = src_u[0]
                if grp == "temp":
                    converted = self._convert_temp(amt, src_u[2], dst_u[2])
                else:
                    converted = (amt * src_u[1]) / dst_u[1]
                out_txt = f"{_fmt_num(converted)} {dst_u[2]}"
                detail = f"{_fmt_num(amt)} {src_u[2]} = {out_txt}"
                return ConversionResult(raw, out_txt, detail, "unit")

        # 4) Conversión de color (#HEX ↔ RGB)
        color_res = self._eval_color(raw, body)
        if color_res is not None:
            return color_res

        # 5) Diferencias simples de fechas y horas (antes de la calculadora matemática)
        dt_res = self._eval_datetime(raw, body)
        if dt_res is not None:
            return dt_res

        # 6) Expresión matemática pura (ej. "250*1.16=", "(45+15)/3")
        if has_eq or re.search(r"[\d)]\s*[+\-*/^%]\s*[\d(]", body):
            val = _safe_eval_math(body)
            if val is not None:
                return ConversionResult(raw, f"= {_fmt_num(val, 6)}", body, "math")

        return None

    @staticmethod
    def _eval_color(raw: str, body: str) -> Optional[ConversionResult]:
        m_hex = _HEX_COLOR_CONV_RE.match(body)
        if m_hex:
            hx = m_hex.group(1)
            if len(hx) == 3:
                r, g, b = (int(ch * 2, 16) for ch in hx)
                canon = f"#{''.join(ch * 2 for ch in hx).upper()}"
                res = f"rgb({r}, {g}, {b})"
            elif len(hx) == 6:
                r, g, b = int(hx[0:2], 16), int(hx[2:4], 16), int(hx[4:6], 16)
                canon = f"#{hx.upper()}"
                res = f"rgb({r}, {g}, {b})"
            else:
                r, g, b, a_byte = (
                    int(hx[0:2], 16),
                    int(hx[2:4], 16),
                    int(hx[4:6], 16),
                    int(hx[6:8], 16),
                )
                a_f = round(a_byte / 255.0, 2)
                canon = f"#{hx.upper()}"
                res = f"rgba({r}, {g}, {b}, {a_f})"
            return ConversionResult(raw, res, f"{canon} → {res}", "color")

        m_rgb = _RGB_FUNC_CONV_RE.match(body)
        if m_rgb:
            r, g, b = int(m_rgb.group(1)), int(m_rgb.group(2)), int(m_rgb.group(3))
            if not (0 <= r <= 255 and 0 <= g <= 255 and 0 <= b <= 255):
                return None
            a_raw = m_rgb.group(4)
            if a_raw is not None:
                a_val = float(a_raw)
                if not (0.0 <= a_val <= 1.0):
                    return None
                a_byte = int(round(a_val * 255.0))
                hx_out = f"#{r:02X}{g:02X}{b:02X}{a_byte:02X}"
                canon_rgb = f"rgba({r}, {g}, {b}, {round(a_val, 2)})"
            else:
                hx_out = f"#{r:02X}{g:02X}{b:02X}"
                canon_rgb = f"rgb({r}, {g}, {b})"
            return ConversionResult(raw, hx_out, f"{canon_rgb} → {hx_out}", "color")

        m_plain = _RGB_PLAIN_CONV_RE.match(body)
        if m_plain:
            r, g, b = int(m_plain.group(1)), int(m_plain.group(2)), int(m_plain.group(3))
            if not (0 <= r <= 255 and 0 <= g <= 255 and 0 <= b <= 255):
                return None
            hx_out = f"#{r:02X}{g:02X}{b:02X}"
            return ConversionResult(raw, hx_out, f"rgb({r}, {g}, {b}) → {hx_out}", "color")

        return None

    @staticmethod
    def _eval_datetime(raw: str, body: str) -> Optional[ConversionResult]:
        m_time = _TIME_DIFF_RE.match(body)
        if m_time:
            h1, mn1, s1 = int(m_time.group(1)), int(m_time.group(2)), int(m_time.group(3) or 0)
            op = m_time.group(4).lower()
            h2, mn2, s2 = int(m_time.group(5)), int(m_time.group(6)), int(m_time.group(7) or 0)
            if not (0 <= h1 <= 23 and 0 <= mn1 <= 59 and 0 <= s1 <= 59):
                return None
            if not (0 <= h2 <= 23 and 0 <= mn2 <= 59 and 0 <= s2 <= 59):
                return None
            t1 = h1 * 3600 + mn1 * 60 + s1
            t2 = h2 * 3600 + mn2 * 60 + s2
            if op == "-":
                diff = t1 - t2
            else:
                diff = t2 - t1
                if diff < 0:
                    diff += 86400
            out = _fmt_duration_seconds(diff)
            total_mins = diff / 60.0
            total_hrs = diff / 3600.0
            detail = f"{_fmt_num(total_mins, 1)} min ({_fmt_num(total_hrs, 2)} h)"
            return ConversionResult(raw, out, detail, "datetime")

        m_date = _DATE_DIFF_RE.match(body)
        if m_date:
            d1 = _parse_date_token(m_date.group(1))
            op = m_date.group(2).lower()
            d2 = _parse_date_token(m_date.group(3))
            if d1 is not None and d2 is not None:
                days = (d1 - d2).days if op == "-" else (d2 - d1).days
                abs_days = abs(days)
                unit_lbl = "día" if abs_days == 1 else "días"
                out = f"{days} {unit_lbl}"
                weeks, rem_d = divmod(abs_days, 7)
                if weeks:
                    w_lbl = "sem" if weeks == 1 else "sems"
                    detail = f"{weeks} {w_lbl} y {rem_d} d ({abs_days * 24:,} h)"
                else:
                    detail = f"{abs_days * 24:,} h"
                return ConversionResult(raw, out, detail, "datetime")

        m_shift = _DATE_SHIFT_RE.match(body)
        if m_shift:
            base_d = _parse_date_token(m_shift.group(1))
            if base_d is not None:
                sign = 1 if m_shift.group(2) == "+" else -1
                amount = int(m_shift.group(3))
                unit_tok = m_shift.group(4).lower()
                mult = 7 if unit_tok.startswith(("sem", "w")) else 1
                delta_days = sign * amount * mult
                target = base_d + timedelta(days=delta_days)
                out = target.isoformat()
                detail = f"{base_d.isoformat()} {m_shift.group(2)} {amount * mult} días"
                return ConversionResult(raw, out, detail, "datetime")

        return None

    @staticmethod
    def _convert_temp(val: float, src: str, dst: str) -> float:
        if src == dst:
            return val
        if src == "°C":
            c = val
        elif src == "°F":
            c = (val - 32.0) * 5.0 / 9.0
        else:
            c = val - 273.15

        if dst == "°C":
            return c
        if dst == "°F":
            return c * 9.0 / 5.0 + 32.0
        return c + 273.15
