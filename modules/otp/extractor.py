"""Extracción y diagnóstico puro de códigos OTP (2FA) sin Win32, red ni Qt."""

from __future__ import annotations

import re
from typing import Optional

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
_CURRENCY_BEFORE_RE = re.compile(
    r"(?:[$€£¥]\s*|(?:MXN|USD|EUR|GBP|CAD|ARS|COP|CLP|PEN|BRL)\s*)$",
    re.IGNORECASE,
)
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
