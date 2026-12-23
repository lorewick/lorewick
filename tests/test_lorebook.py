"""Lorebook: CRUD, upsert-by-title, key activation, chronicle, context."""

import unittest

from server import lorebook, prompts, storage


class LorebookCrudTests(unittest.TestCase):
    def setUp(self):
        storage.lorebook_store.set([])

    def tearDown(self):
        storage.lorebook_store.set([])

    def test_add_normalizes_keys(self):
        e = lorebook.add_entry(
            "  Башня  ", [" Башня ", "Вышка", "  "], "  Каменная башня.  "
        )
        self.assertEqual(e["title"], "Башня")
        self.assertEqual(e["keys"], ["башня", "вышка"])
        self.assertEqual(e["content"], "Каменная башня.")
        self.assertEqual(len(lorebook.list_entries()), 1)

    def test_update_and_delete(self):
        e = lorebook.add_entry("Меч", ["меч"], "Старый меч.")
        u = lorebook.update_entry(e["id"], {"content": "Зачарованный меч."})
        self.assertIsNotNone(u)
        self.assertEqual(u["content"], "Зачарованный меч.")
        self.assertGreaterEqual(u["updated"], e["updated"])
        lorebook.delete_entry(e["id"])
        self.assertEqual(lorebook.list_entries(), [])
        self.assertIsNone(lorebook.update_entry("nonexistent", {"content": "x"}))

    def test_upsert_add_then_update(self):
        r1 = lorebook.upsert_entries(
            [{"title": "Ария", "keys": ["ария"], "content": "Героиня."}],
            tags=["wizard"],
        )
        self.assertEqual(r1, [{"action": "added", "title": "Ария"}])
        r2 = lorebook.upsert_entries(
            [{"title": "ария", "keys": ["героиня"], "content": "Героиня, 20 лет."}]
        )
        self.assertEqual(r2, [{"action": "updated", "title": "ария"}])
        entries = lorebook.list_entries()
        self.assertEqual(len(entries), 1)  # merged by title, not duplicated
        self.assertEqual(entries[0]["content"], "Героиня, 20 лет.")
        self.assertIn("ария", entries[0]["keys"])
        self.assertIn("героиня", entries[0]["keys"])

    def test_upsert_skips_empty_and_garbage(self):
        r = lorebook.upsert_entries(
            [
                {"title": "", "content": "x"},
                {"title": "Y", "content": ""},
                "not-a-dict",
                None,
            ]
        )
        self.assertEqual(r, [])
        self.assertEqual(lorebook.list_entries(), [])

    def test_duplicate_detection_normalizes_and_avoids_false_merges(self):
        e = lorebook.add_entry("Анна", ["анна", "героиня"], "Хранительница.")
        # punctuation/case/patronymic variants map to the same entry
        self.assertEqual(
            lorebook.find_duplicate_entry("  анна (королева)! ")["id"], e["id"]
        )
        # a shared generic key must never merge two different characters
        self.assertIsNone(lorebook.find_duplicate_entry("Борис", ["борис", "героиня"]))
        # CJK titles have no spaces: two-character containment still matches
        zh = lorebook.add_entry("安娜", ["安娜"], "Хранительница.")
        self.assertEqual(lorebook.find_duplicate_entry("安娜女王")["id"], zh["id"])
        self.assertIsNone(lorebook.find_duplicate_entry("完全不同的名字"))

    def test_upsert_merges_title_variant_not_new_character(self):
        lorebook.add_entry("Анна", ["анна", "героиня"], "Хранительница.")
        r = lorebook.upsert_entries(
            [
                {
                    "title": "Анна (королева)",
                    "keys": ["королева"],
                    "content": "Теперь королева.",
                },
                {"title": "Борис", "keys": ["борис", "героиня"], "content": "Рыбак."},
            ]
        )
        self.assertEqual([x["action"] for x in r], ["updated", "added"])
        titles = sorted(e["title"] for e in lorebook.list_entries())
        self.assertEqual(titles, ["Анна", "Борис"])
        self.assertEqual(
            next(e for e in lorebook.list_entries() if e["title"] == "Анна")["content"],
            "Теперь королева.",
        )

    def test_upsert_keys_as_string(self):
        # a string keys value becomes a single key (not split on commas)
        lorebook.upsert_entries(
            [{"title": "Лес", "keys": "тёмный лес", "content": "Тёмный лес."}]
        )
        self.assertEqual(lorebook.list_entries()[0]["keys"], ["тёмный лес"])

    def test_story_entry_tagged(self):
        e = lorebook.add_story_entry("Глава 1", "Текст главы.")
        self.assertIn("story", e["tags"])
        self.assertEqual(e["keys"], ["story"])


class InternalFieldsTests(unittest.TestCase):
    def test_new_entry_defaults(self):
        e = lorebook.new_entry("Башня", ["башня"], "Текст")
        self.assertEqual(e["secondary_keys"], [])
        self.assertFalse(e["selective"])
        self.assertEqual(e["insertion_order"], 100)

    def test_normalize_preserves_internal_fields(self):
        raw = [
            {
                "title": "Замок",
                "keys": ["замок"],
                "secondary_keys": ["Король", "  Трон "],
                "selective": True,
                "insertion_order": "42",
                "content": "Замок.",
            }
        ]
        e = lorebook.normalize_entries(raw)[0]
        self.assertEqual(e["secondary_keys"], ["король", "трон"])
        self.assertTrue(e["selective"])
        self.assertEqual(e["insertion_order"], 42)

    def test_garbage_order_defaults(self):
        for bad in ("abc", None, [], {}, True):
            e = lorebook.normalize_entries([{"title": "X", "insertion_order": bad}])[0]
            self.assertEqual(e["insertion_order"], 100)

    def test_old_entry_without_fields_reads(self):
        e = lorebook.normalize_entries([{"title": "Old", "keys": ["old"]}])[0]
        self.assertEqual(e["secondary_keys"], [])
        self.assertFalse(e["selective"])
        self.assertEqual(e["insertion_order"], 100)

    def test_update_content_keeps_hidden_fields(self):
        storage.lorebook_store.set([])
        e = lorebook.new_entry("X", ["x"], "old")
        storage.lorebook_store.set(
            [dict(e, secondary_keys=["y"], selective=True, insertion_order=7)]
        )
        u = lorebook.update_entry(e["id"], {"content": "new"})
        self.assertEqual(u["content"], "new")
        self.assertEqual(u["secondary_keys"], ["y"])
        self.assertTrue(u["selective"])
        self.assertEqual(u["insertion_order"], 7)
        storage.lorebook_store.set([])


class ActivationTests(unittest.TestCase):
    def test_key_match_with_russian_endings(self):
        e = lorebook.new_entry("Башня", ["башня"], "Каменная башня.")
        msgs = [{"role": "user", "content": "Она шла к башне и смотрела на неё."}]
        active = lorebook.active_entries([e], msgs)
        self.assertEqual(len(active), 1)  # stem "башн" finds "башне"

    def test_constant_entries_always_active(self):
        e = lorebook.new_entry(
            "Правило мира",
            ["xyzzy-never-mentioned"],
            "Магия здесь невозможна.",
            constant=True,
        )
        msgs = [{"role": "user", "content": "Обычный день без магии."}]
        active = lorebook.active_entries([e], msgs)
        self.assertEqual(len(active), 1)

    def test_no_match_no_activation(self):
        e = lorebook.new_entry("Башня", ["башня"], "Каменная башня.")
        msgs = [{"role": "user", "content": "Герой сказал что-то про море."}]
        self.assertEqual(lorebook.active_entries([e], msgs), [])

    def test_short_keys_ignored(self):
        e = lorebook.new_entry("X", ["ab", "cd"], "…")
        msgs = [{"role": "user", "content": "ab cd"}]
        self.assertEqual(lorebook.active_entries([e], msgs), [])

    def test_model_messages_also_count(self):
        e = lorebook.new_entry("Башня", ["башня"], "Каменная башня.")
        msgs = [{"role": "assistant", "content": "Башня была видна отовсюду."}]
        self.assertEqual(lorebook.active_entries([e], msgs), [e])

    def test_short_key_does_not_match_word_prefix(self):
        e = lorebook.new_entry("Кот", ["кот"], "Рыжий кот.")
        msgs = [{"role": "user", "content": "который час?"}]
        self.assertEqual(lorebook.active_entries([e], msgs), [])
        msgs = [{"role": "user", "content": "кот спит"}]
        self.assertEqual(lorebook.active_entries([e], msgs), [e])

    def test_russian_endings(self):
        e = lorebook.new_entry("Башня", ["башня"], "Каменная башня.")
        for text in ("у башне", "вижу башню", "любуюсь башней"):
            self.assertEqual(
                lorebook.active_entries([e], [{"role": "user", "content": text}]),
                [e],
                text,
            )

    def test_phrase_requires_full_phrase(self):
        e = lorebook.new_entry("Лес", ["тёмный лес"], "Тёмный лес.")
        for text, want in (
            ("тёмный лес шумит", [e]),
            ("тёмный", []),
            ("лес", []),
            ("тёмный замок и лес", []),
        ):
            self.assertEqual(
                lorebook.active_entries([e], [{"role": "user", "content": text}]),
                want,
                text,
            )

    def test_selective_secondary_key_required(self):
        e = lorebook.new_entry("Волк", ["волк"], "Серый волк.")
        e["secondary_keys"] = ["луна"]
        e["selective"] = True
        self.assertEqual(
            lorebook.active_entries([e], [{"role": "user", "content": "волк"}]),
            [],
        )
        self.assertEqual(
            lorebook.active_entries(
                [e], [{"role": "user", "content": "волк воет, луна светит"}]
            ),
            [e],
        )

    def test_secondary_keys_ignored_without_selective(self):
        e = lorebook.new_entry("Волк", ["волк"], "Серый волк.")
        e["secondary_keys"] = ["луна"]
        e["selective"] = False
        self.assertEqual(
            lorebook.active_entries([e], [{"role": "user", "content": "волк"}]),
            [e],
        )

    def test_scan_depth_limits_window(self):
        e = lorebook.new_entry("Башня", ["башня"], "Каменная башня.")
        e["scan_depth"] = 2
        msgs = [
            {"role": "user", "content": "башня"},
            {"role": "assistant", "content": "ответ"},
            {"role": "user", "content": "другое"},
        ]
        self.assertEqual(lorebook.active_entries([e], msgs), [])
        e["scan_depth"] = 3
        self.assertEqual(lorebook.active_entries([e], msgs), [e])


class BudgetOrderTests(unittest.TestCase):
    def _matching(self, title, content="x", **extra):
        e = lorebook.new_entry(title, ["ключ"], content)
        e.update(extra)
        return e

    def test_at_most_sixteen_entries(self):
        entries = [self._matching(f"E{i}") for i in range(30)]
        active = lorebook.active_entries(entries, [{"role": "user", "content": "ключ"}])
        self.assertEqual(len(active), 16)

    def test_constants_go_first(self):
        const = self._matching("Const", constant=True, insertion_order=999)
        normal = self._matching("Normal", insertion_order=1)
        active = lorebook.active_entries(
            [normal, const], [{"role": "user", "content": "ключ"}]
        )
        self.assertEqual([e["title"] for e in active], ["Const", "Normal"])

    def test_insertion_order_sorts_equal_scores(self):
        late = self._matching("Late", insertion_order=50)
        early = self._matching("Early", insertion_order=10)
        active = lorebook.active_entries(
            [late, early], [{"role": "user", "content": "ключ"}]
        )
        self.assertEqual([e["title"] for e in active], ["Early", "Late"])

    def test_oversized_entry_skipped_others_kept(self):
        huge = self._matching("Huge", "x" * 7000, insertion_order=1)
        small = self._matching("Small", "ok", insertion_order=2)
        active = lorebook.active_entries(
            [huge, small], [{"role": "user", "content": "ключ"}]
        )
        self.assertEqual([e["title"] for e in active], ["Small"])

    def test_char_budget_respected(self):
        old = lorebook.MAX_ACTIVE_CHARS
        lorebook.MAX_ACTIVE_CHARS = 100
        self.addCleanup(setattr, lorebook, "MAX_ACTIVE_CHARS", old)
        entries = [self._matching(f"E{i}", "x" * 60) for i in range(5)]
        active = lorebook.active_entries(entries, [{"role": "user", "content": "ключ"}])
        self.assertEqual(len(active), 1)
        self.assertLessEqual(
            sum(len(e["content"]) for e in active), lorebook.MAX_ACTIVE_CHARS
        )


class ChronicleTests(unittest.TestCase):
    def test_chronicle_budget_takes_latest(self):
        entries = [
            lorebook.new_entry("Глава 1", [], "A" * 100, tags=["story"]),
            lorebook.new_entry("Глава 2", [], "B" * 100, tags=["story"]),
        ]
        entries[0]["created"] = 1.0
        entries[1]["created"] = 2.0
        text = lorebook.chronicle_text(entries, {"max_story_chars": 150})
        self.assertIn("B" * 50, text)  # the latest chapter fits
        self.assertNotIn("A" * 50, text)  # the older one is over budget
        self.assertIn("Глава 2", text)

    def test_non_story_entries_excluded(self):
        entries = [lorebook.new_entry("Персонаж", [], "Описание.", tags=["wizard"])]
        self.assertEqual(lorebook.chronicle_text(entries, {}), "")


class ContextTests(unittest.TestCase):
    def setUp(self):
        storage.lorebook_store.set([])
        storage.history_store.set([])

    def tearDown(self):
        storage.lorebook_store.set([])
        storage.history_store.set([])

    def test_build_context_english(self):
        lorebook.add_entry("Башня", ["башня"], "Каменная башня на холме.")
        cfg = dict(storage.config_store.get(), lang="en")
        ctx = lorebook.build_context(
            [{"role": "user", "content": "Дорога шла к башне"}], cfg
        )
        self.assertIn("Каменная башня на холме.", ctx)
        self.assertIn("Lorebook (active entries):", ctx)
        self.assertIn("How to write", ctx)  # style block at the end

    def test_build_context_russian(self):
        lorebook.add_entry("Башня", ["башня"], "Каменная башня на холме.")
        cfg = dict(storage.config_store.get(), lang="ru")
        ctx = lorebook.build_context(
            [{"role": "user", "content": "Дорога шла к башне"}], cfg
        )
        self.assertIn("Lorebook (актуальные записи):", ctx)
        self.assertIn("Как писать", ctx)

    def test_build_context_all_locales(self):
        # Regression (P0): context labels used to be a bare en/ru dict lookup,
        # so every other supported locale crashed generation with KeyError.
        # All 14 locales must assemble a full context (every layer populated).
        from server import locale_pack

        lorebook.add_entry("Башня", ["башня"], "Каменная башня на холме.")
        msgs = [{"role": "user", "content": "Дорога шла к башне"}]
        for code in locale_pack.LANGS:
            cfg = dict(storage.config_store.get(), lang=code)
            ctx = lorebook.build_context(
                msgs,
                cfg,
                mode="roleplay",
                player={"name": "Alex", "description": "Hero description."},
                memory_text="Scene memory text.",
                recap="Earlier events text.",
                relevant=["A relevant moment."],
            )
            self.assertIn("Каменная башня на холме.", ctx)
            self.assertIn("Alex", ctx)
            self.assertIn("Hero description.", ctx)
            self.assertIn("Scene memory text.", ctx)
            self.assertIn("Earlier events text.", ctx)
            self.assertIn("A relevant moment.", ctx)
            if code == "ru":
                self.assertIn("Lorebook (актуальные записи):", ctx)
            else:
                self.assertIn(
                    locale_pack.tr(
                        code, "lorebook_label_entries", "Lorebook (active entries):"
                    ),
                    ctx,
                )

    def test_hero_card_block_only_in_roleplay(self):
        msgs = [{"role": "user", "content": "hi"}]
        player = {"name": "Alex", "description": "A wandering cartographer."}
        rp = lorebook.build_context(
            msgs, {"lang": "en", "story_lang": "en"}, mode="roleplay", player=player
        )
        self.assertIn("Player character (hero): Alex", rp)
        self.assertIn("A wandering cartographer.", rp)
        story = lorebook.build_context(
            msgs, {"lang": "en", "story_lang": "en"}, mode="story", player=player
        )
        self.assertNotIn("Player character (hero)", story)
        self.assertNotIn("A wandering cartographer.", story)
        ru = lorebook.build_context(
            msgs, {"lang": "ru", "story_lang": "ru"}, mode="roleplay", player=player
        )
        self.assertIn("Герой игрока: Alex", ru)

    def test_missing_pack_keys_fall_back_to_english(self):
        # A new/partial locale pack must never crash generation: missing
        # label/role keys fall back to the English defaults.
        from unittest import mock

        from server import locale_pack

        lorebook.add_entry("Башня", ["башня"], "Каменная башня на холме.")
        cfg = dict(storage.config_store.get(), lang="de")
        with mock.patch.object(locale_pack, "pack", return_value={}):
            ctx = lorebook.build_context(
                [{"role": "user", "content": "Дорога шла к башне"}],
                cfg,
                mode="roleplay",
                player={"name": "Alex", "description": "Hero description."},
            )
        self.assertIn("Lorebook (active entries):", ctx)
        self.assertIn("Hero description.", ctx)

    def test_style_block_is_last(self):
        # recency order in the prompt: lorebook first, style rules after,
        # the per-turn hint at the very end
        lorebook.add_entry("Башня", ["башня"], "Каменная башня на холме.")
        cfg = dict(storage.config_store.get(), lang="en")
        ctx = lorebook.build_context(
            [{"role": "user", "content": "Дорога шла к башне"}], cfg
        )
        lore_pos = ctx.find("Lorebook (active entries):")
        style_pos = ctx.find("How to write")
        exemplar_pos = ctx.find("Exemplar of the writing bar")
        hint_pos = ctx.find("Direction for this turn:")
        self.assertGreater(lore_pos, -1)
        self.assertGreater(style_pos, lore_pos)
        self.assertGreater(exemplar_pos, style_pos)
        self.assertGreater(hint_pos, exemplar_pos)


class ModeContextTests(unittest.TestCase):
    """build_context(mode=...): story keeps the user's role, roleplay is GM."""

    def setUp(self):
        storage.lorebook_store.set([])
        storage.history_store.set([])

    def tearDown(self):
        storage.lorebook_store.set([])
        storage.history_store.set([])

    def test_roleplay_ignores_custom_system_prompt(self):
        cfg = dict(
            storage.config_store.get(),
            lang="en",
            system_prompt="You are a fairy-tale narrator.",
        )
        ctx = lorebook.build_context(
            [{"role": "user", "content": "I enter the cave"}], cfg, mode="roleplay"
        )
        self.assertIn(prompts.ROLE_PROMPT["roleplay"]["en"], ctx)
        self.assertNotIn("fairy-tale narrator", ctx)
        self.assertIn(prompts.RP_STYLE_RULES["en"], ctx)

    def test_story_keeps_custom_system_prompt(self):
        cfg = dict(
            storage.config_store.get(),
            lang="en",
            system_prompt="You are a fairy-tale narrator.",
        )
        ctx = lorebook.build_context(
            [{"role": "user", "content": "Once upon a time"}], cfg, mode="story"
        )
        self.assertTrue(ctx.startswith("You are a fairy-tale narrator."))
        self.assertIn(prompts.STYLE_RULES["en"], ctx)

    def test_story_without_custom_prompt_uses_builtin_role(self):
        cfg = dict(storage.config_store.get(), lang="en", system_prompt="")
        ctx = lorebook.build_context(
            [{"role": "user", "content": "Once upon a time"}], cfg, mode="story"
        )
        self.assertTrue(ctx.startswith(prompts.ROLE_PROMPT["story"]["en"]))

    def test_default_prompt_localizes_with_story_lang(self):
        # the stored config default IS the English built-in role, frozen at
        # config creation — with a Russian story language the localized
        # built-in replaces the stale-language default
        cfg = dict(
            storage.config_store.get(),
            lang="en",
            story_lang="ru",
            system_prompt=prompts.role_prompt("story", "en"),
        )
        ctx = lorebook.build_context(
            [{"role": "user", "content": "hello"}], cfg, mode="story"
        )
        self.assertTrue(ctx.startswith(prompts.ROLE_PROMPT["story"]["ru"]))
        self.assertNotIn(prompts.ROLE_PROMPT["story"]["en"], ctx)

    def test_custom_prompt_is_never_localized(self):
        # a customized system prompt is the user's own text: it stays as-is
        # even when the story language is Russian
        cfg = dict(
            storage.config_store.get(),
            lang="en",
            story_lang="ru",
            system_prompt="You are a fairy-tale narrator.",
        )
        ctx = lorebook.build_context(
            [{"role": "user", "content": "hello"}], cfg, mode="story"
        )
        self.assertTrue(ctx.startswith("You are a fairy-tale narrator."))

    def test_invalid_mode_falls_back_to_story(self):
        cfg = dict(storage.config_store.get(), lang="en", system_prompt="Custom role.")
        ctx = lorebook.build_context(
            [{"role": "user", "content": "hello"}], cfg, mode="bogus"
        )
        self.assertTrue(ctx.startswith("Custom role."))

    def test_mode_none_uses_active_profile_mode(self):
        # mode=None resolves through the active profile — pin it explicitly so
        # the test does not depend on which profile other modules left active
        pid = storage.create_profile("T-ctx-mode", "story")
        try:
            cfg = dict(
                storage.config_store.get(), lang="en", system_prompt="Custom role."
            )
            ctx = lorebook.build_context([{"role": "user", "content": "hello"}], cfg)
            self.assertTrue(ctx.startswith("Custom role."))
        finally:
            storage.delete_profile(pid)


class NormalizeTests(unittest.TestCase):
    """P1-19: input normalization — damaged entries never reach the store."""

    def test_drops_non_dicts_and_coerces_fields(self):
        raw = [
            "не словарь",
            None,
            {"title": "Башня", "content": "Каменная башня", "keys": "башня"},
            {  # wrong types everywhere, missing constant/updated
                "id": 42,
                "title": 5,
                "content": None,
                "keys": ["Меч", 7, ""],
                "constant": "yes",
                "tags": ["lokki", None, "  "],
                "updated": "вчера",
            },
        ]
        out = lorebook.normalize_entries(raw)
        self.assertEqual(len(out), 2)  # non-dicts dropped
        e1 = out[0]
        self.assertTrue(e1["id"])  # generated
        self.assertEqual(e1["keys"], ["башня"])  # bare string → one key
        self.assertFalse(e1["constant"])  # missing → False
        self.assertIsInstance(e1["updated"], float)  # missing → now
        self.assertIsInstance(e1["created"], float)
        e2 = out[1]
        self.assertEqual(e2["id"], "42")  # coerced to str
        self.assertEqual(e2["title"], "5")
        self.assertEqual(e2["content"], "")
        self.assertEqual(e2["keys"], ["меч", "7"])  # coerced like _clean_keys
        self.assertTrue(e2["constant"])  # truthy → bool
        self.assertEqual(e2["tags"], ["lokki"])
        self.assertIsInstance(e2["updated"], float)  # garbage → now

    def test_none_input(self):
        self.assertEqual(lorebook.normalize_entries(None), [])


class DamagedEntryTests(unittest.TestCase):
    """Generation survives already-corrupted lorebook entries (defensive reads)."""

    def test_entry_score_tolerates_missing_constant(self):
        self.assertEqual(lorebook._entry_score({"title": "x"}, "привет"), 0)

    def test_entry_score_tolerates_bad_keys(self):
        e = {"constant": False, "keys": [7, None, "меч"]}
        self.assertEqual(lorebook._entry_score(e, "меч у стены"), 1)

    def test_build_context_tolerates_damaged_entries(self):
        damaged = [
            {"id": "a", "keys": ["башня"]},  # no constant/title/content
            {  # story chapter without created
                "id": "b",
                "title": "Глава",
                "content": "Текст главы",
                "tags": ["story"],
                "keys": [],
            },
        ]
        cfg = dict(storage.config_store.get(), lang="ru")
        ctx = lorebook.build_context(
            [{"role": "user", "content": "Дорога шла к башне"}], cfg, entries=damaged
        )
        self.assertIn("Текст главы", ctx)  # the chronicle made it through


if __name__ == "__main__":
    unittest.main()
