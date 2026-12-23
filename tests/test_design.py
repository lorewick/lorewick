"""Design-system contract: palette tokens and WCAG contrast, zero dependencies.

Parses the palette blocks in web/css/style.css (the single source of truth)
and checks every palette × day/night combination. This catches the kind of
regression that used to slip through: a token changed for looks, breaking
text contrast in only one of 18 themes.
"""

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CSS_PATH = ROOT / "web" / "css" / "style.css"

PALETTES = (
    "everyday",
    "mono",
    "romantic",
    "anime",
    "neon",
    "book",
    "gothic",
    "yarobot",
    "ocean",
)
THEMES = ("dark", "light")

TEXT_TOKENS = ("--text", "--text2", "--text3")
SURFACES = ("--bg", "--bg2", "--panel", "--panel2")
STATUS_TOKENS = ("--danger", "--ok")


def _parse_css_blocks():
    css = CSS_PATH.read_text(encoding="utf-8")
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.DOTALL)
    blocks = {}
    for m in re.finditer(r"(?P<sel>[^{}]+)\{(?P<body>[^{}]*)\}", css):
        sel = " ".join(m.group("sel").split())
        vals = dict(re.findall(r"(--[\w-]+)\s*:\s*([^;]+);", m.group("body")))
        if vals:
            blocks[sel] = vals
    return blocks


def _parse_color(value):
    value = value.strip()
    if value.startswith("#"):
        h = value[1:]
        if len(h) == 3:
            h = "".join(c * 2 for c in h)
        return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16), 1.0)
    m = re.match(r"rgba?\(([^)]+)\)", value)
    if m:
        parts = [float(x.strip()) for x in m.group(1).split(",")]
        return (parts[0], parts[1], parts[2], parts[3] if len(parts) > 3 else 1.0)
    raise ValueError(f"unsupported colour token: {value!r}")


def _blend(fg, bg):
    a = fg[3]
    return (
        fg[0] * a + bg[0] * (1 - a),
        fg[1] * a + bg[1] * (1 - a),
        fg[2] * a + bg[2] * (1 - a),
        1.0,
    )


def _luminance(c):
    def channel(v):
        v /= 255
        return v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4

    return 0.2126 * channel(c[0]) + 0.7152 * channel(c[1]) + 0.0722 * channel(c[2])


def _contrast(a, b):
    la, lb = _luminance(a), _luminance(b)
    return (max(la, lb) + 0.05) / (min(la, lb) + 0.05)


class DesignTokenTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.blocks = _parse_css_blocks()
        cls.base_dark = cls.blocks[':root, [data-theme="dark"]']
        cls.base_light = cls.blocks['[data-theme="light"]']

    def _tokens(self, palette, theme):
        tokens = dict(self.base_light if theme == "light" else self.base_dark)
        if palette != "everyday":
            key = f'[data-palette="{palette}"][data-theme="{theme}"]'
            self.assertIn(key, self.blocks, f"missing palette block: {key}")
            tokens.update(self.blocks[key])
        return tokens

    def _ratio(self, tokens, fg_token, bg_token, soft=False):
        fg = _parse_color(tokens[fg_token])
        bg = _parse_color(tokens[bg_token])
        if soft:
            bg = _blend(_parse_color(tokens["--accent-soft"]), bg)
        if fg[3] < 1:
            fg = _blend(fg, bg)
        return _contrast(fg, bg)

    def test_all_palettes_have_both_themes(self):
        for palette in PALETTES:
            for theme in THEMES:
                tokens = self._tokens(palette, theme)
                for token in (
                    *TEXT_TOKENS,
                    *SURFACES,
                    *STATUS_TOKENS,
                    "--accent",
                    "--accent-strong",
                    "--accent-soft",
                    "--btn-pri-hi",
                    "--btn-pri-lo",
                    "--btn-pri-text",
                    "--btn-danger-text",
                    "--user-bg",
                    "--code-bg",
                ):
                    self.assertIn(token, tokens, f"{palette}/{theme} missing {token}")

    def test_text_contrast_aa_all_palettes(self):
        failures = []
        for palette in PALETTES:
            for theme in THEMES:
                tokens = self._tokens(palette, theme)
                for token in TEXT_TOKENS:
                    for surface in SURFACES:
                        r = self._ratio(tokens, token, surface)
                        if r < 4.5:
                            failures.append(
                                f"{palette}/{theme}: {token} on {surface} = {r:.2f} < 4.5"
                            )
                for surface in ("--user-bg", "--code-bg"):
                    r = self._ratio(tokens, "--text", surface)
                    if r < 4.5:
                        failures.append(
                            f"{palette}/{theme}: --text on {surface} = {r:.2f} < 4.5"
                        )
        self.assertEqual(failures, [], "\n".join(failures))

    def test_accent_and_status_contrast(self):
        failures = []
        for palette in PALETTES:
            for theme in THEMES:
                tokens = self._tokens(palette, theme)
                for surface in ("--panel", "--bg", "--bg2"):
                    r = self._ratio(tokens, "--accent-strong", surface)
                    if r < 4.5:
                        failures.append(
                            f"{palette}/{theme}: accent-strong on {surface} = {r:.2f} < 4.5"
                        )
                    for token in STATUS_TOKENS:
                        r = self._ratio(tokens, token, surface)
                        if r < 4.5:
                            failures.append(
                                f"{palette}/{theme}: {token} on {surface} = {r:.2f} < 4.5"
                            )
                    r = self._ratio(tokens, "--accent", surface)
                    if r < 3.0:
                        failures.append(
                            f"{palette}/{theme}: accent on {surface} = {r:.2f} < 3.0"
                        )
                for surface in ("--bg", "--bg2", "--panel"):
                    r = self._ratio(tokens, "--accent-strong", surface, soft=True)
                    if r < 4.6:
                        failures.append(
                            f"{palette}/{theme}: active state accent-strong on "
                            f"accent-soft/{surface} = {r:.2f} < 4.6"
                        )
        self.assertEqual(failures, [], "\n".join(failures))

    def test_primary_button_label_contrast(self):
        failures = []
        for palette in PALETTES:
            for theme in THEMES:
                tokens = self._tokens(palette, theme)
                fg = _parse_color(tokens["--btn-pri-text"])
                for stop in ("--btn-pri-hi", "--btn-pri-lo"):
                    r = _contrast(fg, _parse_color(tokens[stop]))
                    if r < 4.5:
                        failures.append(
                            f"{palette}/{theme}: btn-pri-text on {stop} = {r:.2f} < 4.5"
                        )
        self.assertEqual(failures, [], "\n".join(failures))

    def test_danger_button_label_contrast(self):
        # confirmModal's destructive button: label on a solid --danger fill
        failures = []
        for palette in PALETTES:
            for theme in THEMES:
                tokens = self._tokens(palette, theme)
                r = _contrast(
                    _parse_color(tokens["--btn-danger-text"]),
                    _parse_color(tokens["--danger"]),
                )
                if r < 4.5:
                    failures.append(
                        f"{palette}/{theme}: btn-danger-text on --danger = {r:.2f} < 4.5"
                    )
        self.assertEqual(failures, [], "\n".join(failures))

    def test_director_bubble_contrast_all_palettes(self):
        # In the roleplay «Scenario» layout the director beat is a borderless
        # centred stage remark on the page background (no tinted bubble):
        # label in --accent-strong, remark in --text2. Both must stay AA on
        # --bg in every palette/theme.
        css = CSS_PATH.read_text(encoding="utf-8")
        self.assertIn(
            "background: transparent;\n  border: none;\n  box-shadow: none;\n  text-align: center;",
            css,
        )
        failures = []
        for palette in PALETTES:
            for theme in THEMES:
                tokens = self._tokens(palette, theme)
                bg = _parse_color(tokens["--bg"])
                for token in ("--text2", "--accent-strong"):
                    r = _contrast(_parse_color(tokens[token]), bg)
                    if r < 4.5:
                        failures.append(
                            f"{palette}/{theme}: {token} on director remark = {r:.2f} < 4.5"
                        )
        self.assertEqual(failures, [], "\n".join(failures))

    def test_primary_button_uses_token(self):
        css = CSS_PATH.read_text(encoding="utf-8")
        self.assertGreaterEqual(css.count("color: var(--btn-pri-text)"), 2)

    def test_theme_polarity(self):
        for theme in THEMES:
            for palette in PALETTES:
                tokens = self._tokens(palette, theme)
                bg = _luminance(_parse_color(tokens["--bg"]))
                text = _luminance(_parse_color(tokens["--text"]))
                if theme == "dark":
                    self.assertLess(bg, 0.2, f"{palette}/{theme}: bg too light")
                    self.assertGreater(text, 0.5, f"{palette}/{theme}: text too dark")
                else:
                    self.assertGreater(bg, 0.5, f"{palette}/{theme}: bg too dark")
                    self.assertLess(text, 0.4, f"{palette}/{theme}: text too light")

    def test_colour_values_are_valid(self):
        # every colour token must parse as hex/rgb(a) and stay in sRGB
        parsed_count = 0
        for palette in PALETTES:
            for theme in THEMES:
                tokens = self._tokens(palette, theme)
                for key, value in tokens.items():
                    if not key.startswith("--"):
                        continue
                    v = value.strip()
                    if not v.startswith(("#", "rgb")):
                        continue  # shadows/edges like "0 10px ... rgba(...)"
                    parsed = _parse_color(v)
                    parsed_count += 1
                    for c in parsed[:3]:
                        self.assertGreaterEqual(c, 0)
                        self.assertLessEqual(c, 255)
        self.assertGreater(parsed_count, 200)

    def test_design_doc_exists(self):
        self.assertTrue((ROOT / "DESIGN.md").is_file())


if __name__ == "__main__":
    unittest.main()
