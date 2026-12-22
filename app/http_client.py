"""Cliente HTTP ligero basado en urllib.request (ahorra ~18 MB frente a requests)."""

from __future__ import annotations

import http.client
import json
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Callable, Iterator, Optional

DEFAULT_MAX_ERROR_BYTES = 64 * 1024
DEFAULT_MAX_REDIRECTS = 5
DEFAULT_SSE_MAX_LINE_BYTES = 512 * 1024
DEFAULT_SSE_MAX_TOTAL_BYTES = 10 * 1024 * 1024
_READ_CHUNK_BYTES = 64 * 1024
_ALLOWED_SCHEMES = frozenset({"http", "https"})
_SENSITIVE_REDIRECT_HEADERS = frozenset({"authorization", "x-goog-api-key", "cookie"})
_ORIG_URLOPEN = urllib.request.urlopen


class HttpClientError(Exception):
    """Error de petición HTTP con código de estado y cuerpo resumido."""

    def __init__(self, status_code: int, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.message = message


def _build_url(url: str, params: Optional[dict[str, Any]] = None) -> str:
    if not params:
        return url
    query = urllib.parse.urlencode(params)
    sep = "&" if "?" in url else "?"
    return f"{url}{sep}{query}"


def _origin_of(url: str) -> tuple[str, str, int]:
    parsed = urllib.parse.urlparse(url)
    scheme = (parsed.scheme or "").lower()
    host = (parsed.hostname or "").lower().rstrip(".")
    try:
        port = parsed.port
    except ValueError:
        port = None
    if port is None:
        port = 443 if scheme == "https" else 80
    return scheme, host, int(port)


def _validate_http_url(
    url: str,
    url_validator: Optional[Callable[[str], bool]] = None,
) -> str:
    clean = (url or "").strip()
    try:
        parsed = urllib.parse.urlparse(clean)
    except Exception as exc:
        raise HttpClientError(0, f"URL inválida: {exc}") from exc
    if (parsed.scheme or "").lower() not in _ALLOWED_SCHEMES or not parsed.hostname:
        raise HttpClientError(0, f"Esquema o host de URL no permitido: {clean[:80]}")
    if url_validator is not None and not url_validator(clean):
        raise HttpClientError(0, f"URL bloqueada por política de destino: {clean[:80]}")
    return clean


class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Valida esquema/destino en cada salto, limita redirecciones y limpia cabeceras sensibles cross-origin."""

    def __init__(
        self,
        url_validator: Optional[Callable[[str], bool]] = None,
        max_redirects: int = DEFAULT_MAX_REDIRECTS,
    ) -> None:
        super().__init__()
        self._url_validator = url_validator
        self._max_redirects = max(0, int(max_redirects))

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        hops = int(getattr(req, "_ailand_redirect_count", 0))
        if hops >= self._max_redirects:
            raise urllib.error.URLError(f"Demasiadas redirecciones HTTP (>{self._max_redirects})")
        abs_url = urllib.parse.urljoin(req.full_url, newurl)
        _validate_http_url(abs_url, url_validator=self._url_validator)
        new_req = super().redirect_request(req, fp, code, msg, headers, abs_url)
        if new_req is None:
            return None
        new_req._ailand_redirect_count = hops + 1
        if _origin_of(req.full_url) != _origin_of(abs_url):
            for hdr_dict in (new_req.headers, new_req.unredirected_hdrs):
                for key in list(hdr_dict.keys()):
                    if key.lower() in _SENSITIVE_REDIRECT_HEADERS:
                        hdr_dict.pop(key, None)
        return new_req


def _open_request(
    req: urllib.request.Request,
    timeout: float,
    *,
    url_validator: Optional[Callable[[str], bool]] = None,
    max_redirects: int = DEFAULT_MAX_REDIRECTS,
):
    # Respeta monkey-patch directo de urllib.request.urlopen usado por pruebas unitarias.
    if urllib.request.urlopen is not _ORIG_URLOPEN:
        resp = urllib.request.urlopen(req, timeout=timeout)
        get_url = getattr(resp, "geturl", None)
        final_url = str((get_url() if callable(get_url) else None) or req.full_url)
        try:
            _validate_http_url(final_url, url_validator=url_validator)
        except Exception:
            close_fn = getattr(resp, "close", None)
            if callable(close_fn):
                close_fn()
            raise
        return resp
    opener = urllib.request.build_opener(
        _SafeRedirectHandler(url_validator=url_validator, max_redirects=max_redirects)
    )
    return opener.open(req, timeout=timeout)


def _parse_content_length(headers: Any) -> Optional[int]:
    if headers is None:
        return None
    raw = headers.get("Content-Length") if hasattr(headers, "get") else None
    if raw is None or str(raw).strip() == "":
        return None
    try:
        val = int(str(raw).strip())
        return val if val >= 0 else None
    except (TypeError, ValueError):
        return None


def _read_bounded(resp: Any, max_bytes: int) -> bytes:
    limit = max(1, int(max_bytes))
    content_len = _parse_content_length(getattr(resp, "headers", None))
    if content_len is not None and content_len > limit:
        raise HttpClientError(0, f"Respuesta HTTP excede límite de {limit} bytes")

    buf = bytearray()
    while True:
        remaining = (limit + 1) - len(buf)
        if remaining <= 0:
            raise HttpClientError(0, f"Respuesta HTTP excede límite de {limit} bytes")
        chunk = resp.read(min(_READ_CHUNK_BYTES, remaining))
        if not chunk:
            break
        buf.extend(chunk)
        if len(buf) > limit:
            raise HttpClientError(0, f"Respuesta HTTP excede límite de {limit} bytes")
    return bytes(buf)


def _read_error_body(
    exc: urllib.error.HTTPError,
    max_bytes: int = DEFAULT_MAX_ERROR_BYTES,
) -> str:
    limit = max(1, int(max_bytes))
    try:
        raw = exc.read(limit) or b""
        return raw.decode("utf-8", errors="replace")
    except Exception:
        return ""
    finally:
        try:
            exc.close()
        except Exception:
            pass


def _decode_json_body(status: int, raw: bytes) -> Any:
    try:
        return json.loads(raw.decode("utf-8", errors="replace"))
    except json.JSONDecodeError as exc:
        raise HttpClientError(status, f"Respuesta JSON inválida: {exc.msg}") from exc


def http_get_bytes(
    url: str,
    params: Optional[dict[str, Any]] = None,
    headers: Optional[dict[str, str]] = None,
    timeout: float = 10.0,
    max_bytes: int = 15 * 1024 * 1024,
    url_validator: Optional[Callable[[str], bool]] = None,
) -> tuple[int, bytes]:
    full_url = _validate_http_url(_build_url(url, params), url_validator=url_validator)
    req = urllib.request.Request(full_url, headers=headers or {}, method="GET")
    try:
        with _open_request(req, timeout=timeout, url_validator=url_validator) as resp:
            return int(resp.status), _read_bounded(resp, max_bytes)
    except HttpClientError:
        raise
    except urllib.error.HTTPError as exc:
        body = _read_error_body(exc)
        raise HttpClientError(int(exc.code), body or str(exc)) from exc
    except urllib.error.URLError as exc:
        raise HttpClientError(0, str(exc.reason)) from exc
    except (TimeoutError, OSError, http.client.HTTPException) as exc:
        raise HttpClientError(0, str(exc)) from exc


def http_get_json(
    url: str,
    params: Optional[dict[str, Any]] = None,
    headers: Optional[dict[str, str]] = None,
    timeout: float = 8.0,
    max_bytes: int = 5 * 1024 * 1024,
) -> tuple[int, Any]:
    status, raw = http_get_bytes(url, params=params, headers=headers, timeout=timeout, max_bytes=max_bytes)
    return status, _decode_json_body(status, raw)


def http_post_json(
    url: str,
    payload: dict[str, Any],
    headers: Optional[dict[str, str]] = None,
    timeout: float = 45.0,
    max_bytes: int = 5 * 1024 * 1024,
) -> tuple[int, Any]:
    safe_url = _validate_http_url(url)
    data = json.dumps(payload).encode("utf-8")
    merged_headers = {"Content-Type": "application/json"}
    if headers:
        merged_headers.update(headers)
    req = urllib.request.Request(safe_url, data=data, headers=merged_headers, method="POST")
    try:
        with _open_request(req, timeout=timeout) as resp:
            status = int(resp.status)
            raw = _read_bounded(resp, max_bytes)
            return status, _decode_json_body(status, raw)
    except HttpClientError:
        raise
    except urllib.error.HTTPError as exc:
        body = _read_error_body(exc)
        raise HttpClientError(int(exc.code), body or str(exc)) from exc
    except urllib.error.URLError as exc:
        raise HttpClientError(0, str(exc.reason)) from exc
    except (TimeoutError, OSError, http.client.HTTPException) as exc:
        raise HttpClientError(0, str(exc)) from exc


def http_post_sse(
    url: str,
    payload: dict[str, Any],
    headers: Optional[dict[str, str]] = None,
    timeout: float = 28.0,
    max_line_bytes: int = DEFAULT_SSE_MAX_LINE_BYTES,
    max_total_bytes: int = DEFAULT_SSE_MAX_TOTAL_BYTES,
    should_stop: Optional[Callable[[], bool]] = None,
) -> Iterator[dict[str, Any]]:
    """Envía POST esperando Server-Sent Events (text/event-stream) y produce cada objeto JSON."""
    safe_url = _validate_http_url(url)
    line_limit = max(1024, int(max_line_bytes))
    total_limit = max(line_limit, int(max_total_bytes))
    data = json.dumps(payload).encode("utf-8")
    merged_headers = {
        "Content-Type": "application/json",
        "Accept": "text/event-stream",
    }
    if headers:
        merged_headers.update(headers)
    req = urllib.request.Request(safe_url, data=data, headers=merged_headers, method="POST")
    try:
        with _open_request(req, timeout=timeout) as resp:
            resp_headers = getattr(resp, "headers", None)
            ctype = str(resp_headers.get("Content-Type", "")).lower() if resp_headers is not None and hasattr(resp_headers, "get") else ""
            if ctype and "text/html" in ctype:
                raise HttpClientError(int(getattr(resp, "status", 0) or 0), "Respuesta SSE inválida (Content-Type HTML)")
            total_bytes = 0
            while True:
                if should_stop is not None and should_stop():
                    return
                raw_line = resp.readline(line_limit + 1)
                if not raw_line:
                    break
                if len(raw_line) > line_limit and not raw_line.endswith(b"\n"):
                    raise HttpClientError(0, f"Línea SSE excede límite de {line_limit} bytes")
                total_bytes += len(raw_line)
                if total_bytes > total_limit:
                    raise HttpClientError(0, f"Stream SSE excede límite de {total_limit} bytes")
                line = raw_line.decode("utf-8", errors="replace").strip()
                if not line or not line.startswith("data:"):
                    continue
                body = line[5:].strip()
                if not body or body == "[DONE]":
                    continue
                try:
                    obj = json.loads(body)
                except json.JSONDecodeError:
                    continue
                if isinstance(obj, dict):
                    yield obj
    except HttpClientError:
        raise
    except urllib.error.HTTPError as exc:
        body = _read_error_body(exc)
        raise HttpClientError(int(exc.code), body or str(exc)) from exc
    except urllib.error.URLError as exc:
        raise HttpClientError(0, str(exc.reason)) from exc
    except (TimeoutError, OSError, http.client.HTTPException) as exc:
        raise HttpClientError(0, str(exc)) from exc
