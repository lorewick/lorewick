"""Wizard character skill: V2 card draft from wizard material (mock + parse)."""

import unittest
from unittest import mock

from server import api, llm, lorebook, storage, wizard


class LlmCardDraftTests(unittest.TestCase):
    def test_mock_mode_returns_description_draft(self):
        draft = llm.character_card("Мира — хранитель ключей.", {"mock": True})
        self.assertIn("хранитель ключей", draft["description"])

    def test_parses_object_and_drops_unknown_fields(self):
        text = (
            'bla bla {"name": "Mira", "description": "d", "tags": ["x"],'
            ' "bogus": 1} bla'
        )
        with mock.patch.object(llm, "chat", return_value=text):
            draft = llm.character_card("notes", {"lang": "en"})
        self.assertEqual(draft["name"], "Mira")
        self.assertEqual(draft["tags"], ["x"])
        self.assertNotIn("bogus", draft)

    def test_unparseable_falls_back(self):
        with mock.patch.object(llm, "chat", return_value="no json here"):
            draft = llm.character_card("raw notes", {"lang": "en"})
        self.assertEqual(draft["description"], "raw notes")


class WizardDraftTests(unittest.TestCase):
    def setUp(self):
        # earlier modules may leave the bound stores pointing at a removed
        # profile folder — re-bind to the live active profile (as test_backup)
        storage.activate_profile(storage.active_profile_id())
        wizard.reset()

    def tearDown(self):
        wizard.reset()

    def test_empty_wizard_rejected(self):
        with self.assertRaises(ValueError):
            wizard.character_draft("story")

    def test_draft_from_answers_normalized(self):
        wizard.save_answer("world", "Мир с башнями.", "story")
        card = wizard.character_draft("story")
        self.assertEqual(card["spec"], "char_card_v2")
        # mock mode: the raw wizard material lands in description as a draft
        self.assertIn("Мир с башнями.", card["data"]["description"])
        # standard defaults are present
        self.assertEqual(card["data"]["alternate_greetings"], [])

    def test_api_route(self):
        wizard.save_answer("characters", "Мира, хранитель ключей.", "story")
        res = api.handle("POST", "/api/wizard/character", {})
        self.assertTrue(res["ok"])
        self.assertEqual(res["card"]["spec"], "char_card_v2")
        self.assertIn("Мира", res["card"]["data"]["description"])

    def test_draft_includes_source_lorebook_entry(self):
        prev = lorebook.list_entries()
        self.addCleanup(lorebook.list_entries)
        self.addCleanup(lambda: storage.lorebook_store.set(prev))
        lorebook.add_entry("Анна", ["анна"], "Хранительница ключей и картограф.")
        card = wizard.character_draft("story", "Анна")
        self.assertEqual(card["data"]["name"], "Анна")
        self.assertIn("Хранительница ключей", card["data"]["description"])


if __name__ == "__main__":
    unittest.main()


class WizardPromptTests(unittest.TestCase):
    def test_wizard_system_prompts_have_no_named_character_examples(self):
        for lang in ("ru", "en"):
            for mode in ("story", "roleplay"):
                prompt = wizard._wizard_system(lang, mode)
                self.assertNotIn("Анна", prompt)
                self.assertNotIn("Anna", prompt)
                if lang == "ru" and mode == "roleplay":
                    self.assertIn("<", prompt)


class WizardMsgOpsTests(unittest.TestCase):
    """Message tools: edit-and-resend, regenerate, delete (dialogue thread)."""

    def setUp(self):
        storage.activate_profile(storage.active_profile_id())
        wizard.reset()
        self.cfg = storage.config_store.get()
        self.assertTrue(self.cfg.get("mock"))  # pipeline runs offline

    def tearDown(self):
        wizard.reset()

    def _talk(self):
        wizard.send_message("Первое сообщение.", "story")
        wizard.send_message("Второе сообщение.", "story")
        return wizard.chat_history()

    def test_edit_resends_and_drops_old_tail(self):
        msgs = self._talk()
        self.assertEqual(
            [m["role"] for m in msgs], ["user", "assistant", "user", "assistant"]
        )
        # editing cuts the dialogue tail (like ST) and re-runs the pipeline
        r = wizard.edit_message(msgs[0]["id"], "Исправленное первое.", "story")
        out = wizard.chat_history()
        self.assertEqual([m["role"] for m in out], ["user", "assistant"])
        self.assertEqual(out[0]["content"], "Исправленное первое.")
        self.assertEqual(r["reply"], out[-1]["content"])

    def test_edit_assistant_rejected(self):
        msgs = self._talk()
        with self.assertRaises(ValueError):
            wizard.edit_message(msgs[1]["id"], "нет", "story")

    def test_delete_cuts_the_tail(self):
        msgs = self._talk()
        wizard.delete_message(msgs[2]["id"])  # the second user message
        out = wizard.chat_history()
        self.assertEqual([m["role"] for m in out], ["user", "assistant"])
        self.assertEqual(out[0]["content"], "Первое сообщение.")

    def test_unknown_id_rejected(self):
        self._talk()
        with self.assertRaises(ValueError):
            wizard.delete_message("nope")
        with self.assertRaises(ValueError):
            wizard.edit_message("nope", "текст", "story")

    def test_regenerate_replaces_last_answer(self):
        self._talk()
        before = wizard.chat_history()
        wizard.regenerate("story")
        out = wizard.chat_history()
        self.assertEqual(len(out), len(before))
        self.assertEqual(out[-1]["role"], "assistant")
        self.assertEqual(out[:-1], before[:-1])

    def test_regenerate_empty_rejected(self):
        with self.assertRaises(ValueError):
            wizard.regenerate("story")

    def test_api_routes(self):
        self._talk()
        mid = wizard.chat_history()[0]["id"]
        res = api.handle("POST", "/api/wizard/edit", {"id": mid, "text": "Правка."})
        self.assertTrue(res["ok"])
        self.assertEqual(res["wizard_chat"][0]["content"], "Правка.")
        res = api.handle("POST", "/api/wizard/regenerate", {})
        self.assertTrue(res["ok"])
        self.assertEqual(res["wizard_chat"][-1]["role"], "assistant")
        res = api.handle(
            "POST", "/api/wizard/delete", {"id": res["wizard_chat"][0]["id"]}
        )
        self.assertEqual(res["wizard_chat"], [])
