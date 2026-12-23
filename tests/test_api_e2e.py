"""API layer end-to-end: api.handle() contracts, the generation pipeline,
rollback guarantees, SSE frames via handle_stream().

The HTTP layer itself (status codes, guards) is covered in test_security.py.
Everything runs in mock mode against an isolated data directory.
"""

import unittest
from unittest import mock

from server import api, llm, lorebook, prompts, storage, wizard
from server.version import APP_VERSION


class ApiTestBase(unittest.TestCase):
    def setUp(self):
        # deterministic environment: mock mode, unreachable-but-instant URL
        # (nothing listens on port 1), English, empty profile state
        storage.config_store.update(
            lambda d: d.update(
                mock=True,
                lang="en",
                story_lang="",
                api_url="http://127.0.0.1:1/v1",
                api_key="",  # P1-12 tests set their own; never inherit one
                temperature=0.9,
                max_tokens=1024,
                max_history_msgs=40,
            )
        )
        storage.history_store.set([])
        storage.lorebook_store.set([])
        storage.connections_store.set([])  # no remembered servers leaking in
        wizard.reset()

    def seed(self, *pairs):
        for role, content in pairs:
            storage.append_message(role, content)
        return storage.history_store.get()


class StateTests(ApiTestBase):
    def test_state_shape(self):
        r = api.handle("GET", "/api/state", None)
        self.assertTrue(r["ok"])
        for key in (
            "config",
            "provider_online",
            "models",
            "profiles",
            "active_profile",
            "history",
            "lorebook",
            "wizard",
            "wizard_chat",
            "steps",
        ):
            self.assertIn(key, r)
        self.assertFalse(r["provider_online"])  # port 1 is closed
        self.assertEqual(r["app_version"], APP_VERSION)
        self.assertEqual(len(r["steps"]), 6)
        self.assertEqual(r["steps"][0]["key"], "world")

    def test_status_shape(self):
        r = api.handle("GET", "/api/status", None)
        self.assertTrue(r["ok"])
        self.assertEqual(r["history_len"], 0)
        self.assertEqual(r["lorebook_len"], 0)
        self.assertGreaterEqual(r["profiles"], 1)
        self.assertEqual(r["version"], 2)
        self.assertEqual(r["active_profile"], storage.active_profile_id())

    def test_journal_route(self):
        r = api.handle("GET", "/api/journal", None)
        self.assertIsInstance(r["journal"], list)


class ConfigTests(ApiTestBase):
    def test_lang_and_clamping(self):
        r = api.handle(
            "POST",
            "/api/config",
            {
                "lang": "ru",
                "temperature": 57,
                "max_tokens": -5,
                "max_history_msgs": 99999,
                "mock": True,
            },
        )
        cfg = r["config"]
        self.assertEqual(cfg["lang"], "ru")
        self.assertEqual(cfg["temperature"], 2.0)  # clamped to the range top
        self.assertEqual(cfg["max_tokens"], 1)  # clamped to the range bottom
        self.assertEqual(cfg["max_history_msgs"], 500)

    def test_bad_url_rejected(self):
        with self.assertRaises(api.ApiError):
            api.handle("POST", "/api/config", {"api_url": "not-a-url"})

    def test_invalid_number_keeps_previous(self):
        before = storage.config_store.get().get("temperature")
        r = api.handle("POST", "/api/config", {"temperature": "abc"})
        self.assertEqual(r["config"]["temperature"], before)

    def test_director_freq_validation(self):
        r = api.handle("POST", "/api/config", {"director_freq": "often"})
        self.assertEqual(r["config"]["director_freq"], "often")
        r2 = api.handle("POST", "/api/config", {"director_freq": "bogus"})
        self.assertEqual(r2["config"]["director_freq"], "often")
        api.handle("POST", "/api/config", {"director_freq": "off"})
        self.assertEqual(
            api.handle("GET", "/api/state", None)["config"]["director_freq"], "off"
        )
        api.handle("POST", "/api/config", {"director_freq": "sometimes"})

    def test_lang_ru_normalization(self):
        r = api.handle("POST", "/api/config", {"lang": "ru-RU"})
        self.assertEqual(r["config"]["lang"], "ru")
        r = api.handle("POST", "/api/config", {"lang": "pt_br"})
        self.assertEqual(r["config"]["lang"], "pt-BR")
        r = api.handle("POST", "/api/config", {"lang": "zh-CN"})
        self.assertEqual(r["config"]["lang"], "zh-Hans")
        api.handle("POST", "/api/config", {"lang": "en"})

    def test_tts_voice(self):
        r = api.handle("POST", "/api/config", {"tts_voice": "  ru-RU  "})
        self.assertEqual(r["config"]["tts_voice"], "ru-RU")
        r = api.handle("POST", "/api/config", {"tts_voice": "x" * 300})
        self.assertEqual(len(r["config"]["tts_voice"]), 200)
        r = api.handle("POST", "/api/config", {"tts_voice": ""})
        self.assertEqual(r["config"]["tts_voice"], "")

    def test_story_lang(self):
        api.handle("POST", "/api/config", {"lang": "en"})
        r = api.handle("POST", "/api/config", {"story_lang": "ru"})
        self.assertEqual(r["config"]["story_lang"], "ru")
        r = api.handle("POST", "/api/config", {"story_lang": "ja-JP"})
        self.assertEqual(r["config"]["story_lang"], "ja")
        api.handle("POST", "/api/config", {"story_lang": "ru"})
        self.assertEqual(r["config"]["lang"], "en")  # UI language untouched
        r = api.handle("POST", "/api/config", {"story_lang": "RU"})
        self.assertEqual(r["config"]["story_lang"], "ru")  # normalized
        r = api.handle("POST", "/api/config", {"story_lang": "xx"})
        self.assertEqual(r["config"]["story_lang"], "")  # invalid → follow UI
        r = api.handle("POST", "/api/config", {"story_lang": ""})
        self.assertEqual(r["config"]["story_lang"], "")


class ReasoningApiTests(ApiTestBase):
    def setUp(self):
        super().setUp()
        storage.config_store.update(
            lambda d: d.update(model="", thinking=None, reasoning_effort=None)
        )

    def tearDown(self):
        storage.config_store.update(
            lambda d: d.update(
                api_url="http://127.0.0.1:1/v1",
                model="",
                thinking=None,
                reasoning_effort=None,
            )
        )

    def test_reasoning_route(self):
        r = api.handle(
            "POST", "/api/reasoning", {"model": "unsloth/Qwen4-35B-A3B-GGUF"}
        )
        self.assertEqual(r["reasoning"], {"kind": "toggle", "value": None})
        r = api.handle("POST", "/api/reasoning", {"model": "gpt-5"})
        self.assertEqual(r["reasoning"]["kind"], "effort")
        self.assertIn("minimal", r["reasoning"]["levels"])
        r = api.handle("POST", "/api/reasoning", {"model": "llama-x"})
        self.assertIsNone(r["reasoning"])
        r = api.handle("POST", "/api/reasoning", {})
        self.assertIsNone(r["reasoning"])  # no model given, none configured

    def test_reasoning_preview_shows_stored_value(self):
        # regression: the endpoint used to ignore the stored config, so the
        # settings form always rendered "off"/"—" and a Save silently
        # clobbered the stored thinking/effort value with the default
        storage.config_store.update(
            lambda d: d.update(thinking=True, reasoning_effort="high")
        )
        r = api.handle(
            "POST", "/api/reasoning", {"model": "unsloth/Qwen4-35B-A3B-GGUF"}
        )
        self.assertEqual(r["reasoning"], {"kind": "toggle", "value": True})
        r = api.handle("POST", "/api/reasoning", {"model": "gpt-5"})
        self.assertEqual(r["reasoning"]["kind"], "effort")
        self.assertEqual(r["reasoning"]["value"], "high")
        r = api.handle("POST", "/api/reasoning", {"model": "llama-x"})
        self.assertIsNone(r["reasoning"])  # unknown model → no control
        # no override → the configured model decides
        storage.config_store.update(lambda d: d.update(model="qwen3-8b"))
        r = api.handle("POST", "/api/reasoning", {})
        self.assertEqual(r["reasoning"], {"kind": "toggle", "value": True})

    def test_thinking_validation(self):
        self.assertIs(
            api.handle("POST", "/api/config", {"thinking": True})["config"]["thinking"],
            True,
        )
        self.assertIs(
            api.handle("POST", "/api/config", {"thinking": False})["config"][
                "thinking"
            ],
            False,
        )
        self.assertIsNone(
            api.handle("POST", "/api/config", {"thinking": None})["config"]["thinking"]
        )
        # an invalid type keeps the previous value (like the numeric keys)
        before = storage.config_store.get()["thinking"]
        r = api.handle("POST", "/api/config", {"thinking": "yes"})
        self.assertEqual(r["config"]["thinking"], before)

    def test_effort_validation(self):
        r = api.handle("POST", "/api/config", {"reasoning_effort": "HIGH"})
        self.assertEqual(r["config"]["reasoning_effort"], "high")
        r = api.handle("POST", "/api/config", {"reasoning_effort": ""})
        self.assertIsNone(r["config"]["reasoning_effort"])
        before = storage.config_store.get()["reasoning_effort"]
        r = api.handle("POST", "/api/config", {"reasoning_effort": "bogus"})
        self.assertEqual(r["config"]["reasoning_effort"], before)

    def test_status_carries_model_and_reasoning(self):
        storage.config_store.update(lambda d: d.update(model="qwen3-8b", thinking=True))
        r = api.handle("GET", "/api/status", None)
        self.assertEqual(r["model"], "qwen3-8b")
        self.assertEqual(r["reasoning"], {"kind": "toggle", "value": True})

    def test_empty_url_allowed_when_ejecting(self):
        # the Eject button clears the connection: an empty URL must save,
        # and everything downstream stays coherent with "not connected"
        r = api.handle("POST", "/api/config", {"api_url": "", "model": ""})
        self.assertEqual(r["config"]["api_url"], "")
        st = api.handle("GET", "/api/status", None)
        self.assertFalse(st["provider_online"])
        self.assertIsNone(st["model"])
        self.assertIsNone(st["reasoning"])


class ScannerMemoryTests(ApiTestBase):
    """Saving a connection remembers the address for the local scan."""

    def test_loopback_url_is_remembered(self):
        api.handle("POST", "/api/config", {"api_url": "http://127.0.0.1:7777/v1"})
        self.assertIn("http://127.0.0.1:7777/v1", storage.connections_store.get())

    def test_remote_url_is_not_remembered(self):
        api.handle("POST", "/api/config", {"api_url": "http://example.com/v1"})
        self.assertEqual(storage.connections_store.get(), [])

    def test_empty_url_is_not_remembered(self):
        api.handle("POST", "/api/config", {"api_url": ""})
        self.assertEqual(storage.connections_store.get(), [])


class ChatPipelineTests(ApiTestBase):
    def test_chat_mock_flow(self):
        r = api.handle("POST", "/api/chat", {"message": "Начнём сцену."})
        self.assertIn("[mock]", r["reply"])
        self.assertTrue(r["id"])
        self.assertGreater(r["context_chars"], 0)
        hist = storage.history_store.get()
        self.assertEqual(len(hist), 2)
        self.assertEqual(hist[0]["role"], "user")
        self.assertEqual(hist[1]["role"], "assistant")
        self.assertEqual(hist[1]["content"], r["reply"])

    def test_empty_message_rejected(self):
        with self.assertRaises(api.ApiError):
            api.handle("POST", "/api/chat", {"message": "   "})
        self.assertEqual(storage.history_store.get(), [])

    def test_rollback_on_llm_error(self):
        with mock.patch.object(llm, "chat", side_effect=llm.LLMError("down")):
            with self.assertRaises(llm.LLMError):
                api.handle("POST", "/api/chat", {"message": "hi"})
        # the user message must not survive a failed generation
        self.assertEqual(storage.history_store.get(), [])

    def test_rollback_on_empty_reply(self):
        with mock.patch.object(llm, "chat", return_value="   "):
            with self.assertRaises(api.ApiError):
                api.handle("POST", "/api/chat", {"message": "hi"})
        self.assertEqual(storage.history_store.get(), [])

    def test_rollback_after_failed_turn_restores_exact_history(self):
        # a failed turn must leave the exact previous story back in place
        storage.config_store.update(lambda d: d.update(max_history_msgs=4))
        self.addCleanup(
            lambda: storage.config_store.update(lambda d: d.update(max_history_msgs=40))
        )
        before = self.seed(
            ("user", "m1"), ("assistant", "a1"), ("user", "m2"), ("assistant", "a2")
        )
        with mock.patch.object(llm, "chat", side_effect=llm.LLMError("down")):
            with self.assertRaises(llm.LLMError):
                api.handle("POST", "/api/chat", {"message": "m3"})
        after = storage.history_store.get()
        self.assertEqual(after, before)  # m3 gone, order intact
        # and the full history is kept on a successful turn despite the window
        r = api.handle("POST", "/api/chat", {"message": "m3"})
        self.assertTrue(r["id"])
        self.assertEqual(len(storage.history_store.get()), 6)

    def test_lorebook_injected_into_system_prompt(self):
        lorebook.add_entry("Башня", ["башня"], "Каменная башня на холме.")
        captured = []

        def fake_chat(msgs, cfg=None, **kw):
            captured.append(msgs)
            return "ok"

        with mock.patch.object(llm, "chat", side_effect=fake_chat):
            api.handle("POST", "/api/chat", {"message": "Дорога к башне"})
        system = captured[0][0]["content"]
        self.assertIn("Каменная башня на холме.", system)
        self.assertIn("Lorebook (active entries):", system)

    def test_language_note_appended_to_last_user_msg(self):
        # story language ru → the request carries the language note on the
        # last user message; the stored history stays clean
        storage.config_store.update(lambda d: d.update(lang="en", story_lang="ru"))
        captured = []

        def fake_chat(msgs, cfg=None, **kw):
            captured.append(msgs)
            return "ok"

        with mock.patch.object(llm, "chat", side_effect=fake_chat):
            api.handle("POST", "/api/chat", {"message": "hello"})
        last = captured[0][-1]
        self.assertEqual(last["role"], "user")
        self.assertTrue(last["content"].endswith(prompts.LANGUAGE_NOTE["ru"]))
        self.assertIn("hello", last["content"])
        # the note is request-only: the stored message has no trace of it
        hist = storage.history_store.get()
        self.assertEqual(hist[0]["content"], "hello")

    def test_language_note_follows_interface_when_unset(self):
        storage.config_store.update(lambda d: d.update(lang="en", story_lang=""))
        captured = []

        def fake_chat(msgs, cfg=None, **kw):
            captured.append(msgs)
            return "ok"

        with mock.patch.object(llm, "chat", side_effect=fake_chat):
            api.handle("POST", "/api/chat", {"message": "hi"})
        self.assertTrue(
            captured[0][-1]["content"].endswith(prompts.LANGUAGE_NOTE["en"])
        )


class RegenerateTests(ApiTestBase):
    def test_regenerate_replaces_last_reply(self):
        self.seed(("user", "hi"), ("assistant", "old reply"))
        with mock.patch.object(llm, "chat", return_value="new reply"):
            r = api.handle("POST", "/api/regenerate", {})
        self.assertEqual(r["reply"], "new reply")
        hist = storage.history_store.get()
        self.assertEqual(len(hist), 2)
        self.assertEqual(hist[-1]["content"], "new reply")

    def test_regenerate_without_history(self):
        with self.assertRaises(api.ApiError):
            api.handle("POST", "/api/regenerate", {})

    def test_regenerate_rollback_keeps_old_reply(self):
        self.seed(("user", "hi"), ("assistant", "old reply"))
        with mock.patch.object(llm, "chat", side_effect=llm.LLMError("down")):
            with self.assertRaises(llm.LLMError):
                api.handle("POST", "/api/regenerate", {})
        hist = storage.history_store.get()
        self.assertEqual(len(hist), 2)
        self.assertEqual(hist[-1]["content"], "old reply")  # nothing lost

    def test_regenerate_at_truncates_tail(self):
        msgs = self.seed(
            ("user", "u1"), ("assistant", "a1"), ("user", "u2"), ("assistant", "a2")
        )
        target = msgs[1]["id"]
        with mock.patch.object(llm, "chat", return_value="a1-again"):
            api.handle("POST", "/api/regenerate_at", {"id": target})
        hist = storage.history_store.get()
        self.assertEqual([m["content"] for m in hist], ["u1", "a1-again"])

    def test_regenerate_at_rejects_user_message(self):
        msgs = self.seed(("user", "u1"), ("assistant", "a1"))
        with self.assertRaises(api.ApiError):
            api.handle("POST", "/api/regenerate_at", {"id": msgs[0]["id"]})
        self.assertEqual(len(storage.history_store.get()), 2)  # untouched

    def test_regenerate_at_unknown_id(self):
        with self.assertRaises(ValueError):
            api.handle("POST", "/api/regenerate_at", {"id": "no-such-id"})


class RewriteTests(ApiTestBase):
    def test_rewrite_marks_and_replaces(self):
        msgs = self.seed(("user", "u1"), ("assistant", "draft"))
        captured = []

        def fake_chat(msgs_, cfg=None, **kw):
            captured.append(msgs_)
            return "rewritten text"

        with mock.patch.object(llm, "chat", side_effect=fake_chat):
            r = api.handle(
                "POST",
                "/api/rewrite_message",
                {"id": msgs[1]["id"], "instruction": "короче"},
            )
        self.assertEqual(r["reply"], "rewritten text")
        last = storage.history_store.get()[-1]
        self.assertEqual(last["content"], "rewritten text")
        self.assertTrue(last.get("edited"))
        self.assertTrue(last.get("robot"))
        self.assertEqual(last.get("edited_by"), "model")
        # the rewrite instruction reached the model as the last user message
        self.assertIn("короче", captured[0][-1]["content"])

    def test_rewrite_rejects_non_assistant(self):
        msgs = self.seed(
            ("user", "u1"),
        )
        with self.assertRaises(api.ApiError):
            api.handle("POST", "/api/rewrite_message", {"id": msgs[0]["id"]})

    def test_rewrite_carries_language_note(self):
        # the rewrite request also ends with the story-language note
        msgs = self.seed(("user", "u1"), ("assistant", "a1"))
        storage.config_store.update(lambda d: d.update(story_lang="ru"))
        captured = []

        def fake_chat(msgs_, cfg=None, **kw):
            captured.append(msgs_)
            return "rewritten"

        with mock.patch.object(llm, "chat", side_effect=fake_chat):
            api.handle(
                "POST",
                "/api/rewrite_message",
                {"id": msgs[1]["id"], "instruction": "короче"},
            )
        self.assertTrue(
            captured[0][-1]["content"].endswith(prompts.LANGUAGE_NOTE["ru"])
        )


class HistoryCrudTests(ApiTestBase):
    def test_edit_truncates_tail(self):
        msgs = self.seed(("user", "u1"), ("assistant", "a1"), ("user", "u2"))
        r = api.handle(
            "POST", "/api/history/edit", {"id": msgs[1]["id"], "text": "a1-edited"}
        )
        hist = r["history"]
        self.assertEqual([m["content"] for m in hist], ["u1", "a1-edited"])
        self.assertTrue(hist[1]["edited"])
        self.assertEqual(hist[1].get("edited_by"), "user")

    def test_edit_records_last_editor_player_card_name(self):
        from server import characters

        pid = storage.active_profile_id()
        prev_mode = storage.profile_mode(pid)
        prev_player = storage.player_character_store.get()
        cid = characters.create_card(
            {
                "spec": "char_card_v2",
                "spec_version": "1.0",
                "data": {"name": "Саша"},
            }
        )
        try:
            storage._update_item(pid, lambda p: p.__setitem__("mode", "roleplay"))
            characters.set_player_character(cid)
            msgs = self.seed(("user", "u1"), ("assistant", "a1"))
            r = api.handle(
                "POST",
                "/api/history/edit",
                {"id": msgs[1]["id"], "text": "a1-edited"},
            )
            last = r["history"][-1]
            self.assertEqual(last.get("edited_by"), "user")
            self.assertEqual(last.get("edited_name"), "Саша")
            # story mode has no player persona: the hero name never leaks in
            storage._update_item(pid, lambda p: p.__setitem__("mode", "story"))
            msgs = self.seed(("user", "u2"), ("assistant", "a2"))
            r = api.handle(
                "POST",
                "/api/history/edit",
                {"id": msgs[-1]["id"], "text": "a2-edited"},
            )
            self.assertEqual(r["history"][-1].get("edited_name"), "")
        finally:
            storage._update_item(pid, lambda p: p.__setitem__("mode", prev_mode))
            storage.player_character_store.set(prev_player)
            characters.delete_card(cid)

    def test_delete_single_message(self):
        msgs = self.seed(("user", "u1"), ("assistant", "a1"), ("user", "u2"))
        r = api.handle("POST", "/api/history/delete", {"id": msgs[1]["id"]})
        self.assertEqual([m["content"] for m in r["history"]], ["u1", "u2"])

    def test_edit_last(self):
        self.seed(("user", "u1"), ("assistant", "old"))
        r = api.handle("POST", "/api/history/edit_last", {"text": "my version"})
        self.assertEqual(r["history"][-1]["content"], "my version")
        self.assertTrue(r["history"][-1]["edited"])
        self.assertEqual(r["history"][-1].get("edited_by"), "user")

    def test_edit_last_without_assistant_is_noop(self):
        self.seed(
            ("user", "u1"),
        )
        r = api.handle("POST", "/api/history/edit_last", {"text": "x"})
        self.assertEqual(len(r["history"]), 1)  # nothing replaced

    def test_clear(self):
        self.seed(("user", "u1"), ("assistant", "a1"))
        r = api.handle("POST", "/api/history/clear", {})
        self.assertEqual(r["history"], [])

    def test_unknown_message_id(self):
        with self.assertRaises(ValueError):
            api.handle("POST", "/api/history/edit", {"id": "zzz", "text": "x"})


class LorebookApiTests(ApiTestBase):
    def test_add_update_delete(self):
        r = api.handle(
            "POST",
            "/api/lorebook/add",
            {"title": "Меч", "keys": ["меч"], "content": "Старый меч."},
        )
        eid = r["entry"]["id"]
        r2 = api.handle(
            "POST", "/api/lorebook/update", {"id": eid, "content": "Зачарованный меч."}
        )
        self.assertEqual(r2["entry"]["content"], "Зачарованный меч.")
        r3 = api.handle("POST", "/api/lorebook/delete", {"id": eid})
        self.assertEqual(r3["lorebook"], [])

    def test_update_unknown_entry_404(self):
        with self.assertRaises(api.ApiError) as ctx:
            api.handle("POST", "/api/lorebook/update", {"id": "nope", "content": "x"})
        self.assertEqual(ctx.exception.code, 404)

    def test_update_from_chat_mock(self):
        self.seed(
            ("user", "мир из стекла"),
        )
        r = api.handle("POST", "/api/lorebook/update_from_chat", {})
        # mock mode extracts nothing — but the route must succeed cleanly
        self.assertEqual(r["added"], [])
        self.assertEqual(r["updated"], [])

    def test_update_from_chat_empty_history(self):
        with self.assertRaises(api.ApiError):
            api.handle("POST", "/api/lorebook/update_from_chat", {})

    def test_update_from_wizard_empty(self):
        with self.assertRaises(api.ApiError):
            api.handle("POST", "/api/lorebook/update_from_wizard", {})


class CommitStoryTests(ApiTestBase):
    def test_manual_commit(self):
        self.seed(("user", "u1"), ("assistant", "a1"))
        r = api.handle(
            "POST",
            "/api/story/commit",
            {"mode": "manual", "text": "Текст главы.", "title": "Глава X"},
        )
        self.assertEqual(r["entry"]["title"], "Глава X")
        self.assertIn("story", r["entry"]["tags"])
        self.assertEqual(r["cleared"], False)

    def test_auto_commit_mock(self):
        self.seed(("user", "u1"), ("assistant", "a1"))
        r = api.handle("POST", "/api/story/commit", {"mode": "auto"})
        self.assertIn("[mock]", r["entry"]["content"])  # mock summary
        self.assertEqual(r["entry"]["title"], "Chapter 1")
        self.assertIn("story", r["entry"]["tags"])

    def test_commit_clear_after(self):
        self.seed(
            ("user", "u1"),
        )
        r = api.handle(
            "POST",
            "/api/story/commit",
            {"mode": "manual", "text": "x", "clear_after": True},
        )
        self.assertTrue(r["cleared"])
        self.assertEqual(r["history"], [])

    def test_commit_empty_history(self):
        with self.assertRaises(api.ApiError):
            api.handle("POST", "/api/story/commit", {"mode": "manual", "text": "x"})

    def test_manual_commit_empty_text(self):
        self.seed(
            ("user", "u1"),
        )
        with self.assertRaises(api.ApiError):
            api.handle("POST", "/api/story/commit", {"mode": "manual", "text": "  "})


class WizardApiTests(ApiTestBase):
    def test_answers_advance_steps(self):
        api.handle("POST", "/api/wizard/answer", {"key": "world", "text": "мир"})
        self.assertEqual(wizard.state()["step"], 1)
        api.handle("POST", "/api/wizard/answer", {"key": "characters", "text": "герои"})
        self.assertEqual(wizard.state()["step"], 2)

    def test_step_advances_monotonically(self):
        api.handle("POST", "/api/wizard/answer", {"key": "extra", "text": "детали"})
        self.assertEqual(wizard.state()["step"], 6)
        # going back to re-answer an early step must not pull progress back
        api.handle("POST", "/api/wizard/answer", {"key": "world", "text": "новый мир"})
        self.assertEqual(wizard.state()["step"], 6)

    def test_finish_mock_creates_draft_entry(self):
        api.handle("POST", "/api/wizard/answer", {"key": "world", "text": "мир стекла"})
        r = api.handle("POST", "/api/wizard/finish", {})
        self.assertEqual(len(r["added"]), 1)
        # mock normalization keeps the whole draft verbatim (header included)
        self.assertIn("мир стекла", r["added"][0]["content"])
        self.assertTrue(wizard.state()["finished"])
        self.assertEqual(len(lorebook.list_entries()), 1)
        self.assertIn("wizard", lorebook.list_entries()[0]["tags"])

    def test_finish_without_answers(self):
        r = api.handle("POST", "/api/wizard/finish", {})
        self.assertEqual(r["added"], [])

    def test_free_chat_mock(self):
        r = api.handle("POST", "/api/wizard/chat", {"message": "Мир из стекла."})
        self.assertIn("[mock]", r["reply"])
        self.assertEqual(r["added"], [])
        self.assertEqual(len(r["wizard_chat"]), 2)  # user + assistant

    def test_free_chat_empty_message(self):
        with self.assertRaises(api.ApiError):
            api.handle("POST", "/api/wizard/chat", {"message": " "})

    def test_reset(self):
        api.handle("POST", "/api/wizard/chat", {"message": "привет"})
        api.handle("POST", "/api/wizard/reset", {})
        st = wizard.state()
        self.assertFalse(st["active"])
        self.assertEqual(st["answers"], {})
        self.assertEqual(wizard.chat_history(), [])


class ProfileApiTests(ApiTestBase):
    def test_create_switch_rename_delete(self):
        pid_a = storage.active_profile_id()
        storage.append_message("user", "в истории A")

        r = api.handle(
            "POST", "/api/profile/create", {"name": "История B", "mode": "story"}
        )
        pid_b = r["active_profile"]
        self.assertEqual(r["history"], [])  # fresh story, empty history

        r = api.handle("POST", "/api/profile/switch", {"id": pid_a})
        self.assertEqual(r["active_profile"], pid_a)
        self.assertEqual(len(r["history"]), 1)  # history A survived

        api.handle("POST", "/api/profile/rename", {"id": pid_b, "name": "B2"})
        self.assertEqual(storage.profile_name(pid_b), "B2")

        api.handle("POST", "/api/profile/switch", {"id": pid_b})
        r = api.handle("POST", "/api/profile/delete", {"id": pid_b})
        self.assertNotIn(pid_b, [p["id"] for p in r["profiles"]])

    def test_copy_lorebook(self):
        lorebook.add_entry("Башня", ["башня"], "Каменная башня.")
        pid_a = storage.active_profile_id()
        pid_b = api.handle(
            "POST", "/api/profile/create", {"name": "B", "mode": "story"}
        )["active_profile"]
        r = api.handle(
            "POST",
            "/api/profile/copy_lorebook",
            {"source_id": pid_a, "target_id": pid_b},
        )
        self.assertEqual(r["copied"], 1)

    def test_copy_lorebook_same_profile_rejected(self):
        pid = storage.active_profile_id()
        with self.assertRaises(api.ApiError):
            api.handle(
                "POST",
                "/api/profile/copy_lorebook",
                {"source_id": pid, "target_id": pid},
            )

    def test_switch_unknown_profile(self):
        with self.assertRaises(ValueError):
            api.handle("POST", "/api/profile/switch", {"id": "pdeadbeef"})


class ModeApiTests(ApiTestBase):
    """Mode is fixed per profile: creation, state, wizard and generation."""

    def tearDown(self):
        # leave a story profile active so later test classes see the default
        for p in storage.list_profiles():
            if p.get("mode") != "story":
                storage.delete_profile(p["id"])
        remaining = storage.list_profiles()
        if remaining:
            storage.activate_profile(remaining[0]["id"])

    def test_create_rejects_invalid_mode(self):
        with self.assertRaises(api.ApiError) as ctx:
            api.handle("POST", "/api/profile/create", {"name": "X", "mode": "bogus"})
        self.assertEqual(ctx.exception.code, 400)

    def test_create_roleplay_returns_rp_state(self):
        r = api.handle(
            "POST", "/api/profile/create", {"name": "RP", "mode": "roleplay"}
        )
        self.assertEqual(r["mode"], "roleplay")
        self.assertEqual(
            [s["key"] for s in r["steps"]],
            ["hero", "world", "npcs", "tone", "boundaries", "start"],
        )
        self.assertEqual(storage.active_mode(), "roleplay")

    def test_state_follows_active_profile(self):
        pid_rp = api.handle(
            "POST", "/api/profile/create", {"name": "RP", "mode": "roleplay"}
        )["active_profile"]
        r = api.handle("GET", "/api/state", None)
        self.assertEqual(r["mode"], "roleplay")
        _ = api.handle("POST", "/api/profile/create", {"name": "ST", "mode": "story"})[
            "active_profile"
        ]
        r = api.handle("GET", "/api/state", None)
        self.assertEqual(r["mode"], "story")
        self.assertEqual(r["steps"][0]["key"], "world")
        api.handle("POST", "/api/profile/switch", {"id": pid_rp})
        self.assertEqual(api.handle("GET", "/api/state", None)["mode"], "roleplay")

    def test_roleplay_wizard_answers_and_finish(self):
        api.handle("POST", "/api/profile/create", {"name": "RP", "mode": "roleplay"})
        api.handle("POST", "/api/wizard/answer", {"key": "hero", "text": "герой"})
        self.assertEqual(wizard.state()["step"], 1)
        api.handle("POST", "/api/wizard/answer", {"key": "start", "text": "старт"})
        self.assertEqual(wizard.state()["step"], 6)
        r = api.handle("POST", "/api/wizard/finish", {})
        self.assertEqual(len(r["added"]), 1)  # mock draft from the rp answers
        self.assertTrue(wizard.state()["finished"])

    def test_roleplay_generation_uses_builtin_gm_role(self):
        api.handle("POST", "/api/profile/create", {"name": "RP", "mode": "roleplay"})
        storage.config_store.update(
            lambda d: d.update(system_prompt="You are a fairy-tale narrator.")
        )
        captured = []

        def fake_chat(msgs, cfg=None, **kw):
            captured.append(msgs)
            return "ok"

        with mock.patch.object(llm, "chat", side_effect=fake_chat):
            api.handle("POST", "/api/chat", {"message": "Вхожу в таверну"})
        system = captured[0][0]["content"]
        self.assertIn("game master", system)
        self.assertNotIn("fairy-tale narrator", system)

    def test_story_generation_keeps_custom_role(self):
        api.handle("POST", "/api/profile/create", {"name": "ST", "mode": "story"})
        storage.config_store.update(
            lambda d: d.update(system_prompt="You are a fairy-tale narrator.")
        )
        captured = []

        def fake_chat(msgs, cfg=None, **kw):
            captured.append(msgs)
            return "ok"

        with mock.patch.object(llm, "chat", side_effect=fake_chat):
            api.handle("POST", "/api/chat", {"message": "Давным-давно…"})
        system = captured[0][0]["content"]
        self.assertIn("fairy-tale narrator", system)


class ExportApiTests(ApiTestBase):
    def test_export_full_txt(self):
        self.seed(("user", "u1"), ("assistant", "a1"))
        r = api.handle("POST", "/api/export", {"scope": "full", "format": "txt"})
        self.assertEqual(r["count"], 2)
        self.assertIn("u1", r["content"])
        self.assertTrue(r["filename"].startswith("lorewick_"))

    def test_export_with_lorebook(self):
        lorebook.add_entry("Башня", ["башня"], "Каменная башня.")
        self.seed(
            ("user", "u1"),
        )
        r = api.handle(
            "POST",
            "/api/export",
            {"scope": "full", "format": "txt", "include_lorebook": True},
        )
        self.assertIn("Lorebook", r["content"])

    def test_export_bad_format(self):
        with self.assertRaises(api.ApiError):
            api.handle("POST", "/api/export", {"format": "pdf"})


class UnknownRouteTests(ApiTestBase):
    def test_unknown_route_404(self):
        with self.assertRaises(api.ApiError) as ctx:
            api.handle("GET", "/api/nope", None)
        self.assertEqual(ctx.exception.code, 404)
        with self.assertRaises(api.ApiError) as ctx:
            api.handle("POST", "/api/nope", {})
        self.assertEqual(ctx.exception.code, 404)


class StreamEndpointTests(ApiTestBase):
    def _collect(self, body):
        frames = []
        handled = api.handle_stream(
            "POST",
            "/api/generate/stream",
            body,
            lambda kind, data: frames.append((kind, data)),
        )
        self.assertTrue(handled)
        return frames

    def test_chat_stream_frames(self):
        frames = self._collect({"op": "chat", "message": "привет"})
        kinds = [k for k, _ in frames]
        self.assertEqual(kinds[0], "meta")
        self.assertIn("delta", kinds)
        self.assertEqual(kinds[-1], "done")
        done = frames[-1][1]
        self.assertTrue(done["id"])
        self.assertIn("[mock]", done["text"])
        # deltas reassemble into the done text
        delta_text = "".join(d["text"] for k, d in frames if k == "delta")
        self.assertEqual(delta_text, done["text"])
        # history was written exactly once
        hist = storage.history_store.get()
        self.assertEqual(len(hist), 2)
        self.assertEqual(hist[-1]["content"], done["text"])

    def test_unknown_op(self):
        frames = self._collect({"op": "explode"})
        self.assertEqual(frames[0][0], "error")

    def test_empty_message_error_frame(self):
        frames = self._collect({"op": "chat", "message": ""})
        self.assertEqual(frames[0][0], "error")
        self.assertEqual(storage.history_store.get(), [])

    def test_llm_error_frame_and_rollback(self):
        self.seed(("user", "u1"), ("assistant", "a1"))
        with mock.patch.object(llm, "stream_chat", side_effect=llm.LLMError("down")):
            frames = self._collect({"op": "regenerate"})
        self.assertEqual(frames[-1][0], "error")
        self.assertIn("Model unavailable", frames[-1][1]["error"])
        hist = storage.history_store.get()
        self.assertEqual([m["content"] for m in hist], ["u1", "a1"])  # rolled back

    def test_non_stream_path_not_handled(self):
        self.assertFalse(
            api.handle_stream("GET", "/api/state", None, lambda k, d: None)
        )
        self.assertFalse(api.handle_stream("POST", "/api/chat", {}, lambda k, d: None))


class RollbackOnUnexpectedErrorTests(ApiTestBase):
    """P1-08: any unexpected exception after the user message is appended
    must leave no trace — not just the LLMError path handled inline."""

    def test_unexpected_error_rolls_back_the_user_message(self):
        # the audit reproduction: a KeyError inside lorebook.build_context
        # (prompt building) used to orphan the appended user message
        self.seed(("user", "u1"), ("assistant", "a1"))
        with mock.patch.object(
            lorebook, "build_context", side_effect=KeyError("constant")
        ):
            with self.assertRaises(KeyError):
                api.handle("POST", "/api/chat", {"message": "u2"})
        hist = storage.history_store.get()
        self.assertEqual([m["content"] for m in hist], ["u1", "a1"])
        # the failure is in the audit journal
        ops = [e.get("op") for e in storage.load_journal()]
        self.assertIn("generate_error", ops)

    def test_llm_error_still_rolls_back_exactly_once(self):
        # the known path must keep working AND not double-restore through
        # the new guard (a doubled append would duplicate the old messages)
        self.seed(("user", "u1"), ("assistant", "a1"))
        with mock.patch.object(llm, "chat", side_effect=llm.LLMError("down")):
            with self.assertRaises(llm.LLMError):
                api.handle("POST", "/api/chat", {"message": "u2"})
        hist = storage.history_store.get()
        self.assertEqual([m["content"] for m in hist], ["u1", "a1"])


class ApiKeyVisibilityTests(ApiTestBase):
    """P1-12: the API key never leaves the server in a state response."""

    def test_state_has_no_api_key_but_a_flag(self):
        storage.config_store.update(lambda d: d.update(api_key="sk-secret"))
        st = api.handle("GET", "/api/state", {})
        self.assertNotIn("api_key", st["config"])
        self.assertTrue(st["config"]["api_key_set"])

    def test_no_key_flag_false(self):
        st = api.handle("GET", "/api/state", {})
        self.assertNotIn("api_key", st["config"])
        self.assertFalse(st["config"]["api_key_set"])

    def test_config_routes_hide_the_key_and_clearing_works(self):
        # /api/config answers with _state() too — same guarantee
        res = api.handle("POST", "/api/config", {"api_key": "sk-new"})
        self.assertNotIn("api_key", res["config"])
        self.assertTrue(res["config"]["api_key_set"])
        # the key is still stored for the server's own use
        self.assertEqual(storage.config_store.get()["api_key"], "sk-new")
        # an empty string clears it: flag false, stored key gone
        res = api.handle("POST", "/api/config", {"api_key": ""})
        self.assertFalse(res["config"]["api_key_set"])
        self.assertEqual(storage.config_store.get()["api_key"], "")
        # a save without the field never touches the stored key
        api.handle("POST", "/api/config", {"api_key": "sk-keep"})
        api.handle("POST", "/api/config", {"lang": "ru"})
        self.assertEqual(storage.config_store.get()["api_key"], "sk-keep")


if __name__ == "__main__":
    unittest.main()
