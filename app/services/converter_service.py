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
from datetime import datetime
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
    # Datos (base = B, binario 1024)
    "b": ("data", 1.0, "B"),
    "kb": ("data", 1024.0, "KB"),
    "mb": ("data", 1024.0 ** 2, "MB"),
    "gb": ("data", 1024.0 ** 3, "GB"),
    "tb": ("data", 1024.0 ** 4, "TB"),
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
    kind: str  # "currency" | "unit" | "math" | "percent" | "timezone"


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

        # 4) Expresión matemática pura (ej. "250*1.16=", "(45+15)/3")
        if has_eq or re.search(r"[\d)]\s*[+\-*/^%]\s*[\d(]", body):
            val = _safe_eval_math(body)
            if val is not None:
                return ConversionResult(raw, f"= {_fmt_num(val, 6)}", body, "math")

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
