"""Generation queue: model work is serialized across handle()/handle_stream().

A request that arrives while the model is working must wait for it (the lock),
never interleave with — and truncate — the reply in flight.
"""

import threading
import time
import unittest
from unittest import mock

from server import api, llm, storage


def _run(fn):
    """Run fn in a thread; returns (thread, done_event)."""
    done = threading.Event()

    def wrap():
        try:
            fn()
        finally:
            done.set()

    th = threading.Thread(target=wrap)
    th.start()
    return th, done


class GenQueueTests(unittest.TestCase):
    def setUp(self):
        # earlier modules may leave the bound stores pointing at a removed
        # profile folder — re-bind to the live active profile
        storage.activate_profile(storage.active_profile_id())

    def test_json_generation_waits_for_in_flight_stream(self):
        # the SSE generation holds the lock for ~0.4s; the JSON /api/chat
        # issued 0.15s later must not reach the model until it is done
        def slow_stream(msgs, cfg, on_delta=None, cancel=None):
            time.sleep(0.4)
            if on_delta:
                on_delta("ok")
            return "ok"

        t0 = time.monotonic()
        with mock.patch.object(llm, "stream_chat", side_effect=slow_stream):
            th1, d1 = _run(
                lambda: api.handle_stream(
                    "POST",
                    "/api/generate/stream",
                    {"op": "chat", "message": "first"},
                    emit=lambda *a: None,
                )
            )
            time.sleep(0.15)
            with mock.patch.object(llm, "chat", return_value="ok") as m_chat:
                th2, d2 = _run(
                    lambda: api.handle("POST", "/api/chat", {"message": "second"})
                )
                d2.wait(10)
            th1.join(10)
        self.assertTrue(d2.is_set() and d1.is_set())
        # the model call of the second request happened only after the first
        # stream finished — i.e. at least 0.4s after t0 (serialized), not at
        # ~0.15s (racing)
        self.assertGreaterEqual(time.monotonic() - t0, 0.38)
        self.assertTrue(m_chat.called)

    def test_two_json_generations_are_serialized(self):
        calls = []

        def slow_chat(msgs, cfg, cancel=None):
            calls.append(time.monotonic())
            time.sleep(0.3)
            return "ok"

        t0 = time.monotonic()
        with mock.patch.object(llm, "chat", side_effect=slow_chat):
            th1, d1 = _run(
                lambda: api.handle("POST", "/api/chat", {"message": "first"})
            )
            time.sleep(0.1)
            th2, d2 = _run(
                lambda: api.handle("POST", "/api/chat", {"message": "second"})
            )
            d1.wait(10)
            d2.wait(10)
        self.assertEqual(len(calls), 2)
        # the second model call started only after the first finished
        self.assertGreaterEqual(calls[1] - calls[0], 0.28)
        self.assertGreaterEqual(time.monotonic() - t0, 0.55)

    def test_non_generation_post_is_not_queued(self):
        # /api/config must stay responsive while a generation is in flight
        held = threading.Event()
        release = threading.Event()

        def slow_stream(msgs, cfg, on_delta=None, cancel=None):
            held.set()
            release.wait(10)
            return "ok"

        with mock.patch.object(llm, "stream_chat", side_effect=slow_stream):
            th1, _ = _run(
                lambda: api.handle_stream(
                    "POST",
                    "/api/generate/stream",
                    {"op": "chat", "message": "first"},
                    emit=lambda *a: None,
                )
            )
            self.assertTrue(held.wait(5))
            t0 = time.monotonic()
            res = api.handle("POST", "/api/config", {"lang": "en"})
            self.assertLess(time.monotonic() - t0, 0.5)  # answered at once
            self.assertTrue(res["ok"])
            release.set()
            th1.join(10)


class MutationGateTests(unittest.TestCase):
    """BE-6: memory/scene/characters mutations and exports are refused (409)
    while a generation holds the lock — same contract as history/lorebook."""

    def test_mutations_and_exports_refused_while_generating(self):
        self.assertTrue(api._GEN_LOCK.acquire(blocking=False))
        try:
            for path, body in (
                ("/api/memory", {"memory": {}}),
                ("/api/memory/clear", {}),
                ("/api/scene", {"present": []}),
                ("/api/characters/active", {"id": "cx"}),
                ("/api/characters/update", {"id": "cx", "fields": {}}),
                ("/api/characters/duplicate", {"id": "cx"}),
                ("/api/characters/delete", {"id": "cx"}),
                ("/api/characters/library/delete", {"id": "cx"}),
                ("/api/export", {}),
                ("/api/backup/export", {}),
            ):
                with self.assertRaises(api.ApiError) as cm:
                    api.handle("POST", path, body)
                self.assertEqual(cm.exception.code, 409, path)
                self.assertEqual(cm.exception.key, "err.generation_busy", path)
        finally:
            api._GEN_LOCK.release()
        # with the lock free the same routes answer normally again
        api.handle("POST", "/api/memory/clear", {})


class ProfileSwitchRaceTests(unittest.TestCase):
    """A profile switch while the model is generating must never split a turn
    across two histories. The API refuses it (409); even a direct store
    re-bind leaves the reply in the chat that asked for it."""

    def setUp(self):
        self.pid_a = storage.active_profile_id()
        storage.activate_profile(self.pid_a)
        storage.history_store.set([])
        storage.lorebook_store.set([])
        storage.config_store.update(
            lambda d: d.update(mock=True, api_url="http://127.0.0.1:1/v1")
        )
        self.pid_b = storage.create_profile("GenQueue B", "story")
        storage.activate_profile(self.pid_a)
        self.addCleanup(self._cleanup)

    def _cleanup(self):
        try:
            storage.activate_profile(self.pid_a)
            storage.delete_profile(self.pid_b)
        except ValueError:
            pass

    @staticmethod
    def _slow_chat(started, release, reply):
        def slow(msgs, cfg, cancel=None):
            started.set()
            release.wait(10)
            return reply

        return slow

    def test_switch_is_refused_while_generation_runs(self):
        started, release = threading.Event(), threading.Event()
        out = {}
        try:
            with mock.patch.object(
                llm,
                "chat",
                side_effect=self._slow_chat(started, release, "reply from A"),
            ):
                th, done = _run(
                    lambda: out.setdefault(
                        "r", api.handle("POST", "/api/chat", {"message": "from A"})
                    )
                )
                self.assertTrue(started.wait(5))
                with self.assertRaises(api.ApiError) as cm:
                    api.handle("POST", "/api/profile/switch", {"id": self.pid_b})
                self.assertEqual(cm.exception.code, 409)
                self.assertEqual(cm.exception.key, "err.generation_busy")
                self.assertEqual(storage.active_profile_id(), self.pid_a)
                release.set()
                self.assertTrue(done.wait(10))
                th.join(10)
        finally:
            release.set()

        self.assertEqual(out["r"]["reply"], "reply from A")
        a = storage.read_profile_file(self.pid_a, "history")
        b = storage.read_profile_file(self.pid_b, "history")
        self.assertEqual([m["content"] for m in a], ["from A", "reply from A"])
        self.assertEqual(b, [])
        # the queue is free again: the switch is accepted after the turn
        api.handle("POST", "/api/profile/switch", {"id": self.pid_b})
        self.assertEqual(storage.active_profile_id(), self.pid_b)

    def test_direct_rebind_mid_generation_keeps_reply_in_origin(self):
        started, release = threading.Event(), threading.Event()
        try:
            with mock.patch.object(
                llm,
                "chat",
                side_effect=self._slow_chat(started, release, "reply from A"),
            ):
                th, done = _run(
                    lambda: api.handle("POST", "/api/chat", {"message": "from A"})
                )
                self.assertTrue(started.wait(5))
                # bypass the API guard on purpose: the global stores now
                # point at B, but the generation captured A's store.
                storage.activate_profile(self.pid_b)
                release.set()
                self.assertTrue(done.wait(10))
                th.join(10)
        finally:
            release.set()

        a = storage.read_profile_file(self.pid_a, "history")
        b = storage.read_profile_file(self.pid_b, "history")
        self.assertEqual([m["content"] for m in a], ["from A", "reply from A"])
        self.assertEqual(b, [])


if __name__ == "__main__":
    unittest.main()
