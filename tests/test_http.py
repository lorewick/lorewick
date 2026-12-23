"""HTTP layer (server/main.py Handler) over a real socket: static file
caching (P2-02), gzip for text answers (P2-03) and the no-store
guarantee for API responses."""

import gzip
import http.client
import json
import os
import tempfile
import threading
import unittest

from server import api, main, storage
from server.main import Handler, Server


class StaticCacheTests(unittest.TestCase):
    _saved_port = None

    @classmethod
    def setUpClass(cls):
        cls._saved_port = api.SERVER_PORT
        api.SERVER_PORT = 0  # replaced below with the real ephemeral port
        cls._srv = Server(("127.0.0.1", 0), Handler)
        cls._port = cls._srv.server_address[1]
        api.SERVER_PORT = cls._port
        threading.Thread(target=cls._srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls._srv.shutdown()
        cls._srv.server_close()
        api.SERVER_PORT = cls._saved_port

    def get(self, path, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self._port, timeout=10)
        conn.request("GET", path, headers=headers or {})
        resp = conn.getresponse()
        raw = resp.read()
        hdrs = {k.lower(): v for k, v in resp.getheaders()}
        conn.close()
        return resp.status, hdrs, raw

    def test_static_serves_etag_with_no_cache(self):
        status, hdrs, raw = self.get("/css/style.css")
        self.assertEqual(status, 200)
        self.assertTrue(raw)
        self.assertEqual(hdrs.get("cache-control"), "no-cache")
        self.assertTrue(hdrs.get("etag"))

    def test_repeat_request_with_etag_gets_304(self):
        _, hdrs, _ = self.get("/css/style.css")
        etag = hdrs["etag"]
        status, hdrs2, raw2 = self.get("/css/style.css", {"If-None-Match": etag})
        self.assertEqual(status, 304)
        self.assertEqual(raw2, b"")  # a 304 carries no body
        self.assertEqual(hdrs2.get("etag"), etag)
        self.assertEqual(hdrs2.get("cache-control"), "no-cache")

    def test_stale_etag_still_gets_the_body(self):
        status, hdrs, raw = self.get(
            "/css/style.css", {"If-None-Match": '"deadbeef-0"'}
        )
        self.assertEqual(status, 200)
        self.assertTrue(raw)

    def test_etag_follows_the_file(self):
        # a temp web root: rewriting a file must change the ETag (the real
        # web/ tree is never touched by tests)
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "a.css")
            with open(path, "w", encoding="utf-8") as f:
                f.write("body{}")
            real = main.WEB_DIR
            main.WEB_DIR = td
            try:
                _, h1, _ = self.get("/a.css")
                status, _, _ = self.get("/a.css", {"If-None-Match": h1["etag"]})
                self.assertEqual(status, 304)  # unchanged → cached
                with open(path, "w", encoding="utf-8") as f:
                    f.write("body{color:red}")  # size changes too
                _, h2, raw2 = self.get("/a.css")
                self.assertNotEqual(h2["etag"], h1["etag"])
                self.assertIn(b"color", raw2)
            finally:
                main.WEB_DIR = real

    def test_api_answers_stay_no_store(self):
        status, hdrs, _ = self.get("/api/status")
        self.assertEqual(status, 200)
        self.assertEqual(hdrs.get("cache-control"), "no-store")

    def test_head_returns_headers_without_the_body(self):
        conn = http.client.HTTPConnection("127.0.0.1", self._port, timeout=10)
        conn.request("HEAD", "/css/style.css")
        resp = conn.getresponse()
        raw = resp.read()
        hdrs = {k.lower(): v for k, v in resp.getheaders()}
        conn.close()
        self.assertEqual(resp.status, 200)
        self.assertEqual(raw, b"")
        self.assertGreater(int(hdrs["content-length"]), 0)
        self.assertTrue(hdrs.get("etag"))
        self.assertIn("content-security-policy", hdrs)

    def test_head_on_api_is_supported_too(self):
        conn = http.client.HTTPConnection("127.0.0.1", self._port, timeout=10)
        conn.request("HEAD", "/api/status")
        resp = conn.getresponse()
        raw = resp.read()
        conn.close()
        self.assertEqual(resp.status, 200)
        self.assertEqual(raw, b"")

    def test_server_header_hides_the_python_version(self):
        _, hdrs, _ = self.get("/")
        self.assertTrue(hdrs.get("server", "").startswith("Lorewick/"))
        self.assertNotIn("Python", hdrs.get("server", ""))


class GzipTests(unittest.TestCase):
    """P2-03: text answers are gzipped on request; binaries and SSE are not."""

    _saved_port = None

    @classmethod
    def setUpClass(cls):
        cls._saved_port = api.SERVER_PORT
        api.SERVER_PORT = 0
        cls._srv = Server(("127.0.0.1", 0), Handler)
        cls._port = cls._srv.server_address[1]
        api.SERVER_PORT = cls._port
        threading.Thread(target=cls._srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls._srv.shutdown()
        cls._srv.server_close()
        api.SERVER_PORT = cls._saved_port

    def get(self, path, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self._port, timeout=10)
        conn.request("GET", path, headers=headers or {})
        resp = conn.getresponse()
        raw = resp.read()
        hdrs = {k.lower(): v for k, v in resp.getheaders()}
        conn.close()
        return resp.status, hdrs, raw

    def test_text_is_gzipped_and_decompresses(self):
        status, hdrs, raw = self.get("/", {"Accept-Encoding": "gzip"})
        self.assertEqual(status, 200)
        self.assertEqual(hdrs.get("content-encoding"), "gzip")
        self.assertEqual(hdrs.get("vary"), "Accept-Encoding")
        html = gzip.decompress(raw).decode("utf-8")
        self.assertIn("<html", html.lower())

    def test_css_gzip_matches_the_plain_bytes(self):
        _, _, plain = self.get("/css/style.css")
        _, gz_hdrs, gz_raw = self.get("/css/style.css", {"Accept-Encoding": "gzip, br"})
        self.assertEqual(gz_hdrs.get("content-encoding"), "gzip")
        self.assertEqual(gzip.decompress(gz_raw), plain)
        self.assertLess(len(gz_raw), len(plain))  # it actually saves traffic

    def test_api_json_is_gzipped(self):
        _, hdrs, raw = self.get("/api/status", {"Accept-Encoding": "gzip"})
        self.assertEqual(hdrs.get("content-encoding"), "gzip")
        payload = json.loads(gzip.decompress(raw))
        self.assertTrue(payload["ok"])

    def test_without_accept_encoding_no_gzip(self):
        _, hdrs, raw = self.get("/css/style.css")
        self.assertNotIn("content-encoding", hdrs)
        self.assertTrue(raw)  # plain bytes, still a real body

    def test_svg_is_not_compressed(self):
        # only HTML/CSS/JS/JSON are in the gzip list (step 3); image/svg
        # is served as-is — the browser handles it fine either way
        _, hdrs, raw = self.get("/favicon.svg", {"Accept-Encoding": "gzip"})
        self.assertNotIn("content-encoding", hdrs)
        self.assertIn(b"<svg", raw.lower())


if __name__ == "__main__":
    unittest.main()


class P204Tests(unittest.TestCase):
    """HTTP/1.1 keep-alive, socket timeout, thread cap — and the SSE stream
    must survive all of it (write the stream test first, per the audit)."""

    _saved_port = None

    @classmethod
    def setUpClass(cls):
        cls._saved_port = api.SERVER_PORT
        api.SERVER_PORT = 0
        cls._srv = Server(("127.0.0.1", 0), Handler)
        cls._port = cls._srv.server_address[1]
        api.SERVER_PORT = cls._port
        threading.Thread(target=cls._srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls._srv.shutdown()
        cls._srv.server_close()
        api.SERVER_PORT = cls._saved_port

    def req_bytes(self):
        """A valid GET request — the Host guard (_guard) requires our own
        Host, so the raw-socket tests must send the real one."""
        return (
            f"GET /api/status HTTP/1.1\r\nHost: 127.0.0.1:{self._port}\r\n\r\n"
        ).encode()

    def post_stream(self, body):
        """POST /api/generate/stream over a raw socket; returns (headers,
        raw body bytes read until the server closes the connection)."""
        import socket

        payload = json.dumps(body).encode("utf-8")
        req = (
            b"POST /api/generate/stream HTTP/1.1\r\n"
            b"Host: 127.0.0.1\r\n"
            b"Content-Type: application/json\r\n"
            b"Content-Length: " + str(len(payload)).encode() + b"\r\n\r\n" + payload
        )
        conn = socket.create_connection(("127.0.0.1", self._port), timeout=15)
        conn.sendall(req)
        chunks = []
        conn.settimeout(15)
        try:
            while True:
                piece = conn.recv(65536)
                if not piece:
                    break
                chunks.append(piece)
        except (TimeoutError, ConnectionError):
            pass
        conn.close()
        raw = b"".join(chunks)
        head, _, body = raw.partition(b"\r\n\r\n")
        hdrs = {}
        for line in head.split(b"\r\n")[1:]:
            k, _, v = line.partition(b":")
            hdrs[k.strip().lower().decode()] = v.strip().decode()
        return hdrs, body

    def test_sse_stream_completes_end_to_end(self):
        # a slow mock server: 8 pieces, 0.15 s apart — the whole stream takes
        # >1 s while the handler socket timeout is a fraction of that
        from tests.helpers import MockModelServer

        srv = MockModelServer(
            sse_pieces=["а", "б", "в", "г", "д", "е", "ж", "з"], sse_delay=0.15
        ).start()
        self.addCleanup(srv.stop)
        old_timeout = Handler.timeout
        Handler.timeout = 0.5  # would kill a naive read-blocked worker
        self.addCleanup(setattr, Handler, "timeout", old_timeout)
        saved = storage.config_store.get()
        self.addCleanup(storage.config_store.set, saved)
        storage.config_store.update(
            lambda d: d.update(api_url=srv.url, mock=False, lan=False)
        )
        hdrs, body = self.post_stream({"op": "chat", "message": "привет"})
        self.assertEqual(
            hdrs.get("content-type", "").startswith("text/event-stream"), True
        )
        self.assertEqual(hdrs.get("connection"), "close")  # stream ends with the conn
        text = body.decode("utf-8")
        self.assertIn("event: done", text)  # not cut by the timeout (step 4)
        for piece in "абвгдежз":
            self.assertIn(piece, text)

    def test_keep_alive_two_requests_one_connection(self):
        import socket

        conn = socket.create_connection(("127.0.0.1", self._port), timeout=10)
        self.addCleanup(conn.close)
        for _ in range(2):
            conn.sendall(self.req_bytes())
            head = b""
            while b"\r\n\r\n" not in head:
                head += conn.recv(4096)
            headers, _, _ = head.partition(b"\r\n\r\n")
            self.assertIn(b"200 OK", headers)
            length = 0
            for line in headers.split(b"\r\n"):
                if line.lower().startswith(b"content-length:"):
                    length = int(line.split(b":")[1])
            # consume the body so the next request starts clean
            got = len(head) - (head.index(b"\r\n\r\n") + 4)
            while got < length:
                got += len(conn.recv(65536))
        # both answers arrived on ONE connection — keep-alive works

    def test_stalled_client_gets_cut(self):
        # slowloris: send an incomplete request line and stay silent — the
        # socket timeout must close the connection instead of parking a thread
        import socket
        import time

        old_timeout = Handler.timeout
        Handler.timeout = 0.3
        self.addCleanup(setattr, Handler, "timeout", old_timeout)
        conn = socket.create_connection(("127.0.0.1", self._port), timeout=10)
        self.addCleanup(conn.close)
        conn.sendall(self.req_bytes()[:-2])  # incomplete: no final CRLF
        conn.settimeout(5)
        deadline = time.monotonic() + 5
        closed = False
        while time.monotonic() < deadline:
            try:
                if conn.recv(4096) == b"":
                    closed = True
                    break
            except (TimeoutError, ConnectionError):
                closed = True
                break
        self.assertTrue(closed, "stalled connection was not closed")

    def test_thread_cap_answers_503(self):
        # hold every slot, then a new connection must be refused fast
        import socket

        real_slots = main._SLOTS
        main._SLOTS = threading.BoundedSemaphore(1)
        self.addCleanup(setattr, main, "_SLOTS", real_slots)
        self.assertTrue(main._SLOTS.acquire())
        try:
            conn = socket.create_connection(("127.0.0.1", self._port), timeout=10)
            self.addCleanup(conn.close)
            conn.sendall(self.req_bytes())
            conn.settimeout(5)
            head = b""
            while b"\r\n\r\n" not in head:
                piece = conn.recv(4096)
                if not piece:
                    break
                head += piece
            self.assertIn(b"503", head)
        finally:
            main._SLOTS.release()
        # after release the server accepts again
        conn = socket.create_connection(("127.0.0.1", self._port), timeout=10)
        self.addCleanup(conn.close)
        conn.sendall(self.req_bytes())
        conn.settimeout(5)
        self.assertIn(b"200 OK", conn.recv(4096))


class SseHeartbeatTests(unittest.TestCase):
    """P2-05: an idle SSE stream gets comment pings and a retry hint."""

    _saved_port = None

    @classmethod
    def setUpClass(cls):
        cls._saved_port = api.SERVER_PORT
        api.SERVER_PORT = 0
        cls._srv = Server(("127.0.0.1", 0), Handler)
        cls._port = cls._srv.server_address[1]
        api.SERVER_PORT = cls._port
        threading.Thread(target=cls._srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls._srv.shutdown()
        cls._srv.server_close()
        api.SERVER_PORT = cls._saved_port

    def test_idle_stream_receives_pings_and_retry(self):
        # a model server that goes quiet for 0.6 s before answering (plain
        # fallback after a delayed POST) — with the ping interval patched to
        # 0.1 s the connection must survive idle time carrying ": ping"
        from tests.helpers import MockModelServer

        srv = MockModelServer(
            completion="тишина нарушена", stream_mode="plain", completion_delay=0.6
        ).start()
        self.addCleanup(srv.stop)
        old_iv = main._SSE_PING_INTERVAL
        main._SSE_PING_INTERVAL = 0.1
        self.addCleanup(setattr, main, "_SSE_PING_INTERVAL", old_iv)
        saved = storage.config_store.get()
        self.addCleanup(storage.config_store.set, saved)
        storage.config_store.update(
            lambda d: d.update(api_url=srv.url, mock=False, lan=False)
        )
        payload = json.dumps({"op": "chat", "message": "тьм-тьм"}).encode()
        import socket

        conn = socket.create_connection(("127.0.0.1", self._port), timeout=15)
        self.addCleanup(conn.close)
        conn.sendall(
            b"POST /api/generate/stream HTTP/1.1\r\nHost: 127.0.0.1\r\n"
            b"Content-Type: application/json\r\nContent-Length: "
            + str(len(payload)).encode()
            + b"\r\n\r\n"
            + payload
        )
        conn.settimeout(15)
        chunks = []
        try:
            while True:
                piece = conn.recv(65536)
                if not piece:
                    break
                chunks.append(piece)
        except (TimeoutError, ConnectionError):
            pass
        body = b"".join(chunks).partition(b"\r\n\r\n")[2].decode("utf-8")
        self.assertTrue(body.startswith("retry: 3000"), "retry hint missing")
        self.assertGreaterEqual(body.count(": ping"), 2)  # pings during the quiet phase
        self.assertIn("event: done", body)  # the stream still completed
        self.assertIn("тишина нарушена", body)
