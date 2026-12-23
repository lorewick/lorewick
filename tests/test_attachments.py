"""User image attachments: validation, storage, prompt framing and models."""

import base64
import unittest
from unittest import mock

from server import actors, api, attachments, llm, prompts, storage

TINY_PNG_B64 = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAusB9Y9Zl1sAAAAASUVORK5CYII="
IMG = {"mime": "image/png", "data": TINY_PNG_B64}


class AttachmentValidationTests(unittest.TestCase):
    def test_clean_images_accepts_valid_png_and_strips_extras(self):
        res = attachments.clean_images(
            [{"mime": "image/png", "data": TINY_PNG_B64, "name": "x"}]
        )
        self.assertEqual(res, [{"mime": "image/png", "data": TINY_PNG_B64}])
        self.assertEqual(attachments.clean_images(None), [])
        self.assertEqual(attachments.clean_images([]), [])

    def test_clean_images_rejects_bad_payloads(self):
        cases = [
            "not-list",
            [{"mime": "image/svg+xml", "data": TINY_PNG_B64}],
            [{"mime": "image/png", "data": "not base64!!!"}],
            [{"mime": "image/png", "data": base64.b64encode(b"not a png").decode()}],
            [{"mime": "image/jpeg", "data": TINY_PNG_B64}],  # magic mismatch
            [IMG] * (attachments.MAX_IMAGES + 1),
        ]
        for raw in cases:
            with self.subTest(raw=raw):
                with self.assertRaises(attachments.AttachmentError):
                    attachments.clean_images(raw)

    def test_too_many_and_too_large_have_ui_keys(self):
        with self.assertRaises(attachments.AttachmentError) as cm:
            attachments.clean_images([IMG] * (attachments.MAX_IMAGES + 1))
        self.assertEqual(cm.exception.key, "err.image_too_many")
        huge = {
            "mime": "image/png",
            "data": "A" * (attachments.MAX_IMAGE_DATA_CHARS + 1),
        }
        with self.assertRaises(attachments.AttachmentError) as cm2:
            attachments.clean_images([huge])
        self.assertEqual(cm2.exception.key, "err.image_too_large")

    def test_message_images_skips_bad_entries(self):
        msg = {
            "role": "user",
            "images": [IMG, {"mime": "text/html", "data": "x"}, None],
        }
        self.assertEqual(attachments.message_images(msg), [IMG])
        self.assertTrue(attachments.has_images(msg))


class AttachmentPromptTests(unittest.TestCase):
    def test_llm_message_without_images_stays_string(self):
        msg = {"role": "user", "content": "hello"}
        self.assertEqual(
            attachments.llm_message(msg, "en", "roleplay"),
            {"role": "user", "content": "hello"},
        )
        self.assertEqual(
            attachments.llm_message({"role": "assistant", "content": "hi"}, "en"),
            {"role": "assistant", "content": "hi"},
        )

    def test_llm_message_prefixes_roleplay_user_hero_but_not_story(self):
        msg = {
            "role": "user",
            "content": "Привет",
            "hero": {"id": "c12345678", "name": "Александр"},
        }
        self.assertEqual(
            attachments.llm_message(msg, "ru", "roleplay"),
            {"role": "user", "content": "Александр: Привет"},
        )
        self.assertEqual(
            attachments.llm_message(msg, "ru", "story"),
            {"role": "user", "content": "Привет"},
        )
        empty = {
            "role": "user",
            "content": "старое",
            "hero": {"id": "", "name": ""},
        }
        self.assertEqual(
            attachments.llm_message(empty, "ru", "roleplay")["content"],
            "Герой: старое",
        )
        legacy = {"role": "user", "content": "без героя"}
        self.assertEqual(
            attachments.llm_message(legacy, "ru", "roleplay")["content"],
            "без героя",
        )

    def test_llm_message_with_images_has_scene_cue_and_data_url(self):
        msg = {"role": "user", "content": "Посмотри", "images": [IMG]}
        out = attachments.llm_message(msg, "ru", "roleplay")
        parts = out["content"]
        self.assertIsInstance(parts, list)
        self.assertEqual(parts[0]["type"], "text")
        self.assertIn("Посмотри", parts[0]["text"])
        self.assertIn("героя игрока", parts[0]["text"])
        self.assertIn("показывает", parts[0]["text"])
        self.assertEqual(parts[1]["type"], "image_url")
        self.assertEqual(
            parts[1]["image_url"]["url"], f"data:image/png;base64,{TINY_PNG_B64}"
        )

    def test_image_only_message_gets_cue_text(self):
        out = attachments.llm_message(
            {"role": "user", "content": "", "images": [IMG]}, "en", "roleplay"
        )
        text = out["content"][0]["text"]
        self.assertIn("showing", text)
        self.assertIn("handing", text)
        self.assertEqual(len(out["content"]), 2)

    def test_story_mode_uses_story_cue(self):
        out = attachments.llm_message(
            {"role": "user", "content": "x", "images": [IMG]}, "en", "story"
        )
        self.assertIn("user is showing", out["content"][0]["text"])

    def test_scene_hint_adds_image_direction(self):
        history = [{"role": "user", "content": "", "images": [IMG]}]
        hint = prompts.scene_hint(history, "ru", "roleplay")
        self.assertIn("Герой показывает или передаёт изображение", hint)

    def test_append_to_last_user_keeps_image_parts(self):
        msgs = [
            attachments.llm_message(
                {"role": "user", "content": "x", "images": [IMG]}, "en", "roleplay"
            )
        ]
        self.assertTrue(attachments.append_to_last_user(msgs, "\n\nNOTE"))
        self.assertEqual(len(msgs[0]["content"]), 2)
        self.assertTrue(msgs[0]["content"][0]["text"].endswith("\n\nNOTE"))
        self.assertEqual(msgs[0]["content"][1]["type"], "image_url")

    def test_actor_and_director_prompts_attach_history_images(self):
        history = [
            {"role": "user", "content": "Смотри", "images": [IMG]},
            {"role": "assistant", "content": "Ах."},
        ]
        transcript = actors.public_transcript(history, "ru", hero_name="Александр")
        self.assertIn("Александр: Смотри", transcript)
        self.assertIn("показывает или передаёт изображение", transcript)
        a_msgs = actors.actor_messages(
            {"name": "Вика"},
            history,
            {"mock": True},
            {},
            [],
            "ru",
            hero_name="Александр",
        )
        self.assertIsInstance(a_msgs[-1]["content"], list)
        self.assertEqual(
            a_msgs[-1]["content"][1]["image_url"]["url"],
            f"data:image/png;base64,{TINY_PNG_B64}",
        )
        d_msgs = actors.director_messages(
            history, {"mock": True}, {}, [], "ru", hero_name="Александр"
        )
        self.assertIsInstance(d_msgs[-1]["content"], list)
        self.assertEqual(d_msgs[-1]["content"][-1]["type"], "image_url")

    def test_mock_reply_handles_multimodal_content(self):
        msgs = [
            attachments.llm_message(
                {"role": "user", "content": "x", "images": [IMG]}, "en"
            )
        ]
        reply = llm._mock_reply(msgs, {"mock": True, "lang": "en"})
        self.assertIn("[mock]", reply)


class AttachmentApiTests(unittest.TestCase):
    def setUp(self):
        storage.config_store.update(
            lambda d: d.update(
                mock=True,
                lang="en",
                story_lang="",
                api_url="http://127.0.0.1:1/v1",
                api_key="",
                max_history_msgs=40,
            )
        )
        storage.history_store.set([])
        storage.lorebook_store.set([])

    def tearDown(self):
        storage.config_store.update(
            lambda d: d.update(lang="en", story_lang="", mock=True)
        )
        storage.history_store.set([])
        storage.lorebook_store.set([])

    def test_chat_with_image_stores_attachment_and_sends_image_parts(self):
        captured = []

        def fake_chat(msgs, cfg=None, **kw):
            captured.append(msgs)
            return "Вика смотрит на снимок."

        with mock.patch.object(llm, "chat", side_effect=fake_chat):
            res = api.handle(
                "POST", "/api/chat", {"message": "Взгляни", "images": [IMG]}
            )
        self.assertIn("Вика", res["reply"])
        hist = storage.history_store.get()
        self.assertEqual(hist[0]["content"], "Взгляни")
        self.assertEqual(hist[0]["images"], [IMG])
        self.assertNotIn("images", hist[1])
        last_user = [m for m in captured[0] if m["role"] == "user"][-1]
        self.assertIsInstance(last_user["content"], list)
        self.assertEqual(last_user["content"][0]["type"], "text")
        self.assertIn("showing", last_user["content"][0]["text"])
        self.assertEqual(
            last_user["content"][1]["image_url"]["url"],
            f"data:image/png;base64,{TINY_PNG_B64}",
        )

    def test_image_only_message_is_allowed(self):
        with mock.patch.object(llm, "chat", return_value="ok"):
            res = api.handle("POST", "/api/chat", {"message": "   ", "images": [IMG]})
        self.assertEqual(res["reply"], "ok")
        hist = storage.history_store.get()
        self.assertEqual(hist[0]["content"], "")
        self.assertEqual(hist[0]["images"], [IMG])

    def test_empty_message_without_images_still_rejected(self):
        with self.assertRaises(api.ApiError):
            api.handle("POST", "/api/chat", {"message": "   "})
        self.assertEqual(storage.history_store.get(), [])

    def test_bad_image_rejected_before_history_mutation(self):
        with self.assertRaises(api.ApiError) as cm:
            api.handle(
                "POST",
                "/api/chat",
                {"message": "hi", "images": [{"mime": "image/svg+xml", "data": "x"}]},
            )
        self.assertEqual(cm.exception.code, 400)
        self.assertEqual(storage.history_store.get(), [])

    def test_language_note_appends_to_multimodal_text(self):
        storage.config_store.update(lambda d: d.update(lang="en", story_lang="ru"))
        captured = []

        def fake_chat(msgs, cfg=None, **kw):
            captured.append(msgs)
            return "ok"

        with mock.patch.object(llm, "chat", side_effect=fake_chat):
            api.handle("POST", "/api/chat", {"message": "hello", "images": [IMG]})
        last_user = [m for m in captured[0] if m["role"] == "user"][-1]
        text = last_user["content"][0]["text"]
        self.assertTrue(text.endswith(prompts.LANGUAGE_NOTE["ru"]))
        self.assertEqual(last_user["content"][1]["type"], "image_url")

    def test_history_edit_keeps_user_images(self):
        with mock.patch.object(llm, "chat", return_value="ok"):
            api.handle("POST", "/api/chat", {"message": "old", "images": [IMG]})
        uid = storage.history_store.get()[0]["id"]
        r = api.handle("POST", "/api/history/edit", {"id": uid, "text": "new"})
        msg = r["history"][0]
        self.assertEqual(msg["content"], "new")
        self.assertEqual(msg["images"], [IMG])


if __name__ == "__main__":
    unittest.main()
