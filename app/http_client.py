"""Cliente HTTP ligero basado en urllib.request (ahorra ~18 MB frente a requests)."""

from __future__ import annotations

import http.client
import json
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Iterator, Optional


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


def http_get_bytes(
    url: str,
    params: Optional[dict[str, Any]] = None,
    headers: Optional[dict[str, str]] = None,
    timeout: float = 10.0,
) -> tuple[int, bytes]:
    full_url = _build_url(url, params)
    req = urllib.request.Request(full_url, headers=headers or {}, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return int(resp.status), resp.read()
    except urllib.error.HTTPError as exc:
        body = ""
        try:
            body = exc.read().decode("utf-8", errors="replace")
        except Exception:
            pass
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
) -> Iterator[dict[str, Any]]:
    """Envía POST esperando Server-Sent Events (text/event-stream) y produce cada objeto JSON."""
    data = json.dumps(payload).encode("utf-8")
    merged_headers = {
        "Content-Type": "application/json",
        "Accept": "text/event-stream",
    }
    if headers:
        merged_headers.update(headers)
    req = urllib.request.Request(url, data=data, headers=merged_headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            for raw_line in resp:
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
    except urllib.error.HTTPError as exc:
        body = ""
        try:
            body = exc.read().decode("utf-8", errors="replace")
        except Exception:
            pass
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
) -> tuple[int, Any]:
    status, raw = http_get_bytes(url, params=params, headers=headers, timeout=timeout)
    return status, json.loads(raw.decode("utf-8", errors="replace"))


def http_post_json(
    url: str,
    payload: dict[str, Any],
    headers: Optional[dict[str, str]] = None,
    timeout: float = 45.0,
) -> tuple[int, Any]:
    data = json.dumps(payload).encode("utf-8")
    merged_headers = {"Content-Type": "application/json"}
    if headers:
        merged_headers.update(headers)
    req = urllib.request.Request(url, data=data, headers=merged_headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
            return int(resp.status), json.loads(raw.decode("utf-8", errors="replace"))
    except urllib.error.HTTPError as exc:
        body = ""
        try:
            body = exc.read().decode("utf-8", errors="replace")
        except Exception:
            pass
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
) -> Iterator[dict[str, Any]]:
    """Envía POST esperando Server-Sent Events (text/event-stream) y produce cada objeto JSON."""
    data = json.dumps(payload).encode("utf-8")
    merged_headers = {
        "Content-Type": "application/json",
        "Accept": "text/event-stream",
    }
    if headers:
        merged_headers.update(headers)
    req = urllib.request.Request(url, data=data, headers=merged_headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            for raw_line in resp:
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
    except urllib.error.HTTPError as exc:
        body = ""
        try:
            body = exc.read().decode("utf-8", errors="replace")
        except Exception:
            pass
        raise HttpClientError(int(exc.code), body or str(exc)) from exc
    except urllib.error.URLError as exc:
        raise HttpClientError(0, str(exc.reason)) from exc
    except (TimeoutError, OSError, http.client.HTTPException) as exc:
        raise HttpClientError(0, str(exc)) from exc
