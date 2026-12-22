"""Pruebas unitarias de app.http_client (errores de red, límites, redirecciones y SSE)."""

from __future__ import annotations

import http.client
import io
import sys
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from app import http_client as hc


class _FakeResponse:
    def __init__(self, body: bytes = b"", *, status: int = 200, headers: dict[str, str] | None = None, url: str = "") -> None:
        self.status = status
        self.headers = dict(headers or {})
        self._buf = io.BytesIO(body)
        self._url = url
        self.closed = False

    def geturl(self) -> str:
        return self._url

    def read(self, n: int = -1) -> bytes:
        return self._buf.read(n)

    def readline(self, size: int = -1) -> bytes:
        return self._buf.readline(size)

    def close(self) -> None:
        self.closed = True

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        self.close()
        return False


class _FakeErrFp(io.BytesIO):
    def __init__(self, data: bytes) -> None:
        super().__init__(data)
        self.closed_called = False

    def close(self) -> None:
        self.closed_called = True
        super().close()


class _IncompleteReadResp:
    status = 200
    headers: dict[str, str] = {}

    def read(self, _n: int = -1) -> bytes:
        raise http.client.IncompleteRead(b"abc", 10)

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False


class _MidStreamTimeoutSse:
    status = 200
    headers = {"Content-Type": "text/event-stream"}

    def __init__(self) -> None:
        self._step = 0

    def readline(self, _size: int = -1) -> bytes:
        self._step += 1
        if self._step == 1:
            return b'data: {"ok": 1}\n'
        raise TimeoutError("stream read timed out")

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False


class _MidStreamUrlErrSse(_MidStreamTimeoutSse):
    def readline(self, _size: int = -1) -> bytes:
        self._step += 1
        if self._step == 1:
            return b'data: {"ok": 2}\n'
        raise urllib.error.URLError("connection reset")


class HttpClientUnitTests(unittest.TestCase):
    def test_validate_http_url_rejects_unsafe_and_custom_blocked(self) -> None:
        for bad in ("", "file:///etc/passwd", "ftp://example.com/a", "javascript:alert(1)", "https://"):
            with self.assertRaises(hc.HttpClientError):
                hc._validate_http_url(bad)
        with self.assertRaises(hc.HttpClientError):
            hc._validate_http_url(
                "https://blocked.example/x",
                url_validator=lambda u: "allowed" in u,
            )
        self.assertEqual(
            hc._validate_http_url(
                "https://allowed.example/x",
                url_validator=lambda u: "allowed" in u,
            ),
            "https://allowed.example/x",
        )

    def test_http_error_truncates_and_closes_fp(self) -> None:
        big = b"E" * (hc.DEFAULT_MAX_ERROR_BYTES + 2048)
        fp = _FakeErrFp(big)
        exc = urllib.error.HTTPError("https://example.com/err", 500, "Boom", hdrs={}, fp=fp)
        with mock.patch.object(hc.urllib.request, "urlopen", side_effect=exc):
            with self.assertRaises(hc.HttpClientError) as ctx:
                hc.http_get_bytes("https://example.com/err")
        self.assertEqual(ctx.exception.status_code, 500)
        self.assertLessEqual(len(ctx.exception.message), hc.DEFAULT_MAX_ERROR_BYTES)
        self.assertTrue(fp.closed_called)

    def test_http_error_with_fp_none_handled_cleanly(self) -> None:
        exc = urllib.error.HTTPError("https://example.com/err", 502, "Bad Gateway", hdrs={}, fp=None)
        with mock.patch.object(hc.urllib.request, "urlopen", side_effect=exc):
            with self.assertRaises(hc.HttpClientError) as ctx:
                hc.http_get_json("https://example.com/err")
        self.assertEqual(ctx.exception.status_code, 502)

    def test_network_exceptions_converted_to_http_client_error(self) -> None:
        for side_eff in (TimeoutError("timed out"), urllib.error.URLError("dns fail")):
            with mock.patch.object(hc.urllib.request, "urlopen", side_effect=side_eff):
                with self.assertRaises(hc.HttpClientError) as ctx:
                    hc.http_get_bytes("https://example.com/net")
            self.assertEqual(ctx.exception.status_code, 0)

        with mock.patch.object(hc.urllib.request, "urlopen", return_value=_IncompleteReadResp()):
            with self.assertRaises(hc.HttpClientError) as ctx:
                hc.http_get_bytes("https://example.com/inc")
        self.assertEqual(ctx.exception.status_code, 0)

    def test_content_length_bounds_and_malformed_values(self) -> None:
        # Exceeded Content-Length rejected before reading
        with mock.patch.object(
            hc.urllib.request,
            "urlopen",
            return_value=_FakeResponse(b"", headers={"Content-Length": "2048"}),
        ):
            with self.assertRaises(hc.HttpClientError):
                hc.http_get_bytes("https://example.com/huge", max_bytes=1024)

        # Malformed or negative Content-Length safely ignored when body fits
        for bad_cl in ("abc", "-5"):
            with mock.patch.object(
                hc.urllib.request,
                "urlopen",
                return_value=_FakeResponse(b'{"ok":true}', headers={"Content-Length": bad_cl}),
            ):
                status, data = hc.http_get_json("https://example.com/cl", max_bytes=1024)
            self.assertEqual(status, 200)
            self.assertEqual(data, {"ok": True})

        # Chunked body without Content-Length exceeding max_bytes
        with mock.patch.object(
            hc.urllib.request,
            "urlopen",
            return_value=_FakeResponse(b"Z" * 1025, headers={}),
        ):
            with self.assertRaises(hc.HttpClientError):
                hc.http_get_bytes("https://example.com/chunked", max_bytes=1024)

    def test_invalid_json_raises_http_client_error(self) -> None:
        with mock.patch.object(hc.urllib.request, "urlopen", return_value=_FakeResponse(b"{bad")):
            with self.assertRaises(hc.HttpClientError) as ctx:
                hc.http_post_json("https://example.com/post", {"a": 1})
        self.assertEqual(ctx.exception.status_code, 200)

    def test_redirect_handler_security_and_limits(self) -> None:
        handler = hc._SafeRedirectHandler(max_redirects=2)
        orig = urllib.request.Request(
            "https://origin.example/v1/a",
            headers={
                "Authorization": "Bearer secret",
                "X-Goog-Api-Key": "k-123",
                "Cookie": "sid=xyz",
                "User-Agent": "AilandUnit",
            },
        )

        # Same-origin keeps sensitive headers
        same = handler.redirect_request(orig, None, 302, "Found", {}, "https://origin.example/v1/b")
        same_hdrs = {k.lower() for k in same.headers}
        self.assertIn("authorization", same_hdrs)
        self.assertIn("x-goog-api-key", same_hdrs)
        self.assertIn("cookie", same_hdrs)

        # Cross-origin strips sensitive headers
        cross = handler.redirect_request(same, None, 302, "Found", {}, "https://other.example/dest")
        cross_hdrs = {k.lower() for k in cross.headers}
        self.assertNotIn("authorization", cross_hdrs)
        self.assertNotIn("x-goog-api-key", cross_hdrs)
        self.assertNotIn("cookie", cross_hdrs)
        self.assertIn("user-agent", cross_hdrs)

        # Exceeding max_redirects raises URLError
        with self.assertRaises(urllib.error.URLError):
            handler.redirect_request(cross, None, 302, "Found", {}, "https://other.example/loop")

        # Redirect to non-HTTP scheme rejected
        with self.assertRaises(hc.HttpClientError):
            handler.redirect_request(orig, None, 302, "Found", {}, "file:///C:/Windows/win.ini")

    def test_sse_validation_parsing_and_midstream_errors(self) -> None:
        # Reject text/html
        with mock.patch.object(
            hc.urllib.request,
            "urlopen",
            return_value=_FakeResponse(b"<html>bad</html>\n", headers={"Content-Type": "text/html"}),
        ):
            with self.assertRaises(hc.HttpClientError):
                list(hc.http_post_sse("https://example.com/sse", {}))

        # Parse JSON ignoring comments and [DONE]
        sse_body = (
            b": keep-alive\n"
            b"data: not-json\n"
            b'data: {"n": 1}\n'
            b"data: [DONE]\n"
            b'data: {"n": 2}\n'
        )
        with mock.patch.object(
            hc.urllib.request,
            "urlopen",
            return_value=_FakeResponse(sse_body, headers={"Content-Type": "text/event-stream"}),
        ):
            items = list(hc.http_post_sse("https://example.com/sse", {}))
        self.assertEqual(items, [{"n": 1}, {"n": 2}])

        # Line/total limits and should_stop
        with mock.patch.object(
            hc.urllib.request,
            "urlopen",
            return_value=_FakeResponse(b"data: " + b"A" * 1200 + b"\n", headers={"Content-Type": "text/event-stream"}),
        ):
            with self.assertRaises(hc.HttpClientError):
                list(hc.http_post_sse("https://example.com/sse", {}, max_line_bytes=1024))

        with mock.patch.object(
            hc.urllib.request,
            "urlopen",
            return_value=_FakeResponse(
                b"data: " + b"B" * 600 + b"\ndata: " + b"C" * 600 + b"\n",
                headers={"Content-Type": "text/event-stream"},
            ),
        ):
            with self.assertRaises(hc.HttpClientError):
                list(hc.http_post_sse("https://example.com/sse", {}, max_line_bytes=1024, max_total_bytes=1024))

        with mock.patch.object(
            hc.urllib.request,
            "urlopen",
            return_value=_FakeResponse(b'data: {"n": 1}\n', headers={"Content-Type": "text/event-stream"}),
        ):
            self.assertEqual(list(hc.http_post_sse("https://example.com/sse", {}, should_stop=lambda: True)), [])

        # Mid-stream TimeoutError and URLError
        for resp_cls in (_MidStreamTimeoutSse, _MidStreamUrlErrSse):
            gen = hc.http_post_sse("https://example.com/sse", {})
            with mock.patch.object(hc.urllib.request, "urlopen", return_value=resp_cls()):
                first = next(gen)
                self.assertIn("ok", first)
                with self.assertRaises(hc.HttpClientError) as ctx:
                    next(gen)
            self.assertEqual(ctx.exception.status_code, 0)


if __name__ == "__main__":
    unittest.main()
