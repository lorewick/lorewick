"""POST /api/stop cancels in-flight generations server-side.

Covered end-to-end here: a slow mock SSE server, a real generation thread and
a stop that must interrupt mid-stream — the partial text stays in history and
a "stopped" frame replaces "done", so every tab settles on the same state.
"""

import threading
import time
import unittest

from server import api, storage
from tests.helpers import MockModelServer


class StopTest(unittest.TestCase):
    def setUp(self):
        self._cfg = storage.config_store.get()
        self._hist = storage.history_store.get()
        self.addCleanup(lambda: storage.config_store.set(self._cfg))
        self.addCleanup(lambda: storage.history_store.set(self._hist))

    def test_stop_route_idle(self):
        r = api.handle("POST", "/api/stop", {})
        self.assertTrue(r["ok"])
        self.assertEqual(r["stopped"], 0)

    def test_stop_cancels_mid_stream(self):
        srv = MockModelServer(
            sse_pieces=["aa ", "bb ", "cc ", "dd "], sse_delay=0.2
        ).start()
        self.addCleanup(srv.stop)
        cfg = dict(self._cfg)
        cfg.update(mock=False, api_url=srv.url, model="test-model")
        storage.config_store.set(cfg)

        frames = []
        lock = threading.Lock()

        def emit(event, payload):
            with lock:
                frames.append((event, payload))

        th = threading.Thread(
            target=api.handle_stream,
            args=(
                "POST",
                "/api/generate/stream",
                {"op": "chat", "message": "hi"},
                emit,
            ),
        )
        th.start()

        # wait for the first token to arrive, then pull the plug
        deadline = time.time() + 5
        while time.time() < deadline:
            with lock:
                if any(e == "delta" for e, _ in frames):
                    break
            time.sleep(0.02)
        self.assertEqual(api.stop_generations(), 1)
        th.join(10)
        self.assertFalse(th.is_alive())

        events = [e for e, _ in frames]
        self.assertIn("stopped", events)
        self.assertNotIn("done", events)
        self.assertNotIn("error", events)

        hist = storage.history_store.get()
        self.assertEqual(hist[-2]["role"], "user")
        self.assertEqual(hist[-2]["content"], "hi")
        self.assertEqual(hist[-1]["role"], "assistant")
        self.assertTrue(hist[-1]["content"].startswith("aa"))
        self.assertLess(len(hist[-1]["content"]), len("aa bb cc dd "))

    def test_stop_while_sse_headers_sent_but_silent(self):
        # A reasoning model may send SSE headers and then think silently for
        # minutes: stop must not wait for the first token.
        srv = MockModelServer(sse_pieces=["never"], sse_first_delay=30).start()
        self.addCleanup(srv.stop)
        cfg = dict(self._cfg)
        cfg.update(mock=False, api_url=srv.url, model="test-model")
        storage.config_store.set(cfg)
        storage.history_store.set([])

        frames = []
        lock = threading.Lock()

        def emit(event, payload):
            with lock:
                frames.append((event, payload))

        th = threading.Thread(
            target=api.handle_stream,
            args=(
                "POST",
                "/api/generate/stream",
                {"op": "chat", "message": "silent"},
                emit,
            ),
        )
        th.start()
        deadline = time.time() + 5
        while time.time() < deadline:
            if srv.requests:
                break
            time.sleep(0.02)
        t0 = time.monotonic()
        self.assertEqual(api.stop_generations(), 1)
        th.join(5)
        elapsed = time.monotonic() - t0
        self.assertFalse(th.is_alive())
        self.assertLess(elapsed, 3)
        with lock:
            stopped = [p for e, p in frames if e == "stopped"]
        self.assertEqual(len(stopped), 1)
        self.assertIsNone(stopped[0].get("id"))
        hist = storage.history_store.get()
        self.assertEqual([m["role"] for m in hist], ["user"])
        self.assertEqual(hist[-1]["content"], "silent")

    def test_stop_before_first_token_keeps_user_message_and_allows_resend(self):
        srv = MockModelServer(
            completion="slow", stream_mode="plain", completion_delay=30
        ).start()
        self.addCleanup(srv.stop)
        cfg = dict(self._cfg)
        cfg.update(mock=False, api_url=srv.url, model="test-model")
        storage.config_store.set(cfg)
        storage.history_store.set([])

        frames = []
        lock = threading.Lock()

        def emit(event, payload):
            with lock:
                frames.append((event, payload))

        th = threading.Thread(
            target=api.handle_stream,
            args=(
                "POST",
                "/api/generate/stream",
                {"op": "chat", "message": "keep me"},
                emit,
            ),
        )
        th.start()
        deadline = time.time() + 5
        while time.time() < deadline:
            if srv.requests:
                break
            time.sleep(0.02)
        self.assertEqual(api.stop_generations(), 1)
        th.join(10)
        self.assertFalse(th.is_alive())

        with lock:
            stopped = [p for e, p in frames if e == "stopped"]
        self.assertEqual(len(stopped), 1)
        self.assertIsNone(stopped[0].get("id"))
        self.assertTrue(stopped[0].get("user_kept"))

        hist = storage.history_store.get()
        self.assertEqual([m["role"] for m in hist], ["user"])
        self.assertEqual(hist[-1]["content"], "keep me")

        # Immediate edit + resend after stop: the message must not vanish.
        edited = api.handle(
            "POST",
            "/api/history/edit",
            {"id": hist[-1]["id"], "text": "keep me edited"},
        )
        self.assertTrue(edited["ok"])
        storage.config_store.update(lambda d: d.update(mock=True))
        api.handle("POST", "/api/chat", {"message": "second"})
        contents = [m["content"] for m in storage.history_store.get()]
        self.assertIn("keep me edited", contents)
        self.assertIn("second", contents)
        self.assertEqual(storage.history_store.get()[0]["edited"], True)
