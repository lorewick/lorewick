"""Part 1: scene roster, automatic presence and the deterministic director."""

import unittest
from unittest import mock

from server import api, backup, characters, llm, lorebook, scene, storage


def _card(name, **extra):
    data = {"name": name, "description": f"{name} description"}
    data.update(extra)
    return {"spec": "char_card_v2", "spec_version": "1.0", "data": data}


class SceneDirectorTests(unittest.TestCase):
    def setUp(self):
        self.prev_profile = storage.active_profile_id()
        self.prev_cfg = storage.config_store.get()
        self.prev_story = storage.story_characters_store.get()
        self.prev_character = storage.character_store.get()
        self.prev_scene = storage.scene_store.get()
        self.prev_history = storage.history_store.get()
        self.prev_lore = storage.lorebook_store.get()
        self.prev_recap = storage.recap_store.get()
        storage.config_store.update(
            lambda d: d.update(
                mock=True,
                lang="en",
                story_lang="",
                scene_director=True,
                api_url="http://127.0.0.1:1/v1",
            )
        )
        storage.history_store.set([])
        storage.lorebook_store.set([])
        storage.story_characters_store.set([])
        storage.character_store.set({"id": ""})
        storage.scene_store.set(dict(storage.SCENE_DEFAULT))
        self.cards = []

    def tearDown(self):
        for cid in self.cards:
            try:
                characters.delete_card(cid)
            except (ValueError, OSError):
                pass
        storage.activate_profile(self.prev_profile)
        storage.config_store.set(self.prev_cfg)
        storage.story_characters_store.set(self.prev_story)
        storage.character_store.set(self.prev_character)
        storage.scene_store.set(self.prev_scene)
        storage.history_store.set(self.prev_history)
        storage.lorebook_store.set(self.prev_lore)
        storage.recap_store.set(self.prev_recap)

    def _make(self, name, **extra):
        cid = characters.create_card(_card(name, **extra))
        self.cards.append(cid)
        characters.add_to_story(cid)
        return cid

    def test_scene_initializes_from_active_cast_or_story_roster(self):
        vika = self._make("Вика")
        kolya = self._make("Коля")
        characters.set_active_group([vika])
        got = scene.get_scene()
        self.assertEqual(got["present"], [vika])
        self.assertTrue(got["initialized"])
        # no active cast → all story cards
        characters.set_active_group([])
        storage.scene_store.set(dict(storage.SCENE_DEFAULT))
        got2 = scene.get_scene()
        self.assertEqual(got2["present"], [vika, kolya])

    def test_set_scene_validates_story_membership(self):
        vika = self._make("Вика")
        other = characters.create_card(_card("Чужой"))
        self.cards.append(other)
        res = api.handle(
            "POST",
            "/api/scene",
            {"present": [vika], "location": "Комната", "time": "Вечер, спустя час"},
        )
        self.assertEqual(res["scene"]["present"], [vika])
        self.assertEqual(res["scene"]["location"], "Комната")
        self.assertEqual(res["scene"]["time"], "Вечер, спустя час")
        # updating only location/time keeps the other field untouched
        res_loc = api.handle(
            "POST", "/api/scene", {"present": [vika], "location": "Кухня"}
        )
        self.assertEqual(res_loc["scene"]["time"], "Вечер, спустя час")
        res_time = api.handle("POST", "/api/scene", {"present": [vika], "time": "Утро"})
        self.assertEqual(res_time["scene"]["location"], "Кухня")
        self.assertEqual(res_time["scene"]["time"], "Утро")
        cleared = api.handle("POST", "/api/scene", {"present": [vika], "time": ""})
        self.assertEqual(cleared["scene"]["time"], "")
        with self.assertRaises(api.ApiError):
            api.handle("POST", "/api/scene", {"present": [other]})
        with self.assertRaises(api.ApiError):
            api.handle("POST", "/api/scene", {"present": "nope"})

    def test_mention_adds_entering_character_and_selects_speakers(self):
        vika = self._make("Вика")
        kolya = self._make("Коля")
        characters.set_active_group([vika])
        plan = scene.director_plan("Коля зашёл в комнату и сказал Вике: привет")
        self.assertIn(kolya, plan["present"])
        self.assertIn(vika, plan["present"])
        self.assertEqual(plan["speaker_ids"], [kolya, vika])
        self.assertEqual([d["name"] for d in plan["cast"]], ["Коля", "Вика"])
        # persisted scene now contains both
        self.assertIn(kolya, scene.get_scene()["present"])
        # unmentioned present characters fill the second slot, never beyond 2
        oleg = self._make("Олег")
        scene.set_scene([vika, kolya, oleg])
        plan2 = scene.director_plan("Олег, что думаешь?")
        self.assertEqual(plan2["speaker_ids"][0], oleg)
        self.assertLessEqual(len(plan2["speaker_ids"]), 2)

    def test_name_matching_handles_russian_endings(self):
        vika = self._make("Вика")
        kolya = self._make("Коля")
        roster = [{"id": vika, "name": "Вика", "data": {"name": "Вика"}}]
        self.assertEqual(scene.mentioned_ids("Вике передали письмо", roster), [vika])
        roster2 = [{"id": kolya, "name": "Коля", "data": {"name": "Коля"}}]
        self.assertEqual(scene.mentioned_ids("Колю позвали", roster2), [kolya])
        self.assertEqual(scene.mentioned_ids("Николай вошёл", roster2), [])

    def test_roleplay_generation_uses_only_director_cards_and_scene_rules(self):
        rp = storage.create_profile("Scene RP", "roleplay")
        storage.activate_profile(rp)
        try:
            vika = self._make("Вика")
            kolya = self._make("Коля")
            self._make("Олег")
            characters.set_active_group([vika])
            storage.scene_store.set(dict(storage.SCENE_DEFAULT))
            captured = []

            def fake_chat(msgs, cfg=None, **kw):
                captured.append(msgs)
                return "Короткий ответ."

            with mock.patch.object(llm, "chat", side_effect=fake_chat):
                res = api.handle(
                    "POST",
                    "/api/chat",
                    {"message": "Коля зашёл и сказал Вике: привет"},
                )
            # Part 2: one actor call per selected speaker (Коля mentioned first,
            # Вика second), no single-call ensemble prompt.
            self.assertEqual(len(captured), 2)
            self.assertEqual(
                res["reply"],
                "**Коля:** Короткий ответ.\n\n**Вика:** Короткий ответ.",
            )
            kolya_sys = captured[0][0]["content"]
            vika_sys = captured[1][0]["content"]
            self.assertIn("Коля description", kolya_sys)
            self.assertNotIn("Вика description", kolya_sys)
            self.assertIn("Вика description", vika_sys)
            self.assertNotIn("Коля description", vika_sys)
            for call in captured:
                self.assertNotIn("Олег description", call[0]["content"])
            hist = storage.history_store.get()
            self.assertEqual(hist[-1]["character_ids"], [kolya, vika])
            self.assertEqual(hist[-1]["character_id"], kolya)
            self.assertEqual(hist[-1]["speaker_ids"], [kolya, vika])
            self.assertEqual(len(hist[-1]["segments"]), 2)
            self.assertIn(kolya, scene.get_scene()["present"])
        finally:
            storage.activate_profile(self.prev_profile)
            storage.delete_profile(rp)

    def test_director_off_keeps_active_cast_path(self):
        rp = storage.create_profile("Scene RP off", "roleplay")
        storage.activate_profile(rp)
        try:
            vika = self._make("Вика")
            self._make("Олег")
            characters.set_active_group([vika])
            storage.config_store.update(lambda d: d.update(scene_director=False))
            captured = []

            def fake_chat(msgs, cfg=None, **kw):
                captured.append(msgs)
                return "ok"

            with mock.patch.object(llm, "chat", side_effect=fake_chat):
                api.handle("POST", "/api/chat", {"message": "Коля вошёл"})
            system = captured[0][0]["content"]
            self.assertIn("Вика", system)
            self.assertNotIn("Олег description", system)
            self.assertNotIn("Scene rules", system)
            self.assertEqual(storage.history_store.get()[-1]["character_ids"], [vika])
        finally:
            storage.activate_profile(self.prev_profile)
            storage.delete_profile(rp)

    def test_config_flag_and_scene_in_state(self):
        rp = storage.create_profile("Scene state", "roleplay")
        storage.activate_profile(rp)
        try:
            vika = self._make("Вика")
            res = api.handle("POST", "/api/config", {"scene_director": False})
            self.assertFalse(res["config"]["scene_director"])
            api.handle("POST", "/api/scene", {"present": [vika]})
            st = api.handle("GET", "/api/state", None)
            self.assertEqual(st["scene"]["present"], [vika])
        finally:
            storage.activate_profile(self.prev_profile)
            storage.delete_profile(rp)

    def test_status_world_badge_ignores_library_cards_from_other_stories(self):
        pid = storage.create_profile("Badge story", "story")
        storage.activate_profile(pid)
        try:
            library_card = characters.create_card(_card("Старая карточка"))
            self.cards.append(library_card)
            st = api.handle("GET", "/api/status", None)
            self.assertEqual(st["lorebook_len"], 0)
            self.assertEqual(st["characters_len"], 0)
            api.handle("POST", "/api/characters/add_to_story", {"id": library_card})
            st = api.handle("GET", "/api/status", None)
            self.assertEqual(st["characters_len"], 1)
            api.handle("POST", "/api/characters/delete", {"id": library_card})
            st = api.handle("GET", "/api/status", None)
            self.assertEqual(st["characters_len"], 0)
            api.handle(
                "POST",
                "/api/lorebook/add",
                {"title": "Мир", "keys": ["мир"], "content": "Описание."},
            )
            st = api.handle("GET", "/api/status", None)
            self.assertEqual(st["lorebook_len"], 1)
            self.assertEqual(st["characters_len"], 0)
        finally:
            storage.activate_profile(self.prev_profile)
            storage.delete_profile(pid)

    def test_status_world_badge_counts_roleplay_player_hero(self):
        pid = storage.create_profile("Badge RP", "roleplay")
        storage.activate_profile(pid)
        try:
            hero = characters.create_card(_card("Герой"))
            self.cards.append(hero)
            api.handle("POST", "/api/characters/player", {"id": hero})
            st = api.handle("GET", "/api/status", None)
            self.assertEqual(st["characters_len"], 1)
        finally:
            storage.activate_profile(self.prev_profile)
            storage.delete_profile(pid)

    def test_scene_location_and_time_reach_prompts(self):
        rp = storage.create_profile("Scene time RP", "roleplay")
        storage.activate_profile(rp)
        try:
            vika = self._make("Вика")
            scene.set_scene([vika], location="Библиотека", time="Вечер, спустя час")
            captured = []

            def fake_chat(msgs, cfg=None, **kw):
                captured.append(msgs)
                return "ok"

            with mock.patch.object(llm, "chat", side_effect=fake_chat):
                api.handle("POST", "/api/chat", {"message": "Вика, привет"})
            actor_system = captured[0][0]["content"]
            self.assertIn("Scene location: Библиотека.", actor_system)
            self.assertIn("Scene time: Вечер, спустя час.", actor_system)
            ctx = lorebook.build_context(
                storage.history_store.get(),
                {"lang": "en", "story_lang": "en"},
                mode="roleplay",
                scene_state=scene.get_scene(),
                player={"name": "Александр", "description": "Hero."},
            )
            self.assertIn("Scene location: Библиотека.", ctx)
            self.assertIn("Scene time: Вечер, спустя час.", ctx)
            self.assertIn("Present in the scene: Вика.", ctx)
        finally:
            storage.activate_profile(self.prev_profile)
            storage.delete_profile(rp)

    def test_story_scene_location_and_time_reach_prompts(self):
        story = storage.create_profile("Scene time story", "story")
        storage.activate_profile(story)
        try:
            vika = self._make("Вика")
            characters.set_active_group([vika])
            scene.set_scene([vika], location="Библиотека", time="Вечер, спустя час")
            captured = []

            def fake_chat(msgs, cfg=None, **kw):
                captured.append(msgs)
                return "ok"

            with mock.patch.object(llm, "chat", side_effect=fake_chat):
                api.handle("POST", "/api/chat", {"message": "Что дальше?"})
            system = captured[0][0]["content"]
            self.assertIn("Scene location: Библиотека.", system)
            self.assertIn("Scene time: Вечер, спустя час.", system)
            self.assertNotIn("Player hero:", system)
            ctx = lorebook.build_context(
                storage.history_store.get(),
                {"lang": "en", "story_lang": "en"},
                mode="story",
                scene_state=scene.get_scene(),
            )
            self.assertIn("Scene location: Библиотека.", ctx)
            self.assertIn("Scene time: Вечер, спустя час.", ctx)
        finally:
            storage.activate_profile(self.prev_profile)
            storage.delete_profile(story)

    def test_backup_carries_scene(self):
        vika = self._make("Вика")
        scene.set_scene([vika], location="Библиотека", time="Ночь")
        data, _manifest = backup.build_backup()
        parsed = backup.read_backup(data)
        self.assertEqual(parsed["files"][self.prev_profile]["scene"]["present"], [vika])
        self.assertEqual(
            parsed["files"][self.prev_profile]["scene"]["location"], "Библиотека"
        )
        self.assertEqual(parsed["files"][self.prev_profile]["scene"]["time"], "Ночь")
        self.assertIn("scene", backup._PROFILE_FILES)


if __name__ == "__main__":
    unittest.main()
