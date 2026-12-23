"""Style prompts: language selection, exemplar rotation, scene hints, rewrite."""

import unittest

from server import locale_pack, prompts


class LangSelectionTests(unittest.TestCase):
    def test_norm_lang(self):
        self.assertEqual(prompts._norm_lang("ru"), "ru")
        self.assertEqual(prompts._norm_lang("ru-RU"), "ru")
        self.assertEqual(prompts._norm_lang("en"), "en")
        self.assertEqual(prompts._norm_lang(None), "en")
        self.assertEqual(prompts._norm_lang("klingon"), "en")  # unknown → default

    def test_all_strings_have_both_languages(self):
        for name in ("STYLE_RULES", "FEW_SHOT_HEADER"):
            d = getattr(prompts, name)
            self.assertIn("en", d)
            self.assertIn("ru", d)
        self.assertEqual(set(prompts.FEW_SHOT["en"]), {"dark", "light"})
        self.assertEqual(set(prompts.FEW_SHOT["ru"]), {"dark", "light"})
        self.assertEqual(len(prompts._ACCENTS["en"]), len(prompts._ACCENTS["ru"]))


class FewShotTests(unittest.TestCase):
    def test_registers_alternate_by_turn(self):
        dark_en = prompts.FEW_SHOT["en"]["dark"]
        light_en = prompts.FEW_SHOT["en"]["light"]
        self.assertIn(dark_en, prompts.few_shot(0, "en"))  # turn 0 → dark
        self.assertIn(light_en, prompts.few_shot(1, "en"))  # turn 1 → light
        self.assertIn(dark_en, prompts.few_shot(2, "en"))  # and back again
        self.assertIn(light_en, prompts.few_shot(3, "en"))

    def test_header_forbids_copying(self):
        header = prompts.FEW_SHOT_HEADER["en"]
        self.assertIn("do not copy", header)
        self.assertIn("не копируй", prompts.FEW_SHOT_HEADER["ru"])

    def test_russian_exemplars(self):
        self.assertIn(prompts.FEW_SHOT["ru"]["dark"], prompts.few_shot(0, "ru"))


class SceneHintTests(unittest.TestCase):
    def test_question_vs_short_vs_long(self):
        q = [{"role": "user", "content": "Что случилось?"}]
        s = [{"role": "user", "content": "Иди сюда"}]
        long_msg = [{"role": "user", "content": "Д" * 200}]
        self.assertIn(prompts._HINT_QUESTION["en"], prompts.scene_hint(q, "en"))
        self.assertIn(prompts._HINT_SHORT["en"], prompts.scene_hint(s, "en"))
        self.assertIn(prompts._HINT_LONG["en"], prompts.scene_hint(long_msg, "en"))

    def test_assistant_last_means_continue(self):
        msgs = [
            {"role": "user", "content": "hi"},
            {"role": "assistant", "content": "reply"},
        ]
        self.assertIn(prompts._HINT_CONTINUE["en"], prompts.scene_hint(msgs, "en"))

    def test_empty_history_has_no_reaction_hint(self):
        hint = prompts.scene_hint([], "en")
        self.assertIn(prompts._ACCENTS["en"][0], hint)
        self.assertIn(prompts._HINT_FREEDOM["en"], hint)
        self.assertNotIn(prompts._HINT_QUESTION["en"], hint)

    def test_accent_rotates_deterministically(self):
        for turn in range(7):
            msgs = [{"role": "user", "content": "x"}] * turn
            hint = prompts.scene_hint(msgs, "en")
            self.assertIn(prompts._ACCENTS["en"][turn % 6], hint)

    def test_russian_hints(self):
        q = [{"role": "user", "content": "Почему?"}]
        hint = prompts.scene_hint(q, "ru")
        self.assertIn(prompts._HINT_QUESTION["ru"], hint)
        self.assertIn(prompts._HINT_FREEDOM["ru"], hint)


class StyleBlockTests(unittest.TestCase):
    def test_contains_rules_exemplar_and_hint(self):
        msgs = [{"role": "user", "content": "Расскажи"}]
        block = prompts.style_block(msgs, "en")
        self.assertIn(prompts.STYLE_RULES["en"], block)
        self.assertIn(prompts.FEW_SHOT_HEADER["en"], block)
        self.assertIn(prompts._HINT_ACCENT_LABEL["en"], block)

    def test_russian_block(self):
        block = prompts.style_block([], "ru")
        self.assertIn(prompts.STYLE_RULES["ru"], block)
        self.assertIn(prompts._HINT_ACCENT_LABEL["ru"], block)

    def test_fact_contract_present_in_both_languages(self):
        for lang in ("en", "ru"):
            block = prompts.style_block([], lang)
            self.assertIn(prompts.FACT_CONTRACT[lang], block)
        self.assertIn("immutable canon", prompts.FACT_CONTRACT["en"])
        self.assertIn("неизменяемый канон", prompts.FACT_CONTRACT["ru"])

    def test_language_directive_is_present_and_leads(self):
        # the explicit "write in <lang>" line must be in the block (a small
        # model otherwise follows the conversation language) and must lead
        # it — drift-proofing the story-language setting
        for lang in ("en", "ru"):
            block = prompts.style_block([], lang)
            self.assertIn(prompts.LANGUAGE_DIRECTIVE[lang], block)
            self.assertTrue(
                block.startswith(prompts.LANGUAGE_DIRECTIVE[lang]),
                f"{lang}: directive should lead the style block",
            )

    def test_new_locales_have_localized_prompts(self):
        for code in (
            "es",
            "pt-BR",
            "de",
            "fr",
            "it",
            "pl",
            "uk",
            "tr",
            "zh-Hans",
            "ja",
            "ko",
            "id",
        ):
            block = prompts.style_block([], code, "roleplay")
            self.assertIn(prompts.LANGUAGE_DIRECTIVE[code], block)
            self.assertNotIn(
                prompts.LANGUAGE_DIRECTIVE["en"],
                block,
                f"{code}: English directive leaked into style block",
            )
            self.assertTrue(prompts.check_prompt(code).strip())
            self.assertTrue(prompts.continue_prompt(code).strip())
            self.assertTrue(prompts.role_prompt("story", code).strip())

    def test_directive_tables_have_both_languages(self):
        self.assertEqual(set(prompts.LANGUAGE_DIRECTIVE), set(locale_pack.LANGS))
        for v in prompts.LANGUAGE_DIRECTIVE.values():
            self.assertTrue(v.strip())

    def test_language_note_tables_have_both_languages(self):
        self.assertEqual(set(prompts.LANGUAGE_NOTE), set(locale_pack.LANGS))
        for v in prompts.LANGUAGE_NOTE.values():
            self.assertTrue(v.strip())


class RewriteTests(unittest.TestCase):
    def test_instruction_and_original_interpolated(self):
        p = prompts.rewrite_prompt("сделай грустнее", "Текст сцены.", "ru")
        self.assertIn("сделай грустнее", p)
        self.assertIn("Текст сцены.", p)
        self.assertIn(prompts.REWRITE_PROMPT["story"]["ru"].split("\n")[0], p)

    def test_empty_instruction_gets_default(self):
        p = prompts.rewrite_prompt("", "draft", "en")
        self.assertIn(prompts.REWRITE_DEFAULT_INSTRUCTION["en"], p)
        p2 = prompts.rewrite_prompt(None, "draft", "ru")
        self.assertIn(prompts.REWRITE_DEFAULT_INSTRUCTION["ru"], p2)

    def test_original_is_capped(self):
        huge = "x" * 9000
        p = prompts.rewrite_prompt("imp", huge, "en")
        self.assertLess(len(p), 7000)  # the draft is truncated, prompt stays bounded

    def test_no_echo_rule_present(self):
        self.assertIn("echo", prompts.REWRITE_PROMPT["story"]["en"])
        self.assertIn(
            "эха", prompts.REWRITE_PROMPT["story"]["ru"]
        )  # "не начинай с эха…"


class ModeTests(unittest.TestCase):
    """Every mode-specific prompt surface has story and roleplay variants."""

    def test_role_prompt_variants(self):
        self.assertIn("narrator", prompts.role_prompt("story", "en"))
        self.assertIn("game master", prompts.role_prompt("roleplay", "en"))
        self.assertIn("рассказчик", prompts.role_prompt("story", "ru"))
        self.assertIn("мастер игры", prompts.role_prompt("roleplay", "ru"))
        # unknown modes fall back to the story role, not a KeyError
        self.assertEqual(prompts.role_prompt("bogus"), prompts.role_prompt("story"))
        self.assertEqual(
            prompts.role_prompt(None, "ru"), prompts.role_prompt("story", "ru")
        )

    def test_style_rules_follow_mode(self):
        self.assertEqual(
            prompts.style_rules("en", "roleplay"), prompts.RP_STYLE_RULES["en"]
        )
        self.assertEqual(prompts.style_rules("ru"), prompts.STYLE_RULES["ru"])

    def test_roleplay_hints_replace_story_hints(self):
        q = [{"role": "user", "content": "Что ты сделаешь?"}]
        rp_hint = prompts.scene_hint(q, "ru", "roleplay")
        self.assertIn(prompts._RP_HINT_QUESTION["ru"], rp_hint)
        self.assertNotIn(prompts._HINT_QUESTION["ru"], rp_hint)
        act = [{"role": "user", "content": "вхожу в таверну"}]
        self.assertIn(
            prompts._RP_HINT_ACTION["ru"], prompts.scene_hint(act, "ru", "roleplay")
        )
        cont = [{"role": "assistant", "content": "…"}]
        self.assertIn(
            prompts._RP_HINT_CONTINUE["en"], prompts.scene_hint(cont, "en", "roleplay")
        )

    def test_roleplay_accents_rotate(self):
        for turn in range(len(prompts._RP_ACCENTS["en"])):
            msgs = [{"role": "user", "content": "x"}] * turn
            hint = prompts.scene_hint(msgs, "en", "roleplay")
            self.assertIn(
                prompts._RP_ACCENTS["en"][turn % len(prompts._RP_ACCENTS["en"])], hint
            )

    def test_style_block_uses_mode_tables(self):
        block = prompts.style_block([], "en", "roleplay")
        self.assertIn(prompts.RP_STYLE_RULES["en"], block)
        self.assertNotIn(prompts.STYLE_RULES["en"], block)
        block2 = prompts.style_block([], "ru", "story")
        self.assertIn(prompts.STYLE_RULES["ru"], block2)
        self.assertNotIn(prompts.RP_STYLE_RULES["ru"], block2)

    def test_rewrite_prompt_mode(self):
        p = prompts.rewrite_prompt("мягче", "реплика", "ru", "roleplay")
        self.assertIn("мастер игры", p)
        self.assertIn("мягче", p)
        p_en = prompts.rewrite_prompt("softer", "line", "en", "roleplay")
        self.assertIn("game master", p_en)
        # unknown mode → story template (no KeyError)
        self.assertIn("narrator", prompts.rewrite_prompt("x", "y", "en", "bogus"))


if __name__ == "__main__":
    unittest.main()
