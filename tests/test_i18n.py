"""i18n parity: EN/RU dictionaries must have identical key sets, and every
key referenced from markup or views must exist in both languages.

The dictionaries live in web/js/i18n.js (ES module) — they are read through
node so the test always sees the real frontend data, not a copy.
"""

import json
import re
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "web"

I18N_ATTR_RE = re.compile(r'data-i18n(?:-ph|-title|-aria)?="([^"]+)"')
# only statically referenced keys: t("key") / t("key", …). Dynamic building
# (t("prefix_" + x)) is intentionally not matched — such key families are
# checked explicitly below (wizard steps, reasoning levels).
T_CALL_RE = re.compile(r'\bt\(\s*"([^"]+)"\s*[),]')


def _load_dicts():
    """Run node to import the real i18n module and dump all dictionaries."""
    script = (
        f'import {{ i18nDiag }} from "{(WEB / "js" / "i18n.js").as_uri()}";\n'
        "console.log(JSON.stringify(i18nDiag()));\n"
    )
    proc = subprocess.run(
        ["node", "--input-type=module", "-e", script],
        capture_output=True,
        text=True,
        timeout=30,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"node failed: {proc.stderr.strip()}")
    return json.loads(proc.stdout.strip())


class I18nParityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not shutil.which("node"):
            raise unittest.SkipTest("node is not installed")
        cls.dicts = _load_dicts()
        cls.en = cls.dicts["en"]
        cls.ru = cls.dicts["ru"]
        cls.langs = list(cls.dicts)

    def test_key_sets_identical(self):
        en_keys = set(self.en)
        for lang, d in self.dicts.items():
            self.assertEqual(
                set(d),
                en_keys,
                f"{lang} dictionary keys differ from canonical EN",
            )

    def test_no_empty_values(self):
        for lang, d in self.dicts.items():
            empty = [k for k, v in d.items() if not str(v).strip()]
            self.assertEqual(empty, [], f"{lang} has empty values: {empty}")

    def test_placeholder_sets_identical(self):
        ph = re.compile(r"\{(\d+|n|name)\}")
        for lang, d in self.dicts.items():
            if lang == "en":
                continue
            bad = [
                k
                for k in self.en
                if sorted(ph.findall(str(self.en[k]))) != sorted(ph.findall(str(d[k])))
            ]
            self.assertEqual(bad, [], f"{lang} placeholder drift: {bad[:10]}")

    def test_markup_keys_exist(self):
        html = (WEB / "index.html").read_text(encoding="utf-8")
        keys = set(I18N_ATTR_RE.findall(html))
        self.assertTrue(keys, "no data-i18n attributes found — regex broken?")
        for lang, d in self.dicts.items():
            missing = sorted(k for k in keys if k not in d)
            self.assertEqual(missing, [], f"keys missing from {lang}: {missing}")

    def test_static_t_call_keys_exist(self):
        missing = []
        for js in sorted(WEB.glob("js/**/*.js")):
            if js.name == "i18n.js":
                continue  # the dictionary file itself (its comment shows t("key"))
            text = js.read_text(encoding="utf-8")
            for key in T_CALL_RE.findall(text):
                if any(key not in d for d in self.dicts.values()):
                    missing.append(f"{js.name}: {key}")
        self.assertEqual(missing, [], f"t() keys missing from a dictionary: {missing}")

    def test_wizard_step_keys_complete(self):
        # views/wizard.js builds "wizard.step.<mode>.<key>.<part>" dynamically;
        # both chat modes have their own questionnaire (server/wizard.py)
        sets = {
            "story": ("world", "characters", "places", "rules", "plot", "extra"),
            "roleplay": ("hero", "world", "npcs", "tone", "boundaries", "start"),
        }
        for mode, steps in sets.items():
            for step in steps:
                for part in ("title", "q"):
                    key = f"wizard.step.{mode}.{step}.{part}"
                    for lang, d in self.dicts.items():
                        self.assertIn(key, d, f"{lang} missing {key}")

    def test_provider_keys_complete(self):
        # views/settings.js PROVIDERS ids map to provider.<id> labels
        settings_js = (WEB / "js" / "views" / "settings.js").read_text(encoding="utf-8")
        ids = re.findall(r'id:\s*"([a-z_]+)"', settings_js)
        self.assertTrue(ids, "no PROVIDERS ids found — regex broken?")
        for pid in ids:
            key = f"provider.{pid}"
            for lang, d in self.dicts.items():
                self.assertIn(key, d, f"{lang} missing {key}")

    def test_core_eight_languages_are_wired(self):
        html = (WEB / "index.html").read_text(encoding="utf-8")
        for select_id in ("cfg-lang", "cfg-storylang"):
            block = re.search(
                rf'<select id="{select_id}">(.*?)</select>', html, re.DOTALL
            )
            self.assertIsNotNone(block, select_id)
            for code in (
                "en",
                "ru",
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
                self.assertIn(f'value="{code}"', block.group(1), select_id)
        self.assertEqual(
            set(self.langs),
            {
                "en",
                "ru",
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
            },
        )

    def test_server_prompt_packs_match_english_structure(self):
        from server import locale_pack, prompts, storage

        self.assertEqual(set(prompts.STYLE_RULES), set(locale_pack.LANGS))
        self.assertEqual(set(prompts.LANGUAGE_DIRECTIVE), set(locale_pack.LANGS))
        self.assertEqual(set(prompts.CHECK_SYSTEM), set(locale_pack.LANGS))
        packs = ROOT / "server" / "locales"
        en = json.loads((packs / "en.json").read_text(encoding="utf-8"))
        ph = re.compile(r"\{[a-zA-Z_][a-zA-Z0-9_]*\}")
        for code in locale_pack.LANGS:
            if code in ("en", "ru"):
                continue
            data = json.loads((packs / f"{code}.json").read_text(encoding="utf-8"))
            self.assertEqual(set(data), set(en), code)
            for key, value in en.items():
                self.assertEqual(
                    sorted(ph.findall(json.dumps(value, ensure_ascii=False))),
                    sorted(ph.findall(json.dumps(data[key], ensure_ascii=False))),
                    f"{code}.{key} placeholder drift",
                )
                block = prompts.style_block([], code, "roleplay")
                self.assertTrue(block.strip())
        self.assertEqual(storage.story_lang({"story_lang": "pt-BR"}), "pt-BR")
        self.assertEqual(storage.story_lang({"lang": "de"}), "de")
        self.assertEqual(storage.normalize_lang("es-MX"), "es")
        self.assertEqual(storage.normalize_lang("unknown"), "en")

    def test_reasoning_level_keys_complete(self):
        # main.js / settings.js build "settings.reasoning_<level>" dynamically
        # from the effort levels the server module knows about
        from server import reasoning

        for lvl in reasoning.EFFORT_LEVELS:
            key = f"settings.reasoning_{lvl}"
            for lang, d in self.dicts.items():
                self.assertIn(key, d, f"{lang} missing {key}")


if __name__ == "__main__":
    unittest.main()
