"""INF-8: a client that disconnects mid-SSE (ClientGone) must not leave a
half-written history. The next delta write fails with BrokenPipe/Reset,
api._generate rolls the turn back (undo) and main._serve_sse records a
"stream_abort" journal entry.

Real HTTP server + raw socket, slow mock model (the test_stop pattern): the
abort is detected on the next delta write — the 15 s ping thread is never
waited for.
"""

import json
import os
import socket
import threading
import time
import unittest

from server import api, storage
from server.main import Handler, Server
from tests.helpers import MockModelServer


class SseClientAbortTests(unittest.TestCase):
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

    def setUp(self):
        # a dedicated story profile: the rollback comparison must not depend
        # on whatever mode/profile an earlier module left active
        prev_active = storage.active_profile_id()
        self._pid = storage.create_profile("SSE-abort", "story")
        storage.activate_profile(self._pid)

        def _restore_profile():
            storage.activate_profile(prev_active)
            try:
                storage.delete_profile(self._pid)
            except ValueError:
                pass

        self.addCleanup(_restore_profile)
        self._cfg = storage.config_store.get()
        self.addCleanup(lambda: storage.config_store.set(self._cfg))
        self._seed = [
            {"id": "seed-u1", "role": "user", "content": "old question", "ts": 1.0},
            {"id": "seed-a1", "role": "assistant", "content": "old answer", "ts": 2.0},
        ]
        storage.history_store.set(self._seed)

    def _use_model(self, srv):
        storage.config_store.update(
            lambda d: d.update(
                api_url=srv.url, mock=False, model="test-model", lan=False, stream=True
            )
        )

    def _post_stream(self, body):
        """Open POST /api/generate/stream on a raw socket (Host guard wants
        our own host; the Host header without a port is accepted)."""
        payload = json.dumps(body).encode("utf-8")
        conn = socket.create_connection(("127.0.0.1", self._port), timeout=15)
        conn.sendall(
            b"POST /api/generate/stream HTTP/1.1\r\n"
            b"Host: 127.0.0.1\r\n"
            b"Content-Type: application/json\r\n"
            b"Content-Length: " + str(len(payload)).encode() + b"\r\n\r\n" + payload
        )
        conn.settimeout(15)
        return conn

    @staticmethod
    def _read_until(conn, marker):
        buf = b""
        while marker not in buf:
            piece = conn.recv(4096)
            if not piece:
                raise AssertionError(f"stream ended before {marker!r}: {buf!r}")
            buf += piece
        return buf

    @staticmethod
    def _abort_count():
        return sum(
            1 for e in storage.load_journal(limit=400) if e["op"] == "stream_abort"
        )

    def _wait_abort_logged(self, before):
        # stream_abort is written only after handle_stream fully unwound,
        # i.e. after the rollback — its appearance is the completion signal
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            if self._abort_count() > before:
                return
            time.sleep(0.05)
        self.fail("server never logged stream_abort after the disconnect")

    def _assert_history_rolled_back(self):
        self.assertEqual(storage.history_store.get(), self._seed)
        # the rollback must be on disk too, not only in the in-memory store
        path = os.path.join(storage.PROFILES_DIR, self._pid, "history.json")
        with open(path, encoding="utf-8") as f:
            self.assertEqual(json.load(f), self._seed)

    def test_abort_mid_delta_rolls_back_and_logs_stream_abort(self):
        # 12 pieces 0.15 s apart: after the first delta the client closes the
        # socket; the server keeps writing deltas into a dead connection, so
        # the abort surfaces on a delta write (not on the 15 s ping)
        srv = MockModelServer(
            sse_pieces=[f"tok{i} " for i in range(12)], sse_delay=0.15
        ).start()
        self.addCleanup(srv.stop)
        self._use_model(srv)
        before = self._abort_count()
        conn = self._post_stream({"op": "chat", "message": "abort me"})
        try:
            buf = self._read_until(conn, b"event: delta")
            self.assertIn(b"tok0", buf)  # a real text piece reached the client
        finally:
            conn.close()  # FIN now, RST on the next server write → BrokenPipe
        self._wait_abort_logged(before)
        self._assert_history_rolled_back()

    def test_abort_before_first_delta_rolls_back_and_logs_stream_abort(self):
        # the model sends headers, then thinks silently: the client leaves
        # right after "meta"; the very first delta write must notice the gone
        # client and roll back the user message committed before the call
        srv = MockModelServer(
            sse_pieces=["never ", "shown"], sse_first_delay=0.6, sse_delay=0.2
        ).start()
        self.addCleanup(srv.stop)
        self._use_model(srv)
        before = self._abort_count()
        conn = self._post_stream({"op": "chat", "message": "abort me early"})
        try:
            self._read_until(conn, b"event: meta")
        finally:
            conn.close()
        self._wait_abort_logged(before)
        self._assert_history_rolled_back()


if __name__ == "__main__":
    unittest.main()
