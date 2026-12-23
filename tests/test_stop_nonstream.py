"""POST /api/stop must also work for non-streaming generations.

Regression cover for the "stop is a no-op outside SSE" bug: the non-stream
path (JSON /api/chat, the wizard question, the fact extractor) used to run
llm.chat() without a cancel token, so a stop press did nothing and the
generation lock stayed held for the full timeout + retries (minutes). Now:
every locked request carries a token, the blocking request runs where the
stop flag is polled, and a cancelled request settles as {"stopped": true}.
"""

import threading
import time
import unittest
from unittest import mock

from server import api, llm, storage, wizard
from tests.helpers import MockModelServer


class NonStreamStopTest(unittest.TestCase):
    def setUp(self):
        self._cfg = storage.config_store.get()
        self._hist = storage.history_store.get()
        self.addCleanup(lambda: storage.config_store.set(self._cfg))
        self.addCleanup(lambda: storage.history_store.set(self._hist))

    def _slow_cfg(self, srv):
        cfg = dict(self._cfg)
        cfg.update(mock=False, api_url=srv.url, model="test-model")
        storage.config_store.set(cfg)
        return cfg

    def test_pre_cancelled_token_never_requests(self):
        tok = llm.CancelToken()
        tok.cancel()
        with self.assertRaises(llm.Cancelled):
            llm.chat([{"role": "user", "content": "hi"}], self._cfg, cancel=tok)

    def test_ambient_token_cancels_without_explicit_param(self):
        tok = llm.CancelToken()
        tok.cancel()
        llm.set_cancel_token(tok)
        self.addCleanup(llm.clear_cancel_token)
        with self.assertRaises(llm.Cancelled):
            llm.chat([{"role": "user", "content": "hi"}], self._cfg)

    def test_stop_interrupts_json_chat_fast(self):
        # a non-stream server that stays silent for 30s (like a real local
        # model): the stop must free the request in ~instantly, not in 30s
        srv = MockModelServer(completion="slow answer", completion_delay=30).start()
        self.addCleanup(srv.stop)
        self._slow_cfg(srv)

        hist_before = len(storage.history_store.get())
        result = {}

        def run():
            result["r"] = api.handle("POST", "/api/chat", {"message": "hi"})

        t0 = time.monotonic()
        th = threading.Thread(target=run)
        th.start()

        # wait until the request actually reached the (sleeping) server
        deadline = time.time() + 5
        while time.time() < deadline:
            if srv.requests:
                break
            time.sleep(0.02)
        self.assertEqual(api.stop_generations(), 1)
        th.join(10)
        elapsed = time.monotonic() - t0

        self.assertFalse(th.is_alive())
        self.assertLess(elapsed, 20)  # far below the 30s server silence
        self.assertTrue(result["r"].get("stopped"))
        self.assertTrue(result["r"].get("user_kept"))
        # stopping before any content must NOT delete the user's message
        hist = storage.history_store.get()
        self.assertEqual(len(hist), hist_before + 1)
        self.assertEqual(hist[-1]["role"], "user")
        self.assertEqual(hist[-1]["content"], "hi")

    def test_stop_interrupts_wizard_question_gracefully(self):
        # the wizard question also blocks on the generation lock: a stop must
        # end it quickly and the wizard must keep working (backup question)
        srv = MockModelServer(completion="slow answer", completion_delay=30).start()
        self.addCleanup(srv.stop)
        self._slow_cfg(srv)
        wizard.reset()
        self.addCleanup(wizard.reset)

        result = {}

        def run():
            result["r"] = api.handle(
                "POST", "/api/wizard/chat", {"message": "a hero named Vale"}
            )

        t0 = time.monotonic()
        th = threading.Thread(target=run)
        th.start()
        deadline = time.time() + 5
        while time.time() < deadline:
            if srv.requests:
                break
            time.sleep(0.02)
        api.stop_generations()
        th.join(10)
        elapsed = time.monotonic() - t0

        self.assertFalse(th.is_alive())
        self.assertLess(elapsed, 20)
        r = result["r"]
        self.assertTrue(r["ok"])
        # the dialogue continues: user message + a (backup) wizard answer
        roles = [m["role"] for m in r["wizard_chat"]]
        self.assertEqual(roles[-2:], ["user", "assistant"])
        self.assertTrue(r["wizard_chat"][-1]["content"].strip())

    def test_cancelled_generation_settles_as_stopped(self):
        # whatever raises Cancelled inside a locked request, the client gets
        # a clean stopped result — never a 500
        def cancel_now(msgs, cfg, cancel=None, **kw):
            if cancel is not None:
                cancel.cancel()
            raise llm.Cancelled("")

        with mock.patch.object(llm, "chat", side_effect=cancel_now):
            r = api.handle("POST", "/api/chat", {"message": "hi"})
        self.assertTrue(r["stopped"])
        self.assertEqual(r["reply"], "")
        self.assertTrue(r.get("user_kept"))
        hist = storage.history_store.get()
        self.assertEqual(hist[-1]["role"], "user")
        self.assertEqual(hist[-1]["content"], "hi")

    def test_lock_released_after_stop(self):
        # the whole point of the cancel plumbing: the generation lock is
        # free right after the stop, so the next generation starts at once
        srv = MockModelServer(completion="slow", completion_delay=30).start()
        self.addCleanup(srv.stop)
        self._slow_cfg(srv)

        th = threading.Thread(
            target=lambda: api.handle("POST", "/api/chat", {"message": "hi"})
        )
        th.start()
        deadline = time.time() + 5
        while time.time() < deadline:
            if srv.requests:
                break
            time.sleep(0.02)
        api.stop_generations()
        th.join(10)

        # a second request must not queue behind the cancelled one: point the
        # config at a fast completion and time it
        fast = MockModelServer(completion="fast").start()
        self.addCleanup(fast.stop)
        cfg = dict(self._cfg)
        cfg.update(mock=False, api_url=fast.url, model="test-model")
        storage.config_store.set(cfg)
        t0 = time.monotonic()
        r = api.handle("POST", "/api/chat", {"message": "again"})
        self.assertLess(time.monotonic() - t0, 5)
        self.assertEqual(r["reply"], "fast")


if __name__ == "__main__":
    unittest.main()
