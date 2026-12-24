"""Intercambio y renovación de tokens OAuth2 para Discord Local RPC."""

from __future__ import annotations

import json
import logging
import urllib.error
import urllib.parse
import urllib.request

from app.config import USER_AGENT
from app.http_client import _SafeRedirectHandler, _read_bounded

log = logging.getLogger("ailand.discord")

_DISCORD_TOKEN_URL = "https://discord.com/api/oauth2/token"
_DISCORD_REDIRECT_URI = "http://127.0.0.1"
_DISCORD_SCOPES = ["rpc", "rpc.voice.read", "rpc.voice.write"]
_MAX_OAUTH_RESPONSE_BYTES = 65536
_ORIG_URLOPEN = urllib.request.urlopen


def _is_discord_token_url(url: str) -> bool:
    """Permite exclusivamente el endpoint oficial HTTPS de tokens OAuth2 de Discord."""
    if not url or not isinstance(url, str):
        return False
    try:
        parsed = urllib.parse.urlparse(url.strip())
    except Exception:
        return False
    host = (parsed.hostname or "").lower().rstrip(".")
    return (
        parsed.scheme.lower() == "https"
        and host == "discord.com"
        and parsed.path == "/api/oauth2/token"
    )


def _open_discord_oauth(req: urllib.request.Request, timeout: float = 12.0):
    """Abre petición OAuth bloqueando redirecciones para no filtrar client_secret ni refresh_token."""
    if urllib.request.urlopen is not _ORIG_URLOPEN:
        resp = urllib.request.urlopen(req, timeout=timeout)
        get_url = getattr(resp, "geturl", None)
        final_url = str((get_url() if callable(get_url) else None) or req.full_url)
        if not _is_discord_token_url(final_url):
            close_fn = getattr(resp, "close", None)
            if callable(close_fn):
                close_fn()
            raise RuntimeError("Redirección OAuth de Discord bloqueada por política de seguridad.")
        return resp
    opener = urllib.request.build_opener(
        _SafeRedirectHandler(url_validator=_is_discord_token_url, max_redirects=0)
    )
    return opener.open(req, timeout=timeout)


def _exchange_oauth_token(
    client_id: str,
    client_secret: str,
    *,
    code: str = "",
    refresh_token: str = "",
) -> dict:
    """Intercambia código OAuth o refresh token contra la API oficial de Discord."""
    params = {
        "client_id": client_id,
        "client_secret": client_secret,
    }
    if refresh_token:
        params["grant_type"] = "refresh_token"
        params["refresh_token"] = refresh_token
    else:
        params["grant_type"] = "authorization_code"
        params["code"] = code
        params["redirect_uri"] = _DISCORD_REDIRECT_URI

    body = urllib.parse.urlencode(params).encode("utf-8")
    if not _is_discord_token_url(_DISCORD_TOKEN_URL):
        raise RuntimeError("URL OAuth de Discord no autorizada.")
    req = urllib.request.Request(
        _DISCORD_TOKEN_URL,
        data=body,
        headers={"Content-Type": "application/x-www-form-urlencoded", "User-Agent": USER_AGENT},
        method="POST",
    )
    try:
        with _open_discord_oauth(req, timeout=12.0) as resp:
            raw = _read_bounded(resp, _MAX_OAUTH_RESPONSE_BYTES).decode("utf-8", errors="replace")
            obj = json.loads(raw)
            if not isinstance(obj, dict) or not obj.get("access_token"):
                raise RuntimeError("Respuesta OAuth de Discord inválida.")
            return obj
    except urllib.error.HTTPError as exc:
        err_key = ""
        err_desc = ""
        try:
            body_txt = exc.read(8192).decode("utf-8", errors="replace")
            parsed = json.loads(body_txt)
            if isinstance(parsed, dict):
                err_key = str(parsed.get("error") or "")
                err_desc = str(parsed.get("error_description") or "")
        except Exception:
            pass
        detail = err_desc or err_key or exc.reason or f"HTTP {exc.code}"
        log.warning("Fallo OAuth Discord (HTTP %s): %s", exc.code, detail)
        if err_key == "invalid_grant":
            raise RuntimeError("La autorización de Discord expiró. Vuelve a conectar en Ajustes.")
        if err_key == "invalid_client":
            raise RuntimeError("Client ID o Client Secret de Discord inválidos.")
        raise RuntimeError(f"Error OAuth de Discord (HTTP {exc.code}): {detail}") from exc
