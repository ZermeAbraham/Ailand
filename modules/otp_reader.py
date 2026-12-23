"""Lector pasivo y blindado en RAM de códigos OTP (2FA) con pegado rápido y exclusión del historial."""

from __future__ import annotations

import ctypes
import email
import email.header
import email.utils
import hashlib
import html as _html_mod
import imaplib
import logging
import os
import re
import select
import socket
import ssl
import threading
import time
from ctypes import wintypes
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QObject, QTimer, Signal

from app.crypto import (
    dpapi_decrypt_b64 as dpapi_decrypt_b64,
    dpapi_encrypt_b64 as dpapi_encrypt_b64,
)

log = logging.getLogger("ailand.otp")

OTP_TTL_MS = 30_000
_CF_UNICODETEXT = 13
_GMEM_MOVEABLE = 0x0002
_INPUT_KEYBOARD = 1
_KEYEVENTF_KEYUP = 0x0002
_VK_CONTROL = 0x11
_VK_V = 0x56

_ALLOWED_AUMID_OR_APP = (
    "imap_email",
    "chrome",
    "chromium",
    "msedge",
    "edge",
    "brave",
    "firefox",
    "floorp",
    "waterfox",
    "librewolf",
    "thorium",
    "yandex",
    "outlook",
    "olk",
    "outlookforwindows",
    "thunderbird",
    "microsoft.windowscommunicationsapps",
    "yourphone",
    "phoneexperiencehost",
    "phone",
    "link to windows",
    "enlace móvil",
    "enlace movil",
    "vínculo con windows",
    "vinculo con windows",
    "phone link",
    "unison",
    "kdeconnect",
    "kde connect",
    "samsungflow",
    "samsung flow",
    "pushbullet",
    "correo",
    "mail",
    "gmail",
    "yahoo",
    "zoho",
    "fastmail",
    "tutanota",
    "bluemail",
    "blue mail",
    "canary",
    "postbox",
    "airmail",
    "spike",
    "twobird",
    "icloud",
    "google",
    "whatsapp",
    "telegram",
    "signal",
    "beeper",
    "messenger",
    "viber",
    "slack",
    "teams",
    "msteams",
    "discord",
    "proton",
    "spark",
    "wino",
    "mailspring",
    "emclient",
    "em client",
    "betterbird",
    "opera",
    "vivaldi",
    "arc",
    "zen",
    "mensajes",
    "messages",
    "sms",
    "authenticator",
    "authy",
    "1password",
    "bitwarden",
    "ente",
    "2fas",
    "duo",
    "okta",
)

IMAP_UNAVAILABLE_PROVIDERS: dict[str, str] = {
    "outlook": "Outlook / Hotmail retiró contraseñas por IMAP; requiere OAuth 2.0 (aún no disponible).",
}

IMAP_PRESETS: dict[str, tuple[str, str]] = {
    "gmail": ("Gmail (imap.gmail.com)", "imap.gmail.com"),
    "icloud": ("iCloud Mail (imap.mail.me.com)", "imap.mail.me.com"),
    "yahoo": ("Yahoo Mail (imap.mail.yahoo.com)", "imap.mail.yahoo.com"),
    "custom": ("Otro servidor IMAP", ""),
    "outlook": ("Outlook / Hotmail (No disponible — requiere OAuth)", "outlook.office365.com"),
}

GMAIL_APP_PASSWORD_URL = "https://myaccount.google.com/apppasswords"


def is_imap_provider_available(provider: str, host: str = "") -> tuple[bool, str]:
    """Valida si el proveedor/host IMAP admite contraseña de aplicación sin OAuth."""
    prov = (provider or "").strip().lower()
    h = (host or "").strip().lower()
    if prov in IMAP_UNAVAILABLE_PROVIDERS:
        return False, IMAP_UNAVAILABLE_PROVIDERS[prov]
    if "office365.com" in h or "outlook." in h or "hotmail." in h or "live.com" in h:
        return False, IMAP_UNAVAILABLE_PROVIDERS["outlook"]
    return True, ""


def _sanitize_imap_error(exc: Exception, password: str = "") -> str:
    msg = str(exc or "").strip()
    if password and password in msg:
        msg = msg.replace(password, "***")
    return msg

_BROWSER_EXES = {
    "chrome.exe",
    "msedge.exe",
    "brave.exe",
    "firefox.exe",
    "opera.exe",
    "vivaldi.exe",
    "arc.exe",
}

_LOGIN_TITLE_HINTS = (
    "iniciar sesión",
    "iniciar sesion",
    "sign in",
    "log in",
    "login",
    "verificación",
    "verificacion",
    "verification",
    "2fa",
    "código",
    "codigo",
    "otp",
    "autentic",
    "universidad",
    "university",
    "campus",
    "portal",
    "sso",
    "okta",
    "canvas",
    "moodle",
    "blackboard",
    "entra",
    "microsoft",
    "outlook",
    "siiau",
    "alumno",
    "estudiante",
    "banorte",
    "bbva",
    "santander",
    "banamex",
    "hsbc",
    "nubank",
    "mercado",
    "discord",
    "steam",
    "google",
    "github",
    "paypal",
    "amazon",
)

_INVISIBLE_WS_RE = re.compile(r"[\u200b\u200c\u200d\ufeff]")
_SPECIAL_WS_RE = re.compile(r"[\u00a0\u2009\u202f\u2007]")
_GOOGLE_G_CODE_RE = re.compile(r"(?<![A-Za-z0-9])G-(\d{6})(?!\d)")

_OTP_ANCHORS_RE = re.compile(
    r"(c[oó]digo(?!\s+(?:postal|de\s+descuento|promocional|de\s+error|de\s+barras|qr|fuente"
    r"|de\s+(?:rastreo|operaci[oó]n|transacci[oó]n|movimiento|comprobante|referencia|transferencia|autorizaci[oó]n|seguimiento|cup[oó]n|reserva(?:ci[oó]n)?|promoci[oó]n)"
    r"|de\s+confirmaci[oó]n\s+de\s+(?:pedido|compra|orden|reserva|vuelo|env[ií]o)"
    r"|interbancario|bancario|swift|bic|iban))"
    r"|(?<!zip\s)(?<!postal\s)(?<!promo\s)(?<!discount\s)(?<!coupon\s)(?<!error\s)(?<!status\s)"
    r"(?<!area\s)(?<!bar\s)(?<!qr\s)(?<!source\s)(?<!tracking\s)(?<!transaction\s)(?<!operation\s)"
    r"(?<!reference\s)(?<!transfer\s)(?<!authorization\s)(?<!auth\s)(?<!approval\s)(?<!swift\s)"
    r"(?<!bic\s)(?<!iban\s)(?<!routing\s)(?<!sort\s)(?<!confirmation\s)(?<!booking\s)(?<!order\s)"
    r"(?<!flight\s)(?<!voucher\s)(?<!referral\s)\bcode\b"
    r"|verificaci[oó]n|verificar|verification|\bverify\b"
    r"|one[-\s]?time|single[-\s]?use|un\s+solo\s+uso"
    r"|\botp\b|\b2fa\b|\bmfa\b|two[-\s]?factor|doble\s+factor|dos\s+pasos"
    r"|clave(?!\s+(?:de\s+)?(?:rastreo|interbancaria|spei|operaci[oó]n|transacci[oó]n|transferencia|elector|fiscal|catastral))"
    r"|passcode|\btoken\b"
    r"|autenticaci[oó]n|autenticar|authentication|authenticate"
    r"|\bnip\b|\bpin\b|\bG-\d{6}\b)",
    re.IGNORECASE,
)
_STRONG_OTP_ANCHOR_RE = re.compile(
    r"(\botp\b|\b2fa\b|\bmfa\b|one[-\s]?time|single[-\s]?use|un\s+solo\s+uso"
    r"|c[oó]digo\s+(?:de\s+)?(?:verificaci[oó]n|seguridad|acceso|temporal|din[aá]mico|confirmaci[oó]n|pago|un\s+solo\s+uso)"
    r"|(?:verification|security|login|pass|one[-\s]?time|single[-\s]?use)\s*code"
    r"|passcode|\bnip\b|\bpin\b\s+(?:din[aá]mico|temporal|de\s+seguridad)|\btoken\b|\bG-\d{6}\b)",
    re.IGNORECASE,
)
_BANK_RECEIPT_CONTEXT_RE = re.compile(
    r"(transferencia\s+(?:realizada|exitosa|enviada|recibida|aplicada|completada|spei|interbancaria)"
    r"|(?:enviaste|recibiste|realizaste)\s+(?:una?\s+)?(?:transferencia|pago|dep[oó]sito|env[ií]o)"
    r"|comprobante\s+de\s+(?:transferencia|operaci[oó]n|pago|movimiento|spei)"
    r"|aviso\s+de\s+(?:transferencia|movimiento|cargo|abono|dep[oó]sito)"
    r"|(?:abono|dep[oó]sito|retiro|pago)\s+(?:recibido|realizado|aplicado|exitoso)"
    r"|clave\s+de\s+rastreo"
    r"|(?:wire\s+)?transfer\s+(?:completed|sent|received|successful|receipt)"
    r"|payment\s+(?:received|completed|receipt|successful)"
    r"|transaction\s+receipt"
    r"|compra\s+(?:aprobada|realizada|confirmada|exitosa|rechazada|en\s+l[ií]nea)"
    r"|cargo\s+(?:a\s+tu\s+tarjeta|realizado|aprobado|pendiente)"
    r"|pago\s+(?:de\s+servicio|aprobado|confirmado|exitoso|programado)"
    r"|suscripci[oó]n\s+(?:renovada|confirmada|activa|cancelada)"
    r"|pedido\s+(?:confirmado|enviado|entregado|en\s+camino|recibido)"
    r"|tu\s+(?:pedido|compra|paquete|env[ií]o|factura|orden|reserva|reservaci[oó]n)"
    r"|order\s+(?:confirmed|shipped|delivered|summary|receipt)"
    r"|invoice\s+(?:paid|ready|available|#|number)"
    r"|factura\s+(?:electr[oó]nica|disponible|emitida|#|n[uú]mero)"
    r"|paquete\s+(?:en\s+camino|entregado)"
    r"|delivery\s+(?:confirmed|update|scheduled)"
    r"|estado\s+de\s+cuenta"
    r"|resumen\s+(?:de\s+cuenta|mensual)"
    r"|(?:nuevo|new)\s+(?:inicio\s+de\s+sesi[oó]n|sign[-\s]?in|login)\s+(?:detectado|desde|from|detected|on|en)"
    r"|se\s+(?:inici[oó]|detect[oó])\s+(?:sesi[oó]n|un\s+acceso)"
    r"|password\s+(?:changed|updated|reset\s+successful)"
    r"|contrase[ñn]a\s+(?:cambiada|actualizada))",
    re.IGNORECASE,
)
_OTP_TOKEN_RE = re.compile(
    r"(?<![#\w])(\d{4}[-\s]\d{4}|\d{3}[-\s]\d{3,4}|\d{2}[-\s]\d{2}[-\s]\d{2}|[A-Z0-9]{3}[-\s][A-Z0-9]{3}|[A-Z0-9]{4,8})(?![\w])"
)
_SHORT_PAIR_DATE_RE = re.compile(r"^\d{2}[-\s]\d{2}[-\s]\d{2}$")
_CURRENCY_BEFORE_RE = re.compile(r"(?:[$€£¥]\s*|(?:MXN|USD|EUR|GBP|CAD|ARS|COP|CLP|PEN|BRL)\s*)$", re.IGNORECASE)
_CURRENCY_AFTER_RE = re.compile(
    r"^\s*(?:MXN|USD|EUR|GBP|CAD|ARS|COP|CLP|PEN|BRL|pesos|d[oó]lares|euros)\b",
    re.IGNORECASE,
)
_FALSE_POSITIVE_BEFORE_RE = re.compile(
    r"(?:pedido|orden|order|factura|invoice|ticket|folio(?:\s+de\s+(?:operaci[oó]n|transacci[oó]n|transferencia|movimiento|pago|rastreo))?|gu[ií]a|tracking|"
    r"ref(?:erencia)?(?:\s+num[eé]rica|\s+de\s+(?:pago|transferencia|operaci[oó]n))?|total|importe|monto|precio|tel[eé]fono|\btel\b|llama\s+al|call|"
    r"color|background|terminada\s+en|terminaci[oó]n|ending\s+in|last\s+4|[uú]ltimos\s+4|"
    r"tarjeta|card|cuenta(?:\s+(?:destino|origen|beneficiari[ao]|emisora|clabe))?|account|clabe|"
    r"rastreo|clave\s+de\s+rastreo|spei|operaci[oó]n|transacci[oó]n|transaction(?:\s+id)?|movimiento|"
    r"comprobante|recibo|receipt|transferencia|transfer|"
    r"(?:n[uú]mero|no\.?|id)\s+de\s+(?:autorizaci[oó]n|confirmaci[oó]n|operaci[oó]n|transacci[oó]n|transferencia|pago|movimiento|referencia|rastreo)|"
    r"autorizaci[oó]n|authorization|approval|aprobaci[oó]n|"
    r"confirmation\s+(?:number|no\.?|id|#)|"
    r"sucursal|convenio|concepto|lote|batch|terminal|afiliaci[oó]n|beneficiario|emisor|destino|origen|"
    r"puerto|port|ext\.?|c\.?p\.?|zip|"
    r"compra|cargo|(?<!c[oó]digo\sde\s)(?<!clave\sde\s)pago|env[ií]o|paquete|reserva(?:ci[oó]n)?|booking|vuelo|flight|asiento|seat|puerta|gate|"
    r"mesa|turno|cita|versi[oó]n|version|build|commit|issue|pull\s+request|\bpr\b|l[ií]nea|line|"
    r"error|status|cup[oó]n|coupon|promo(?:ci[oó]n)?|descuento|discount|cliente|usuario|contrato|"
    r"p[oó]liza|medidor|servicio|sala|calle|av\.?|col\.?|cel\.?|whatsapp|\bip\b|dispositivo|modelo)\s*[#:\-Nn°º.*•xX\s]*$",
    re.IGNORECASE,
)
_FALSE_POSITIVE_AFTER_RE = re.compile(
    r"^\s*(?:%|px\b|mb\b|gb\b|tb\b|kb\b|kbps\b|mbps\b|gbps\b|hz\b|mhz\b|ghz\b|fps\b|ms\b|"
    r"seg\b|sec\b|min\b|hrs?\b|h\b|am\b|pm\b|cm\b|mm\b|km\b|kg\b|gr\b|lb\b|oz\b|ml\b|"
    r"mah\b|wh\b|rpm\b|dpi\b|ppi\b|°|º|d[ií]as\b|days\b|meses\b|months\b|a[ñn]os\b|years\b|"
    r"puntos\b|pts\b|views\b|vistas\b|likes\b|mensajes\b|archivos\b|productos\b|unidades\b)",
    re.IGNORECASE,
)
_TECH_ALNUM_FP_RE = re.compile(
    r"^(?:(?:HTTP|ERR|VER|WIN|RTX|GTX|UTF|TLS|CVE|USD|MXN|EUR|GBP|CAD|ARS|COP|CLP|PEN|BRL|"
    r"ORD|REF|INV|FAC|FOL|TRK|SKU|EXT|TEL|CEL|PID|PORT|MOD|REV|SHA|MD|CRC|RFC|CURP|ZIP|CP|ID|NO|NUM|V)[A-Z]?\d+"
    r"|\d{3,4}(?:P|K|I|TI|HZ|MHZ|GHZ|FPS|MS|MB|GB|TB|KB|W|V|MAH|WH|PX|RPM|DPI|PPI|Q[1-4]|X|S|A|B))$",
    re.IGNORECASE,
)
_PHONE_BEFORE_RE = re.compile(r"(?:\+?\d{1,3}[\s\-()])?\d{2,3}[\s\-]$")
_PHONE_AFTER_RE = re.compile(r"^[\s\-]\d{3,4}(?!\d)")
_DOMAIN_EXT_AFTER_RE = re.compile(r"^\.[a-z]{2,4}\b", re.IGNORECASE)
_MASK_BEFORE_RE = re.compile(r"(?:\*{2,}|•{2,}|[xX]{2,})\s*$")
_COMPOUND_HYPHEN_BEFORE_RE = re.compile(r"[A-Za-z0-9]{2,}-\s*$")
_COMPOUND_HYPHEN_AFTER_RE = re.compile(r"^\s*-[A-Za-z0-9]{2,}")
_EXPLICIT_PIN_COLON_RE = re.compile(
    r"(?:c[oó]digo|code|otp|pin|nip|passcode|clave|token)\s*(?::|es|is|[-—])\s*$",
    re.IGNORECASE,
)
_EXPLICIT_OTP_WORD_BEFORE_RE = re.compile(
    r"\b(?:c[oó]digo|code|otp|pin|nip|passcode|clave|token|2fa|mfa)\s*$",
    re.IGNORECASE,
)
_LABEL_CUE_BEFORE_RE = re.compile(
    r"(?:c[oó]digo|code|otp|pin|nip|passcode|clave|token|2fa|mfa)"
    r"(?:\s+[a-z\u00e1\u00e9\u00ed\u00f3\u00fa\u00f1\-]{1,18}){0,4}"
    r"\s*(?::|\bes\b|\bis\b|[-—])\s*$",
    re.IGNORECASE,
)
_LABEL_CUE_AFTER_RE = re.compile(
    r"^\s*(?:es\s+(?:tu|su|el)\s+(?:c[oó]digo|clave|otp|pin|nip|token)|is\s+(?:your|the)\s+(?:[a-z0-9\-]+\s+){0,2}(?:code|otp|pin|passcode|token))",
    re.IGNORECASE,
)
_CALENDAR_YEARS = {str(y) for y in range(1990, 2040)}
_MAX_OTP_ANCHOR_DIST = 95
_MIN_OTP_SCORE = 45

_user32 = ctypes.WinDLL("user32", use_last_error=True)
_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)


class _MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class _KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class _HARDWAREINPUT(ctypes.Structure):
    _fields_ = [
        ("uMsg", wintypes.DWORD),
        ("wParamL", wintypes.WORD),
        ("wParamH", wintypes.WORD),
    ]


class _INPUT_UNION(ctypes.Union):
    _fields_ = [
        ("mi", _MOUSEINPUT),
        ("ki", _KEYBDINPUT),
        ("hi", _HARDWAREINPUT),
    ]


class _INPUT(ctypes.Structure):
    _fields_ = [
        ("type", wintypes.DWORD),
        ("union", _INPUT_UNION),
    ]


_user32.RegisterClipboardFormatW.argtypes = [wintypes.LPCWSTR]
_user32.RegisterClipboardFormatW.restype = wintypes.UINT
_user32.OpenClipboard.argtypes = [wintypes.HWND]
_user32.OpenClipboard.restype = wintypes.BOOL
_user32.CloseClipboard.argtypes = []
_user32.CloseClipboard.restype = wintypes.BOOL
_user32.EmptyClipboard.argtypes = []
_user32.EmptyClipboard.restype = wintypes.BOOL
_user32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
_user32.SetClipboardData.restype = wintypes.HANDLE
_user32.GetClipboardData.argtypes = [wintypes.UINT]
_user32.GetClipboardData.restype = wintypes.HANDLE
_user32.IsClipboardFormatAvailable.argtypes = [wintypes.UINT]
_user32.IsClipboardFormatAvailable.restype = wintypes.BOOL
_user32.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(_INPUT), ctypes.c_int]
_user32.SendInput.restype = wintypes.UINT
_user32.SetForegroundWindow.argtypes = [wintypes.HWND]
_user32.SetForegroundWindow.restype = wintypes.BOOL
_user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
_user32.GetAsyncKeyState.restype = wintypes.SHORT
_user32.IsWindow.argtypes = [wintypes.HWND]
_user32.IsWindow.restype = wintypes.BOOL

_kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
_kernel32.GlobalAlloc.restype = wintypes.HGLOBAL
_kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
_kernel32.GlobalLock.restype = ctypes.c_void_p
_kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
_kernel32.GlobalUnlock.restype = wintypes.BOOL
_kernel32.GlobalFree.argtypes = [wintypes.HGLOBAL]
_kernel32.GlobalFree.restype = wintypes.HGLOBAL


def is_allowed_otp_source(aumid: str, app_name: str = "") -> bool:
    """Filtra notificaciones por lista blanca de navegadores, correo y Enlace Móvil."""
    combined = f"{aumid or ''} {app_name or ''}".strip().lower()
    if not combined:
        return False
    return any(tok in combined for tok in _ALLOWED_AUMID_OR_APP)


def _normalize_otp_text(title: str, body: str) -> str:
    raw = f"{title or ''} {body or ''}"
    raw = _INVISIBLE_WS_RE.sub("", raw)
    raw = _SPECIAL_WS_RE.sub(" ", raw)
    return raw.strip()


def diagnose_otp_extraction(title: str, body: str) -> tuple[Optional[str], str]:
    """Extrae código OTP por puntuación contextual y devuelve motivo legible sin exponer secretos."""
    text = _normalize_otp_text(title, body)
    if not text:
        return None, "Notificación vacía"
    anchors = [m for m in _OTP_ANCHORS_RE.finditer(text)]
    if not anchors:
        return None, "Sin palabra ancla OTP (código, verificación, 2FA, PIN...)"
    is_bank_receipt = bool(_BANK_RECEIPT_CONTEXT_RE.search(text))
    strong_anchors = [m for m in _STRONG_OTP_ANCHOR_RE.finditer(text)] if is_bank_receipt else []
    if is_bank_receipt and not strong_anchors:
        return None, "Comprobante bancario/transferencia sin ancla OTP fuerte"

    candidates: list[tuple[int, int, str]] = []  # (score, -start, token)
    saw_candidate = False

    # Formato explícito Google SMS/correo: G-123456
    for gm in _GOOGLE_G_CODE_RE.finditer(text):
        saw_candidate = True
        g_tok = gm.group(1)
        g_start, g_end = gm.span()
        before_g = text[max(0, g_start - 8) : g_start]
        after_g = text[g_end : min(len(text), g_end + 8)]
        if "://" in before_g or after_g.startswith("/"):
            continue
        candidates.append((120, -g_start, g_tok))

    for m in _OTP_TOKEN_RE.finditer(text):
        raw_tok = m.group(1)
        tok = raw_tok.replace("-", "").replace(" ", "")
        digit_count = sum(1 for c in tok if c.isdigit())
        if digit_count < 3 or len(tok) < 4 or len(tok) > 8:
            continue
        saw_candidate = True
        start, end = m.span()
        before = text[max(0, start - 6) : start]
        before_wide = text[max(0, start - 38) : start]
        after = text[end : min(len(text), end + 38)]
        after_short = after[:12]

        # Rechazar montos, decimales, URLs y horas (14:30)
        if _CURRENCY_BEFORE_RE.search(before_wide) or _CURRENCY_AFTER_RE.search(after_short):
            continue
        if before.endswith(",") or after_short.startswith(","):
            continue
        if after_short.startswith(".") and len(after_short) > 1 and after_short[1].isdigit():
            continue
        if before.endswith("/") or before.endswith("=") or "://" in before_wide[-16:]:
            continue
        if before.endswith("/") and after_short.startswith("/"):
            continue
        # Evitar correos, direcciones IP y extensiones de dominio/archivo
        if before.endswith("@") or after_short.startswith("@"):
            continue
        if (before and before[-1] == "." and len(before) >= 2 and before[-2].isdigit()) or (
            after_short.startswith(".") and len(after_short) > 1 and after_short[1].isdigit()
        ):
            continue
        if _DOMAIN_EXT_AFTER_RE.search(after_short):
            continue
        # Evitar horas tipo 14:30 o fechas tipo 12/04/2026
        if before and before[-1] == "/" and after_short and after_short[0] == "/":
            continue
        if before and before[-1].isdigit() and after_short and after_short[0] == ":":
            continue
        # Descartar fragmentos de cuentas enmascaradas (****4829) e IDs compuestos (20261222-482910-BBVA)
        if _MASK_BEFORE_RE.search(before):
            continue
        if _COMPOUND_HYPHEN_BEFORE_RE.search(before) or _COMPOUND_HYPHEN_AFTER_RE.search(after_short):
            continue
        if _FALSE_POSITIVE_BEFORE_RE.search(before_wide):
            continue
        if _FALSE_POSITIVE_AFTER_RE.search(after_short):
            continue

        # Cercanía con palabra ancla OTP
        active_anchors = strong_anchors if is_bank_receipt else anchors
        min_dist = min(min(abs(start - a.end()), abs(a.start() - end)) for a in active_anchors)
        if min_dist > _MAX_OTP_ANCHOR_DIST:
            continue

        has_label_before = bool(_LABEL_CUE_BEFORE_RE.search(before_wide))
        has_label_after = bool(_LABEL_CUE_AFTER_RE.search(after))
        has_explicit_label = has_label_before or has_label_after or bool(_EXPLICIT_PIN_COLON_RE.search(before_wide))

        is_pure_digits = tok.isdigit()
        has_sep = "-" in raw_tok or " " in raw_tok

        # Rechazar identificadores técnicos alfanuméricos comunes (1080P, SHA256, HTTP404, ID1234...)
        if not is_pure_digits:
            if _TECH_ALNUM_FP_RE.match(tok):
                continue
            if not has_explicit_label:
                continue

        # Rechazar fechas/pares tipo 12-04-26 salvo etiqueta o palabra OTP directa antes
        if (
            _SHORT_PAIR_DATE_RE.match(raw_tok)
            and not has_explicit_label
            and not _EXPLICIT_OTP_WORD_BEFORE_RE.search(before_wide)
        ):
            continue

        # Rechazar fragmentos de números telefónicos (55 1234 5678) sin etiqueta explícita
        if is_pure_digits and not has_explicit_label:
            if _PHONE_BEFORE_RE.search(before_wide[-12:]) or _PHONE_AFTER_RE.search(after_short):
                continue

        # Descartar años calendarios comunes salvo si llevan etiqueta explícita antes
        if tok in _CALENDAR_YEARS and not _EXPLICIT_PIN_COLON_RE.search(before_wide):
            continue

        if is_pure_digits and len(tok) == 6:
            score = 40
        elif is_pure_digits and has_sep:
            score = 34
        elif is_pure_digits and len(tok) == 4:
            score = 18
        elif is_pure_digits:
            score = 28
        else:
            score = 18

        if has_label_before:
            score += 45
        if has_label_after:
            score += 45
        score += int(30 * max(0.0, 1.0 - (min_dist / float(_MAX_OTP_ANCHOR_DIST))))
        if score < _MIN_OTP_SCORE:
            continue
        candidates.append((score, -start, tok))

    if candidates:
        candidates.sort(reverse=True)
        return candidates[0][2], "Código extraído"
    if saw_candidate:
        return None, "Descartado como falso positivo (monto, año, pedido, unidad o baja confianza)"
    return None, "No se encontró secuencia válida de 4-8 dígitos"


def extract_otp_code(title: str, body: str) -> Optional[str]:
    """Extrae códigos OTP (4-8 chars) exigiendo palabra ancla cercana y descartando montos/pedidos/años."""
    code, _reason = diagnose_otp_extraction(title, body)
    return code


def is_clipboard_excluded_from_monitor() -> bool:
    """Devuelve True si el contenido actual del portapapeles está marcado para excluirse del historial."""
    try:
        fmt = _user32.RegisterClipboardFormatW("ExcludeClipboardContentFromMonitorProcessing")
        if fmt and _user32.IsClipboardFormatAvailable(fmt):
            return True
    except Exception as exc:
        log.debug("No se pudo verificar ExcludeClipboardContentFromMonitorProcessing: %s", exc)
    return False


def is_browser_or_login_foreground() -> tuple[bool, int]:
    """Comprueba si la ventana en primer plano es un navegador o diálogo de inicio de sesión."""
    try:
        hwnd = int(_user32.GetForegroundWindow() or 0)
        if not hwnd:
            return False, 0

        title_buf = ctypes.create_unicode_buffer(256)
        _user32.GetWindowTextW(hwnd, title_buf, 256)
        title_l = title_buf.value.lower()

        exe_name = ""
        pid = wintypes.DWORD(0)
        _user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value:
            h_proc = _kernel32.OpenProcess(0x1000, False, int(pid.value))
            if h_proc:
                try:
                    sz = wintypes.DWORD(512)
                    buf = ctypes.create_unicode_buffer(512)
                    if _kernel32.QueryFullProcessImageNameW(h_proc, 0, buf, byref := ctypes.byref(sz)):
                        _ = byref
                        exe_name = Path(buf.value).name.lower()
                finally:
                    _kernel32.CloseHandle(h_proc)

        if exe_name in _BROWSER_EXES:
            return True, hwnd
        if any(hint in title_l for hint in _LOGIN_TITLE_HINTS):
            return True, hwnd
        return False, hwnd
    except Exception:
        return False, 0


def _alloc_clipboard_bytes(raw: bytes) -> Optional[int]:
    hmem = _kernel32.GlobalAlloc(_GMEM_MOVEABLE, len(raw))
    if not hmem:
        return None
    ptr = _kernel32.GlobalLock(hmem)
    if not ptr:
        _kernel32.GlobalFree(hmem)
        return None
    try:
        ctypes.memmove(ptr, raw, len(raw))
    finally:
        _kernel32.GlobalUnlock(hmem)
    return int(hmem)


def _open_clipboard_retry(attempts: int = 12, delay_sec: float = 0.008) -> bool:
    """Reintenta OpenClipboard ante contención breve de Windows 11 (cbdhsvc / Win+V)."""
    for i in range(max(1, attempts)):
        if _user32.OpenClipboard(None):
            return True
        if i + 1 < attempts:
            time.sleep(delay_sec)
    return False


def read_clipboard_text_win32() -> Optional[str]:
    if not _open_clipboard_retry():
        return None
    try:
        if not _user32.IsClipboardFormatAvailable(_CF_UNICODETEXT):
            return None
        h = _user32.GetClipboardData(_CF_UNICODETEXT)
        if not h:
            return None
        ptr = _kernel32.GlobalLock(h)
        if not ptr:
            return None
        try:
            return ctypes.wstring_at(ptr)
        finally:
            _kernel32.GlobalUnlock(h)
    finally:
        _user32.CloseClipboard()


def write_clipboard_excluded_from_history(text: str) -> bool:
    """Copia texto vía Win32 deshabilitando explícitamente Win+V y sincronización en la nube."""
    raw_txt = (text or "").encode("utf-16-le") + b"\x00\x00"
    if not _open_clipboard_retry():
        return False
    try:
        _user32.EmptyClipboard()
        h_txt = _alloc_clipboard_bytes(raw_txt)
        if not h_txt or not _user32.SetClipboardData(_CF_UNICODETEXT, h_txt):
            if h_txt:
                _kernel32.GlobalFree(h_txt)
            return False

        # Formatos oficiales de Windows 10/11 para excluir del historial (CanIncludeInClipboardHistory=0)
        # y del monitor de portapapeles / nube.
        flags_specs = (
            ("CanIncludeInClipboardHistory", b"\x00\x00\x00\x00"),
            ("CanUploadToCloudClipboard", b"\x00\x00\x00\x00"),
            ("ExcludeClipboardContentFromMonitorProcessing", b"\x01\x00\x00\x00"),
        )
        for fmt_name, val_bytes in flags_specs:
            fmt = _user32.RegisterClipboardFormatW(fmt_name)
            if fmt:
                h_flag = _alloc_clipboard_bytes(val_bytes)
                if h_flag:
                    if not _user32.SetClipboardData(fmt, h_flag):
                        _kernel32.GlobalFree(h_flag)
        return True
    finally:
        _user32.CloseClipboard()


def restore_clipboard_text_win32(prev_text: Optional[str]) -> bool:
    if not _open_clipboard_retry():
        return False
    try:
        _user32.EmptyClipboard()
        if prev_text:
            raw_txt = prev_text.encode("utf-16-le") + b"\x00\x00"
            h_txt = _alloc_clipboard_bytes(raw_txt)
            if not h_txt or not _user32.SetClipboardData(_CF_UNICODETEXT, h_txt):
                if h_txt:
                    _kernel32.GlobalFree(h_txt)
                return False
            # Evitar que restauraciones (o tests) contaminen el historial Win+V o la nube
            for fmt_name, val_bytes in (
                ("CanIncludeInClipboardHistory", b"\x00\x00\x00\x00"),
                ("CanUploadToCloudClipboard", b"\x00\x00\x00\x00"),
                ("ExcludeClipboardContentFromMonitorProcessing", b"\x01\x00\x00\x00"),
            ):
                fmt = _user32.RegisterClipboardFormatW(fmt_name)
                if fmt:
                    h_flag = _alloc_clipboard_bytes(val_bytes)
                    if h_flag and not _user32.SetClipboardData(fmt, h_flag):
                        _kernel32.GlobalFree(h_flag)
        return True
    finally:
        _user32.CloseClipboard()


def send_ctrl_v_win32() -> bool:
    """Inyecta Ctrl+V mediante SendInput nativo liberando antes modificadores L/R residuales."""
    events: list[tuple[int, int]] = []
    # Si el usuario aún sostiene Shift/Alt/Win (izq. o der.) tras pulsar el atajo, soltarlos antes de Ctrl+V
    for mod_vk in (0xA0, 0xA1, 0xA4, 0xA5, 0x5B, 0x5C, 0x10, 0x12):
        try:
            if int(_user32.GetAsyncKeyState(mod_vk)) & 0x8000:
                events.append((mod_vk, _KEYEVENTF_KEYUP))
        except Exception:
            pass
    events.extend(
        (
            (_VK_CONTROL, 0),
            (_VK_V, 0),
            (_VK_V, _KEYEVENTF_KEYUP),
            (_VK_CONTROL, _KEYEVENTF_KEYUP),
        )
    )
    inputs = (_INPUT * len(events))()
    for i, (vk, flags) in enumerate(events):
        inputs[i].type = _INPUT_KEYBOARD
        inputs[i].union.ki.wVk = vk
        inputs[i].union.ki.dwFlags = flags
    sent = int(_user32.SendInput(len(events), inputs, ctypes.sizeof(_INPUT)))
    return sent == len(events)


class OtpReader(QObject):
    """Gestiona códigos OTP detectados en tiempo real con memoria cifrada/limpiable y TTL 30s."""

    otp_detected = Signal(str, str, int)  # code, source_app, target_hwnd
    otp_expired = Signal()
    diagnostic_updated = Signal(dict)  # metadatos seguros sin contenido ni códigos

    _DEDUP_TTL_SEC = 60.0

    def __init__(self, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self._suspended = False
        self._active_code: str = ""
        self._active_source: str = ""
        self._target_hwnd: int = 0
        self._backup_clipboard: Optional[str] = None
        self._backup_image = None
        self._clipboard_dirty = False
        self._paste_in_progress = False
        self._recent_salt = os.urandom(16)
        self._recent_codes: dict[str, float] = {}
        self._allow_any_app = False
        self._notification_permission = "Desactivado"
        self._last_diagnostic: dict = {
            "permission": self._notification_permission,
            "channel": "",
            "source_app": "—",
            "aumid": "",
            "allowed_source": None,
            "outcome": "Sin eventos aún",
            "timestamp": "",
        }

        self._ttl_timer = QTimer(self)
        self._ttl_timer.setSingleShot(True)
        self._ttl_timer.setInterval(OTP_TTL_MS)
        self._ttl_timer.timeout.connect(self.expire_and_wipe)

        self._paste_timer = QTimer(self)
        self._paste_timer.setSingleShot(True)
        self._paste_timer.timeout.connect(self._dispatch_paste)

        self._wipe_after_paste_timer = QTimer(self)
        self._wipe_after_paste_timer.setSingleShot(True)
        self._wipe_after_paste_timer.timeout.connect(self.expire_and_wipe)

        self.imap_watcher = ImapOtpWatcher(parent=self)
        self.imap_watcher.otp_email_arrived.connect(self._on_imap_email_arrived)

    @property
    def has_active_otp(self) -> bool:
        return bool(self._active_code)

    @property
    def allow_any_app(self) -> bool:
        return self._allow_any_app

    def set_allow_any_app(self, enabled: bool) -> None:
        self._allow_any_app = bool(enabled)

    @property
    def is_suspended(self) -> bool:
        return self._suspended

    def set_suspended(self, suspended: bool) -> None:
        sus = bool(suspended)
        self._suspended = sus
        if self.imap_watcher is not None:
            self.imap_watcher.set_suspended(sus)
        if sus:
            self.expire_and_wipe()

    def notify_system_resume(self) -> None:
        if self.imap_watcher is not None:
            self.imap_watcher.notify_system_resume()

    def set_notification_permission(self, label: str) -> None:
        clean = str(label or "").strip() or "Desactivado"
        self._notification_permission = clean
        self._last_diagnostic["permission"] = clean
        self.diagnostic_updated.emit(dict(self._last_diagnostic))

    def get_diagnostic_snapshot(self) -> dict:
        return dict(self._last_diagnostic)

    def _record_diagnostic(
        self,
        channel: str,
        source_app: str,
        allowed_source: Optional[bool],
        outcome: str,
        aumid: str = "",
    ) -> None:
        self._last_diagnostic = {
            "permission": self._notification_permission,
            "channel": channel,
            "source_app": (source_app or "Desconocida")[:64],
            "aumid": (aumid or "")[:64],
            "allowed_source": allowed_source,
            "outcome": outcome,
            "timestamp": datetime.now().strftime("%H:%M:%S"),
        }
        self.diagnostic_updated.emit(dict(self._last_diagnostic))

    def _code_dedup_key(self, code: str) -> str:
        return hashlib.sha256(self._recent_salt + code.encode("utf-8")).hexdigest()

    def _prune_recent_codes(self, now_m: Optional[float] = None) -> None:
        ref = time.monotonic() if now_m is None else now_m
        expired_keys = [k for k, ts in self._recent_codes.items() if (ref - ts) >= self._DEDUP_TTL_SEC]
        for k in expired_keys:
            self._recent_codes.pop(k, None)

    def _on_imap_email_arrived(self, source_label: str, subject: str, body: str) -> None:
        self.on_notification("imap_email", source_label, subject, body, require_login_foreground=False)

    def on_notification(
        self,
        aumid: str,
        app_name: str,
        title: str,
        body: str,
        require_login_foreground: bool = False,
    ) -> Optional[str]:
        channel = "imap" if aumid == "imap_email" else "notification"
        src_label = (app_name or aumid or "Desconocida").strip()
        if self._suspended:
            self._record_diagnostic(channel, src_label, None, "Suspendido por Modo Juego", aumid=aumid)
            return None
        allowed = True if self._allow_any_app else is_allowed_otp_source(aumid, app_name)
        if not allowed:
            self._record_diagnostic(channel, src_label, False, "App fuera de la lista permitida", aumid=aumid)
            return None
        code, reason = diagnose_otp_extraction(title, body)
        if not code:
            if (
                channel == "notification"
                and self.imap_watcher is not None
                and self.imap_watcher.is_connected
            ):
                combined = f"{aumid or ''} {app_name or ''}".lower()
                is_mail_or_bridge = any(
                    k in combined
                    for k in (
                        "outlook",
                        "olk",
                        "mail",
                        "correo",
                        "gmail",
                        "chrome",
                        "edge",
                        "firefox",
                        "brave",
                        "yourphone",
                        "phone",
                        "enlace",
                        "thunderbird",
                        "wino",
                        "spark",
                        "proton",
                        "icloud",
                        "yahoo",
                    )
                )
                if is_mail_or_bridge or _OTP_ANCHORS_RE.search(f"{title or ''} {body or ''}"):
                    if self.imap_watcher.trigger_instant_check(reason="notif_bridge"):
                        reason = f"{reason} • Consultando correo IMAP al instante"
            self._record_diagnostic(channel, src_label, True, reason, aumid=aumid)
            return None

        now_m = time.monotonic()
        self._prune_recent_codes(now_m)
        dedup_key = self._code_dedup_key(code)
        if dedup_key in self._recent_codes:
            self._record_diagnostic(channel, src_label, True, "Duplicado reciente (ya avisado)", aumid=aumid)
            return None

        target_hwnd = 0
        if require_login_foreground:
            allowed_fg, fg_hwnd = is_browser_or_login_foreground()
            if not allowed_fg:
                self._record_diagnostic(channel, src_label, True, "Ventana de destino no activa", aumid=aumid)
                return None
            target_hwnd = fg_hwnd

        self._recent_codes[dedup_key] = now_m
        self._active_code = code
        self._active_source = app_name or aumid or "OTP"
        self._target_hwnd = target_hwnd
        self._ttl_timer.start(OTP_TTL_MS)
        self._record_diagnostic(channel, src_label, True, "Código extraído", aumid=aumid)
        self.otp_detected.emit(code, self._active_source, target_hwnd)
        return code

    def paste_active_otp(self, target_hwnd: int = 0) -> bool:
        """Copia el OTP excluyendo historial Win+V, enfoca la ventana activa y pega Ctrl+V bajo acción del usuario."""
        code = self._active_code
        if not code or self._suspended or self._paste_in_progress:
            return False

        backup = read_clipboard_text_win32()
        backup_img = None
        if backup is None:
            try:
                from PySide6.QtGui import QGuiApplication

                cb_q = QGuiApplication.clipboard()
                if cb_q is not None and cb_q.mimeData() is not None and cb_q.mimeData().hasImage():
                    img = cb_q.image()
                    if img is not None and not img.isNull():
                        backup_img = img.copy()
            except Exception:
                backup_img = None
        if not write_clipboard_excluded_from_history(code):
            return False
        self._paste_in_progress = True
        self._ttl_timer.stop()
        self._backup_clipboard = backup
        self._backup_image = backup_img
        self._clipboard_dirty = True

        fg_now = 0
        try:
            fg_now = int(_user32.GetForegroundWindow() or 0)
        except Exception:
            fg_now = 0

        eff_hwnd = int(target_hwnd or 0) or self._target_hwnd or fg_now
        already_focused = not eff_hwnd or eff_hwnd == fg_now
        if eff_hwnd and eff_hwnd != fg_now:
            try:
                _user32.SetForegroundWindow(wintypes.HWND(eff_hwnd))
            except Exception as exc:
                log.debug("SetForegroundWindow falló al pegar OTP: %s", exc)

        self._paste_timer.start(20 if already_focused else 60)
        self._wipe_after_paste_timer.start(400 if already_focused else 450)
        return True

    def _dispatch_paste(self) -> None:
        if self._suspended or not self._paste_in_progress:
            return
        send_ctrl_v_win32()

    def expire_and_wipe(self) -> None:
        self._ttl_timer.stop()
        self._paste_timer.stop()
        self._wipe_after_paste_timer.stop()
        self._paste_in_progress = False
        self._prune_recent_codes()
        if self._clipboard_dirty:
            try:
                if self._backup_image is not None:
                    from PySide6.QtGui import QGuiApplication

                    cb_q = QGuiApplication.clipboard()
                    if cb_q is not None:
                        cb_q.setImage(self._backup_image)
                else:
                    restore_clipboard_text_win32(self._backup_clipboard)
            except Exception as exc:
                log.debug("No se pudo restaurar el portapapeles tras OTP: %s", exc)
            self._clipboard_dirty = False
        self._backup_clipboard = None
        self._backup_image = None

        if self._active_code:
            # Sobrescritura explícita del código en RAM antes de liberar
            _scrub = "0" * len(self._active_code)
            self._active_code = _scrub
            self._active_code = ""
            self._active_source = ""
            self._target_hwnd = 0
            self.otp_expired.emit()

    def configure_imap(
        self,
        enabled: bool,
        host: str,
        email_addr: str,
        password: str,
        port: int = 993,
        provider: str = "",
    ) -> None:
        if self.imap_watcher is not None:
            self.imap_watcher.configure(
                enabled, host, email_addr, password, port=port, provider=provider
            )

    def shutdown(self) -> None:
        self._paste_timer.stop()
        self._wipe_after_paste_timer.stop()
        if self.imap_watcher is not None:
            self.imap_watcher.stop()
        self._recent_codes.clear()
        self.expire_and_wipe()


# Cifrado DPAPI re-exportado desde app.crypto por compatibilidad (dpapi_encrypt_b64, dpapi_decrypt_b64)


def _decode_mime_header(val: str) -> str:
    if not val:
        return ""
    parts = []
    for chunk, enc in email.header.decode_header(val):
        if isinstance(chunk, bytes):
            parts.append(chunk.decode(enc or "utf-8", errors="ignore"))
        else:
            parts.append(str(chunk))
    return "".join(parts).strip()


def _clean_html_fragment(raw_html: str) -> str:
    cleaned = re.sub(r"<!--.*?-->", " ", raw_html, flags=re.DOTALL)
    cleaned = re.sub(r"<head[^>]*>.*?</head>", " ", cleaned, flags=re.IGNORECASE | re.DOTALL)
    cleaned = re.sub(r"<style[^>]*>.*?</style>", " ", cleaned, flags=re.IGNORECASE | re.DOTALL)
    cleaned = re.sub(r"<script[^>]*>.*?</script>", " ", cleaned, flags=re.IGNORECASE | re.DOTALL)
    cleaned = re.sub(r"<[^>]+>", " ", cleaned)
    cleaned = _html_mod.unescape(cleaned)
    return re.sub(r"\s+", " ", cleaned).strip()


def _extract_email_body(msg: email.message.Message) -> str:
    plain_parts: list[str] = []
    html_parts: list[str] = []
    for part in msg.walk() if msg.is_multipart() else [msg]:
        ctype = (part.get_content_type() or "").lower()
        if ctype not in ("text/plain", "text/html"):
            continue
        payload = part.get_payload(decode=True)
        if not payload:
            continue
        charset = part.get_content_charset() or "utf-8"
        try:
            decoded = payload.decode(charset, errors="ignore")
        except LookupError:
            decoded = payload.decode("utf-8", errors="ignore")
        if ctype == "text/plain":
            plain_parts.append(decoded)
        else:
            html_parts.append(decoded)

    plain_text = "\n".join(plain_parts).strip() if plain_parts else ""
    html_text = _clean_html_fragment(html_parts[0]) if html_parts else ""
    if plain_text:
        if html_text and not extract_otp_code("", plain_text):
            return f"{html_text}\n{plain_text}"[:4000]
        return plain_text[:4000]
    if html_text:
        return html_text[:4000]
    return ""


def _parse_imap_message_age_seconds(
    internaldate_raw: Optional[bytes],
    date_hdr: str,
    now_utc: Optional[datetime] = None,
) -> Optional[float]:
    """Devuelve antigüedad en segundos usando INTERNALDATE o Date header (sin descargar cuerpo)."""
    ref = now_utc or datetime.now(timezone.utc)
    if internaldate_raw:
        try:
            tt = imaplib.Internaldate2tuple(internaldate_raw)
            if tt is not None:
                ts = time.mktime(tt)
                dt_int = datetime.fromtimestamp(ts, tz=timezone.utc)
                return (ref - dt_int).total_seconds()
        except Exception:
            pass
    if date_hdr:
        try:
            dt = email.utils.parsedate_to_datetime(date_hdr)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return (ref - dt.astimezone(timezone.utc)).total_seconds()
        except Exception:
            pass
    return None


def _extract_fetch_payload(fdata: object) -> bytes:
    """Extrae el bloque de bytes principal de una respuesta IMAP FETCH."""
    if not isinstance(fdata, (list, tuple)):
        return b""
    chunks: list[bytes] = []
    for item in fdata:
        if isinstance(item, tuple) and len(item) >= 2 and isinstance(item[1], (bytes, bytearray)):
            chunks.append(bytes(item[1]))
    return b"\r\n".join(chunks)


def _extract_internaldate_bytes(fdata: object) -> Optional[bytes]:
    if not isinstance(fdata, (list, tuple)):
        return None
    for item in fdata:
        head = item[0] if isinstance(item, tuple) and item else item
        if isinstance(head, (bytes, bytearray)) and b"INTERNALDATE" in bytes(head).upper():
            return bytes(head)
    return None


def _imap_source_label(host: str) -> str:
    hl = (host or "").lower()
    if "gmail" in hl:
        return "Gmail"
    if "mail.me.com" in hl or "icloud" in hl:
        return "iCloud"
    if "yahoo" in hl:
        return "Yahoo"
    return "Correo"


def test_imap_connection(
    host: str,
    email_addr: str,
    password: str,
    port: int = 993,
    provider: str = "",
) -> tuple[bool, str]:
    """Prueba la conexión IMAP SSL sin marcar ni descargar correos."""
    h = (host or "").strip()
    u = (email_addr or "").strip()
    p = (password or "").strip()
    ok_prov, prov_err = is_imap_provider_available(provider, h)
    if not ok_prov:
        return False, prov_err
    if not h or not u or not p:
        return False, "Completa servidor IMAP, correo y contraseña de aplicación."
    ctx = ssl.create_default_context()
    conn = None
    try:
        conn = imaplib.IMAP4_SSL(h, int(port or 993), ssl_context=ctx, timeout=8)
        conn.login(u, p)
        typ, data = conn.select("INBOX", readonly=True)
        if typ != "OK":
            return False, "Autenticado, pero no se pudo abrir INBOX."
        count = data[0].decode("ascii", errors="ignore") if data and data[0] else "?"
        caps = {
            (c.decode("ascii", "ignore") if isinstance(c, bytes) else str(c)).upper()
            for c in getattr(conn, "capabilities", ())
        }
        idle_tag = "IDLE activo" if "IDLE" in caps else "sin IDLE"
        return True, f"Conexión OK ({h} • {count} mensajes • {idle_tag})"
    except imaplib.IMAP4.error as exc:
        return False, f"Credenciales o IMAP rechazados: {_sanitize_imap_error(exc, p)}"
    except Exception as exc:
        return False, f"Error de red IMAP: {_sanitize_imap_error(exc, p)}"
    finally:
        if conn is not None:
            try:
                conn.logout()
            except Exception:
                pass


class _PeekableSockFile:
    """Reemplaza conn.file con buffer explícito sin lock bloqueante para IDLE + FETCH."""

    def __init__(self, sock) -> None:
        self._sock = sock
        self._buf = bytearray()

    def has_pending(self) -> bool:
        if self._buf:
            return True
        pending_fn = getattr(self._sock, "pending", None)
        if callable(pending_fn):
            try:
                return int(pending_fn()) > 0
            except Exception:
                return False
        return False

    def _fill(self, min_bytes: int = 1) -> bool:
        while len(self._buf) < min_bytes:
            chunk = self._sock.recv(8192)
            if not chunk:
                return False
            self._buf.extend(chunk)
        return True

    def readline(self, limit: int = -1) -> bytes:
        while True:
            nl = self._buf.find(b"\n")
            if nl >= 0:
                end = nl + 1 if limit < 0 else min(nl + 1, limit)
                out = bytes(self._buf[:end])
                del self._buf[:end]
                return out
            if limit >= 0 and len(self._buf) >= limit:
                out = bytes(self._buf[:limit])
                del self._buf[:limit]
                return out
            chunk = self._sock.recv(4096)
            if not chunk:
                out = bytes(self._buf)
                self._buf.clear()
                return out
            self._buf.extend(chunk)

    def read(self, size: int = -1) -> bytes:
        if size == 0:
            return b""
        if size < 0:
            while True:
                chunk = self._sock.recv(8192)
                if not chunk:
                    break
                self._buf.extend(chunk)
            out = bytes(self._buf)
            self._buf.clear()
            return out
        while len(self._buf) < size:
            chunk = self._sock.recv(max(4096, size - len(self._buf)))
            if not chunk:
                break
            self._buf.extend(chunk)
        take = min(size, len(self._buf))
        out = bytes(self._buf[:take])
        del self._buf[:take]
        return out

    def close(self) -> None:
        self._buf.clear()


class ImapOtpWatcher(QObject):
    """Cliente IMAP IDLE (RFC 2177) persistente en un hilo único; 0 conexiones sin cuenta."""

    otp_email_arrived = Signal(str, str, str)  # source_label, subject, body
    status_changed = Signal(str, bool)  # status_text, is_connected

    _IDLE_RENEW_SEC = 22 * 60  # < 29 min límite RFC 2177
    _IDLE_BROWSER_SEC = 4.0
    _IDLE_LOGIN_SEC = 1.5
    _FALLBACK_WAIT_SEC = 10.0
    _BACKOFF_STEPS = (2, 5, 15, 30, 60)
    _MAX_EMAIL_AGE_SEC = 600.0
    _MAX_BODY_BYTES = 131072

    def __init__(self, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self._lock = threading.RLock()
        self._wake_event = threading.Event()
        self._wake_r: Optional[socket.socket] = None
        self._wake_w: Optional[socket.socket] = None
        try:
            r_sock, w_sock = socket.socketpair()
            r_sock.setblocking(False)
            w_sock.setblocking(False)
            self._wake_r = r_sock
            self._wake_w = w_sock
        except OSError as exc:
            log.debug("Socketpair de despertar IMAP no disponible: %s", exc)
        self._stop_flag = False
        self._enabled = False
        self._suspended = False
        self._provider = ""
        self._host = ""
        self._port = 993
        self._email = ""
        self._password = ""
        self._config_gen = 0
        self._force_reconnect = False
        self._reset_backoff = False
        self._instant_check_requested = False
        self._instant_followup_deadlines: list[float] = []
        self._last_instant_trigger_mono = 0.0
        self._last_uid = 0
        self._uid_validity = ""
        self._seen_uids: list[int] = []
        self._thread: Optional[threading.Thread] = None
        self._worker_active = False
        self._active_conn: Optional[imaplib.IMAP4_SSL] = None
        self._connected = False
        self._status_text = "Sin cuenta configurada"

    def _signal_wake(self) -> None:
        self._wake_event.set()
        ws = self._wake_w
        if ws is not None:
            try:
                ws.send(b"\x01")
            except (BlockingIOError, OSError):
                pass

    def _drain_wake_sock(self) -> None:
        rs = self._wake_r
        if rs is None:
            return
        while True:
            try:
                chunk = rs.recv(256)
                if not chunk:
                    break
            except (BlockingIOError, OSError):
                break

    def _close_wake_socks(self) -> None:
        for attr in ("_wake_r", "_wake_w"):
            s = getattr(self, attr, None)
            setattr(self, attr, None)
            if s is not None:
                try:
                    s.close()
                except OSError:
                    pass

    def trigger_instant_check(self, reason: str = "") -> bool:
        """Despierta IDLE en <1ms para consultar correo nuevo de inmediato."""
        with self._lock:
            if not self._is_ready_locked():
                return False
            now_m = time.monotonic()
            if (now_m - self._last_instant_trigger_mono) < 0.35:
                return True
            self._last_instant_trigger_mono = now_m
            self._instant_check_requested = True
            self._instant_followup_deadlines = [now_m + 0.45, now_m + 1.1, now_m + 2.2]
            log.debug("Consulta instantánea IMAP solicitada (%s)", reason or "manual")
            self._signal_wake()
            return True

    @classmethod
    def _compute_idle_window_sec(cls) -> float:
        try:
            is_login, hwnd = is_browser_or_login_foreground()
            if not hwnd:
                return float(cls._IDLE_RENEW_SEC)
            if is_login:
                title_buf = ctypes.create_unicode_buffer(256)
                _user32.GetWindowTextW(hwnd, title_buf, 256)
                tl = title_buf.value.lower()
                if any(h in tl for h in _LOGIN_TITLE_HINTS):
                    return cls._IDLE_LOGIN_SEC
                return cls._IDLE_BROWSER_SEC
        except Exception as exc:
            log.debug("Error calculando ventana adaptativa IMAP: %s", exc)
        return float(cls._IDLE_RENEW_SEC)

    @property
    def is_running(self) -> bool:
        return bool(self._worker_active or (self._thread is not None and self._thread.is_alive()))

    @property
    def is_connected(self) -> bool:
        return self._connected

    @property
    def status_text(self) -> str:
        return self._status_text

    def _set_status(self, text: str, connected: bool) -> None:
        clean = str(text or "").strip()
        conn_b = bool(connected)
        if clean != self._status_text or conn_b != self._connected:
            self._status_text = clean
            self._connected = conn_b
            try:
                self.status_changed.emit(clean, conn_b)
            except RuntimeError:
                pass

    def _is_ready_locked(self) -> bool:
        return bool(
            not self._stop_flag
            and self._enabled
            and not self._suspended
            and self._host
            and self._email
            and self._password
        )

    def _ensure_worker_locked(self) -> None:
        if not self._is_ready_locked():
            return
        if not self._worker_active:
            self._worker_active = True
            self._thread = threading.Thread(
                target=self._worker_loop,
                name="AilandImapIdle",
                daemon=True,
            )
            self._thread.start()

    def _abort_conn_socket(self, conn: Optional[imaplib.IMAP4_SSL]) -> None:
        """Despierta un recv/select bloqueante sin tocar BufferedReader desde otro hilo."""
        if conn is None:
            return
        raw_sock = getattr(conn, "sock", None)
        if raw_sock is not None:
            try:
                raw_sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

    def _close_conn_quiet(self, conn: Optional[imaplib.IMAP4_SSL], send_logout: bool = False) -> None:
        if conn is None:
            return
        if send_logout:
            try:
                conn.logout()
            except Exception:
                pass
        self._abort_conn_socket(conn)
        for attr in ("file", "sock"):
            obj = getattr(conn, attr, None)
            if obj is not None:
                try:
                    obj.close()
                except Exception:
                    pass
        try:
            conn.shutdown()
        except Exception:
            pass

    def configure(
        self,
        enabled: bool,
        host: str,
        email_addr: str,
        password: str,
        port: int = 993,
        provider: str = "",
    ) -> None:
        ok_prov, prov_err = is_imap_provider_available(provider, host)
        with self._lock:
            self._config_gen += 1
            self._last_uid = 0
            self._uid_validity = ""
            self._seen_uids.clear()
            self._force_reconnect = True
            self._reset_backoff = True

            if not ok_prov:
                self._enabled = False
                self._provider = (provider or "").strip().lower()
                self._host = ""
                self._email = ""
                self._password = ""
                self._stop_flag = False
                self._signal_wake()
                self._abort_conn_socket(self._active_conn)
                self._set_status(prov_err, False)
                return

            self._enabled = bool(enabled)
            self._provider = (provider or "").strip().lower()
            self._host = (host or "").strip()
            self._email = (email_addr or "").strip()
            self._password = (password or "").strip() if self._enabled else ""
            self._port = max(1, int(port or 993))
            self._stop_flag = False
            self._signal_wake()

            if self._is_ready_locked():
                self._abort_conn_socket(self._active_conn)
                self._set_status(f"Conectando a {self._host}...", False)
                self._ensure_worker_locked()
            else:
                self._abort_conn_socket(self._active_conn)
                if self._enabled and self._suspended:
                    self._set_status("Pausado (Modo Juego)", False)
                elif self._enabled:
                    self._set_status("Completa correo y contraseña de aplicación", False)
                else:
                    self._set_status("Sin cuenta configurada", False)

    def set_suspended(self, suspended: bool) -> None:
        with self._lock:
            sus = bool(suspended)
            if sus == self._suspended:
                return
            self._suspended = sus
            self._signal_wake()
            if sus:
                self._abort_conn_socket(self._active_conn)
                if self._enabled and self._host:
                    self._set_status("Pausado (Modo Juego)", False)
            elif self._is_ready_locked():
                self._reset_backoff = True
                self._set_status(f"Reconectando a {self._host}...", False)
                self._ensure_worker_locked()

    def notify_system_resume(self) -> None:
        """Fuerza reconexión inmediata tras suspensión de Windows o cambio de red."""
        with self._lock:
            if not self._is_ready_locked():
                return
            self._force_reconnect = True
            self._reset_backoff = True
            self._signal_wake()
            self._abort_conn_socket(self._active_conn)
            self._ensure_worker_locked()

    def stop(self) -> None:
        with self._lock:
            self._stop_flag = True
            self._enabled = False
            self._instant_check_requested = False
            self._instant_followup_deadlines.clear()
            if self._password:
                self._password = ""
            self._signal_wake()
            conn = self._active_conn
            th = self._thread
        self._abort_conn_socket(conn)
        if th is not None and th.is_alive() and th is not threading.current_thread():
            th.join(timeout=0.8)
        self._close_wake_socks()
        self._set_status("Desconectado", False)

    def _connect_and_login(self, host: str, port: int, user: str, pwd: str) -> imaplib.IMAP4_SSL:
        ctx = ssl.create_default_context()
        conn = imaplib.IMAP4_SSL(host, port, ssl_context=ctx, timeout=15)
        try:
            raw_sock = getattr(conn, "sock", None)
            if raw_sock is not None:
                try:
                    raw_sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
                except OSError:
                    pass
                old_file = getattr(conn, "file", None)
                if old_file is not None:
                    try:
                        old_file.close()
                    except Exception:
                        pass
                conn.file = _PeekableSockFile(raw_sock)
            conn.login(user, pwd)
            typ, _ = conn.select("INBOX", readonly=True)
            if typ != "OK":
                raise imaplib.IMAP4.error("No se pudo abrir INBOX en modo solo lectura")
            return conn
        except Exception:
            self._close_conn_quiet(conn, send_logout=False)
            raise

    def _read_uidvalidity_and_uidnext(self, conn: imaplib.IMAP4_SSL) -> tuple[str, int]:
        uidv = ""
        uidnext = 0
        try:
            _t, vdata = conn.response("UIDVALIDITY")
            if vdata and vdata[0]:
                uidv = vdata[0].decode("ascii", errors="ignore").strip()
        except Exception:
            pass
        try:
            _t, ndata = conn.response("UIDNEXT")
            if ndata and ndata[0]:
                uidnext = int(ndata[0].decode("ascii", errors="ignore").strip())
        except Exception:
            pass
        return uidv, uidnext

    def _mark_uid_seen(self, uid_int: int) -> bool:
        if uid_int in self._seen_uids:
            return False
        self._seen_uids.append(uid_int)
        if len(self._seen_uids) > 64:
            self._seen_uids.pop(0)
        return True

    def _sync_mailbox_baseline(self, conn: imaplib.IMAP4_SSL, host: str) -> None:
        uidv, uidnext = self._read_uidvalidity_and_uidnext(conn)
        if uidv and uidv != self._uid_validity:
            self._uid_validity = uidv
            self._last_uid = 0
            self._seen_uids.clear()

        if self._last_uid == 0:
            if uidnext > 1:
                max_uid = uidnext - 1
            else:
                typ, data = conn.uid("SEARCH", None, "ALL")
                max_uid = 0
                if typ == "OK" and data and data[0]:
                    nums = [int(x) for x in data[0].split() if x.isdigit()]
                    if nums:
                        max_uid = max(nums)
            # Revisar solo los últimos 2 mensajes por si llegó un OTP segundos antes de conectar
            self._last_uid = max(0, max_uid - 2)
        self._fetch_new_uids(conn, host)

    def _fetch_new_uids(self, conn: imaplib.IMAP4_SSL, host: str) -> int:
        start_uid = max(1, self._last_uid + 1)
        typ, data = conn.uid("SEARCH", None, f"UID {start_uid}:*")
        if typ != "OK" or not data or not data[0]:
            return 0
        uids = sorted(
            int(tok)
            for tok in data[0].split()
            if tok.isdigit() and int(tok) > self._last_uid
        )
        if not uids:
            return 0
        self._last_uid = max(self._last_uid, uids[-1])
        processed = 0
        for uid_int in uids[-5:]:
            if not self._mark_uid_seen(uid_int):
                continue
            self._process_single_uid(conn, uid_int, host)
            processed += 1
        return processed

    def _process_single_uid(self, conn: imaplib.IMAP4_SSL, uid_int: int, host: str) -> None:
        uid_s = str(uid_int)
        ftyp, hdata = conn.uid(
            "FETCH",
            uid_s,
            "(INTERNALDATE BODY.PEEK[HEADER.FIELDS (SUBJECT FROM DATE CONTENT-TYPE CONTENT-TRANSFER-ENCODING MIME-VERSION)])",
        )
        if ftyp != "OK" or not hdata:
            return
        hdr_bytes = _extract_fetch_payload(hdata)
        if not hdr_bytes:
            return
        hdr_msg = email.message_from_bytes(hdr_bytes)
        age_sec = _parse_imap_message_age_seconds(
            _extract_internaldate_bytes(hdata),
            hdr_msg.get("Date", ""),
        )
        if age_sec is not None and age_sec > self._MAX_EMAIL_AGE_SEC:
            return

        subject = _decode_mime_header(hdr_msg.get("Subject", ""))
        label = _imap_source_label(host)
        if extract_otp_code(subject, ""):
            self.otp_email_arrived.emit(label, subject, "")
            return

        body = ""
        btyp, bdata = conn.uid(
            "FETCH",
            uid_s,
            f"(BODY.PEEK[TEXT]<0.{self._MAX_BODY_BYTES}>)",
        )
        if btyp == "OK" and bdata:
            text_bytes = _extract_fetch_payload(bdata)
            if text_bytes:
                full_partial = hdr_bytes.rstrip(b"\r\n") + b"\r\n\r\n" + text_bytes
                body = _extract_email_body(email.message_from_bytes(full_partial))

        if extract_otp_code(subject, body):
            self.otp_email_arrived.emit(label, subject, body)

    def _idle_step(self, conn: imaplib.IMAP4_SSL, gen: int) -> str:
        caps = {
            (c.decode("ascii", "ignore") if isinstance(c, bytes) else str(c)).upper()
            for c in getattr(conn, "capabilities", ())
        }
        raw_sock = getattr(conn, "sock", None)
        if "IDLE" not in caps or raw_sock is None or not hasattr(conn, "_new_tag"):
            deadline = time.monotonic() + min(self._FALLBACK_WAIT_SEC, self._compute_idle_window_sec())
            while time.monotonic() < deadline:
                with self._lock:
                    if (
                        self._stop_flag
                        or not self._enabled
                        or self._suspended
                        or self._force_reconnect
                        or self._config_gen != gen
                    ):
                        return "wake"
                    if self._instant_check_requested:
                        self._instant_check_requested = False
                        self._drain_wake_sock()
                        return "instant"
                self._wake_event.wait(timeout=0.25)
                self._wake_event.clear()
                self._drain_wake_sock()
            conn.noop()
            return "pulse"

        # Revisar antes de entrar en IDLE si ya llegó una solicitud instantánea
        with self._lock:
            if self._instant_check_requested:
                self._instant_check_requested = False
                self._drain_wake_sock()
                return "instant"

        tag = conn._new_tag()
        conn.send(tag + b" IDLE\r\n")

        def _has_stream_data() -> bool:
            fobj = getattr(conn, "file", None)
            has_pend = getattr(fobj, "has_pending", None)
            if callable(has_pend) and has_pend():
                return True
            return getattr(raw_sock, "pending", lambda: 0)() > 0

        # Esperar confirmación '+' del servidor antes de entrar en espera pasiva
        ack_deadline = time.monotonic() + 8.0
        got_ack = False
        while time.monotonic() < ack_deadline:
            if not _has_stream_data():
                readable, _, _ = select.select([raw_sock], [], [], 0.5)
                if not readable:
                    with self._lock:
                        if (
                            self._stop_flag
                            or not self._enabled
                            or self._suspended
                            or self._force_reconnect
                            or self._config_gen != gen
                        ):
                            try:
                                conn.send(b"DONE\r\n")
                            except Exception:
                                pass
                            return "wake"
                    continue
            line = conn.readline()
            if not line:
                raise EOFError("Conexión IMAP cerrada durante IDLE")
            if line.startswith(b"+"):
                got_ack = True
                break
            if line.startswith(tag):
                raise imaplib.IMAP4.error("El servidor rechazó IDLE")
        if not got_ack:
            raise TimeoutError("Timeout esperando confirmación IDLE del servidor")

        now_m = time.monotonic()
        with self._lock:
            next_followup = None
            while self._instant_followup_deadlines and self._instant_followup_deadlines[0] <= now_m:
                self._instant_followup_deadlines.pop(0)
            if self._instant_followup_deadlines:
                next_followup = self._instant_followup_deadlines[0]
        idle_deadline = now_m + self._compute_idle_window_sec()
        if next_followup is not None:
            idle_deadline = min(idle_deadline, next_followup)
        last_adaptive_eval = now_m

        reason = "pulse"
        while True:
            now_m = time.monotonic()
            with self._lock:
                if (
                    self._stop_flag
                    or not self._enabled
                    or self._suspended
                    or self._force_reconnect
                    or self._config_gen != gen
                ):
                    reason = "wake"
                    break
                if self._instant_check_requested:
                    self._instant_check_requested = False
                    self._drain_wake_sock()
                    reason = "instant"
                    break
            if now_m >= idle_deadline:
                reason = "pulse"
                break
            # Re-evaluar ventana adaptativa cada ~0.75s para acelerar si el usuario abre Chrome/login
            if (now_m - last_adaptive_eval) >= 0.75:
                last_adaptive_eval = now_m
                adaptive_dl = now_m + self._compute_idle_window_sec()
                idle_deadline = min(idle_deadline, adaptive_dl)
                if now_m >= idle_deadline:
                    reason = "pulse"
                    break
            if not _has_stream_data():
                wait_t = min(1.0, max(0.05, idle_deadline - now_m))
                wake_r = self._wake_r
                rlist = [raw_sock, wake_r] if wake_r is not None else [raw_sock]
                try:
                    readable, _, _ = select.select(rlist, [], [], wait_t)
                except (OSError, ValueError):
                    readable = []
                if not readable:
                    continue
                if wake_r is not None and wake_r in readable:
                    self._drain_wake_sock()
                    with self._lock:
                        if self._instant_check_requested:
                            self._instant_check_requested = False
                            reason = "instant"
                            break
                        if (
                            self._stop_flag
                            or not self._enabled
                            or self._suspended
                            or self._force_reconnect
                            or self._config_gen != gen
                        ):
                            reason = "wake"
                            break
                    if raw_sock not in readable:
                        continue
            line = conn.readline()
            if not line:
                raise EOFError("Conexión IMAP cerrada en IDLE")
            up = line.upper()
            if up.startswith(b"* BYE"):
                raise EOFError("Servidor cerró sesión IMAP (BYE)")
            if up.startswith(b"* ") and (b" EXISTS" in up or b" RECENT" in up or b" FETCH" in up):
                reason = "activity"
                break

        conn.send(b"DONE\r\n")
        done_deadline = time.monotonic() + 8.0
        got_done = False
        while time.monotonic() < done_deadline:
            if not _has_stream_data():
                readable, _, _ = select.select([raw_sock], [], [], 0.5)
                if not readable:
                    continue
            line = conn.readline()
            if not line:
                raise EOFError("Conexión IMAP cerrada tras DONE")
            if line.startswith(tag):
                got_done = True
                break
        if not got_done:
            raise TimeoutError("Timeout esperando cierre de IDLE (DONE)")
        return reason

    def _worker_loop(self) -> None:
        backoff_idx = 0
        try:
            while True:
                with self._lock:
                    if not self._is_ready_locked():
                        self._active_conn = None
                        self._worker_active = False
                        self._thread = None
                        return
                    gen = self._config_gen
                    host = self._host
                    port = self._port
                    user = self._email
                    pwd = self._password
                    self._force_reconnect = False
                    if self._reset_backoff:
                        backoff_idx = 0
                        self._reset_backoff = False
                    self._wake_event.clear()
                    self._drain_wake_sock()

                conn: Optional[imaplib.IMAP4_SSL] = None
                auth_failed = False
                try:
                    conn = self._connect_and_login(host, port, user, pwd)
                    with self._lock:
                        if self._stop_flag or not self._enabled or self._suspended or self._config_gen != gen:
                            self._close_conn_quiet(conn, send_logout=True)
                            continue
                        self._active_conn = conn
                    backoff_idx = 0
                    self._set_status(f"Conectado (IDLE) • {host}", True)
                    self._sync_mailbox_baseline(conn, host)

                    while True:
                        with self._lock:
                            if (
                                self._stop_flag
                                or not self._enabled
                                or self._suspended
                                or self._force_reconnect
                                or self._config_gen != gen
                            ):
                                break
                        outcome = self._idle_step(conn, gen)
                        if outcome == "wake":
                            break
                        found = self._fetch_new_uids(conn, host)
                        if found > 0:
                            with self._lock:
                                self._instant_followup_deadlines.clear()
                        elif outcome == "pulse":
                            now_p = time.monotonic()
                            with self._lock:
                                while self._instant_followup_deadlines and self._instant_followup_deadlines[0] <= now_p:
                                    self._instant_followup_deadlines.pop(0)
                except imaplib.IMAP4.error as exc:
                    safe_err = _sanitize_imap_error(exc, pwd)
                    log.info("IMAP OTP error: %s", safe_err)
                    auth_failed = "AUTH" in safe_err.upper() or "LOGIN" in safe_err.upper() or "CRED" in safe_err.upper()
                    self._set_status(
                        "Credenciales rechazadas en IMAP" if auth_failed else f"Error IMAP: {safe_err[:80]}",
                        False,
                    )
                except Exception as exc:
                    safe_err = _sanitize_imap_error(exc, pwd)
                    log.debug("IMAP OTP reconectando: %s", safe_err)
                    with self._lock:
                        if self._is_ready_locked():
                            self._set_status("Reconectando IMAP...", False)
                finally:
                    with self._lock:
                        if self._active_conn is conn:
                            self._active_conn = None
                    self._close_conn_quiet(conn, send_logout=False)

                with self._lock:
                    if not self._is_ready_locked():
                        self._worker_active = False
                        self._thread = None
                        return
                    if self._force_reconnect or self._config_gen != gen:
                        continue

                wait_s = 60 if auth_failed else self._BACKOFF_STEPS[min(backoff_idx, len(self._BACKOFF_STEPS) - 1)]
                backoff_idx = min(backoff_idx + 1, len(self._BACKOFF_STEPS) - 1)
                self._wake_event.wait(timeout=wait_s)
                self._wake_event.clear()
        finally:
            with self._lock:
                self._worker_active = False
                self._thread = None
