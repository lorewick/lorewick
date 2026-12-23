"""Part 4: structured story memory, chronicler, hierarchy, API, eval stand."""

import io
import json
import os
import unittest
import zipfile
from unittest import mock

from server import (
    actors,
    api,
    backup,
    characters,
    chronicle,
    eval_memory,
    llm,
    lorebook,
    scene,
    semantic,
    storage,
)


def _card(name, secret="CARD_SECRET"):
    return {
        "spec": "char_card_v2",
        "spec_version": "1.0",
        "data": {
            "name": name,
            "description": f"{name} {secret}",
            "personality": f"{name} calm",
        },
    }


def _msg(mid, role, content, segments=None, **extra):
    msg = {"id": mid, "role": role, "content": content, **extra}
    if segments is not None:
        msg["segments"] = segments
    return msg


class MemoryBase(unittest.TestCase):
    def setUp(self):
        self.prev_pid = storage.active_profile_id()
        self.prev_cfg = storage.config_store.get()
        self.pid = storage.create_profile("Chronicle test", "roleplay")
        storage.activate_profile(self.pid)
        storage.config_store.update(
            lambda d: d.update(
                mock=True,
                lang="en",
                story_lang="",
                scene_director=True,
                max_history_msgs=40,
            )
        )
        self.cards = []

    def tearDown(self):
        for cid in self.cards:
            try:
                characters.delete_card(cid)
            except (ValueError, OSError):
                pass
        storage.activate_profile(self.prev_pid)
        try:
            storage.delete_profile(self.pid)
        except ValueError:
            pass
        storage.config_store.set(self.prev_cfg)

    def make_card(self, name, secret="CARD_SECRET"):
        cid = characters.create_card(_card(name, secret))
        self.cards.append(cid)
        characters.add_to_story(cid)
        return cid


class MemoryStorageTests(MemoryBase):
    def test_default_memory_shape(self):
        mem = chronicle.get_memory()
        self.assertEqual(mem["version"], 1)
        self.assertEqual(mem["scenes"], [])
        self.assertEqual(mem["chapters"], [])
        self.assertEqual(mem["characters"], {})
        self.assertEqual(mem["threads"], [])
        self.assertEqual(mem["source_msg_ids"], {})
        self.assertEqual(mem["last_scene"], {"present": [], "location": "", "time": ""})

    def test_normalize_legacy_and_dirty_data(self):
        raw = {
            "last_msg_id": "m7",
            "scenes": [
                {"id": "s1", "summary": "A" * 5000, "participants": ["c12345678"]},
                {"summary": ""},
                "bad",
            ],
            "chapters": [{"id": "ch1", "summary": "chapter"}],
            "characters": {
                "c12345678": {
                    "location": "hall",
                    "mood": "calm",
                    "goals": "one goal",
                    "knows": ["secret"],
                    "updated": "bad",
                },
                "bad-id": {"mood": "x"},
            },
            "threads": [f"t{i}" for i in range(20)],
            "fact_sources": {" Key ": ["m1", "m2"]},
            "last_scene": {"present": ["c12345678"], "location": "Hall"},
        }
        mem = chronicle.normalize_memory(raw, cid_map={"c12345678": "c87654321"})
        self.assertEqual(len(mem["scenes"]), 1)
        self.assertEqual(len(mem["scenes"][0]["summary"]), chronicle.SCENE_SUMMARY_MAX)
        self.assertEqual(mem["scenes"][0]["participants"], ["c87654321"])
        self.assertEqual(mem["characters"]["c87654321"]["goals"], ["one goal"])
        self.assertNotIn("c12345678", mem["characters"])
        self.assertLessEqual(len(mem["threads"]), chronicle.MAX_THREADS)
        self.assertEqual(mem["source_msg_ids"]["key"], ["m1", "m2"])
        self.assertEqual(mem["last_scene"]["present"], ["c12345678"])
        self.assertEqual(mem["chapters"][0]["summary"], "chapter")

    def test_set_get_clear(self):
        chronicle.set_memory(
            {
                "last_msg_id": "m1",
                "scenes": [{"id": "s1", "summary": "scene"}],
                "threads": ["find the key"],
            }
        )
        mem = chronicle.get_memory()
        self.assertEqual(mem["scenes"][0]["summary"], "scene")
        self.assertEqual(mem["threads"], ["find the key"])
        self.assertGreater(mem["updated"], 0)
        chronicle.clear_memory()
        mem = chronicle.get_memory()
        self.assertEqual(mem["scenes"], [])
        self.assertEqual(mem["threads"], [])

    def test_profile_memory_is_isolated_and_legacy_file_migrates(self):
        chronicle.set_memory({"scenes": [{"id": "s1", "summary": "story A"}]})
        other = storage.create_profile("Other memory", "story")
        try:
            storage.activate_profile(other)
            self.assertEqual(chronicle.get_memory()["scenes"], [])
            # an old profile may have legacy fact_sources and no last_scene
            path = os.path.join(storage._profile_dir(other), "memory.json")
            with open(path, "w", encoding="utf-8") as f:
                json.dump(
                    {
                        "scenes": [{"id": "sa", "summary": "old"}],
                        "fact_sources": {"Old fact": ["m1"]},
                    },
                    f,
                )
            storage.activate_profile(other)
            mem = chronicle.get_memory()
            self.assertEqual(mem["scenes"][0]["summary"], "old")
            self.assertEqual(mem["source_msg_ids"]["old fact"], ["m1"])
            storage.activate_profile(self.pid)
            self.assertEqual(chronicle.get_memory()["scenes"][0]["summary"], "story A")
        finally:
            storage.activate_profile(self.pid)
            storage.delete_profile(other)


class ChroniclePromptTests(unittest.TestCase):
    def test_prompt_has_schema_and_russian_variant(self):
        mem = chronicle.normalize_memory({"threads": ["promise"]})
        en = chronicle.chronicle_prompt(
            "User: hi", mem, {"c12345678": "Vika"}, ["Old fact"], "en"
        )
        self.assertEqual([m["role"] for m in en], ["system", "user"])
        self.assertIn("strict JSON", en[0]["content"])
        self.assertIn("scene_summary", en[1]["content"])
        self.assertIn("Old fact", en[1]["content"])
        ru = chronicle.chronicle_prompt(
            "User: привет", mem, {"c12345678": "Вика"}, [], "ru"
        )
        self.assertIn("хронист", ru[0]["content"].lower())
        self.assertIn("JSON", ru[1]["content"])

    def test_parse_response_handles_fences_and_garbage(self):
        parsed = chronicle.parse_chronicle_response(
            '```json\n{"scene_summary":"ok","facts":[]}\n```'
        )
        self.assertEqual(parsed["scene_summary"], "ok")
        self.assertIsNone(chronicle.parse_chronicle_response("not json"))
        self.assertIsNone(chronicle.parse_chronicle_response(""))
        self.assertIsNone(chronicle.parse_chronicle_response("[1,2]"))


class ChronicleLogicTests(MemoryBase):
    def setUp(self):
        super().setUp()
        self.vika = self.make_card("Вика", "VIKA_SECRET")
        self.kolya = self.make_card("Коля", "KOLYA_SECRET")
        self.lena = self.make_card("Лена", "LENA_SECRET")
        scene.set_scene([self.vika, self.kolya], location="Таверна")

    def _batch(self, n=8, with_segments=True, start=0):
        out = []
        for i in range(n):
            mid = f"m{start + i}"
            if i % 2 == 0:
                out.append(_msg(mid, "user", f"user turn {start + i}"))
            elif with_segments:
                speaker = self.vika if (i // 2) % 2 == 0 else self.kolya
                name = "Вика" if speaker == self.vika else "Коля"
                out.append(
                    _msg(
                        mid,
                        "assistant",
                        f"**{name}:** line {start + i}",
                        segments=[
                            {
                                "kind": "speaker",
                                "speaker_id": speaker,
                                "name": name,
                                "text": f"line {start + i}",
                            }
                        ],
                    )
                )
            else:
                out.append(_msg(mid, "assistant", f"reply {start + i}"))
        return out

    def test_maybe_update_threshold_and_mock_skip(self):
        msgs = self._batch(8)
        store = storage.history_store
        captured = []

        def fake_chat(prompt, cfg=None, **kw):
            captured.append((prompt, cfg))
            return json.dumps({"scene_summary": "They met."})

        with mock.patch.object(llm, "chat", side_effect=fake_chat):
            store.set(msgs[:7])
            self.assertFalse(chronicle.maybe_update(store, {"mock": False}))
            # mock mode skips even with enough messages
            store.set(msgs)
            self.assertFalse(chronicle.maybe_update(store, {"mock": True}))
            self.assertEqual(captured, [])
            self.assertTrue(chronicle.maybe_update(store, {"mock": False}))
        self.assertEqual(len(captured), 1)
        self.assertLessEqual(captured[0][1]["max_tokens"], 700)
        self.assertIn("They met.", chronicle.get_memory()["scenes"][0]["summary"])
        # second call without new messages does nothing
        with mock.patch.object(llm, "chat", side_effect=fake_chat):
            self.assertFalse(chronicle.maybe_update(store, {"mock": False}))
        self.assertEqual(len(captured), 1)

    def test_maybe_update_skips_when_memory_edited_mid_call(self):
        # BE-6: a manual edit landing during the LLM call must survive —
        # the chronicler drops its stale snapshot instead of clobbering it
        store = storage.history_store
        store.set(self._batch(8))
        holder = {}

        def fake_chat(prompt, cfg=None, **kw):
            mem = chronicle.get_memory()
            mem["last_scene"] = {"present": [], "location": "Manual place"}
            chronicle.set_memory(mem)
            holder["manual"] = chronicle.get_memory()
            return json.dumps({"scene_summary": "They met."})

        with mock.patch.object(llm, "chat", side_effect=fake_chat):
            self.assertFalse(chronicle.maybe_update(store, {"mock": False}))
        self.assertEqual(chronicle.get_memory(), holder["manual"])

    def test_scene_boundary_triggers_on_location_change(self):
        store = storage.history_store
        answers = iter(
            [
                json.dumps({"scene_summary": "First scene."}),
                json.dumps({"scene_summary": "Moved to the cellar."}),
            ]
        )
        with mock.patch.object(llm, "chat", side_effect=lambda *a, **k: next(answers)):
            store.set(self._batch(8))
            self.assertTrue(chronicle.maybe_update(store, {"mock": False}))
            more = self._batch(4, start=8)
            store.set(self._batch(8) + more)
            # only 4 new messages and the scene has not changed → not yet
            self.assertFalse(chronicle.maybe_update(store, {"mock": False}))
            scene.set_scene([self.vika, self.kolya], location="Подвал")
            self.assertTrue(chronicle.maybe_update(store, {"mock": False}))
        self.assertEqual(len(chronicle.get_memory()["scenes"]), 2)

    def test_json_fallback_and_errors_never_raise(self):
        store = storage.history_store
        store.set(self._batch(8))
        with mock.patch.object(llm, "chat", return_value="plain text summary"):
            self.assertTrue(chronicle.maybe_update(store, {"mock": False}))
        mem = chronicle.get_memory()
        self.assertEqual(mem["scenes"][0]["summary"], "plain text summary")
        store.set(self._batch(8, start=8))
        before = chronicle.get_memory()
        with mock.patch.object(llm, "chat", side_effect=llm.LLMError("down")):
            self.assertFalse(chronicle.maybe_update(store, {"mock": False}))
        self.assertEqual(chronicle.get_memory()["scenes"], before["scenes"])
        store.set(self._batch(8, start=16))
        with mock.patch.object(llm, "chat", side_effect=RuntimeError("boom")):
            self.assertFalse(chronicle.maybe_update(store, {"mock": False}))

    def test_apply_chronicle_facts_lorebook_dedupe_and_manual_protection(self):
        lorebook.add_entry(
            "Правила таверны", ["правила"], "Ручное правило", tags=["manual"]
        )
        messages = self._batch(8)
        data = {
            "scene_summary": "Вика спрятала ключ.",
            "facts": [
                {
                    "title": "Серебряный ключ",
                    "keys": ["ключ", "серебро"],
                    "content": "Вика спрятала серебряный ключ.",
                },
                {
                    "title": "Правила таверны",
                    "keys": ["правила"],
                    "content": "Автоправило",
                },
            ],
            "character_updates": [
                {
                    "id": self.vika,
                    "location": "hall",
                    "mood": "calm",
                    "goals": ["keep key"],
                    "knows": ["secret vika"],
                },
                {
                    "id": self.kolya,
                    "location": "outside",
                    "knows": ["secret kolya"],
                },
                {"id": self.lena, "knows": ["secret lena"]},
            ],
            "open_threads": ["Find the key"],
        }
        mem = chronicle.apply_chronicle({}, data, messages, {"mock": True})
        entries = lorebook.list_entries()
        auto = [e for e in entries if e["title"] == "Серебряный ключ"]
        manual = [e for e in entries if e["title"] == "Правила таверны"]
        self.assertEqual(len(auto), 1)
        self.assertIn("auto", auto[0]["tags"])
        self.assertEqual(manual[0]["content"], "Ручное правило")
        self.assertNotIn("auto", manual[0]["tags"])
        self.assertEqual(
            mem["source_msg_ids"]["серебряный ключ"], [m["id"] for m in messages]
        )
        self.assertIn(self.vika, mem["characters"])
        self.assertIn(self.kolya, mem["characters"])  # Kolya spoke in the batch
        self.assertNotIn(self.lena, mem["characters"])  # never a witness
        self.assertEqual(mem["characters"][self.kolya]["knows"], ["secret kolya"])
        self.assertEqual(mem["threads"], ["Find the key"])
        self.assertEqual(mem["last_msg_id"], messages[-1]["id"])
        self.assertEqual(mem["last_scene"]["location"], "Таверна")

        # contradiction: same fact title updates the auto entry, not duplicate
        data2 = {
            "scene_summary": "Ключ перенесли.",
            "facts": [
                {
                    "title": "Серебряный ключ",
                    "keys": ["сундук"],
                    "content": "Ключ теперь в сундуке.",
                }
            ],
            "character_updates": [{"id": self.vika, "location": "cellar"}],
        }
        messages2 = self._batch(4, start=8)
        mem = chronicle.apply_chronicle(mem, data2, messages2, {"mock": True})
        auto = [e for e in lorebook.list_entries() if e["title"] == "Серебряный ключ"]
        self.assertEqual(len(auto), 1)
        self.assertIn("сундук", auto[0]["content"])
        self.assertIn("сундук", auto[0]["keys"])
        self.assertEqual(mem["characters"][self.vika]["location"], "cellar")
        self.assertEqual(
            mem["source_msg_ids"]["серебряный ключ"], [m["id"] for m in messages2]
        )

    def test_compaction_folds_scenes_and_chapters(self):
        mem = {
            "scenes": [
                {
                    "id": f"s{i}",
                    "summary": f"scene {i} silver key",
                    "msg_ids": [f"m{i}"],
                }
                for i in range(31)
            ]
        }
        compacted = chronicle.compact_memory(mem)
        self.assertEqual(len(compacted["scenes"]), 21)
        self.assertEqual(len(compacted["chapters"]), 1)
        self.assertIn("scene 0", compacted["chapters"][0]["summary"])
        self.assertIn("scene 9", compacted["chapters"][0]["summary"])
        self.assertNotIn("scene 10", compacted["chapters"][0]["summary"])
        self.assertEqual(len(compacted["chapters"][0]["msg_ids"]), 10)
        # chapter bound: 13 chapters are merged down to 12
        mem2 = {
            "chapters": [
                {"id": f"ch{i}", "summary": f"chapter {i}", "scene_ids": [f"s{i}"]}
                for i in range(13)
            ]
        }
        c2 = chronicle.compact_memory(mem2)
        self.assertEqual(len(c2["chapters"]), chronicle.MAX_CHAPTERS)
        self.assertIn("chapter 0", c2["chapters"][0]["summary"])
        self.assertIn("chapter 1", c2["chapters"][0]["summary"])
        self.assertLessEqual(
            len(c2["chapters"][0]["summary"]), chronicle.CHAPTER_SUMMARY_MAX
        )

    def test_context_retrieval_privacy_and_budgets(self):
        mem = {
            "scenes": [
                {"id": "s1", "summary": "Вика спрятала серебряный ключ под половицей."},
                {"id": "s2", "summary": "Коля боится огня после пожара."},
            ],
            "characters": {
                self.vika: {
                    "location": "hall",
                    "mood": "calm",
                    "knows": ["пароль чёрного хода — сова-полночь"],
                },
                self.kolya: {
                    "location": "hall",
                    "mood": "tense",
                    "knows": ["тайна-коли-7"],
                },
            },
            "threads": ["Find the key"],
        }
        chronicle.set_memory(mem)
        cfg = {"mock": True}
        ru = chronicle.public_context("ru", query="серебряный ключ", cfg=cfg)
        self.assertIn("серебряный ключ", ru)
        self.assertIn("Find the key", ru)
        self.assertIn("Вика", ru)
        self.assertNotIn("сова-полночь", ru)
        self.assertNotIn("тайна-коли-7", ru)
        self.assertLessEqual(len(ru), chronicle.CONTEXT_MAX_CHARS)
        vika_mem = chronicle.actor_memory_text(self.vika, "ru", cfg=cfg)
        self.assertIn("сова-полночь", vika_mem)
        self.assertNotIn("тайна-коли-7", vika_mem)
        kolya_mem = chronicle.actor_memory_text(self.kolya, "ru", cfg=cfg)
        self.assertIn("тайна-коли-7", kolya_mem)
        self.assertNotIn("сова-полночь", kolya_mem)
        self.assertLessEqual(len(vika_mem), chronicle.ACTOR_MEMORY_MAX_CHARS)
        # huge memory stays inside budget
        chronicle.set_memory(
            {
                "scenes": [
                    {"id": f"s{i}", "summary": "очень длинная сцена " + "x" * 1000}
                    for i in range(40)
                ],
                "characters": {
                    self.vika: {
                        "goals": ["g" * 200] * 10,
                        "relationships": ["r" * 200] * 10,
                        "knows": ["k" * 200] * 10,
                    }
                },
                "threads": ["t" * 500] * 10,
            }
        )
        big = chronicle.public_context("ru", cfg=cfg)
        self.assertLessEqual(len(big), chronicle.CONTEXT_MAX_CHARS)
        big_actor = chronicle.actor_memory_text(self.vika, "ru", cfg=cfg)
        self.assertLessEqual(len(big_actor), chronicle.ACTOR_MEMORY_MAX_CHARS)

    def test_retrieval_finds_compacted_chapter_not_only_scenes(self):
        cfg = {"mock": True}
        chronicle.set_memory(
            {
                "scenes": [{"id": "s25", "summary": "Recent tavern chatter."}],
                "chapters": [
                    {
                        "id": "ch1",
                        "summary": "Early: Вика спрятала серебряный ключ под половицей.",
                    }
                ],
            }
        )
        ctx = chronicle.public_context("ru", query="серебряный ключ", cfg=cfg)
        self.assertIn("серебряный ключ", ctx)
        found = chronicle.retrieve_relevant("серебряный ключ", cfg=cfg)
        self.assertTrue(found)
        self.assertEqual(found[0]["kind"], "chapter")

    def test_semantic_indexes_scenes_and_retrieves_them(self):
        mem = {
            "scenes": [
                {"id": "s1", "summary": "Вика спрятала серебряный ключ в таверне."}
            ],
            "chapters": [{"id": "ch1", "summary": "Old castle and dragon history."}],
        }
        chronicle.set_memory(mem)
        strict_cfg = {
            "mock": False,
            "api_url": "http://127.0.0.1:1/v1",
            "api_key": "k",
            "model": "chat",
        }
        calls = []

        def fake_embed(texts, cfg):
            calls.append(list(texts))
            return [[1.0, 0.0] for _ in texts]

        with mock.patch.object(llm, "embedding_model", return_value="emb"):
            semantic.clear_index()
            idx = semantic.sync_index(
                [
                    {"id": "m1", "role": "user", "content": "hello"},
                ],
                strict_cfg,
                now=100,
                embed_fn=fake_embed,
            )
        roles = [(c["role"], c.get("kind")) for c in idx["chunks"]]
        self.assertIn(("memory", "scene"), roles)
        self.assertIn(("memory", "chapter"), roles)
        self.assertTrue(any("серебряный ключ" in t for batch in calls for t in batch))
        # raw-message retrieval does not return memory chunks
        self.assertEqual(
            semantic.retrieve(
                [{"id": "m1", "role": "user", "content": "hello"}],
                "серебряный",
                cfg={"mock": True},
                window=0,
                now=200,
            ),
            [],
        )
        hits = semantic.retrieve_scene_chunks(
            "серебряный ключ", cfg={"mock": True}, limit=2, now=200
        )
        self.assertTrue(hits)
        self.assertIn("серебряный ключ", hits[0]["text"])
        self.assertEqual(hits[0]["kind"], "scene")


class ChronicleIntegrationTests(MemoryBase):
    def setUp(self):
        super().setUp()
        self.vika = self.make_card("Вика", "VIKA_SECRET")
        self.kolya = self.make_card("Коля", "KOLYA_SECRET")
        characters.set_active_group([self.vika])
        scene.set_scene([self.vika, self.kolya], location="Таверна")

    def test_build_context_and_actor_prompt_include_memory(self):
        ctx = lorebook.build_context(
            [{"role": "user", "content": "hi"}],
            {"lang": "en", "story_lang": "en"},
            mode="roleplay",
            memory_text="- Вика: hall",
        )
        self.assertIn("Memory (scene, characters, open threads):", ctx)
        self.assertIn("- Вика: hall", ctx)
        ctx_ru = lorebook.build_context(
            [{"role": "user", "content": "привет"}],
            {"lang": "ru", "story_lang": "ru"},
            mode="roleplay",
            memory_text="- Вика: зал",
        )
        self.assertIn("Память истории", ctx_ru)
        self.assertIn("- Вика: зал", ctx_ru)
        msgs = actors.actor_messages(
            _card("Вика")["data"],
            [{"role": "user", "content": "hi"}],
            {"mock": True},
            {"location": "hall"},
            ["Вика"],
            "ru",
            memory_text="- Вика: знает пароль",
        )
        self.assertIn("Что ты знаешь и помнишь:", msgs[0]["content"])
        self.assertIn("знает пароль", msgs[0]["content"])
        self.assertIn("Место сцены", msgs[0]["content"])

    def test_actor_turn_receives_own_memory_only(self):
        chronicle.set_memory(
            {
                "scenes": [{"id": "s1", "summary": "Вика спрятала ключ."}],
                "characters": {
                    self.vika: {"location": "hall", "knows": ["секрет-вики"]},
                    self.kolya: {"location": "hall", "knows": ["секрет-коли"]},
                },
            }
        )
        captured = []

        def fake_chat(msgs, cfg=None, **kw):
            captured.append((msgs, cfg))
            return "Ответ."

        storage.config_store.update(lambda d: d.update(scene_director=True))
        with mock.patch.object(llm, "chat", side_effect=fake_chat):
            res = api.handle("POST", "/api/chat", {"message": "Вика, расскажи"})
        self.assertIn("Ответ.", res["reply"])
        self.assertGreaterEqual(len(captured), 1)
        # Vika's actor prompt sees her own memory and her own card only
        vika_sys = next(
            msgs[0]["content"]
            for msgs, _cfg in captured
            if "VIKA_SECRET" in msgs[0]["content"]
        )
        self.assertIn("секрет-вики", vika_sys)
        self.assertNotIn("секрет-коли", vika_sys)
        self.assertNotIn("KOLYA_SECRET", vika_sys)
        for msgs, _cfg in captured:
            kolya_sys = next(
                (m["content"] for m in msgs if "KOLYA_SECRET" in m["content"]),
                "",
            )
            if kolya_sys:
                self.assertIn("секрет-коли", kolya_sys)
                self.assertNotIn("секрет-вики", kolya_sys)
        # last prompt has public memory without private knows
        story = " ".join(str(m.get("content") or "") for m in captured[-1][0])
        self.assertIn("Вика спрятала ключ.", story)
        self.assertNotIn("секрет-вики", story)

    def test_generation_prompt_includes_public_memory(self):
        chronicle.set_memory(
            {"scenes": [{"id": "s1", "summary": "The tavern is quiet."}]}
        )
        captured = []

        def fake_chat(msgs, cfg=None, **kw):
            captured.append(msgs)
            return "ok"

        with mock.patch.object(llm, "chat", side_effect=fake_chat):
            api.handle("POST", "/api/chat", {"message": "Continue"})
        system = captured[0][0]["content"]
        self.assertIn("The tavern is quiet.", system)
        self.assertEqual(system.count("The tavern is quiet."), 1)

    def test_successful_turn_calls_chronicler_hook_and_failure_does_not(self):
        with (
            mock.patch.object(llm, "chat", return_value="reply"),
            mock.patch.object(chronicle, "maybe_update") as chron,
            mock.patch.object(api.memory, "maybe_update") as recap,
        ):
            api.handle("POST", "/api/chat", {"message": "hi"})
        chron.assert_called_once()
        recap.assert_called_once()
        chron.reset_mock()
        with (
            mock.patch.object(llm, "chat", side_effect=llm.LLMError("down")),
            mock.patch.object(chronicle, "maybe_update") as chron2,
        ):
            with self.assertRaises(llm.LLMError):
                api.handle("POST", "/api/chat", {"message": "hi"})
        chron2.assert_not_called()

    def test_memory_api_inspect_edit_clear_and_state(self):
        state = api.handle("GET", "/api/state", None)
        self.assertIn("memory", state)
        self.assertEqual(state["memory"]["scenes"], [])
        got = api.handle("GET", "/api/memory", None)
        self.assertEqual(got["memory"]["scenes"], [])
        saved = api.handle(
            "POST",
            "/api/memory",
            {
                "memory": {
                    "threads": ["Keep the key safe"],
                    "characters": {self.vika: {"location": "cellar", "knows": ["pw"]}},
                    "scenes": [{"id": "s1", "summary": "In the cellar."}],
                }
            },
        )
        self.assertEqual(saved["memory"]["threads"], ["Keep the key safe"])
        self.assertEqual(saved["memory"]["characters"][self.vika]["knows"], ["pw"])
        self.assertEqual(
            api.handle("GET", "/api/state", None)["memory"]["scenes"][0]["summary"],
            "In the cellar.",
        )
        with self.assertRaises(api.ApiError):
            api.handle("POST", "/api/memory", {"memory": "bad"})
        cleared = api.handle("POST", "/api/memory/clear", {})
        self.assertEqual(cleared["memory"]["threads"], [])
        self.assertEqual(chronicle.get_memory()["scenes"], [])

    def test_clear_history_and_commit_clear_after_reset_memory(self):
        chronicle.set_memory(
            {"threads": ["open"], "scenes": [{"id": "s1", "summary": "x"}]}
        )
        api.handle("POST", "/api/history/clear", {})
        self.assertEqual(chronicle.get_memory()["threads"], [])
        chronicle.set_memory({"threads": ["again"]})
        storage.history_store.set([_msg("m1", "user", "hi")])
        api.handle(
            "POST",
            "/api/story/commit",
            {"mode": "manual", "text": "Chapter", "clear_after": True},
        )
        self.assertEqual(chronicle.get_memory()["threads"], [])
        storage.history_store.set([])

    def test_memory_backup_roundtrip_and_old_archive(self):
        chronicle.set_memory(
            {
                "scenes": [
                    {
                        "id": "s1",
                        "summary": "Backup scene",
                        "participants": [self.vika],
                    }
                ],
                "characters": {
                    self.vika: {
                        "location": "hall",
                        "knows": ["secret"],
                    }
                },
                "threads": ["promise"],
                "source_msg_ids": {"fact": ["m1"]},
                "last_scene": {"present": [self.vika], "location": "Hall"},
            }
        )
        data, _ = backup.build_backup()
        storage.delete_profile(self.pid)
        storage.activate_profile(self.prev_pid)
        before = {p["id"] for p in storage.list_profiles()}
        backup.import_backup(data)
        new_profiles = [
            p
            for p in storage.list_profiles()
            if p["id"] not in before and p["name"] == "Chronicle test"
        ]
        self.assertEqual(len(new_profiles), 1)
        imported = new_profiles[0]["id"]
        try:
            storage.activate_profile(imported)
            mem = chronicle.get_memory()
            self.assertEqual(mem["scenes"][0]["summary"], "Backup scene")
            self.assertEqual(mem["threads"], ["promise"])
            self.assertEqual(mem["source_msg_ids"]["fact"], ["m1"])
            # card ids were remapped to the copied card; both scenes and state follow
            new_card_ids = characters.story_card_ids()
            self.assertTrue(new_card_ids)
            for cid in list(mem["characters"]) + list(mem["scenes"][0]["participants"]):
                self.assertIn(cid, new_card_ids)
        finally:
            storage.activate_profile(self.prev_pid)
            storage.delete_profile(imported)

    def test_old_backup_without_memory_imports_default(self):
        storage.history_store.set([_msg("m1", "user", "hi")])
        data, _ = backup.build_backup()
        src = zipfile.ZipFile(io.BytesIO(data))
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as dst:
            for info in src.infolist():
                if info.filename.endswith("/memory.json"):
                    continue
                dst.writestr(info, src.read(info.filename))
        before = {p["id"] for p in storage.list_profiles()}
        backup.import_backup(buf.getvalue())
        new_profiles = [
            p
            for p in storage.list_profiles()
            if p["id"] not in before and p["name"] == "Chronicle test"
        ]
        self.assertEqual(len(new_profiles), 1)
        imported = new_profiles[0]["id"]
        try:
            storage.activate_profile(imported)
            self.assertEqual(chronicle.get_memory()["scenes"], [])
            self.assertEqual(chronicle.get_memory()["source_msg_ids"], {})
        finally:
            storage.activate_profile(self.prev_pid)
            storage.delete_profile(imported)


class EvalStandTests(unittest.TestCase):
    def test_eval_stand_runs_long_scenario_and_passes(self):
        prev_cfg = storage.config_store.get()
        try:
            report = eval_memory.run_eval(messages=280, lang="ru")
            self.assertTrue(report["ok"], report["checks"])
            names = {c["name"] for c in report["checks"]}
            for required in (
                "call_count",
                "recall_key",
                "contradiction_single_auto_fact",
                "secret_isolation",
                "context_budgets",
                "latency",
            ):
                self.assertIn(required, names)
            self.assertEqual(report["metrics"]["chronicler_calls"], 35)
            self.assertEqual(report["metrics"]["other_llm_calls"], 0)
            self.assertGreater(report["metrics"]["chapters"], 0)
        finally:
            storage.config_store.set(prev_cfg)

    def test_eval_stand_rejects_out_of_range(self):
        with self.assertRaises(ValueError):
            eval_memory.run_eval(messages=100)


if __name__ == "__main__":
    unittest.main()
