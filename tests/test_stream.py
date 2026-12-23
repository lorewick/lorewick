"""Streaming transport: SSE parsing, plain-JSON tolerance, 400 fallback,
fail-fast after the first delta (a retry would duplicate text)."""

import unittest
from unittest import mock

from server import llm
from tests.helpers import MockModelServer


def _cfg(url, **kw):
    cfg = {"mock": False, "api_url": url, "model": "test-model"}
    cfg.update(kw)
    return cfg


class SseHappyPathTests(unittest.TestCase):
    def test_deltas_stream_and_reassemble(self):
        pieces = ["Once ", "upon ", "a time"]
        srv = MockModelServer(sse_pieces=pieces).start()
        self.addCleanup(srv.stop)
        deltas = []
        text = llm.stream_chat(
            [{"role": "user", "content": "hi"}], _cfg(srv.url), on_delta=deltas.append
        )
        self.assertEqual(text, "".join(pieces))
        self.assertEqual(deltas, pieces)  # one callback per frame, in order

    def test_request_actually_asks_for_stream(self):
        srv = MockModelServer().start()
        self.addCleanup(srv.stop)
        llm.stream_chat([{"role": "user", "content": "hi"}], _cfg(srv.url))
        payload, headers = srv.last_post()
        self.assertTrue(payload["stream"])
        self.assertEqual(headers.get("Content-Type"), "application/json")

    def test_api_key_header_on_stream(self):
        srv = MockModelServer().start()
        self.addCleanup(srv.stop)
        llm.stream_chat(
            [{"role": "user", "content": "hi"}], _cfg(srv.url, api_key="k123")
        )
        _, headers = srv.last_post()
        self.assertEqual(headers.get("Authorization"), "Bearer k123")


class FallbackTests(unittest.TestCase):
    def test_reject400_falls_back_to_plain_completion(self):
        srv = MockModelServer(
            completion="Plain fallback text", stream_mode="reject400"
        ).start()
        self.addCleanup(srv.stop)
        deltas = []
        text = llm.stream_chat(
            [{"role": "user", "content": "hi"}], _cfg(srv.url), on_delta=deltas.append
        )
        self.assertEqual(text, "Plain fallback text")
        self.assertEqual(deltas, ["Plain fallback text"])  # whole reply as one delta
        posts = [r for r in srv.requests if r[0] == "POST"]
        self.assertEqual(len(posts), 2)  # stream attempt + fallback
        self.assertTrue(posts[0][2]["stream"])  # first asked for streaming
        self.assertFalse(posts[1][2]["stream"])  # fallback did not

    def test_server_ignoring_stream_answers_plain_json(self):
        srv = MockModelServer(
            completion="JSON despite stream", stream_mode="plain"
        ).start()
        self.addCleanup(srv.stop)
        deltas = []
        text = llm.stream_chat(
            [{"role": "user", "content": "hi"}], _cfg(srv.url), on_delta=deltas.append
        )
        self.assertEqual(text, "JSON despite stream")
        self.assertEqual(deltas, ["JSON despite stream"])


class FailFastTests(unittest.TestCase):
    def test_no_retry_after_first_delta(self):
        calls = {"n": 0}

        def _flaky(url, payload, timeout, cfg, on_delta, cancel=None):
            calls["n"] += 1
            on_delta("partial ")  # a token reached the user…
            raise OSError("connection dropped")  # …then the stream died

        with mock.patch.object(llm, "_stream_request", side_effect=_flaky):
            with self.assertRaises(llm.LLMError):
                llm.stream_chat(
                    [{"role": "user", "content": "hi"}],
                    _cfg("http://127.0.0.1:1/v1"),
                    retries=3,
                )
        self.assertEqual(calls["n"], 1)  # exactly one attempt — no duplicated text

    def test_server_error_exhausts_retries(self):
        srv = MockModelServer(post_error=500).start()
        self.addCleanup(srv.stop)
        with self.assertRaises(llm.LLMError):
            llm.stream_chat(
                [{"role": "user", "content": "hi"}], _cfg(srv.url), retries=1
            )
        posts = [r for r in srv.requests if r[0] == "POST"]
        self.assertEqual(len(posts), 1)  # retries=1 → one attempt, then give up


class DeltaExtractionTests(unittest.TestCase):
    def test_delta_and_message_shapes(self):
        self.assertEqual(
            llm._extract_delta({"choices": [{"delta": {"content": "x"}}]}), "x"
        )
        self.assertEqual(
            llm._extract_delta({"choices": [{"message": {"content": "y"}}]}), "y"
        )

    def test_garbage_is_tolerated(self):
        for bad in ({}, {"choices": []}, {"choices": [{}]}, None, "not-a-dict", 42):
            self.assertEqual(llm._extract_delta(bad), "")


if __name__ == "__main__":
    unittest.main()
