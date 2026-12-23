"""HTTP layer: loopback guards, Host/Origin checks, content-type and body
limits, status codes, static sandbox, security headers, SSE over the wire.

A real server runs on an ephemeral port for the whole module.
"""

import http.client
import json
import threading
import unittest
from unittest import mock

from server import llm, storage
from server.main import MAX_BODY, Handler, Server

_srv = None
_port = None


def setUpModule():
    global _srv, _port
    # a clean slate regardless of what earlier modules left behind
    storage.config_store.update(lambda d: d.update(mock=True, lang="en"))
    storage.history_store.set([])
    _srv = Server(("127.0.0.1", 0), Handler)
    _port = _srv.server_address[1]
    threading.Thread(target=_srv.serve_forever, daemon=True).start()


def tearDownModule():
    _srv.shutdown()
    _srv.server_close()


def request(method, path, body=None, headers=None, timeout=15):
    """Raw HTTP request through http.client (no URL normalization)."""
    conn = http.client.HTTPConnection("127.0.0.1", _port, timeout=timeout)
    h = dict(headers or {})
    if body is not None and not isinstance(body, bytes):
        body = json.dumps(body).encode("utf-8")
    if body is not None and "Content-Type" not in h:
        h["Content-Type"] = "application/json"
    conn.request(method, path, body=body, headers=h)
    resp = conn.getresponse()
    data = resp.read()
    conn.close()
    return resp.status, dict(resp.getheaders()), data


class GuardTests(unittest.TestCase):
    def test_localhost_host_ok(self):
        status, _, _ = request(
            "GET", "/api/status", headers={"Host": f"127.0.0.1:{_port}"}
        )
        self.assertEqual(status, 200)

    def test_foreign_host_rejected(self):
        # DNS rebinding: a page points evil.com at 127.0.0.1 — the Host header
        # gives it away
        status, _, body = request(
            "GET", "/api/state", headers={"Host": "evil.example.com"}
        )
        self.assertEqual(status, 403)
        self.assertFalse(json.loads(body)["ok"])

    def test_foreign_origin_rejected(self):
        status, _, _ = request(
            "POST",
            "/api/history/clear",
            body={},
            headers={"Origin": "http://evil.example.com"},
        )
        self.assertEqual(status, 403)

    def test_own_origin_ok(self):
        status, _, _ = request(
            "POST",
            "/api/history/clear",
            body={},
            headers={"Origin": f"http://127.0.0.1:{_port}"},
        )
        self.assertEqual(status, 200)

    def test_missing_origin_ok(self):
        # same-origin browser requests to localhost may omit Origin; the Host
        # check above is the actual guard
        status, _, _ = request("GET", "/api/status")
        self.assertEqual(status, 200)


class ContentTypeTests(unittest.TestCase):
    def test_non_json_post_rejected(self):
        status, _, _ = request(
            "POST",
            "/api/chat",
            body=b"message=hi",
            headers={"Content-Type": "text/plain"},
        )
        self.assertEqual(status, 415)

    def test_early_refusal_closes_connection(self):
        # BE-12: the unread body of a refused POST must not desync the next
        # keep-alive request — the server closes the connection instead.
        import socket

        s = socket.create_connection(("127.0.0.1", _port), timeout=5)
        self.addCleanup(s.close)
        body = b"message=hi"
        s.sendall(
            b"POST /api/chat HTTP/1.1\r\nHost: 127.0.0.1\r\n"
            b"Content-Type: text/plain\r\nContent-Length: "
            + str(len(body)).encode()
            + b"\r\n\r\n"
            + body
        )
        chunks = []
        while True:
            part = s.recv(65536)  # raises socket.timeout if kept alive
            if not part:
                break  # EOF: the server closed, as required
            chunks.append(part)
        data = b"".join(chunks)
        self.assertIn(b"415", data.split(b"\r\n", 1)[0])

    def test_json_with_charset_ok(self):
        status, _, _ = request(
            "POST",
            "/api/history/clear",
            body={},
            headers={"Content-Type": "application/json; charset=utf-8"},
        )
        self.assertEqual(status, 200)

    def test_malformed_json_body_treated_as_empty(self):
        # a broken body must not crash the server: it becomes {} →
        # /api/chat then rejects the empty message with 400
        status, _, body = request(
            "POST",
            "/api/chat",
            body=b"{not json",
            headers={"Content-Type": "application/json"},
        )
        self.assertEqual(status, 400)
        self.assertIn("empty message", json.loads(body)["error"])


class BodyLimitTests(unittest.TestCase):
    def test_oversized_body_rejected(self):
        big = b"x" * (MAX_BODY + 10)
        status, _, body = request("POST", "/api/chat", body=big)
        self.assertEqual(status, 413)
        self.assertIn("too large", json.loads(body)["error"])


class StatusCodeTests(unittest.TestCase):
    def test_unknown_route_404(self):
        status, _, body = request("GET", "/api/nope")
        self.assertEqual(status, 404)
        self.assertFalse(json.loads(body)["ok"])

    def test_value_error_maps_to_400(self):
        status, _, body = request("POST", "/api/regenerate_at", body={"id": "zzz"})
        self.assertEqual(status, 400)

    def test_api_error_code_preserved(self):
        status, _, _ = request(
            "POST", "/api/lorebook/update", body={"id": "missing", "content": "x"}
        )
        self.assertEqual(status, 404)

    def test_llm_error_maps_to_503(self):
        storage.history_store.set([])  # earlier modules/classes left state
        storage.config_store.update(lambda d: d.update(mock=False))
        try:
            with mock.patch.object(llm, "chat", side_effect=llm.LLMError("down")):
                status, _, body = request("POST", "/api/chat", body={"message": "hi"})
        finally:
            storage.config_store.update(lambda d: d.update(mock=True))
        self.assertEqual(status, 503)
        self.assertIn("Model unavailable", json.loads(body)["error"])
        # and the failed turn left no trace
        self.assertEqual(storage.history_store.get(), [])


class StaticTests(unittest.TestCase):
    def test_index_served(self):
        status, headers, body = request("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn("text/html", headers["Content-Type"])
        self.assertIn(b"<html", body.lower())

    def test_assets_served_with_correct_types(self):
        for path, ctype in (
            ("/css/style.css", "text/css"),
            ("/js/main.js", "text/javascript"),
        ):
            status, headers, _ = request("GET", path)
            self.assertEqual(status, 200)
            self.assertIn(ctype, headers["Content-Type"])

    def test_missing_file_404(self):
        status, _, _ = request("GET", "/definitely-missing.js")
        self.assertEqual(status, 404)

    def test_traversal_blocked(self):
        # http.client sends the path verbatim — no normalization on our side
        for path in (
            "/../../server/storage.py",
            "/..%2f..%2fserver%2fstorage.py",
            "/js/../../server/storage.py",
        ):
            status, _, body = request("GET", path)
            self.assertIn(status, (403, 404), f"{path} → {status}")
            self.assertNotIn(b"LOREWICK_DATA_DIR", body)  # no source leaked


class SecurityHeaderTests(unittest.TestCase):
    def test_headers_on_api_and_static(self):
        for path in ("/api/status", "/"):
            _, headers, _ = request("GET", path)
            self.assertEqual(headers.get("X-Content-Type-Options"), "nosniff")
            self.assertEqual(headers.get("X-Frame-Options"), "DENY")
            self.assertEqual(headers.get("Referrer-Policy"), "no-referrer")
        # caching policy differs by design (P2-02): API answers must never
        # be stored, static assets may be stored but must revalidate
        _, api_headers, _ = request("GET", "/api/status")
        self.assertEqual(api_headers.get("Cache-Control"), "no-store")
        _, static_headers, _ = request("GET", "/")
        self.assertEqual(static_headers.get("Cache-Control"), "no-cache")

    def test_csp_and_permissions_policy_on_every_response(self):
        # P1-10: CSP is the second line of defence after the escape-first
        # markdown renderer; Permissions-Policy switches off the device APIs
        # the app never uses
        for path in ("/api/status", "/", "/js/main.js"):
            _, headers, _ = request("GET", path)
            csp = headers.get("Content-Security-Policy", "")
            self.assertIn("default-src 'self'", csp, path)
            self.assertIn("script-src 'self'", csp, path)
            self.assertIn("object-src 'none'", csp, path)
            self.assertEqual(
                headers.get("Permissions-Policy"),
                "camera=(), microphone=(self), geolocation=()",
                path,
            )

    def test_no_cors_preflight(self):
        # the server never answers OPTIONS — a foreign page cannot preflight
        status, _, _ = request("OPTIONS", "/api/state")
        self.assertNotEqual(status, 200)


class SseOverHttpTests(unittest.TestCase):
    def test_stream_frames(self):
        conn = http.client.HTTPConnection("127.0.0.1", _port, timeout=15)
        conn.request(
            "POST",
            "/api/generate/stream",
            body=json.dumps({"op": "chat", "message": "привет"}),
            headers={"Content-Type": "application/json"},
        )
        resp = conn.getresponse()
        self.assertEqual(resp.status, 200)
        self.assertIn("text/event-stream", resp.getheader("Content-Type"))
        # P1-10: the security headers ride the SSE response too
        self.assertIn(
            "default-src 'self'", resp.getheader("Content-Security-Policy", "")
        )
        raw = resp.read().decode("utf-8")
        conn.close()

        frames = []
        for raw_block in raw.split("\n\n"):
            block = raw_block.strip()
            if not block:
                continue
            event = data = None
            for line in block.split("\n"):
                if line.startswith("event: "):
                    event = line[7:]
                elif line.startswith("data: "):
                    data = json.loads(line[6:])
            if event:
                frames.append((event, data))
        kinds = [k for k, _ in frames]
        self.assertEqual(kinds[0], "meta")
        self.assertEqual(kinds[-1], "done")
        self.assertIn("delta", kinds)
        self.assertIn("[mock]", frames[-1][1]["text"])
        # the turn was saved exactly once
        hist = storage.history_store.get()
        self.assertEqual(len(hist), 2)

    def test_stream_guarded(self):
        status, _, _ = request(
            "POST",
            "/api/generate/stream",
            body={"op": "chat", "message": "hi"},
            headers={"Origin": "http://evil.example.com"},
        )
        self.assertEqual(status, 403)

    def test_stream_unknown_op_error_frame(self):
        conn = http.client.HTTPConnection("127.0.0.1", _port, timeout=15)
        conn.request(
            "POST",
            "/api/generate/stream",
            body=json.dumps({"op": "bogus"}),
            headers={"Content-Type": "application/json"},
        )
        resp = conn.getresponse()
        raw = resp.read().decode("utf-8")
        conn.close()
        self.assertIn("event: error", raw)


if __name__ == "__main__":
    unittest.main()
