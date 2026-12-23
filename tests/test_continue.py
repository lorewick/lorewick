"""Truncated replies: finish_reason detection, auto-continue and Continue button API."""

import unittest
from unittest import mock

from server import api, llm, storage
from tests.helpers import MockModelServer


class ContinueBase(unittest.TestCase):
    def setUp(self):
        self.prev_active = storage.active_profile_id()
        self._saved_cfg = storage.config_store.get()
        storage.activate_profile(self.prev_active)
        storage.history_store.set([])
        storage.lorebook_store.set([])
        storage.clear_recap()
        self.servers = []

    def tearDown(self):
        for s in self.servers:
            s.stop()
        storage.config_store.set(self._saved_cfg)
        storage.activate_profile(self.prev_active)
        storage.history_store.set([])
        storage.clear_recap()

    def _server(self, **kw):
        srv = MockModelServer(**kw).start()
        self.servers.append(srv)
        storage.config_store.update(
            lambda d: d.update(
                mock=False,
                api_url=srv.url,
                api_key="",
                model="test-model",
                lang="en",
                story_lang="",
                max_history_msgs=40,
                max_tokens=1024,
            )
        )
        return srv


class FinishReasonTests(ContinueBase):
    def test_chat_reads_finish_reason(self):
        srv = self._server(completion="short", finish_reasons=["length"])
        cfg = storage.config_store.get()
        llm.chat([{"role": "user", "content": "hi"}], cfg)
        self.assertEqual(llm.last_finish_reason(), "length")
        self.assertTrue(srv.requests)

    def test_stream_reads_finish_reason(self):
        self._server(sse_pieces=["a", "b"], finish_reasons=["length"])
        cfg = storage.config_store.get()
        llm.stream_chat([{"role": "user", "content": "hi"}], cfg)
        self.assertEqual(llm.last_finish_reason(), "length")


class AutoContinueTests(ContinueBase):
    def test_auto_continues_until_stop(self):
        srv = self._server(
            completion=["Part one", " part two"],
            finish_reasons=["length", "stop"],
        )
        r = api.handle("POST", "/api/chat", {"message": "hi"})
        self.assertEqual(r["reply"], "Part one part two")
        self.assertNotIn("truncated", r)
        hist = storage.history_store.get()
        self.assertEqual(hist[-1]["content"], "Part one part two")
        self.assertNotIn("truncated", hist[-1])
        posts = [p for m, _path, p, _h in srv.requests if m == "POST"]
        self.assertEqual(len(posts), 2)
        last_msgs = posts[-1]["messages"]
        self.assertEqual(last_msgs[-2]["role"], "assistant")
        self.assertEqual(last_msgs[-2]["content"], "Part one")
        self.assertIn("Continue the unfinished reply", last_msgs[-1]["content"])

    def test_marks_truncated_after_max_auto_rounds(self):
        srv = self._server(
            completion=["one", " two", " three", " tail"],
            finish_reasons=["length", "length", "length", "stop"],
        )
        r = api.handle("POST", "/api/chat", {"message": "hi"})
        self.assertEqual(r["reply"], "one two three")
        self.assertTrue(r["truncated"])
        hist = storage.history_store.get()
        self.assertEqual(hist[-1]["content"], "one two three")
        self.assertTrue(hist[-1]["truncated"])
        self.assertEqual(
            len([1 for m, *_ in srv.requests if m == "POST"]),
            1 + api.MAX_AUTO_CONTINUE,
        )

    def test_stream_auto_continue(self):
        calls = {"n": 0}

        def fake_stream(msgs, cfg, on_delta=None, cancel=None, **kw):
            calls["n"] += 1
            if calls["n"] == 1:
                llm.set_last_finish_reason("length")
                on_delta("A")
                return "A"
            llm.set_last_finish_reason("stop")
            on_delta(" B")
            return " B"

        frames = []

        def emit(kind, data):
            frames.append((kind, data))

        with mock.patch.object(llm, "stream_chat", side_effect=fake_stream):
            api.handle_stream(
                "POST", "/api/generate/stream", {"op": "chat", "message": "hi"}, emit
            )
        done = [d for k, d in frames if k == "done"][-1]
        self.assertEqual(done["text"], "A B")
        deltas = "".join(d["text"] for k, d in frames if k == "delta")
        self.assertEqual(deltas, "A B")
        self.assertEqual(len(storage.history_store.get()), 2)

    def test_mock_reply_is_not_truncated(self):
        storage.config_store.update(lambda d: d.update(mock=True))
        r = api.handle("POST", "/api/chat", {"message": "hi"})
        self.assertIn("[mock]", r["reply"])
        self.assertNotIn("truncated", r)


class ManualContinueTests(ContinueBase):
    def _seed_truncated(self):
        storage.append_message("user", "tell me")
        storage.append_message("assistant", "one two three", truncated=True)

    def test_manual_continue_appends_to_same_message(self):
        self._seed_truncated()
        srv = self._server(completion=" tail", finish_reasons=["stop"])
        hist = storage.history_store.get()
        r = api.handle("POST", "/api/history/continue", {"id": hist[-1]["id"]})
        self.assertEqual(r["content"], "one two three tail")
        self.assertFalse(r["truncated"])
        hist2 = storage.history_store.get()
        self.assertEqual(len(hist2), 2)
        self.assertEqual(hist2[-1]["content"], "one two three tail")
        self.assertNotIn("truncated", hist2[-1])
        posts = [p for m, _p, p, _h in srv.requests if m == "POST"]
        self.assertEqual(len(posts), 1)
        self.assertIn(
            "Continue the unfinished reply", posts[0]["messages"][-1]["content"]
        )

    def test_manual_continue_works_without_truncated_flag(self):
        storage.append_message("user", "tell me")
        storage.append_message("assistant", "Hello")
        self._server(completion=" world", finish_reasons=["stop"])
        r = api.handle("POST", "/api/history/continue", {})
        self.assertEqual(r["content"], "Hello world")

    def test_continue_updates_selected_variant(self):
        storage.history_store.set(
            [
                {"id": "u1", "role": "user", "content": "hi", "ts": 1.0},
                {
                    "id": "a1",
                    "role": "assistant",
                    "content": "v2",
                    "ts": 2.0,
                    "variants": ["v1", "v2"],
                    "variant_index": 1,
                    "truncated": True,
                },
            ]
        )
        self._server(completion=" more", finish_reasons=["stop"])
        api.handle("POST", "/api/history/continue", {"id": "a1"})
        m = storage.history_store.get()[-1]
        self.assertEqual(m["content"], "v2 more")
        self.assertEqual(m["variants"], ["v1", "v2 more"])
        self.assertEqual(m["variant_index"], 1)
        self.assertNotIn("truncated", m)

    def test_continue_errors(self):
        self._server(completion="x", finish_reasons=["stop"])
        with self.assertRaises(api.ApiError) as cm:
            api.handle("POST", "/api/history/continue", {})
        self.assertEqual(cm.exception.code, 400)
        storage.append_message("user", "hi")
        storage.append_message("assistant", "partial", truncated=True)
        with self.assertRaises(api.ApiError) as cm:
            api.handle("POST", "/api/history/continue", {"id": "not-the-last"})
        self.assertEqual(cm.exception.code, 400)

    def test_continue_failure_leaves_message_untouched(self):
        self._seed_truncated()
        with mock.patch.object(llm, "chat", side_effect=llm.LLMError("down")):
            with self.assertRaises(llm.LLMError):
                api.handle("POST", "/api/history/continue", {})
        hist = storage.history_store.get()
        self.assertEqual(hist[-1]["content"], "one two three")
        self.assertTrue(hist[-1]["truncated"])

    def test_continue_waits_for_active_generation(self):
        self._seed_truncated()
        import threading
        import time

        started, release = threading.Event(), threading.Event()
        calls = {"n": 0}

        def fake_chat(msgs, cfg=None, cancel=None):
            calls["n"] += 1
            if calls["n"] == 1:
                started.set()
                release.wait(10)
                return "generated"
            llm.set_last_finish_reason("stop")
            return " tail"

        result = {}

        def run_chat():
            result["chat"] = api.handle("POST", "/api/chat", {"message": "hi"})

        def run_continue():
            result["cont"] = api.handle("POST", "/api/history/continue", {})

        with mock.patch.object(llm, "chat", side_effect=fake_chat):
            t_chat = threading.Thread(target=run_chat)
            t_chat.start()
            self.assertTrue(started.wait(5))
            t_cont = threading.Thread(target=run_continue)
            t_cont.start()
            time.sleep(0.1)
            self.assertNotIn("cont", result)  # serialized behind the chat turn
            release.set()
            t_chat.join(10)
            t_cont.join(10)
        self.assertIn("cont", result)
        self.assertTrue(result["cont"]["content"].endswith("tail"))


if __name__ == "__main__":
    unittest.main()
