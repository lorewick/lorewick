"""Switching the player hero mid-story keeps each user turn's author."""

import unittest
from unittest import mock

from server import actors, api, characters, exporter, llm, lorebook, memory, storage


def _raw_card(name):
    return {
        "spec": "char_card_v2",
        "spec_version": "1.0",
        "data": {"name": name, "description": f"{name} description"},
    }


class MultiHeroTests(unittest.TestCase):
    def setUp(self):
        self.prev_profile = storage.active_profile_id()
        self.prev_cfg = storage.config_store.get()
        self.pid = storage.create_profile("Multi hero", "roleplay")
        self.cards = []
        storage.activate_profile(self.pid)
        storage.history_store.set([])
        storage.story_characters_store.set([])
        storage.character_store.set({"id": ""})
        storage.scene_store.set(dict(storage.SCENE_DEFAULT))
        storage.config_store.update(
            lambda d: d.update(
                mock=True,
                lang="ru",
                story_lang="ru",
                api_url="http://127.0.0.1:1/v1",
            )
        )

    def tearDown(self):
        storage.config_store.set(self.prev_cfg)
        storage.activate_profile(self.prev_profile)
        for cid in self.cards:
            try:
                characters.delete_card(cid)
            except ValueError:
                pass
        storage.delete_profile(self.pid)

    def _card(self, name):
        cid = characters.create_card(_raw_card(name))
        self.cards.append(cid)
        return cid

    def test_messages_keep_old_hero_and_prompt_labels_separate_heroes(self):
        alex = self._card("Александр")
        boris = self._card("Борис")
        api.handle("POST", "/api/characters/player", {"id": alex})
        captured = []

        def fake_chat(msgs, cfg=None, **kw):
            captured.append(msgs)
            return "Хорошо."

        with mock.patch.object(llm, "chat", side_effect=fake_chat):
            api.handle("POST", "/api/chat", {"message": "Привет от Александра"})
            api.handle("POST", "/api/characters/player", {"id": boris})
            api.handle("POST", "/api/chat", {"message": "Привет от Бориса"})

        history = storage.history_store.get()
        users = [m for m in history if m.get("role") == "user"]
        self.assertEqual(len(users), 2)
        self.assertEqual(users[0]["hero"]["id"], alex)
        self.assertEqual(users[0]["hero"]["name"], "Александр")
        self.assertEqual(users[1]["hero"]["id"], boris)
        self.assertEqual(users[1]["hero"]["name"], "Борис")
        self.assertEqual(users[0]["content"], "Привет от Александра")

        # Request history is prefixed per message; the system prompt names the
        # current hero and warns not to attribute old turns to the new hero.
        first_users = [
            str(m.get("content") or "")
            for call in captured
            for m in call
            if m.get("role") == "user"
        ]
        self.assertTrue(
            any(c.startswith("Александр: Привет от Александра") for c in first_users)
        )
        boris_calls = [
            call
            for call in captured
            if any(
                m.get("role") == "system"
                and "Текущий герой игрока: Борис" in str(m.get("content") or "")
                for m in call
            )
        ]
        self.assertTrue(boris_calls)
        boris_system = next(
            str(m.get("content") or "")
            for m in boris_calls[-1]
            if m.get("role") == "system"
        )
        self.assertIn("Текущий герой игрока: Борис", boris_system)
        self.assertIn("Александр", boris_system)
        self.assertIn("Связность героя игрока", boris_system)
        self.assertIn("Борис description", boris_system)
        message_texts = "\n".join(
            str(m.get("content") or "")
            for call in boris_calls
            for m in call
            if m.get("role") == "user"
        )
        self.assertIn("Александр: Привет от Александра", message_texts)
        self.assertIn("Борис: Привет от Бориса", message_texts)

        transcript = actors.public_transcript(history, "ru", hero_name="Борис")
        self.assertIn("Александр: Привет от Александра", transcript)
        self.assertIn("Борис: Привет от Бориса", transcript)

        actor_msgs = actors.actor_messages(
            {"name": "Вика"},
            history,
            {"mock": True},
            {},
            [],
            "ru",
            hero_name="Борис",
            hero_data=characters.get_card(boris)["card"]["data"],
        )
        self.assertIn("Связность героя игрока", actor_msgs[0]["content"])
        self.assertIn("Александр", actor_msgs[-1]["content"])
        self.assertIn("Борис", actor_msgs[-1]["content"])

        # Editing an old hero's message attributes it to that hero, not the new one.
        edited = api.handle(
            "POST",
            "/api/history/edit",
            {"id": users[0]["id"], "text": "Исправлено от Александра"},
        )
        self.assertEqual(edited["history"][0]["edited_name"], "Александр")
        self.assertEqual(edited["history"][0]["hero"]["id"], alex)

    def test_switching_backfills_legacy_user_turns(self):
        alex = self._card("Александр")
        boris = self._card("Борис")
        api.handle("POST", "/api/characters/player", {"id": alex})
        # Simulate a history written before per-message hero metadata existed.
        storage.history_store.set(
            [
                {"id": "m1", "role": "user", "content": "старое", "ts": 1.0},
                {"id": "m2", "role": "assistant", "content": "ответ", "ts": 2.0},
                {"id": "m3", "role": "user", "content": "ещё", "ts": 3.0},
            ]
        )
        api.handle("POST", "/api/characters/player", {"id": boris})
        history = storage.history_store.get()
        self.assertEqual(history[0]["hero"]["id"], alex)
        self.assertEqual(history[0]["hero"]["name"], "Александр")
        self.assertEqual(history[2]["hero"]["id"], alex)
        self.assertEqual(history[2]["hero"]["name"], "Александр")

    def test_choosing_first_hero_does_not_claim_anonymous_history(self):
        boris = self._card("Борис")
        storage.history_store.set(
            [{"id": "m1", "role": "user", "content": "до героя", "ts": 1.0}]
        )
        api.handle("POST", "/api/characters/player", {"id": boris})
        msg = storage.history_store.get()[0]
        self.assertEqual(msg["hero"]["id"], "")
        self.assertEqual(msg["hero"]["name"], "")

    def test_lorebook_and_recap_use_per_message_heroes(self):
        history = [
            {
                "role": "user",
                "content": "Я Александр",
                "hero": {"id": "c12345678", "name": "Александр"},
            },
            {"role": "assistant", "content": "Да."},
            {
                "role": "user",
                "content": "Я Борис",
                "hero": {"id": "c87654321", "name": "Борис"},
            },
        ]
        ctx = lorebook.build_context(
            history,
            {"lang": "en", "story_lang": "en"},
            mode="roleplay",
            player={"name": "Борис", "description": "Новый герой."},
        )
        self.assertIn("Player hero continuity", ctx)
        self.assertIn("Current player hero: Борис", ctx)
        self.assertIn("Александр", ctx)

        rec = memory.build_transcript(history)
        self.assertIn("Александр: Я Александр", rec)
        self.assertIn("Борис: Я Борис", rec)

        export = exporter.build_export(history, [], "S", fmt="txt", cfg={"lang": "en"})
        self.assertIn("Александр:", export["content"])
        self.assertIn("Борис:", export["content"])


if __name__ == "__main__":
    unittest.main()
