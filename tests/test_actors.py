"""Part 2: actor subagents, narrator fallback and segmented turn assembly."""

import unittest
from unittest import mock

from server import actors, api, characters, llm, scene, storage


def _card(name, **extra):
    data = {
        "name": name,
        "description": f"{name.upper()}_CARD_SECRET",
        "personality": f"{name} personality",
    }
    data.update(extra)
    return {"spec": "char_card_v2", "spec_version": "1.0", "data": data}


class ActorUnitTests(unittest.TestCase):
    def test_silence_detection(self):
        for text in ("SILENCE", "silence.", "[SILENCE]", "PASS", "молчу…", " (pass) "):
            self.assertTrue(actors.is_silence(text), text)
        for text in ("I say SILENCE later", "pass the salt", "", None):
            self.assertFalse(actors.is_silence(text), text)

    def test_clean_actor_text_strips_name_prefix_and_clips(self):
        data = {"name": "Вика"}
        self.assertEqual(
            actors.clean_actor_text("**Вика:** «Привет.»", data), "«Привет.»"
        )
        self.assertEqual(actors.clean_actor_text("Вика — Привет", data), "Привет")
        long = "слово " * 300
        clipped = actors.clean_actor_text(long, data)
        self.assertLessEqual(len(clipped), actors.MAX_ACTOR_CHARS + 1)
        self.assertTrue(clipped.endswith("…"))

    def test_director_messages_hint_clean_and_sampling(self):
        history = [
            {
                "role": "assistant",
                "content": "Туман.",
                "segments": [{"kind": "director", "text": "Туман ползёт."}],
            }
        ]
        hint = actors.DIRECTOR_HINTS["ru"][0]
        with mock.patch.object(actors.random, "choice", return_value=hint):
            msgs = actors.director_messages(
                history,
                {"temperature": 0.9},
                {"location": "Зал"},
                ["Вика"],
                "ru",
                hero_name="Александр",
                memory_text="Анна — предательница.",
                hero_data={"name": "Александр", "description": "Странствующий писец."},
            )
        self.assertIn("режиссёр сцены", msgs[0]["content"])
        self.assertIn(hint, msgs[-1]["content"])
        self.assertIn("Туман ползёт.", msgs[-1]["content"])
        self.assertIn("Анна — предательница.", msgs[-1]["content"])
        self.assertIn("Странствующий писец.", msgs[0]["content"])
        cfg = actors.director_cfg(
            {"temperature": 0.9, "max_tokens": 1024, "frequency_penalty": 0.2}
        )
        self.assertLessEqual(cfg["max_tokens"], 260)
        self.assertGreaterEqual(cfg["temperature"], 0.85)
        self.assertGreaterEqual(cfg["presence_penalty"], 0.25)
        self.assertEqual(
            actors.clean_director_text("**Режиссёр:** «Свет дрогнул.»"),
            "Свет дрогнул.",
        )
        self.assertEqual(
            actors.format_segment({"kind": "director", "text": "Тишина."}),
            "Тишина.",
        )

    def test_public_transcript_formats_segments_and_has_no_card_data(self):
        history = [
            {"role": "user", "content": "Привет, Вика"},
            {
                "role": "assistant",
                "content": "ignored",
                "segments": [
                    {
                        "kind": "speaker",
                        "speaker_id": "c12345678",
                        "name": "Вика",
                        "text": "Здравствуй.",
                    }
                ],
            },
            {"role": "assistant", "content": "Старый ответ."},
        ]
        text = actors.public_transcript(
            history, "ru", hero_name="Герой", card_names={"c12345678": "Вика"}
        )
        self.assertIn("Герой: Привет, Вика", text)
        self.assertIn("Вика: Здравствуй.", text)
        self.assertIn("Рассказчик: Старый ответ.", text)
        self.assertNotIn("CARD_SECRET", text)
        self.assertIn("SILENCE", actors.actor_role_prompt("ru", "Вика"))
        self.assertIn("SILENCE", actors.actor_role_prompt("en", "Vika"))
        self.assertIn("Вика", actors.actor_role_prompt("ru", "Вика"))


class ActorTurnTests(unittest.TestCase):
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
                max_tokens=1024,
            )
        )
        storage.history_store.set([])
        storage.lorebook_store.set([])
        storage.story_characters_store.set([])
        storage.character_store.set({"id": ""})
        storage.scene_store.set(dict(storage.SCENE_DEFAULT))
        storage.recap_store.set(dict(storage.RECAP_DEFAULT))
        self.cards = []
        self.rp = storage.create_profile("Actor RP", "roleplay")
        storage.activate_profile(self.rp)

    def tearDown(self):
        for cid in self.cards:
            try:
                characters.delete_card(cid)
            except (ValueError, OSError):
                pass
        storage.activate_profile(self.prev_profile)
        try:
            storage.delete_profile(self.rp)
        except ValueError:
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

    def _two_cards(self):
        vika = self._make("Вика")
        kolya = self._make("Коля")
        characters.set_active_group([vika])
        storage.scene_store.set(dict(storage.SCENE_DEFAULT))
        return vika, kolya

    def test_one_silent_actor_leaves_only_speaker_segment(self):
        vika, kolya = self._two_cards()
        captured = []

        def fake_chat(msgs, cfg=None, **kw):
            captured.append((msgs, cfg))
            system = msgs[0]["content"]
            if "КОЛЯ_CARD_SECRET" in system:
                return "**Коля:** «Я не отдам письмо.»"
            return "SILENCE"

        with mock.patch.object(llm, "chat", side_effect=fake_chat):
            res = api.handle(
                "POST",
                "/api/chat",
                {"message": "Коля зашёл и сказал Вике: привет"},
            )
        self.assertEqual(len(captured), 2)  # 2 actors, no narrator
        self.assertEqual(res["reply"], "**Коля:** «Я не отдам письмо.»")
        hist = storage.history_store.get()
        msg = hist[-1]
        self.assertEqual(msg["character_ids"], [kolya])
        self.assertEqual(msg["speaker_ids"], [kolya])
        self.assertEqual(len(msg["segments"]), 1)
        self.assertEqual(msg["segments"][0]["speaker_id"], kolya)
        self.assertEqual(msg["segments"][0]["text"], "«Я не отдам письмо.»")
        # each actor only sees own card; cfg max_tokens is capped for actors
        k_sys = captured[0][0][0]["content"]
        v_sys = captured[1][0][0]["content"]
        self.assertIn("КОЛЯ_CARD_SECRET", k_sys)
        self.assertNotIn("ВИКА_CARD_SECRET", k_sys)
        self.assertIn("ВИКА_CARD_SECRET", v_sys)
        self.assertNotIn("КОЛЯ_CARD_SECRET", v_sys)
        self.assertLessEqual(captured[0][1]["max_tokens"], actors.MAX_ACTOR_TOKENS)
        self.assertIn("SILENCE", captured[0][0][0]["content"])
        self.assertEqual(hist[-1]["content"], "**Коля:** «Я не отдам письмо.»")
        self.assertNotIn("ВИКА_CARD_SECRET", str(hist[-1]))

    def test_all_silent_falls_back_to_narrator_without_cards(self):
        vika, kolya = self._two_cards()
        captured = []

        def fake_chat(msgs, cfg=None, **kw):
            captured.append(msgs)
            system = msgs[0]["content"]
            if "You are playing the character" in system:
                return "SILENCE"
            return "Мир вокруг замер."

        with mock.patch.object(llm, "chat", side_effect=fake_chat):
            res = api.handle(
                "POST",
                "/api/chat",
                {"message": "Коля зашёл и сказал Вике: привет"},
            )
        self.assertEqual(len(captured), 3)  # 2 actors + narrator
        narrator = captured[-1]
        self.assertIn("game master", narrator[0]["content"])
        self.assertNotIn("КОЛЯ_CARD_SECRET", narrator[0]["content"])
        self.assertNotIn("ВИКА_CARD_SECRET", narrator[0]["content"])
        self.assertIn("stayed silent", narrator[-1]["content"])
        self.assertEqual(res["reply"], "Мир вокруг замер.")
        msg = storage.history_store.get()[-1]
        self.assertEqual(msg["speaker_ids"], [])
        self.assertNotIn("character_ids", msg)
        self.assertEqual(
            msg["segments"], [{"kind": "narration", "text": "Мир вокруг замер."}]
        )

    def test_empty_scene_calls_only_narrator(self):
        captured = []

        def fake_chat(msgs, cfg=None, **kw):
            captured.append(msgs)
            return "Тишина в комнате."

        with mock.patch.object(llm, "chat", side_effect=fake_chat):
            res = api.handle("POST", "/api/chat", {"message": "Осматриваюсь"})
        self.assertEqual(len(captured), 1)
        self.assertEqual(res["reply"], "Тишина в комнате.")
        msg = storage.history_store.get()[-1]
        self.assertEqual(msg["segments"][0]["kind"], "narration")
        self.assertEqual(msg["speaker_ids"], [])

    def test_actor_stop_saves_partial_segment_and_keeps_user_message(self):
        vika, kolya = self._two_cards()

        def fake_chat(msgs, cfg=None, **kw):
            raise llm.Cancelled("«Подожди»")

        with mock.patch.object(llm, "chat", side_effect=fake_chat):
            res = api.handle("POST", "/api/chat", {"message": "Коля, ответь Вике"})
        self.assertTrue(res.get("stopped"))
        hist = storage.history_store.get()
        self.assertEqual(hist[-1]["content"], "**Коля:** «Подожди»")
        self.assertEqual(hist[0]["content"], "Коля, ответь Вике")

    def test_streaming_deltas_assemble_segments_and_done_payload(self):
        vika, kolya = self._two_cards()
        calls = {"n": 0}

        def fake_stream(msgs, cfg=None, on_delta=None, cancel=None, **kw):
            calls["n"] += 1
            text = "«Я здесь.»" if calls["n"] == 1 else "«Слышу.»"
            for piece in (text[:4], text[4:]):
                on_delta(piece)
            return text

        frames = []
        with mock.patch.object(llm, "stream_chat", side_effect=fake_stream):
            handled = api.handle_stream(
                "POST",
                "/api/generate/stream",
                {"op": "chat", "message": "Коля зашёл и сказал Вике: привет"},
                lambda kind, data: frames.append((kind, data)),
            )
        self.assertTrue(handled)
        self.assertEqual(frames[0][0], "meta")
        self.assertIn("scene", frames[0][1])
        stage_frames = [d for k, d in frames if k == "stage"]
        self.assertEqual([s["stage"] for s in stage_frames], ["speaker", "speaker"])
        self.assertEqual(frames[-1][0], "done")
        done = frames[-1][1]
        delta_text = "".join(d["text"] for k, d in frames if k == "delta")
        self.assertEqual(delta_text, done["text"])
        self.assertEqual(done["text"], "**Коля:** «Я здесь.»\n\n**Вика:** «Слышу.»")
        self.assertEqual(len(done["segments"]), 2)
        self.assertEqual(done["speaker_ids"], [kolya, vika])
        hist = storage.history_store.get()
        self.assertEqual(hist[-1]["segments"], done["segments"])

    def test_director_trigger_chance_cooldown_and_force(self):
        cfg = {"director_freq": "sometimes", "mock": False}
        with mock.patch.object(actors.random, "random", return_value=0.29):
            self.assertTrue(actors.should_describe([], cfg))
        with mock.patch.object(actors.random, "random", return_value=0.31):
            self.assertFalse(actors.should_describe([], cfg))
        director_msg = {
            "role": "assistant",
            "content": "Туман.",
            "segments": [{"kind": "director", "text": "Туман."}],
        }
        with mock.patch.object(actors.random, "random", return_value=0.0):
            # one-turn cooldown: no director beat right after another one
            self.assertFalse(actors.should_describe([director_msg], cfg))
        # forced after four assistant turns without a director beat
        hist = [{"role": "assistant", "content": "a"}] * 4
        with mock.patch.object(actors.random, "random", return_value=0.99):
            self.assertTrue(actors.should_describe(hist, cfg))
        self.assertFalse(actors.should_describe([], {"director_freq": "off"}))
        self.assertFalse(
            actors.should_describe([], {"director_freq": "often", "mock": True})
        )

    def test_director_segment_added_before_actors(self):
        vika, kolya = self._two_cards()
        storage.config_store.update(
            lambda d: d.update(mock=False, director_freq="sometimes")
        )
        calls = []

        def fake_chat(msgs, cfg=None, **kw):
            calls.append(msgs)
            system = msgs[0]["content"]
            if "scene director" in system:
                return "Rain taps against the tavern windows."
            if "You are playing the character" in system:
                return "«Я здесь.»" if "КОЛЯ_CARD_SECRET" in system else "«Слышу.»"
            return "The world waits."

        with (
            mock.patch.object(actors, "should_describe", return_value=True),
            mock.patch.object(actors.random, "random", return_value=0.1),
            mock.patch.object(llm, "chat", side_effect=fake_chat),
        ):
            res = api.handle("POST", "/api/chat", {"message": "Коля, говори"})
        self.assertIn("Rain taps against the tavern windows.", res["reply"])
        self.assertTrue(res["reply"].startswith("Rain taps"))
        msg = storage.history_store.get()[-1]
        self.assertEqual(
            [seg["kind"] for seg in msg["segments"]],
            ["director", "speaker", "speaker"],
        )
        self.assertEqual(msg["speaker_ids"], [kolya, vika])
        self.assertEqual(
            msg["segments"][0]["text"], "Rain taps against the tavern windows."
        )
        self.assertIn("Коля:", res["reply"])
        self.assertIn("Вика:", res["reply"])
        director_prompt = next(
            msgs for msgs in calls if "scene director" in msgs[0]["content"]
        )
        self.assertIn("1–3 sentences", director_prompt[-1]["content"])
        self.assertIn("Do not write character dialogue", director_prompt[-1]["content"])

    def test_director_dropped_when_actors_silent_and_narrator_runs(self):
        vika, kolya = self._two_cards()
        storage.config_store.update(
            lambda d: d.update(mock=False, director_freq="sometimes")
        )
        calls = {"director": 0}

        def fake_chat(msgs, cfg=None, **kw):
            system = msgs[0]["content"]
            if "scene director" in system:
                calls["director"] += 1
                return "The camera lingers on the empty chair."
            if "You are playing the character" in system:
                return "SILENCE"
            return "The world holds its breath."

        with (
            mock.patch.object(actors, "should_describe", return_value=True),
            mock.patch.object(llm, "chat", side_effect=fake_chat),
        ):
            res = api.handle("POST", "/api/chat", {"message": "Коля, говори"})
        self.assertEqual(calls["director"], 1)
        self.assertEqual(res["reply"], "The world holds its breath.")
        msg = storage.history_store.get()[-1]
        self.assertEqual(
            msg["segments"],
            [{"kind": "narration", "text": "The world holds its breath."}],
        )
        self.assertNotIn("director", [seg["kind"] for seg in msg["segments"]])

    def test_regenerate_keeps_variants_and_new_segments(self):
        vika, kolya = self._two_cards()
        calls = {"n": 0}

        def fake_chat(msgs, cfg=None, **kw):
            calls["n"] += 1
            return "Первый." if calls["n"] <= 2 else "Второй."

        with mock.patch.object(llm, "chat", side_effect=fake_chat):
            first = api.handle("POST", "/api/chat", {"message": "Коля, говори"})
            self.assertIn("Первый.", first["reply"])
            second = api.handle("POST", "/api/regenerate", {})
            self.assertIn("Второй.", second["reply"])
        msg = storage.history_store.get()[-1]
        self.assertEqual(len(msg["variants"]), 2)
        self.assertIn("Первый.", msg["variants"][0])
        self.assertIn("Второй.", msg["variants"][1])
        self.assertEqual(len(msg["segments"]), 2)
        self.assertTrue(all(seg["text"] == "Второй." for seg in msg["segments"]))

    def test_scene_next_continues_scene_without_new_user_message(self):
        vika, kolya = self._two_cards()
        api.handle("POST", "/api/scene", {"present": [vika, kolya], "location": "Зал"})
        storage.append_message("user", "Начало сцены.")
        storage.append_message("assistant", "Старый ход.")
        captured = []

        def fake_chat(msgs, cfg=None, **kw):
            captured.append(msgs)
            return "Продолжение."

        with (
            mock.patch.object(
                scene, "_continuation_speakers", return_value=[vika, kolya]
            ),
            mock.patch.object(llm, "chat", side_effect=fake_chat),
        ):
            res = api.handle("POST", "/api/scene/next", {})
        self.assertEqual(len(captured), 2)
        self.assertIn("scene continues", captured[0][-1]["content"].lower())
        self.assertEqual(len(storage.history_store.get()), 3)
        msg = storage.history_store.get()[-1]
        self.assertEqual(msg["role"], "assistant")
        self.assertEqual(len(msg["segments"]), 2)
        self.assertIn("Продолжение.", res["reply"])

    def test_scene_next_varies_speaker_hint_and_sampling(self):
        vika, kolya = self._two_cards()
        oleg = self._make("Олег")
        present = [vika, kolya, oleg]
        history = [
            {"role": "assistant", "speaker_ids": [vika], "content": "Ход."},
        ]
        self.assertIn(vika, scene._recent_speaker_ids(history))
        with (
            mock.patch.object(scene.random, "random", return_value=0.9),
            mock.patch.object(
                scene.random, "choice", side_effect=lambda pool: pool[-1]
            ),
        ):
            self.assertEqual(scene._continuation_speakers(present, [vika]), [oleg])
        # the continuation prompt carries a random new direction and forbids
        # repeating earlier turns; actor cfg is warmed for variety
        hint = actors.CONTINUATION_HINTS["ru"][0]
        with mock.patch.object(actors.random, "choice", return_value=hint):
            msgs = actors.actor_messages(
                {"name": "Вика", "description": "x"},
                history,
                {"temperature": 0.9},
                {"location": "Зал"},
                ["Вика", "Коля"],
                "ru",
                continue_scene=True,
            )
        user_text = msgs[-1]["content"]
        self.assertIn(hint, user_text)
        self.assertIn("Не повторяй", user_text)
        self.assertIn("Сцена продолжается", user_text)
        cfg = actors.continuation_cfg(
            {"temperature": 0.9, "frequency_penalty": 0.2, "max_tokens": 1024}
        )
        self.assertGreater(cfg["temperature"], 0.9)
        self.assertGreaterEqual(cfg["presence_penalty"], 0.35)
        self.assertGreaterEqual(cfg["frequency_penalty"], 0.35)
        self.assertLessEqual(cfg["max_tokens"], actors.MAX_ACTOR_TOKENS)

    def test_edit_clears_segments_but_keeps_speaker_metadata(self):
        vika, kolya = self._two_cards()

        def fake_chat(msgs, cfg=None, **kw):
            return "Реплика."

        with mock.patch.object(llm, "chat", side_effect=fake_chat):
            api.handle("POST", "/api/chat", {"message": "Коля, говори"})
        hist = storage.history_store.get()
        target = hist[-1]["id"]
        api.handle("POST", "/api/history/edit", {"id": target, "text": "Правка."})
        edited = storage.history_store.get()[-1]
        self.assertEqual(edited["content"], "Правка.")
        self.assertTrue(edited["edited"])
        self.assertNotIn("segments", edited)
        self.assertNotIn("speaker_ids", edited)
        self.assertIn(kolya, edited.get("character_ids", []))


if __name__ == "__main__":
    unittest.main()
