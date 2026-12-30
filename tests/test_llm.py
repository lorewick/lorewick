"""LLM client: URL validation, payload building, mock mode, retries, headers."""

import json
import re
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

from server import llm
from tests.helpers import MockModelServer


class UrlValidationTests(unittest.TestCase):
    def test_missing_url(self):
        with self.assertRaises(llm.LLMError):
            llm._require_url({})
        with self.assertRaises(llm.LLMError):
            llm._require_url({"api_url": "   "})

    def test_only_http_https(self):
        with self.assertRaises(llm.LLMError):
            llm._require_url({"api_url": "ftp://127.0.0.1:1234/v1"})
        with self.assertRaises(llm.LLMError):
            llm._require_url({"api_url": "localhost:1234/v1"})

    def test_trailing_slash_stripped(self):
        self.assertEqual(
            llm._require_url({"api_url": "http://127.0.0.1:1234/v1/"}),
            "http://127.0.0.1:1234/v1",
        )


class PayloadTests(unittest.TestCase):
    def test_defaults(self):
        p = llm.build_payload([], {}, stream=False)
        self.assertEqual(p["model"], "local-model")
        self.assertEqual(p["temperature"], 0.9)
        self.assertEqual(p["max_tokens"], 1024)
        self.assertFalse(p["stream"])

    def test_optional_sampling_only_when_meaningful(self):
        p = llm.build_payload(
            [],
            {"top_p": 0, "frequency_penalty": 0.0, "presence_penalty": None},
            stream=True,
        )
        self.assertNotIn("top_p", p)
        self.assertNotIn("frequency_penalty", p)
        self.assertNotIn("presence_penalty", p)
        p2 = llm.build_payload(
            [], {"top_p": 0.95, "frequency_penalty": 0.2}, stream=True
        )
        self.assertEqual(p2["top_p"], 0.95)
        self.assertEqual(p2["frequency_penalty"], 0.2)
        self.assertTrue(p2["stream"])

    def test_model_and_messages_passed_through(self):
        msgs = [{"role": "user", "content": "hi"}]
        p = llm.build_payload(msgs, {"model": "gemma-x"}, stream=False)
        self.assertEqual(p["model"], "gemma-x")
        self.assertEqual(p["messages"], msgs)


class MockTests(unittest.TestCase):
    def test_mock_chat_is_marked_and_localized(self):
        msgs = [
            {"role": "system", "content": "sys"},
            {"role": "user", "content": "привет"},
        ]
        en = llm.chat(msgs, {"mock": True, "lang": "en"})
        ru = llm.chat(msgs, {"mock": True, "lang": "ru"})
        for text in (en, ru):
            self.assertIn("[mock]", text)  # language-neutral marker tests match on
        self.assertIn("(6 chars)", en)  # len("привет") == 6
        self.assertIn("[mock]", ru)

    def test_mock_chat_reports_context_sizes(self):
        msgs = [
            {"role": "system", "content": "A" * 10},
            {"role": "user", "content": "B" * 5},
        ]
        text = llm.chat(msgs, {"mock": True, "lang": "en"})
        self.assertIn("(5 chars)", text)  # last user message length
        self.assertIn("(10 chars", text)  # system context length

    def test_mock_follows_story_lang_override(self):
        msgs = [{"role": "user", "content": "hi"}]
        override = llm.chat(msgs, {"mock": True, "lang": "en", "story_lang": "ru"})
        self.assertIn("Я получил", override)  # override wins over lang
        follow_en = llm.chat(msgs, {"mock": True, "lang": "en", "story_lang": ""})
        self.assertIn("received your message", follow_en)  # "" → follow lang
        follow_ru = llm.chat(msgs, {"mock": True, "lang": "ru", "story_lang": ""})
        self.assertIn("Я получил", follow_ru)

    def test_mock_stream_deltas_reconstruct_the_reply(self):
        msgs = [{"role": "user", "content": "stream me"}]
        deltas = []
        text = llm.stream_chat(
            msgs, {"mock": True, "lang": "en"}, on_delta=deltas.append
        )
        self.assertGreater(len(deltas), 1)  # streamed in pieces, not one blob
        self.assertEqual("".join(deltas), text)  # pieces reassemble exactly
        self.assertIn("[mock]", text)

    def test_mock_chunks_are_word_aligned(self):
        text = "one two three four five six seven eight nine ten"
        chunks = llm._mock_chunks(text, size=32)
        self.assertEqual(" ".join(" ".join(chunks).split()), " ".join(text.split()))
        for c in chunks:
            self.assertFalse(c.startswith(" "))


class ListModelsTests(unittest.TestCase):
    def test_unreachable_returns_none(self):
        # port 1 is reserved and never listening — connection refused is instant
        self.assertIsNone(llm.list_models({"api_url": "http://127.0.0.1:1/v1"}))

    def test_invalid_url_returns_none(self):
        self.assertIsNone(llm.list_models({"api_url": "no-scheme"}))
        self.assertIsNone(llm.list_models({}))

    def test_lists_models_from_server(self):
        srv = MockModelServer().start()
        self.addCleanup(srv.stop)
        self.assertEqual(
            llm.list_models({"api_url": srv.url}), ["test-model", "other-model"]
        )


class ModelCacheTests(unittest.TestCase):
    """P2-01: polling must not hammer an unreachable model server."""

    def setUp(self):
        llm._models_cache.clear()
        self.addCleanup(llm._models_cache.clear)
        self.calls = []
        self.fail_with = None  # set to make the fake transport raise
        real = llm._OPENER.open

        class _Resp:
            def read(self):
                return b'{"data": [{"id": "m-1"}, {"id": "m-2"}]}'

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

        def fake_urlopen(req, timeout=None):
            self.calls.append(req.full_url)
            if self.fail_with is not None:
                raise self.fail_with
            return _Resp()

        llm._OPENER.open = fake_urlopen
        self.addCleanup(setattr, llm._OPENER, "open", real)

    def test_second_call_served_from_cache(self):
        cfg = {"api_url": "http://127.0.0.1:9/v1"}
        self.assertEqual(llm.list_models(cfg), ["m-1", "m-2"])
        self.assertEqual(llm.list_models(cfg), ["m-1", "m-2"])
        self.assertEqual(len(self.calls), 1)  # no second HTTP request

    def test_force_bypasses_the_cache(self):
        cfg = {"api_url": "http://127.0.0.1:9/v1"}
        llm.list_models(cfg)
        llm.list_models(cfg, force=True)
        self.assertEqual(len(self.calls), 2)

    def test_entry_expires_after_ttl(self):
        cfg = {"api_url": "http://127.0.0.1:9/v1"}
        llm.list_models(cfg)
        # age the entry past the TTL instead of sleeping for real
        key = next(iter(llm._models_cache))
        ts, result = llm._models_cache[key]
        llm._models_cache[key] = (ts - llm._MODELS_TTL - 1, result)
        self.assertEqual(llm.list_models(cfg), ["m-1", "m-2"])
        self.assertEqual(len(self.calls), 2)

    def test_failures_are_cached_too(self):
        # the whole point: a dead server must not be re-probed every poll
        self.fail_with = ConnectionRefusedError("refused")
        cfg = {"api_url": "http://127.0.0.1:9/v1"}
        self.assertIsNone(llm.list_models(cfg))
        self.assertIsNone(llm.list_models(cfg))
        self.assertEqual(len(self.calls), 1)

    def test_different_urls_and_keys_do_not_share_entries(self):
        llm.list_models({"api_url": "http://127.0.0.1:9/v1"})
        llm.list_models({"api_url": "http://127.0.0.1:10/v1"})
        llm.list_models({"api_url": "http://127.0.0.1:9/v1", "api_key": "k-1"})
        self.assertEqual(len(self.calls), 3)
        # the raw API key never sits in a cache key
        self.assertNotIn("k-1", "".join(llm._models_cache))


class ChatHttpTests(unittest.TestCase):
    def test_plain_completion(self):
        srv = MockModelServer(completion="Once upon a time").start()
        self.addCleanup(srv.stop)
        cfg = {"mock": False, "api_url": srv.url, "model": "test-model"}
        self.assertEqual(
            llm.chat([{"role": "user", "content": "hi"}], cfg), "Once upon a time"
        )
        payload, headers = srv.last_post()
        self.assertFalse(payload["stream"])
        self.assertNotIn("Authorization", headers)  # no api_key — no header

    def test_api_key_bearer_header(self):
        srv = MockModelServer().start()
        self.addCleanup(srv.stop)
        cfg = {"mock": False, "api_url": srv.url, "api_key": "secret-key"}
        llm.chat([{"role": "user", "content": "hi"}], cfg)
        _, headers = srv.last_post()
        self.assertEqual(headers.get("Authorization"), "Bearer secret-key")

    def test_http_404_fails_fast_without_retry(self):
        # a 4xx is permanent: retries are pointless, exactly one request
        srv = MockModelServer(post_error=404).start()
        self.addCleanup(srv.stop)
        cfg = {"mock": False, "api_url": srv.url}
        with self.assertRaises(llm.LLMError):
            llm.chat([{"role": "user", "content": "hi"}], cfg, retries=3)
        posts = [r for r in srv.requests if r[0] == "POST"]
        self.assertEqual(len(posts), 1)  # one attempt, no retries

    def test_unreachable_raises_llm_error(self):
        cfg = {"mock": False, "api_url": "http://127.0.0.1:1/v1"}
        with self.assertRaises(llm.LLMError):
            llm.chat([{"role": "user", "content": "hi"}], cfg, retries=1)


class TransformTests(unittest.TestCase):
    def test_extract_entries_mock_returns_empty(self):
        self.assertEqual(llm.extract_entries("какой-то текст", {"mock": True}), [])

    def test_normalize_wizard_mock_falls_back_to_draft(self):
        raw = "Мир, где всё из стекла."
        entries = llm.normalize_wizard(raw, {"mock": True, "lang": "ru"})
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["content"], raw)  # the draft is never lost
        self.assertIn("Мастер", entries[0]["title"])

    def test_repair_json_array_tolerates_truncation(self):
        text = (
            'prefix [{"title": "A", "keys": ["a"], "content": "ca"}'
            ', {"title": "B", "keys": ["b"], "content": "cb"}], {"title": "cut'
        )
        entries = llm._repair_json_array(text)
        self.assertEqual([e["title"] for e in entries], ["A", "B"])

    def test_parse_entries_json_strict_array(self):
        text = 'here you go: [{"title": "X", "content": "c"}] hope it helps'
        self.assertEqual(llm._parse_entries_json(text)[0]["title"], "X")
        self.assertEqual(llm._parse_entries_json("no json here"), [])


_SUMMARIZE_CFG = {"lang": "en"}


class SummarizeMapReduceTests(unittest.TestCase):
    """Regression (BE-4): summarize() used to silently cut the input at
    12000 chars — with commit_story(clear_after=True) the tail of a long
    history was deleted without ever being summarized. Long transcripts
    must now be compressed piece by piece, keeping every message."""

    def test_short_transcript_single_call(self):
        calls = []

        def fake_chat(messages, cfg=None, **kw):
            calls.append(messages[0]["content"])
            return "chapter"

        with mock.patch.object(llm, "chat", side_effect=fake_chat):
            out = llm.summarize("User: hi\nAssistant: hello", cfg=_SUMMARIZE_CFG)
        self.assertEqual(out, "chapter")
        self.assertEqual(len(calls), 1)
        self.assertIn("User: hi", calls[0])

    def test_long_transcript_keeps_every_message(self):
        # 100 messages × ~210 chars ≈ 21k > 12000: the fake model
        # "compresses" by listing the event markers it sees; the final
        # chapter must carry ALL of them, in order.
        transcript = "\n".join(f"User: event {i} " + "x" * 200 for i in range(100))
        self.assertGreater(len(transcript), llm.SUMMARIZE_INPUT_CHARS)
        calls = []

        def fake_chat(messages, cfg=None, **kw):
            prompt = messages[0]["content"]
            calls.append(prompt)
            found = sorted({int(n) for n in re.findall(r"event (\d+)", prompt)})
            # keep the marker prefix so later reduce rounds still see them
            return "summary " + " ".join(f"event {n}" for n in found)

        with mock.patch.object(llm, "chat", side_effect=fake_chat):
            out = llm.summarize(transcript, cfg=_SUMMARIZE_CFG)
        self.assertGreaterEqual(len(calls), 3)  # pieces + final combine
        tokens = out.split()
        for i in range(100):
            self.assertIn(str(i), tokens)
        # order survived the map-reduce
        nums = [int(t) for t in tokens if t.isdigit()]
        self.assertEqual(nums, sorted(nums))
        # no single call ever exceeded the input budget (+prompt overhead)
        for prompt in calls:
            self.assertLess(len(prompt), llm.SUMMARIZE_INPUT_CHARS + 2000)

    def test_all_empty_replies_return_empty(self):
        with mock.patch.object(llm, "chat", return_value="  "):
            self.assertEqual(llm.summarize("x" * 30000, cfg=_SUMMARIZE_CFG), "")

    def test_non_compressing_model_raises_instead_of_looping(self):
        with mock.patch.object(llm, "chat", return_value="y" * 30000):
            with self.assertRaises(llm.LLMError):
                llm.summarize("x" * 30000, cfg=_SUMMARIZE_CFG)

    def test_split_transcript_preserves_text_and_budget(self):
        text = "a" * 25000
        pieces = llm._split_transcript(text, 12000)
        self.assertEqual("".join(pieces), text)
        self.assertTrue(all(len(p) <= 12000 for p in pieces))
        lines = "".join(f"User: line {i}\n" for i in range(1000))
        pieces = llm._split_transcript(lines, 500)
        self.assertEqual("".join(pieces), lines)
        self.assertTrue(all(len(p) <= 500 for p in pieces))
        # whole lines stay whole when they fit
        self.assertTrue(all(p.endswith("\n") for p in pieces))


class RedirectGuardTests(unittest.TestCase):
    """BE-5: a 3xx must never carry the API key to another origin, and a
    loopback connection must never leave loopback."""

    def _serve(self, handler_cls):
        srv = ThreadingHTTPServer(("127.0.0.1", 0), handler_cls)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.shutdown)
        self.addCleanup(srv.server_close)
        return srv

    @staticmethod
    def _bouncer(location):
        class Bouncer(BaseHTTPRequestHandler):
            def do_POST(self):
                self.send_response(302)
                self.send_header("Location", location)
                self.send_header("Content-Length", "0")
                self.end_headers()

            def log_message(self, *args):
                pass

        return Bouncer

    @staticmethod
    def _target(seen):
        class Target(BaseHTTPRequestHandler):
            def do_GET(self):
                # urllib turns a 302-after-POST into a GET
                seen["auth"] = self.headers.get("Authorization")
                body = json.dumps({"choices": [{"message": {"content": "ok"}}]}).encode(
                    "utf-8"
                )
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        return Target

    def _cfg(self, port):
        return {
            "mock": False,
            "api_url": f"http://127.0.0.1:{port}/v1",
            "api_key": "sk-secret",
            "model": "test-model",
        }

    def test_loopback_redirect_to_external_is_refused(self):
        srv = self._serve(self._bouncer("http://external.example.invalid/v1/chat"))
        cfg = self._cfg(srv.server_address[1])
        with self.assertRaises(urllib.error.HTTPError) as cm:
            llm._post_json(cfg["api_url"] + "/chat/completions", {}, cfg=cfg)
        self.assertEqual(cm.exception.code, 302)  # surfaced, not followed

    def test_redirect_between_loopback_hosts_drops_authorization(self):
        seen = {}
        target = self._serve(self._target(seen))
        # 127.0.0.1 -> localhost: both loopback (allowed), but a different
        # origin — the key must not travel
        location = f"http://localhost:{target.server_address[1]}/v1/chat"
        srv = self._serve(self._bouncer(location))
        cfg = self._cfg(srv.server_address[1])
        out = llm._post_json(cfg["api_url"] + "/chat/completions", {}, cfg=cfg)
        self.assertEqual(out["choices"][0]["message"]["content"], "ok")
        self.assertIsNone(seen["auth"])

    def test_same_host_redirect_keeps_authorization(self):
        seen = {}
        target = self._serve(self._target(seen))
        location = f"http://127.0.0.1:{target.server_address[1]}/v1/chat"
        srv = self._serve(self._bouncer(location))
        cfg = self._cfg(srv.server_address[1])
        llm._post_json(cfg["api_url"] + "/chat/completions", {}, cfg=cfg)
        self.assertEqual(seen["auth"], "Bearer sk-secret")


class CancelTimingTests(unittest.TestCase):
    """BE-8: stop must free the request even before response headers arrive,
    and must interrupt the retry backoff instead of holding the lock."""

    def _cfg(self, srv):
        return {
            "mock": False,
            "api_url": srv.url,
            "model": "test-model",
            "api_key": "sk-test",
        }

    def test_stop_during_header_wait_frees_request(self):
        # a non-streaming server stays silent for 10s before headers; the
        # old code published cancel.resp only AFTER urlopen returned, so
        # stop could not close anything and the socket lived on
        srv = MockModelServer(completion="late", completion_delay=10).start()
        self.addCleanup(srv.stop)
        tok = llm.CancelToken()
        result = {}

        def run():
            try:
                llm._post_json(
                    srv.url + "/chat/completions",
                    {"model": "test-model"},
                    cfg=self._cfg(srv),
                    cancel=tok,
                    timeout=30,
                )
            except llm.Cancelled:
                result["cancelled"] = True

        t = threading.Thread(target=run, daemon=True)
        t0 = time.monotonic()
        t.start()
        time.sleep(0.3)  # let the request enter the header wait
        tok.cancel()
        t.join(3)
        self.assertFalse(t.is_alive())
        self.assertTrue(result.get("cancelled"))
        self.assertLess(time.monotonic() - t0, 3)

    def test_stop_interrupts_retry_backoff(self):
        srv = MockModelServer(post_error=500).start()
        self.addCleanup(srv.stop)
        tok = llm.CancelToken()
        result = {}

        def run():
            try:
                llm.chat(
                    [{"role": "user", "content": "hi"}],
                    self._cfg(srv),
                    retries=3,
                    cancel=tok,
                )
            except llm.Cancelled:
                result["cancelled"] = True

        t = threading.Thread(target=run, daemon=True)
        t0 = time.monotonic()
        t.start()
        time.sleep(0.3)  # first attempt failed; now inside the 1s backoff
        tok.cancel()
        t.join(2)
        self.assertFalse(t.is_alive())
        self.assertTrue(result.get("cancelled"))
        self.assertLess(time.monotonic() - t0, 1.5)


class ExtractHardeningTests(unittest.TestCase):
    """The fact extractor must survive small models: no repetition penalties
    (they fight repeated JSON keys), a system message, known-entry context,
    and one retry when the answer parses to nothing."""

    def _cfg(self, srv, **extra):
        cfg = {"mock": False, "api_url": srv.url, "lang": "en"}
        cfg.update(extra)
        return cfg

    def test_penalties_zeroed_and_system_message_sent(self):
        srv = MockModelServer(completion='[{"title": "A", "content": "c"}]').start()
        self.addCleanup(srv.stop)
        entries = llm.extract_entries(
            "some source text",
            self._cfg(srv, frequency_penalty=0.2, presence_penalty=0.5),
        )
        self.assertEqual(entries[0]["title"], "A")
        payload, _ = srv.last_post()
        # zeroed penalties are simply not sent (build_payload skips <= 0)
        self.assertNotIn("frequency_penalty", payload)
        self.assertNotIn("presence_penalty", payload)
        self.assertEqual(payload["messages"][0]["role"], "system")

    def test_extract_prompt_uses_schema_placeholders_not_sample_characters(self):
        # Regression: the old prompt showed an "example answer" with a named
        # character and biography. Weak models copied it into the lorebook
        # even when the user never mentioned that character.
        for lang, schema, warning in (
            ("ru", "<заголовок>", "не создавай"),
            ("en", "<heading>", "do NOT invent"),
        ):
            srv = MockModelServer(completion="[]").start()
            self.addCleanup(srv.stop)
            llm.extract_entries(
                "пользователь описал только город и районы"
                if lang == "ru"
                else "the user described only the city and its districts",
                self._cfg(srv, lang=lang),
            )
            payload, _ = srv.last_post()
            prompt = payload["messages"][-1]["content"]
            self.assertIn(schema, prompt)
            self.assertIn(warning, prompt)
            for leaked in (
                "Вика",
                "Vika",
                "19-летняя",
                "19-year-old",
                "смекалистая",
                "loves to dominate",
                "Пример ответа",
                "Example answer",
            ):
                self.assertNotIn(leaked, prompt)

    def test_known_titles_appear_in_the_prompt(self):
        srv = MockModelServer(completion='[{"title": "Vika", "content": "c"}]').start()
        self.addCleanup(srv.stop)
        llm.extract_entries("текст", self._cfg(srv, lang="ru"), known="Вика, Город")
        payload, _ = srv.last_post()
        self.assertIn("Вика, Город", payload["messages"][-1]["content"])

    def test_existing_entries_appear_with_autonomous_update_rules(self):
        srv = MockModelServer(
            completion='[{"title": "Anna", "content": "changed"}]'
        ).start()
        self.addCleanup(srv.stop)
        llm.extract_entries(
            "Anna changed sides",
            self._cfg(srv),
            existing=[{"title": "Anna", "content": "Keeper of keys."}],
        )
        payload, _ = srv.last_post()
        prompt = payload["messages"][-1]["content"]
        self.assertIn("Anna: Keeper of keys.", prompt)
        self.assertIn("Current lorebook entries", prompt)
        self.assertIn("update them yourself", prompt)

    def test_retry_once_when_the_answer_parses_to_nothing(self):
        srv = MockModelServer(
            completion=[
                "нет json здесь",
                '[{"title": "A", "content": "c"}]',
            ]
        ).start()
        self.addCleanup(srv.stop)
        entries = llm.extract_entries("x" * 200, self._cfg(srv))
        self.assertEqual([e["title"] for e in entries], ["A"])
        posts = [r for r in srv.requests if r[0] == "POST"]
        self.assertEqual(len(posts), 2)  # first attempt + one retry
        self.assertIn("Reminder", posts[-1][2]["messages"][-1]["content"])

    def test_short_text_does_not_pay_for_a_retry(self):
        srv = MockModelServer(completion="no json here").start()
        self.addCleanup(srv.stop)
        self.assertEqual(llm.extract_entries("да, верно", self._cfg(srv)), [])
        posts = [r for r in srv.requests if r[0] == "POST"]
        self.assertEqual(len(posts), 1)  # one call only


class EmptyReplyRetryTests(unittest.TestCase):
    """Reasoning models (Qwen4/DeepSeek-R1…) can spend the whole max_tokens
    budget on thinking and return empty content. The client must grow the
    budget and retry rather than hand an empty reply up (which the API turns
    into a history rollback)."""

    def test_grow_max_tokens_doubles_then_caps(self):
        payload = {"max_tokens": 1024}
        self.assertTrue(llm._grow_max_tokens(payload))
        self.assertEqual(payload["max_tokens"], 2048)
        payload["max_tokens"] = llm._MAX_TOKENS_CAP
        self.assertFalse(llm._grow_max_tokens(payload))  # already at the cap
        self.assertEqual(payload["max_tokens"], llm._MAX_TOKENS_CAP)

    def test_chat_empty_reply_retries_with_larger_budget(self):
        srv = MockModelServer(completion=["", "Once upon a time"]).start()
        self.addCleanup(srv.stop)
        cfg = {"mock": False, "api_url": srv.url, "model": "qwen4-test"}
        text = llm.chat([{"role": "user", "content": "hi"}], cfg, retries=3)
        self.assertEqual(text, "Once upon a time")
        posts = [r for r in srv.requests if r[0] == "POST"]
        self.assertEqual(len(posts), 2)  # empty + one retry
        self.assertLess(posts[0][2]["max_tokens"], posts[1][2]["max_tokens"])

    def test_stream_empty_reply_retries_with_larger_budget(self):
        # an SSE stream with no content frames: every attempt comes back empty
        srv = MockModelServer(sse_pieces=[]).start()
        self.addCleanup(srv.stop)
        cfg = {"mock": False, "api_url": srv.url, "model": "qwen4-test"}
        with self.assertRaises(llm.LLMError):  # never got content
            llm.stream_chat([{"role": "user", "content": "hi"}], cfg, retries=2)
        posts = [r for r in srv.requests if r[0] == "POST"]
        self.assertEqual(len(posts), 2)
        self.assertLess(posts[0][2]["max_tokens"], posts[1][2]["max_tokens"])


if __name__ == "__main__":
    unittest.main()
