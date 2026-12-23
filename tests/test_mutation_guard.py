"""P1-06: data mutations are refused (409) while a generation is in flight.

History edit/delete/clear rewrite the transcript the generation appends to
(and rolls back on stop) — racing them could resurrect or drop the edited
messages. Lorebook add/update/delete and a settings reset mutate the same
profile state the turn is built from. The API refuses all of them with a
clear 409 (err.generation_busy); they succeed again once the turn is over.
"""

import threading
import time
import unittest
from unittest import mock

from server import api, llm, storage


def _run(fn):
    done = threading.Event()

    def wrap():
        try:
            fn()
        finally:
            done.set()

    th = threading.Thread(target=wrap)
    th.start()
    return th, done


class MutationGuardTests(unittest.TestCase):
    def setUp(self):
        storage.activate_profile(storage.active_profile_id())
        storage.history_store.set([])
        storage.lorebook_store.set([])
        storage.config_store.update(
            lambda d: d.update(mock=True, api_url="http://127.0.0.1:1/v1")
        )
        storage.append_message("user", "hello")
        storage.append_message("assistant", "hi there")

    def _busy_generation(self):
        """Start a slow generation that blocks until `release` is set."""
        started, release = threading.Event(), threading.Event()

        def slow(msgs, cfg, cancel=None):
            started.set()
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                if release.wait(0.02):
                    return "reply"
                stopped = getattr(cancel, "stopped", None)
                if stopped is not None and stopped.is_set():
                    raise llm.Cancelled("")
            return "reply"

        patcher = mock.patch.object(llm, "chat", side_effect=slow)
        patcher.start()
        self.addCleanup(patcher.stop)
        th, done = _run(lambda: api.handle("POST", "/api/chat", {"message": "next"}))
        return started, release, th, done

    def _assert_409(self, method, path, body):
        with self.assertRaises(api.ApiError) as cm:
            api.handle(method, path, body)
        self.assertEqual(cm.exception.code, 409)
        self.assertEqual(cm.exception.key, "err.generation_busy")

    def test_history_mutations_refused_while_generating(self):
        started, release, th, done = self._busy_generation()
        try:
            self.assertTrue(started.wait(5))
            h0 = storage.history_store.get()
            self._assert_409(
                "POST", "/api/history/edit", {"id": h0[0]["id"], "text": "x"}
            )
            self._assert_409("POST", "/api/history/delete", {"id": h0[0]["id"]})
            self._assert_409("POST", "/api/history/edit_last", {"text": "x"})
            self._assert_409("POST", "/api/history/clear", {})
            # nothing changed while the model was working (besides the
            # user message the generation itself appended at turn start)
            self.assertEqual(
                [m["content"] for m in storage.history_store.get()],
                ["hello", "hi there", "next"],
            )
        finally:
            release.set()
            self.assertTrue(done.wait(10))
            th.join(10)
        # after the turn: the very same edits succeed
        api.handle("POST", "/api/history/edit", {"id": h0[0]["id"], "text": "edited"})
        self.assertEqual(storage.history_store.get()[0]["content"], "edited")

    def test_lorebook_and_reset_refused_while_generating(self):
        started, release, th, done = self._busy_generation()
        try:
            self.assertTrue(started.wait(5))
            self._assert_409(
                "POST", "/api/lorebook/add", {"title": "T", "content": "C"}
            )
            self._assert_409("POST", "/api/settings/reset", {})
            self.assertEqual(storage.lorebook_store.get(), [])
            # reset must not have touched the config either
            self.assertEqual(storage.config_store.get()["mock"], True)
        finally:
            release.set()
            self.assertTrue(done.wait(10))
            th.join(10)
        api.handle("POST", "/api/lorebook/add", {"title": "T", "content": "C"})
        self.assertEqual(len(storage.lorebook_store.get()), 1)

    def test_config_and_stop_stay_responsive_while_generating(self):
        # the guard must not swallow the routes that have to stay live:
        # /api/config answered at once, /api/stop interrupts the generation
        started, release, th, done = self._busy_generation()
        try:
            self.assertTrue(started.wait(5))
            res = api.handle("POST", "/api/config", {"lang": "en"})
            self.assertTrue(res["ok"])
            api.handle("POST", "/api/stop", {})
            self.assertTrue(done.wait(10))
            th.join(10)
        finally:
            release.set()

    def test_edit_succeeds_when_nothing_is_generating(self):
        # the guard is only about concurrency: with an idle queue every
        # mutation goes through as before
        h = storage.history_store.get()
        res = api.handle("POST", "/api/history/edit", {"id": h[0]["id"], "text": "ok"})
        self.assertTrue(res["ok"])
        self.assertEqual(storage.history_store.get()[0]["content"], "ok")


if __name__ == "__main__":
    unittest.main()
