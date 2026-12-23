"""Scanner: loopback-only policy, remembered connections, scan_local shape.

Most probing is monkeypatched (_port_open / _probe) — the tests never touch
the network, not even loopback. The P1-14 redirect tests are the deliberate
exception: they run a real 127.0.0.1 HTTP server (a redirecting local
service is exactly the threat model) and block every non-loopback
connection at the socket level to prove none is attempted.
"""

import http.server
import socket
import threading
import unittest
import urllib.request
from unittest import mock

from server import scanner, storage


class ScannerTestBase(unittest.TestCase):
    def setUp(self):
        storage.connections_store.set([])
        # no real server on any port during tests; probes return nothing
        patch_open = mock.patch.object(scanner, "_port_open", return_value=False)
        patch_probe = mock.patch.object(scanner, "_probe", return_value=None)
        self.m_open = patch_open.start()
        self.m_probe = patch_probe.start()
        self.addCleanup(patch_open.stop)
        self.addCleanup(patch_probe.stop)


class LoopbackPolicyTests(ScannerTestBase):
    def test_is_loopback_accepts_own_machine(self):
        for url in (
            "http://127.0.0.1:8888/v1",
            "http://localhost:1234/v1",
            "http://[::1]:1234/v1",
            "https://127.0.0.1/v1",
        ):
            self.assertTrue(scanner._is_loopback(url), url)

    def test_is_loopback_rejects_everything_else(self):
        for url in (
            "http://192.168.1.23:1234/v1",
            "http://10.0.0.5:8000/v1",
            "http://172.16.0.2:11434/v1",
            "http://example.com/v1",
            "ftp://127.0.0.1",
            "",
            "not-a-url",
        ):
            self.assertFalse(scanner._is_loopback(url), url)

    def test_remember_stores_loopback_only(self):
        self.assertTrue(scanner.remember("http://127.0.0.1:8888/v1"))
        self.assertFalse(scanner.remember("http://192.168.1.23:1234/v1"))
        self.assertFalse(scanner.remember("http://example.com/v1"))
        self.assertFalse(scanner.remember(""))
        self.assertEqual(storage.connections_store.get(), ["http://127.0.0.1:8888/v1"])

    def test_remember_dedup_and_cap(self):
        for i in range(10):
            scanner.remember(f"http://127.0.0.1:{9000 + i}/v1")
        scanner.remember("http://127.0.0.1:9000/v1")  # again → moves to front
        stored = storage.connections_store.get()
        self.assertEqual(len(stored), 8)  # cap kept
        self.assertEqual(stored[0], "http://127.0.0.1:9000/v1")
        self.assertNotIn("http://127.0.0.1:9001/v1", stored)  # oldest dropped


class ScanLocalTests(ScannerTestBase):
    def test_ports_allowlist_shape(self):
        # sanity: fixed, non-empty, int ports; key defaults must stay covered
        self.assertGreaterEqual(len(scanner.PORTS), 10)
        for port, name in scanner.PORTS.items():
            self.assertIsInstance(port, int)
            self.assertTrue(str(name).strip())
        for expected in (1234, 11434, 8000, 8080, 8888, 9931):
            self.assertIn(expected, scanner.PORTS)

    def test_allowlist_hit(self):
        self.m_open.return_value = True
        self.m_probe.return_value = ["model-a"]
        found = scanner.scan_local()
        entry = next(f for f in found if f["url"] == "http://127.0.0.1:1234/v1")
        self.assertEqual(entry["service"], "LM Studio")
        self.assertEqual(entry["models"], ["model-a"])

    def test_unrelated_server_on_shared_port_ignored(self):
        # port open but nothing OpenAI-compatible (404 / non-JSON answer,
        # e.g. a dev server on 3000 or 8080) — must NOT be reported
        self.m_open.return_value = True
        self.m_probe.return_value = None
        self.assertEqual(scanner.scan_local(), [])

    def test_auth_required_server_reported_without_models(self):
        # 401/403 → an API server that needs a key: reported, models unknown
        self.m_open.return_value = True
        self.m_probe.return_value = scanner.AUTH_REQUIRED
        found = scanner.scan_local()
        self.assertTrue(found)
        self.assertTrue(all(f["models"] is None for f in found))

    def test_closed_ports_not_reported(self):
        self.assertEqual(scanner.scan_local(), [])  # setUp: nothing open

    def test_remembered_url_is_probed(self):
        # 9123 is deliberately NOT in the allowlist — this tests the
        # "remembered address" source, which reports service=None
        scanner.remember("http://127.0.0.1:9123/v1")
        self.m_open.side_effect = lambda host, port: port == 9123
        self.m_probe.return_value = ["m1", "m2"]
        found = scanner.scan_local()
        entry = next(f for f in found if f["url"] == "http://127.0.0.1:9123/v1")
        self.assertIsNone(entry["service"])  # frontend localizes this label
        self.assertEqual(entry["models"], ["m1", "m2"])

    def test_remembered_duplicate_of_allowlist_not_shown_twice(self):
        scanner.remember("http://127.0.0.1:1234/v1")
        self.m_open.return_value = True
        self.m_probe.return_value = ["x"]
        found = scanner.scan_local()
        rows_1234 = [f for f in found if f["url"].endswith(":1234/v1")]
        self.assertEqual(len(rows_1234), 1)
        self.assertEqual(rows_1234[0]["service"], "LM Studio")  # named wins

    def test_ports_are_probed_in_parallel(self):
        # two ports wait for each other: sequential probing would deadlock
        # and fail via BrokenBarrierError; the pool lets both pass
        barrier = threading.Barrier(2, timeout=2)
        watched = {1234, 11434}

        def fake_open(host, port):
            if port in watched:
                barrier.wait()
            return False

        self.m_open.side_effect = fake_open
        self.assertEqual(scanner.scan_local(), [])
        self.assertFalse(barrier.broken)

    def test_remembered_url_without_v1_gets_prefix(self):
        scanner.remember("http://127.0.0.1:9123")
        self.m_open.side_effect = lambda host, port: port == 9123

        def probe(url):
            return ["m"] if url.endswith("/v1/models") else None

        self.m_probe.side_effect = probe
        found = scanner.scan_local()
        entry = next(f for f in found if ":9123" in f["url"])
        self.assertEqual(entry["url"], "http://127.0.0.1:9123/v1")
        self.assertEqual(entry["models"], ["m"])


class RedirectPolicyTests(unittest.TestCase):
    """P1-14: a local service must not be able to redirect the probe off
    the machine — urllib follows redirects by default."""

    def setUp(self):
        self.hits = []  # paths received by the local server
        outer = self

        class H(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                outer.hits.append(self.path)
                if self.path == "/final":
                    body = b'{"data": [{"id": "m-redirect"}]}'
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                else:
                    self.send_response(302)
                    self.send_header(
                        "Location",
                        self.server.loc_template.format(
                            port=self.server.server_address[1]
                        ),
                    )
                    self.end_headers()

            def log_message(self, *args):
                pass

        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.httpd.shutdown)
        self.addCleanup(self.httpd.server_close)

    def _block_external(self):
        """Record and block every non-loopback connection attempt.

        Both http.client and _port_open go through socket.create_connection,
        so this catches a followed redirect even where DNS would fail
        silently in a sandbox — the attempt itself is the proof."""
        real = socket.create_connection
        attempts = []

        def fake(address, *args, **kwargs):
            if address[0] not in scanner._LOOPBACK_HOSTS:
                attempts.append((address[0], address[1]))
                raise OSError(f"external connection blocked in test: {address[0]}")
            return real(address, *args, **kwargs)

        patcher = mock.patch.object(socket, "create_connection", fake)
        patcher.start()
        self.addCleanup(patcher.stop)
        return attempts

    def test_external_redirect_is_not_followed(self):
        # the audit reproduction: a local server 302s to example.com.
        # The probe must fail, the local server must see exactly one
        # request, and example.com must never be connected to.
        self.httpd.loc_template = "http://example.com/v1/models"
        attempts = self._block_external()
        result = scanner._probe(f"http://127.0.0.1:{self.port}/start")
        self.assertIsNone(result)
        self.assertEqual(self.hits, ["/start"])  # one request, not followed
        self.assertEqual(attempts, [])  # no connection to example.com

    def test_loopback_redirect_still_works(self):
        # not over-blocking: a redirect inside loopback (e.g. /start →
        # /final) is still followed, so a redirecting server is found
        self.httpd.loc_template = "http://127.0.0.1:{port}/final"
        result = scanner._probe(f"http://127.0.0.1:{self.port}/start")
        self.assertEqual(result, ["m-redirect"])
        self.assertEqual(self.hits, ["/start", "/final"])

    def test_opener_has_exactly_one_redirect_handler(self):
        # if the default HTTPRedirectHandler survived next to the
        # loopback one, it would follow whatever this one refused
        handlers = [
            h
            for h in scanner._OPENER.handlers
            if isinstance(h, urllib.request.HTTPRedirectHandler)
        ]
        self.assertEqual(len(handlers), 1)
        self.assertIsInstance(handlers[0], scanner._LoopbackRedirects)


if __name__ == "__main__":
    unittest.main()
