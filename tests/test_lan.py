"""LAN access: the pure-stdlib QR encoder, the token gate and the live
rebind config flow.

The QR cross-check against the installed `qrcode` library is skipped when the
library is absent — the runtime itself must stay dependency-free, the library
is a test-only oracle. Note: the library's add_data() splits data into
mode-optimized chunks by default (optimize=20), so every comparison passes
optimize=0 to get pure byte-mode encoding identical to server/qr.py.
"""

import http.client
import json
import threading
import unittest
from unittest import mock

from server import api, qr, storage
from server.main import Handler, Server

try:
    import qrcode as qrlib
    from qrcode.constants import ERROR_CORRECT_M

    HAVE_QRLIB = True
except ImportError:
    HAVE_QRLIB = False


# ---------------------------------------------------------------- QR encoder


class QrEncoderTests(unittest.TestCase):
    def test_byte_capacities(self):
        self.assertEqual(
            [qr.byte_capacity(v) for v in range(1, 6)], [14, 26, 42, 62, 84]
        )
        self.assertEqual(qr.MAX_BYTES, 84)

    def test_pick_version_boundaries(self):
        cases = [
            (14, 1),
            (15, 2),
            (26, 2),
            (27, 3),
            (42, 3),
            (43, 4),
            (62, 4),
            (63, 5),
            (84, 5),
        ]
        for length, version in cases:
            self.assertEqual(
                qr.pick_version(length), version, f"{length} bytes → v{version}"
            )

    def test_matrix_sizes(self):
        for version, size in ((1, 21), (2, 25), (3, 29), (4, 33), (5, 37)):
            m = qr.matrix("x" * qr.byte_capacity(version), version=version)
            self.assertEqual(len(m), size)
            self.assertTrue(all(len(row) == size for row in m))
            self.assertTrue(all(c in (0, 1) for row in m for c in row))

    def test_too_long_raises(self):
        with self.assertRaises(ValueError):
            qr.matrix("x" * (qr.MAX_BYTES + 1))

    def test_finder_patterns(self):
        # 7x7 finder at three corners: dark ring border, light ring,
        # dark 3x3 core (Chebyshev distance from the center)
        m = qr.matrix("hello lan")
        size = len(m)
        for r0, c0 in ((0, 0), (0, size - 7), (size - 7, 0)):
            for r in range(7):
                for c in range(7):
                    ring = max(abs(r - 3), abs(c - 3))
                    self.assertEqual(
                        bool(m[r0 + r][c0 + c]),
                        ring != 2,
                        f"finder cell ({r0 + r},{c0 + c})",
                    )

    def test_svg_renders(self):
        s = qr.svg("http://192.168.0.5:8766/?k=abc123")
        self.assertTrue(s.startswith("<svg"))
        self.assertIn("viewBox", s)
        self.assertIn("</svg>", s)


@unittest.skipUnless(HAVE_QRLIB, "qrcode library not installed (oracle only)")
class QrLibraryComparisonTests(unittest.TestCase):
    def _lib_matrix(self, text):
        q = qrlib.QRCode(
            version=None, error_correction=ERROR_CORRECT_M, box_size=1, border=0
        )
        q.add_data(text.encode("utf-8"), optimize=0)  # pure byte mode
        q.make(fit=True)
        return q.get_matrix()

    def test_matrices_identical(self):
        # boundary lengths per version + a realistic LAN URL; all lowercase
        # so both encoders are forced into byte mode
        cases = [
            "a" * 14,
            "a" * 15,
            "a" * 26,
            "a" * 27,
            "a" * 42,
            "a" * 43,
            "a" * 62,
            "a" * 63,
            "a" * 84,
            "http://192.168.1.5:8766/?k=0123456789abcdef",
            "hello world",
        ]
        for text in cases:
            with self.subTest(text=text[:24]):
                mine = qr.matrix(text)
                theirs = self._lib_matrix(text)
                self.assertEqual(len(mine), len(theirs))
                for r in range(len(mine)):
                    self.assertEqual(
                        [bool(c) for c in mine[r]],
                        [bool(c) for c in theirs[r]],
                        f"row {r} differs for {text!r}",
                    )


# ---------------------------------------------------------------- config API


class LanConfigTests(unittest.TestCase):
    def setUp(self):
        storage.config_store.update(lambda d: d.update(lan=False, lan_token=""))

    def tearDown(self):
        storage.config_store.update(lambda d: d.update(lan=False, lan_token=""))

    def test_enable_generates_token_and_rebind_hint(self):
        res = api._save_config({"lan": True})
        cfg = storage.config_store.get()
        self.assertTrue(cfg["lan"])
        self.assertEqual(len(str(cfg["lan_token"])), 32)  # token_hex(16)
        self.assertEqual(res.get("rebind"), "0.0.0.0")

    def test_disable_rebinds_to_loopback(self):
        api._save_config({"lan": True})
        res = api._save_config({"lan": False})
        self.assertEqual(res.get("rebind"), "127.0.0.1")
        self.assertFalse(storage.config_store.get()["lan"])

    def test_no_rebind_hint_without_flip(self):
        # saving other settings while LAN is on must NOT rebind anything
        api._save_config({"lan": True})
        res = api._save_config({"lan": True, "model": "m"})
        self.assertNotIn("rebind", res)
        # and a payload without the lan key never rebinds either
        res = api._save_config({"model": "m2"})
        self.assertNotIn("rebind", res)

    def test_token_kept_on_reenable(self):
        api._save_config({"lan": True})
        token = storage.config_store.get()["lan_token"]
        api._save_config({"lan": False})
        api._save_config({"lan": True})
        self.assertEqual(storage.config_store.get()["lan_token"], token)

    def test_regen_rotates_token(self):
        api._save_config({"lan": True})
        old = storage.config_store.get()["lan_token"]
        api._save_config({"lan_token_regen": True})
        new = storage.config_store.get()["lan_token"]
        self.assertNotEqual(old, new)
        self.assertEqual(len(new), 32)

    def test_lan_qr_refuses_when_disabled(self):
        with self.assertRaises(api.ApiError) as ctx:
            api._lan_qr()
        self.assertEqual(ctx.exception.code, 400)

    def test_lan_qr_payload(self):
        api._save_config({"lan": True})
        res = api._lan_qr()
        token = storage.config_store.get()["lan_token"]
        self.assertTrue(res["url"].startswith(f"http://{api.lan_ip()}:"))
        self.assertIn(f"?k={token}", res["url"])
        self.assertTrue(res["svg"].startswith("<svg"))


class PublicUrlTests(unittest.TestCase):
    def tearDown(self):
        import os

        os.environ.pop(api.PUBLIC_URL_ENV, None)

    def test_fallback_lan_url(self):
        import os

        os.environ.pop(api.PUBLIC_URL_ENV, None)
        url = api.lan_access_url("tok")
        self.assertTrue(url.startswith(f"http://{api.lan_ip()}:"))
        self.assertTrue(url.endswith("/?k=tok"))

    def test_public_url_with_token_and_trailing_slash(self):
        import os

        os.environ[api.PUBLIC_URL_ENV] = "https://chat.example.lan/"
        self.assertEqual(api.public_url(), "https://chat.example.lan")
        self.assertEqual(api.lan_access_url("tok"), "https://chat.example.lan/?k=tok")
        self.assertEqual(api.lan_access_url(""), "https://chat.example.lan/")

    def test_garbage_public_url_ignored(self):
        import os

        for bad in (
            "ftp://chat.example.lan",
            "https://chat example.lan",
            "https://chat.example.lan/?x=1",
            "https://chat.example.lan/#frag",
            "not-a-url",
        ):
            os.environ[api.PUBLIC_URL_ENV] = bad
            self.assertEqual(api.public_url(), "", bad)
            self.assertTrue(
                api.lan_access_url("t").startswith(f"http://{api.lan_ip()}:")
            )

    def test_lan_qr_uses_public_url(self):
        import os

        os.environ[api.PUBLIC_URL_ENV] = "https://chat.example.lan"
        storage.config_store.update(lambda d: d.update(lan=True, lan_token="tok"))
        self.addCleanup(
            lambda: storage.config_store.update(lambda d: d.update(lan=False))
        )
        res = api._lan_qr()
        self.assertEqual(res["url"], "https://chat.example.lan/?k=tok")
        self.assertTrue(res["svg"].startswith("<svg"))


# ---------------------------------------------------------------- token gate


class _FakeHandler:
    """Just enough of a Handler for _gate/_guard unit tests."""

    _gate = Handler._gate
    _guard = Handler._guard

    def __init__(self, ip, path="/api/status", host=None, port=9999):
        self.client_address = (ip, 40000)
        self.path = path
        self.headers = {"Host": host if host is not None else f"127.0.0.1:{port}"}
        self.server = mock.Mock(server_address=("0.0.0.0", port))


class GateTests(unittest.TestCase):
    def setUp(self):
        storage.config_store.update(
            lambda d: d.update(lan=False, lan_token="gate-token")
        )

    def tearDown(self):
        storage.config_store.update(lambda d: d.update(lan=False))

    def test_loopback_uses_host_guard(self):
        self.assertIsNone(_FakeHandler("127.0.0.1")._gate("/api/status"))
        bad = _FakeHandler("127.0.0.1", host="evil.example.com")._gate("/x")
        self.assertEqual(bad[0], 403)

    def test_lan_disabled_blocks_everything(self):
        for path in ("/", "/api/status"):
            bad = _FakeHandler("192.168.0.9", path=path)._gate(path)
            self.assertEqual(bad[0], 403, path)
            self.assertIn("disabled", bad[1])

    def test_lan_enabled_static_open(self):
        storage.config_store.update(lambda d: d.update(lan=True))
        self.assertIsNone(_FakeHandler("192.168.0.9", path="/")._gate("/"))
        self.assertIsNone(
            _FakeHandler("192.168.0.9", path="/js/main.js")._gate("/js/main.js")
        )

    def test_lan_api_requires_token(self):
        storage.config_store.update(lambda d: d.update(lan=True))
        h = _FakeHandler("192.168.0.9", path="/api/status")
        self.assertEqual(h._gate("/api/status")[0], 401)
        h = _FakeHandler("192.168.0.9", path="/api/status?k=wrong")
        self.assertEqual(h._gate("/api/status?k=wrong")[0], 401)
        h = _FakeHandler("192.168.0.9", path="/api/status?k=gate-token")
        self.assertIsNone(h._gate("/api/status?k=gate-token"))

    def test_lan_qr_api_also_gated(self):
        storage.config_store.update(lambda d: d.update(lan=True))
        h = _FakeHandler("192.168.0.9", path="/api/lan_qr")
        self.assertEqual(h._gate("/api/lan_qr")[0], 401)


# ---------------------------------------------------------------- over HTTP

_lan_ip = api.lan_ip()
_has_network = _lan_ip not in ("127.0.0.1", "")


@unittest.skipUnless(_has_network, "no non-loopback IP on this machine")
class LanHttpTests(unittest.TestCase):
    """A server bound to 0.0.0.0, reached through the machine's own LAN IP —
    the client address is then non-loopback and the token gate applies for
    real, while loopback connections keep working without any token."""

    _srv = None
    _port = None
    _saved_port = None

    @classmethod
    def setUpClass(cls):
        storage.config_store.update(
            lambda d: d.update(lan=True, lan_token="httptoken", mock=True)
        )
        cls._saved_port = api.SERVER_PORT
        api.SERVER_PORT = 0  # replaced below with the real ephemeral port
        cls._srv = Server(("0.0.0.0", 0), Handler)
        cls._port = cls._srv.server_address[1]
        api.SERVER_PORT = cls._port
        threading.Thread(target=cls._srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls._srv.shutdown()
        cls._srv.server_close()
        api.SERVER_PORT = cls._saved_port
        storage.config_store.update(lambda d: d.update(lan=False, lan_token=""))

    def request(self, method, path, host=None, body=None):
        conn = http.client.HTTPConnection(host or _lan_ip, self._port, timeout=15)
        data = json.dumps(body).encode() if body is not None else None
        headers = {"Content-Type": "application/json"} if data else {}
        conn.request(method, path, body=data, headers=headers)
        resp = conn.getresponse()
        raw = resp.read()
        conn.close()
        return resp.status, raw

    def test_loopback_needs_no_token(self):
        status, _ = self.request("GET", "/api/status", host="127.0.0.1")
        self.assertEqual(status, 200)

    def test_lan_static_open_without_token(self):
        status, raw = self.request("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn(b"<html", raw.lower())

    def test_lan_api_blocked_without_token(self):
        status, _ = self.request("GET", "/api/status")
        self.assertEqual(status, 401)

    def test_lan_api_blocked_with_wrong_token(self):
        status, _ = self.request("GET", "/api/status?k=wrong")
        self.assertEqual(status, 401)

    def test_lan_api_works_with_token(self):
        status, raw = self.request("GET", "/api/status?k=httptoken")
        self.assertEqual(status, 200)
        self.assertTrue(json.loads(raw)["ok"])

    def test_lan_qr_endpoint_with_token(self):
        status, raw = self.request("GET", "/api/lan_qr?k=httptoken")
        self.assertEqual(status, 200)
        payload = json.loads(raw)
        self.assertIn("?k=httptoken", payload["url"])
        self.assertTrue(payload["url"].startswith(f"http://{_lan_ip}:{self._port}/"))
        self.assertTrue(payload["svg"].startswith("<svg"))

    def test_lan_stream_gated(self):
        status, _ = self.request(
            "POST", "/api/generate/stream", body={"op": "chat", "message": "hi"}
        )
        self.assertEqual(status, 401)

    def test_lan_disabled_blocks_even_static(self):
        storage.config_store.update(lambda d: d.update(lan=False))
        try:
            status, _ = self.request("GET", "/")
            self.assertEqual(status, 403)
            status, _ = self.request("GET", "/api/status?k=httptoken")
            self.assertEqual(status, 403)
        finally:
            storage.config_store.update(lambda d: d.update(lan=True))


if __name__ == "__main__":
    unittest.main()
