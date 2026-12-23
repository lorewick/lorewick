"""Wizard CRUD commands, character candidates and empty finish."""

import unittest
from unittest import mock

from server import api, characters, llm, lorebook, storage, wizard, wizard_ops


class WizardOpsBase(unittest.TestCase):
    def _cleanup_card(self, cid):
        try:
            characters.delete_card(cid)
        except (ValueError, OSError):
            pass

    def setUp(self):
        self.prev = storage.active_profile_id()
        storage.activate_profile(self.prev)
        storage.lorebook_store.set([])
        storage.history_store.set([])
        storage.character_store.set({"id": ""})
        storage.story_characters_store.set([])
        wizard.reset()
        self._cfg = storage.config_store.get()
        storage.config_store.update(lambda d: d.update(mock=True, lang="ru"))

    def tearDown(self):
        wizard.reset()
        storage.lorebook_store.set([])
        storage.character_store.set({"id": ""})
        storage.story_characters_store.set([])
        storage.config_store.set(self._cfg)


class WizardCommandTests(WizardOpsBase):
    def test_delete_entries_and_cards_by_name(self):
        lorebook.add_entry("Анна", ["анна"], "Хранительница ключей.")
        lorebook.add_entry("Борис", ["борис"], "Старый рыбак.")
        cid = characters.create_card(
            {"spec": "char_card_v2", "spec_version": "1.0", "data": {"name": "Анна"}}
        )
        characters.add_to_story(cid)
        res = api.handle(
            "POST",
            "/api/wizard/chat",
            {"message": "Удали всех персонажей по имени Анна"},
        )
        self.assertIn("Анна", res["reply"])
        self.assertEqual([e["title"] for e in lorebook.list_entries()], ["Борис"])
        self.assertEqual(res["characters"], [])
        self.assertEqual(res["wizard_chat"][-1]["role"], "assistant")

    def test_delete_not_found_replies(self):
        res = api.handle(
            "POST", "/api/wizard/chat", {"message": "Удали персонажа по имени Зоя"}
        )
        self.assertIn("Не нашёл", res["reply"])
        self.assertEqual(
            res["wizard_chat"][-2]["content"], "Удали персонажа по имени Зоя"
        )

    def test_search_finds_entry_and_card(self):
        lorebook.add_entry("Маяк", ["маяк"], "Каменный маяк на скале.")
        cid = characters.create_card(
            {"spec": "char_card_v2", "spec_version": "1.0", "data": {"name": "Поля"}}
        )
        characters.add_to_story(cid)
        res = api.handle("POST", "/api/wizard/chat", {"message": "Найди маяк"})
        self.assertIn("Маяк", res["reply"])
        self.assertIn("Каменный маяк", res["reply"])
        res2 = api.handle("POST", "/api/wizard/chat", {"message": "Покажи Полю"})
        self.assertIn("Поля", res2["reply"])

    def test_copy_entry_and_card(self):
        lorebook.add_entry("Борис", ["борис"], "Старый рыбак.")
        res = api.handle("POST", "/api/wizard/chat", {"message": "Скопируй Бориса"})
        titles = [e["title"] for e in lorebook.list_entries()]
        self.assertIn("Борис", titles)
        self.assertIn("Борис (копия)", titles)
        self.assertIn("Борис (копия)", res["reply"])

        cid = characters.create_card(
            {"spec": "char_card_v2", "spec_version": "1.0", "data": {"name": "Вика"}}
        )
        characters.add_to_story(cid)
        res2 = api.handle("POST", "/api/wizard/chat", {"message": "Скопируй Вику"})
        names = [c["name"] for c in res2["characters"]]
        self.assertIn("Вика", names)
        self.assertIn("Вика (копия)", names)

    def test_edits_rename_replace_and_append(self):
        e = lorebook.add_entry("Борис", ["борис"], "Старый рыбак.")
        api.handle(
            "POST",
            "/api/wizard/chat",
            {"message": "Переименуй Бориса в Борис Великий"},
        )
        self.assertEqual(lorebook.list_entries()[0]["title"], "Борис Великий")

        lorebook.update_entry(e["id"], {"content": "Старый рыбак у моря."})
        api.handle(
            "POST",
            "/api/wizard/chat",
            {"message": "В записи Борис Великий замени моря на маяка"},
        )
        self.assertIn("у маяка", lorebook.list_entries()[0]["content"])

        api.handle(
            "POST",
            "/api/wizard/chat",
            {"message": "Измени Борис Великий: он теперь любит штормы"},
        )
        self.assertIn("любит штормы", lorebook.list_entries()[0]["content"])


class WizardCardCommandTests(WizardOpsBase):
    def test_moves_plain_lorebook_entry_into_filled_character_card(self):
        lorebook.add_entry("Анна", ["анна"], "Хранительница ключей. Носит синий плащ.")
        res = api.handle(
            "POST",
            "/api/wizard/chat",
            {"message": "Сделай карточку персонажа Анны из записи лорбука"},
        )
        self.assertIn("Анна", res["reply"])
        self.assertIn("карточк", res["reply"].lower())
        self.assertEqual(res.get("created_cards"), ["Анна"])
        story = characters.list_story_cards()
        self.assertTrue(any(c["name"] == "Анна" for c in story))
        card = next(c for c in story if c["name"] == "Анна")
        self.addCleanup(self._cleanup_card, card["id"])
        full = characters.get_card(card["id"])["card"]
        self.assertIn("Хранительница ключей", full["data"]["description"])
        titles = [e["title"] for e in lorebook.list_entries()]
        self.assertNotIn("Анна", titles)
        self.assertEqual(res["wizard_chat"][-1]["role"], "assistant")

    def test_edits_existing_active_character_card(self):
        cid = characters.create_card(
            {
                "spec": "char_card_v2",
                "spec_version": "1.0",
                "data": {
                    "name": "Борис",
                    "description": "Старый рыбак.",
                    "personality": "Молчаливый.",
                },
            }
        )
        characters.add_to_story(cid)
        self.addCleanup(self._cleanup_card, cid)
        res = api.handle(
            "POST",
            "/api/wizard/chat",
            {"message": "Измени карточку Бориса: он теперь капитан"},
        )
        self.assertEqual(res.get("edited_cards"), ["Борис"])
        data = characters.get_card(cid)["card"]["data"]
        self.assertIn("Старый рыбак", data["description"])
        self.assertIn("капитан", data["description"])
        self.assertEqual(data["personality"], "Молчаливый.")

    def test_create_card_command_creates_full_card_not_lorebook_entry(self):
        res = api.handle(
            "POST",
            "/api/wizard/chat",
            {"message": "Добавь карточку персонажа Талия"},
        )
        self.assertEqual(res.get("created_cards"), ["Талия"])
        self.assertEqual(lorebook.list_entries(), [])
        story = characters.list_story_cards()
        card = next(c for c in story if c["name"] == "Талия")
        self.addCleanup(self._cleanup_card, card["id"])
        full = characters.get_card(card["id"])["card"]
        self.assertIn("Добавь карточку персонажа Талия", full["data"]["description"])
        self.assertIn("Создана карточка", res["reply"])

    def test_create_card_existing_library_card_updates_it_no_duplicate(self):
        cid = characters.create_card(
            {
                "spec": "char_card_v2",
                "spec_version": "1.0",
                "data": {
                    "name": "Талия",
                    "description": "Старое описание.",
                    "personality": "Спокойная.",
                },
            }
        )
        self.addCleanup(self._cleanup_card, cid)
        res = api.handle(
            "POST",
            "/api/wizard/chat",
            {"message": "Добавь карточку персонажа Талия"},
        )
        self.assertEqual(res.get("edited_cards"), ["Талия"])
        self.assertIn("уже существовала", res["reply"])
        self.assertIn("другое имя", res["reply"])
        self.assertEqual(
            len([c for c in characters.list_cards() if c["name"] == "Талия"]), 1
        )
        self.assertTrue(any(c["id"] == cid for c in characters.list_story_cards()))
        data = characters.get_card(cid)["card"]["data"]
        self.assertEqual(data["personality"], "Спокойная.")
        self.assertEqual(data["description"], "Старое описание.")

    def test_convert_entry_to_card_updates_existing_named_card(self):
        cid = characters.create_card(
            {
                "spec": "char_card_v2",
                "spec_version": "1.0",
                "data": {"name": "Талия", "description": "Старое описание."},
            }
        )
        self.addCleanup(self._cleanup_card, cid)
        lorebook.add_entry("Талия", ["талия"], "Хранительница ключей.")
        res = api.handle(
            "POST",
            "/api/wizard/chat",
            {"message": "Сделай карточку персонажа Талии из записи лорбука"},
        )
        self.assertEqual(res.get("edited_cards"), ["Талия"])
        self.assertIn("уже существовала", res["reply"])
        self.assertEqual(lorebook.list_entries(), [])
        self.assertEqual(
            len([c for c in characters.list_cards() if c["name"] == "Талия"]), 1
        )
        data = characters.get_card(cid)["card"]["data"]
        self.assertIn("Хранительница ключей", data["description"])

    def test_extracted_fact_updates_story_card_not_lorebook_duplicate(self):
        cid = characters.create_card(
            {
                "spec": "char_card_v2",
                "spec_version": "1.0",
                "data": {
                    "name": "Талия",
                    "description": "Хранительница ключей.",
                    "aliases": ["Тали"],
                },
            }
        )
        characters.add_to_story(cid)
        self.addCleanup(self._cleanup_card, cid)
        captured = {}

        def fake_extract(source, cfg=None, max_entries=8, known="", existing=None):
            captured["known"] = known
            captured["existing"] = existing
            return [
                {
                    "title": "тали",
                    "keys": ["талия"],
                    "content": "Талия стала капитаном.",
                }
            ]

        with mock.patch.object(wizard, "extract_entries", side_effect=fake_extract):
            res = api.handle(
                "POST",
                "/api/wizard/chat",
                {"message": "Талия стала капитаном."},
            )
        self.assertIn("Талия", captured["known"])
        self.assertTrue(
            any(e.get("title") == "Талия" for e in captured["existing"] or [])
        )
        self.assertEqual(lorebook.list_entries(), [])
        self.assertIn("Талия", res["updated"])
        data = characters.get_card(cid)["card"]["data"]
        self.assertIn("Хранительница ключей", data["description"])
        self.assertIn("стала капитаном", data["description"])

    def test_extracted_full_revision_replaces_card_description(self):
        cid = characters.create_card(
            {
                "spec": "char_card_v2",
                "spec_version": "1.0",
                "data": {"name": "Талия", "description": "Хранительница ключей."},
            }
        )
        characters.add_to_story(cid)
        self.addCleanup(self._cleanup_card, cid)

        def fake_extract(source, cfg=None, max_entries=8, known="", existing=None):
            return [
                {
                    "title": "Талия",
                    "keys": ["талия"],
                    "content": "Хранительница ключей. Теперь она капитан.",
                }
            ]

        with mock.patch.object(wizard, "extract_entries", side_effect=fake_extract):
            api.handle(
                "POST",
                "/api/wizard/chat",
                {"message": "Талия теперь капитан."},
            )
        data = characters.get_card(cid)["card"]["data"]
        self.assertEqual(
            data["description"], "Хранительница ключей. Теперь она капитан."
        )

    def test_llm_edit_character_card_sends_current_card_and_parses(self):
        captured = {}

        def fake_chat(messages, cfg=None, **kw):
            captured["prompt"] = messages[-1]["content"]
            captured["cfg"] = cfg
            return '{"name": "Борис", "description": "Бывалый капитан.", "tags": ["моряк"]}'

        with mock.patch.object(llm, "chat", side_effect=fake_chat):
            patch = llm.edit_character_card(
                {"name": "Борис", "description": "Старый рыбак."},
                "Сделай его капитаном",
                "Мир: портовый город.",
                {"lang": "ru", "temperature": 0.9},
            )
        self.assertIn("Старый рыбак", captured["prompt"])
        self.assertIn("капитаном", captured["prompt"])
        self.assertIn("портовый город", captured["prompt"])
        self.assertEqual(patch["description"], "Бывалый капитан.")
        self.assertEqual(patch["tags"], ["моряк"])

    def test_wizard_auto_updates_existing_world_entry(self):
        lorebook.add_entry("Анна", ["анна"], "Хранительница ключей.")
        captured = {}

        def fake_extract(source, cfg=None, max_entries=8, known="", existing=None):
            captured["existing"] = existing
            return [
                {
                    "title": "Анна",
                    "keys": ["анна", "предательница"],
                    "content": "Анна оказалась предательницей и забрала ключи.",
                }
            ]

        with mock.patch.object(wizard, "extract_entries", side_effect=fake_extract):
            res = api.handle(
                "POST",
                "/api/wizard/chat",
                {"message": "Оказалось, Анна — предательница."},
            )
        self.assertTrue(captured["existing"])
        updated = lorebook.list_entries()[0]
        self.assertEqual(
            updated["content"], "Анна оказалась предательницей и забрала ключи."
        )
        self.assertIn("предательница", updated["keys"])
        self.assertEqual(res["updated"], ["Анна"])

    def test_npc_and_full_character_phrases_convert_entry(self):
        phrases = (
            "Сделай из Анны NPC",
            "Сделай Анну NPC",
            "Сделай из Анны НПС",
            "Сделай из Анны неписем",
            "Сделай из Анны полноценного персонажа",
            "Сделай Анну полноценным персонажем",
            "Преврати Анну в полноценного персонажа",
            "Преврати запись «Анна» в NPC",
            "Оформи Анну как NPC",
            "Переведи Анну в NPC",
            "Переделай запись Анна в персонажа",
            "Создай полноценного персонажа из Анны",
            "Заведи Анну как NPC",
        )
        for phrase in phrases:
            storage.lorebook_store.set([])
            storage.character_store.set({"id": ""})
            storage.story_characters_store.set([])
            wizard.reset()
            lorebook.add_entry(
                "Анна", ["анна"], "Хранительница ключей. Носит синий плащ."
            )
            res = api.handle("POST", "/api/wizard/chat", {"message": phrase})
            self.assertEqual(res.get("created_cards"), ["Анна"], phrase)
            self.assertEqual(lorebook.list_entries(), [], phrase)
            story = characters.list_story_cards()
            card = next(c for c in story if c["name"] == "Анна")
            full = characters.get_card(card["id"])["card"]
            self.assertIn("Хранительница ключей", full["data"]["description"], phrase)
            self.assertEqual(res.get("added"), [], phrase)
            self._cleanup_card(card["id"])

    def test_english_npc_and_full_character_phrases_convert_entry(self):
        storage.config_store.update(lambda d: d.update(mock=True, lang="en"))
        phrases = (
            "Make Anna an NPC",
            "Turn Anna into an NPC",
            "Turn Anna's lorebook entry into a full character",
            "Make a full character out of Anna",
            "Convert Anna into a character card",
            "Promote Anna to NPC",
            "Make Anna a full-fledged character",
        )
        for phrase in phrases:
            storage.lorebook_store.set([])
            storage.character_store.set({"id": ""})
            storage.story_characters_store.set([])
            wizard.reset()
            lorebook.add_entry(
                "Anna", ["anna"], "Keeper of the keys. Wears a blue cloak."
            )
            res = api.handle("POST", "/api/wizard/chat", {"message": phrase})
            self.assertEqual(res.get("created_cards"), ["Anna"], phrase)
            self.assertEqual(lorebook.list_entries(), [], phrase)
            story = characters.list_story_cards()
            card = next(c for c in story if c["name"] == "Anna")
            full = characters.get_card(card["id"])["card"]
            self.assertIn("Keeper of the keys", full["data"]["description"], phrase)
            self._cleanup_card(card["id"])

    def test_npc_statements_are_not_card_commands(self):
        for text in (
            "Анна — NPC в таверне.",
            "Анна теперь NPC.",
            "Добавь персонажа Анну: она любит кофе.",
        ):
            self.assertIsNone(wizard_ops.handle_command(text, "ru", "story"), text)


class WizardCharacterAndFinishTests(WizardOpsBase):
    def test_character_candidates_and_named_draft(self):
        lorebook.add_entry("Анна", ["анна"], "Хранительница ключей.")
        lorebook.add_entry("Борис", ["борис"], "Старый рыбак.")
        cand = api.handle("GET", "/api/wizard/characters", None)["candidates"]
        self.assertIn("Анна", cand)
        self.assertIn("Борис", cand)
        res = api.handle("POST", "/api/wizard/character", {"name": "Анна"})
        self.assertEqual(res["card"]["data"]["name"], "Анна")
        self.assertTrue(res["card"]["data"]["description"])

    def test_auto_character_draft_skips_hero_with_existing_card(self):
        lorebook.add_entry("Талия", ["талия"], "Хранительница ключей.")
        lorebook.add_entry("Борис", ["борис"], "Старый рыбак.")
        wizard.save_answer("characters", "Талия, Талия, Талия и ещё Борис.", "story")
        cid = characters.create_card(
            {
                "spec": "char_card_v2",
                "spec_version": "1.0",
                "data": {"name": "Талия", "description": "Уже есть карточка."},
            }
        )
        characters.add_to_story(cid)
        self.addCleanup(self._cleanup_card, cid)
        cand = api.handle("GET", "/api/wizard/characters", None)["candidates"]
        self.assertNotIn("Талия", cand)
        self.assertIn("Борис", cand)
        res = api.handle("POST", "/api/wizard/character", {})
        self.assertEqual(res["card"]["data"]["name"], "Борис")
        self.assertIn("Selected character: Борис", res["card"]["data"]["description"])
        self.assertNotIn(
            "Selected character: Талия", res["card"]["data"]["description"]
        )

    def test_finish_updates_existing_card_instead_of_lorebook_duplicate(self):
        cid = characters.create_card(
            {
                "spec": "char_card_v2",
                "spec_version": "1.0",
                "data": {"name": "Талия", "description": "Старое описание."},
            }
        )
        characters.add_to_story(cid)
        self.addCleanup(self._cleanup_card, cid)
        wizard.save_answer("characters", "Талия — капитан.", "story")
        with mock.patch.object(
            wizard,
            "normalize_wizard",
            return_value=[
                {
                    "title": "Талия",
                    "keys": ["талия"],
                    "content": "Талия — капитан корабля.",
                }
            ],
        ):
            res = wizard.finish(mode="story")
        self.assertEqual(res, [])
        self.assertEqual(lorebook.list_entries(), [])
        data = characters.get_card(cid)["card"]["data"]
        self.assertIn("капитан корабля", data["description"])

    def test_import_replace_existing_updates_card_without_duplicate(self):
        cid = characters.create_card(
            {
                "spec": "char_card_v2",
                "spec_version": "1.0",
                "data": {
                    "name": "Талия",
                    "description": "Старое описание.",
                    "personality": "Спокойная.",
                },
            }
        )
        self.addCleanup(self._cleanup_card, cid)
        res = api.handle(
            "POST",
            "/api/characters/import",
            {
                "replace_existing": True,
                "card": {
                    "spec": "char_card_v2",
                    "spec_version": "1.0",
                    "data": {"name": "Талия", "description": "Новое описание."},
                },
            },
        )
        self.assertTrue(res["updated"])
        self.assertEqual(res["id"], cid)
        self.assertEqual(
            len([c for c in characters.list_cards() if c["name"] == "Талия"]), 1
        )
        data = characters.get_card(cid)["card"]["data"]
        self.assertEqual(data["description"], "Новое описание.")
        self.assertEqual(data["personality"], "Спокойная.")

    def test_empty_finish_is_allowed_and_marks_finished(self):
        res = api.handle("POST", "/api/wizard/finish", {})
        self.assertEqual(res["added"], [])
        self.assertTrue(res["wizard"]["finished"])
        self.assertFalse(res["wizard"]["active"])

    def test_normal_message_still_creates_question(self):
        res = api.handle(
            "POST", "/api/wizard/chat", {"message": "Расскажу про город у моря."}
        )
        self.assertTrue(res["reply"])
        self.assertEqual(res["wizard_chat"][-1]["role"], "assistant")


if __name__ == "__main__":
    unittest.main()
