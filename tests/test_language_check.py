"""Language hygiene: automatic foreign-script cleanup, suspicious words,
prompt contract and the manual model check/undo endpoints."""

import unittest
from unittest import mock

from server import api, language_check, llm, prompts, storage


class LanguageCheckUnitTests(unittest.TestCase):
    def test_removes_foreign_script_and_keeps_whitelisted_names(self):
        wl = language_check.normalize_whitelist(["Анна", "Sword"])
        res = language_check.clean_model_text(
            "Анна вошла 突然 в дом и положила Sword на стол.", "ru", wl
        )
        self.assertTrue(res["changed"])
        self.assertEqual(res["text"], "Анна вошла в дом и положила Sword на стол.")
        self.assertEqual(res["removed"], ["突然"])
        self.assertEqual(res["suspicious"], [])

    def test_suspicious_latin_words_are_reported_not_removed(self):
        wl = language_check.normalize_whitelist(["Sword"])
        res = language_check.clean_model_text(
            "Он взял sword и открыл portal.", "ru", wl
        )
        self.assertFalse(res["changed"])
        self.assertEqual(res["text"], "Он взял sword и открыл portal.")
        self.assertEqual(res["suspicious"], ["portal"])

    def test_code_spans_and_urls_are_protected(self):
        text = "Код: `突然` и https://example.com/突然 — ок."
        res = language_check.clean_model_text(text, "ru")
        self.assertFalse(res["changed"])
        self.assertEqual(res["text"], text)

    def test_english_target_symmetry(self):
        res = language_check.clean_model_text(
            "She opened the door дверь quietly.", "en"
        )
        self.assertEqual(res["suspicious"], ["дверь"])
        self.assertFalse(res["changed"])
        res2 = language_check.clean_model_text("She opened 突然 the door.", "en")
        self.assertEqual(res2["text"], "She opened the door.")
        self.assertEqual(res2["removed"], ["突然"])

    def test_cjk_and_other_scripts_respect_target_locale(self):
        zh = "她走进房间，突然停下。"
        res = language_check.clean_model_text(zh, "zh-Hans")
        self.assertEqual(res["text"], zh)
        self.assertFalse(res["changed"])
        ja = "彼は静かに笑った。テスト。"
        res = language_check.clean_model_text(ja, "ja")
        self.assertEqual(res["text"], ja)
        self.assertFalse(res["changed"])
        ko = "그는 조용히 웃었다."
        res = language_check.clean_model_text(ko, "ko")
        self.assertEqual(res["text"], ko)
        self.assertFalse(res["changed"])
        # Ukrainian is Cyrillic-native, Latin words are only suspicious
        uk = "Вона взяла sword і вийшла 突然."
        res = language_check.clean_model_text(uk, "uk")
        self.assertEqual(res["text"], "Вона взяла sword і вийшла.")
        self.assertEqual(res["removed"], ["突然"])
        self.assertEqual(res["suspicious"], ["sword"])

    def test_whitelist_words_include_multi_word_names_and_keys(self):
        wl = language_check.normalize_whitelist(["Анна Мария", "tower"])
        self.assertIn("анна мария", wl)
        self.assertIn("мария", wl)
        self.assertIn("tower", wl)

    def test_find_suspicious_is_case_insensitive(self):
        wl = language_check.normalize_whitelist(["Sword"])
        self.assertEqual(
            language_check.find_suspicious("Это Sword и portal.", "ru", wl),
            ["portal"],
        )

    def test_language_prompts_have_both_languages(self):
        for lang in ("en", "ru"):
            self.assertIn(lang, prompts.LANGUAGE_CONTRACT)
            self.assertTrue(prompts.LANGUAGE_CONTRACT[lang].strip())
            self.assertTrue(prompts.check_prompt(lang).strip())
        self.assertIn("Chinese", prompts.LANGUAGE_CONTRACT["en"])
        self.assertIn("иероглифы", prompts.LANGUAGE_CONTRACT["ru"])
        self.assertIn("орфограф", prompts.check_prompt("ru"))
        block = prompts.style_block([], "ru")
        self.assertIn(prompts.LANGUAGE_CONTRACT["ru"], block)


class LanguageCheckApiTests(unittest.TestCase):
    def setUp(self):
        self._cfg = storage.config_store.get()
        self._hist = storage.history_store.get()
        self._lb = storage.lorebook_store.get()
        self.addCleanup(lambda: storage.config_store.set(self._cfg))
        self.addCleanup(lambda: storage.history_store.set(self._hist))
        self.addCleanup(lambda: storage.lorebook_store.set(self._lb))
        storage.config_store.update(
            lambda d: d.update(
                lang="ru",
                story_lang="ru",
                mock=False,
                api_url="http://127.0.0.1:1/v1",
                max_history_msgs=40,
                max_tokens=1024,
            )
        )
        storage.history_store.set([])
        storage.lorebook_store.set([])

    def test_auto_clean_on_generation_and_undo(self):
        with mock.patch.object(
            llm, "chat", return_value="Она вошла 突然 в комнату и улыбнулась."
        ):
            res = api.handle("POST", "/api/chat", {"message": "Опиши сцену"})
        self.assertEqual(res["reply"], "Она вошла в комнату и улыбнулась.")
        self.assertEqual(res.get("language_fixed"), 1)
        hist = storage.history_store.get()
        msg = hist[-1]
        self.assertEqual(msg["content"], "Она вошла в комнату и улыбнулась.")
        self.assertEqual(msg["lang_original"], "Она вошла 突然 в комнату и улыбнулась.")
        self.assertEqual(msg["lang_fixes"], ["突然"])

        undone = api.handle("POST", "/api/history/undo_language", {"id": msg["id"]})
        self.assertEqual(undone["content"], "Она вошла 突然 в комнату и улыбнулась.")
        self.assertNotIn("lang_original", storage.history_store.get()[-1])
        self.assertNotIn("lang_fixes", storage.history_store.get()[-1])

    def test_suspicious_words_are_not_auto_removed(self):
        with mock.patch.object(
            llm, "chat", return_value="Он взял sword и открыл portal."
        ):
            res = api.handle("POST", "/api/chat", {"message": "Опиши"})
        self.assertEqual(res["reply"], "Он взял sword и открыл portal.")
        self.assertNotIn("language_fixed", res)
        self.assertNotIn("lang_original", storage.history_store.get()[-1])

    def test_manual_check_changes_message_in_place_and_undo(self):
        storage.history_store.set(
            [
                {"id": "u1", "role": "user", "content": "Привет", "ts": 1},
                {"id": "a1", "role": "assistant", "content": "Он взял sword.", "ts": 2},
                {"id": "u2", "role": "user", "content": "Дальше", "ts": 3},
            ]
        )
        captured = {}

        def fake_chat(messages, cfg=None, **kwargs):
            captured["messages"] = messages
            captured["cfg"] = cfg
            return "Он взял меч."

        with mock.patch.object(llm, "chat", side_effect=fake_chat):
            res = api.handle("POST", "/api/history/check", {"id": "a1"})
        self.assertTrue(res["changed"])
        self.assertEqual(res["content"], "Он взял меч.")
        hist = storage.history_store.get()
        self.assertEqual(hist[1]["content"], "Он взял меч.")
        self.assertEqual(hist[1]["lang_original"], "Он взял sword.")
        self.assertEqual(len(hist), 3)  # tail is NOT truncated
        self.assertIn("корректор", captured["messages"][0]["content"])
        self.assertLessEqual(captured["cfg"]["temperature"], 0.2)

        undone = api.handle("POST", "/api/history/undo_language", {"id": "a1"})
        self.assertEqual(undone["content"], "Он взял sword.")
        self.assertEqual(storage.history_store.get()[1]["content"], "Он взял sword.")
        self.assertNotIn("lang_original", storage.history_store.get()[1])

    def test_manual_check_reports_no_change(self):
        storage.history_store.set(
            [{"id": "a1", "role": "assistant", "content": "Всё хорошо.", "ts": 1}]
        )
        with mock.patch.object(llm, "chat", return_value="Всё хорошо."):
            res = api.handle("POST", "/api/history/check", {"id": "a1"})
        self.assertFalse(res["changed"])
        self.assertNotIn("lang_original", storage.history_store.get()[0])

    def test_manual_check_rejects_unusable_output(self):
        storage.history_store.set(
            [
                {
                    "id": "a1",
                    "role": "assistant",
                    "content": "Очень длинный текст " * 20,
                    "ts": 1,
                }
            ]
        )
        with mock.patch.object(llm, "chat", return_value="x"):
            with self.assertRaises(api.ApiError) as cm:
                api.handle("POST", "/api/history/check", {"id": "a1"})
        self.assertEqual(cm.exception.code, 502)
        self.assertEqual(cm.exception.key, "err.check_failed")
        # unchanged
        self.assertTrue(
            storage.history_store.get()[0]["content"].startswith("Очень длинный")
        )

    def test_auto_check_config_toggle_and_generation(self):
        res = api.handle("POST", "/api/config", {"auto_lang_check": True})
        self.assertTrue(res["config"]["auto_lang_check"])
        calls = []

        def fake_chat(messages, cfg=None, **kwargs):
            calls.append(messages)
            system = messages[0]["content"]
            if "корректор" in system:
                return "Он взял меч."
            return "Он взял sword."

        with mock.patch.object(llm, "chat", side_effect=fake_chat):
            out = api.handle("POST", "/api/chat", {"message": "Опиши"})
        self.assertEqual(out["reply"], "Он взял меч.")
        self.assertTrue(out.get("language_auto_fixed"))
        self.assertEqual(len(calls), 2)  # generation + proofreader
        self.assertIn("корректор", calls[1][0]["content"])
        msg = storage.history_store.get()[-1]
        self.assertEqual(msg["content"], "Он взял меч.")
        self.assertEqual(msg["lang_original"], "Он взял sword.")
        self.assertTrue(msg.get("lang_checked"))
        undone = api.handle("POST", "/api/history/undo_language", {"id": msg["id"]})
        self.assertEqual(undone["content"], "Он взял sword.")
        api.handle("POST", "/api/config", {"auto_lang_check": False})

    def test_auto_check_failure_keeps_generated_reply(self):
        api.handle("POST", "/api/config", {"auto_lang_check": True})
        calls = {"n": 0}

        def fake_chat(messages, cfg=None, **kwargs):
            calls["n"] += 1
            if calls["n"] == 1:
                return "Он взял sword."
            raise llm.LLMError("proofreader down")

        with mock.patch.object(llm, "chat", side_effect=fake_chat):
            out = api.handle("POST", "/api/chat", {"message": "Опиши"})
        self.assertEqual(out["reply"], "Он взял sword.")
        self.assertNotIn("language_auto_fixed", out)
        self.assertEqual(storage.history_store.get()[-1]["content"], "Он взял sword.")
        api.handle("POST", "/api/config", {"auto_lang_check": False})

    def test_auto_check_segments_preserve_speakers(self):
        segments = [
            {"kind": "speaker", "speaker_id": "c1", "name": "Вика", "text": "превет"},
            {"kind": "speaker", "speaker_id": "c2", "name": "Коля", "text": "Привет."},
        ]
        cfg = dict(storage.config_store.get(), auto_lang_check=True, mock=False)
        with mock.patch.object(
            api,
            "_proofread_text",
            side_effect=lambda text, c: text.replace("превет", "привет"),
        ):
            reply, new_segs, changed = api._auto_language_check(
                "**Вика:** превет\n\n**Коля:** Привет.", cfg, segments
            )
        self.assertTrue(changed)
        self.assertEqual(reply, "**Вика:** привет\n\n**Коля:** Привет.")
        self.assertEqual(new_segs[0]["text"], "привет")
        self.assertEqual(new_segs[0]["speaker_id"], "c1")
        self.assertEqual(new_segs[1]["text"], "Привет.")

    def test_check_fences_are_stripped(self):
        storage.history_store.set(
            [{"id": "a1", "role": "assistant", "content": "превет", "ts": 1}]
        )
        with mock.patch.object(llm, "chat", return_value="```text\nпривет\n```"):
            res = api.handle("POST", "/api/history/check", {"id": "a1"})
        self.assertTrue(res["changed"])
        self.assertEqual(res["content"], "привет")


if __name__ == "__main__":
    unittest.main()
