"""Dev tooling and static-web hygiene checks.

These run without any npm packages installed: they lock the configuration and
the fixes found by the dev-only linters (ESLint/stylelint/html-validate) so a
missing local tool never hides a regression.
"""

import json
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "web"


def _i18n_text():
    """All locale dictionaries concatenated (canonical EN + translations)."""
    return "\n".join(
        p.read_text(encoding="utf-8")
        for p in sorted((WEB / "js" / "locales").glob("*.js"))
    )


class ToolingConfigTests(unittest.TestCase):
    def test_dev_configs_exist_and_are_wired(self):
        for name in (
            "eslint.config.mjs",
            "stylelint.config.mjs",
            ".htmlvalidate.json",
            "prettier.config.mjs",
        ):
            self.assertTrue((ROOT / name).is_file(), f"missing dev config: {name}")
        pkg = json.loads((ROOT / "package.json").read_text(encoding="utf-8"))
        scripts = pkg.get("scripts", {})
        for name in ("lint:js", "lint:css", "lint:html", "audit:ui"):
            self.assertIn(name, scripts)
        self.assertTrue((ROOT / "scripts" / "ui_audit.mjs").is_file())
        deps = pkg.get("devDependencies", {})
        for name in (
            "eslint",
            "stylelint",
            "html-validate",
            "playwright-core",
            "axe-core",
        ):
            self.assertIn(name, deps)
        ci = (ROOT / "scripts" / "ci.sh").read_text(encoding="utf-8")
        self.assertIn("ESLint", ci)
        self.assertIn("Stylelint", ci)
        self.assertIn("html-validate", ci)
        gitignore = (ROOT / ".gitignore").read_text(encoding="utf-8")
        self.assertIn("node_modules/", gitignore)
        self.assertIn(".mypy_cache/", gitignore)
        self.assertTrue((ROOT / "package-lock.json").is_file())
        self.assertNotIn("lighthouse", pkg.get("devDependencies", {}))

    def test_architecture_and_docs_are_wired(self):
        for name in (
            "ARCHITECTURE.md",
            "DESIGN.md",
            "ROADMAP.md",
            "CHANGELOG.md",
            "LICENSE",
        ):
            self.assertTrue((ROOT / name).is_file(), f"missing doc: {name}")
        arch = (ROOT / "ARCHITECTURE.md").read_text(encoding="utf-8")
        for token in (
            "Zero runtime dependencies",
            "Local-first",
            "tests/run_tests.py",
            "What Is Intentionally Not a Defect",
            "Where to Start an Audit",
        ):
            self.assertIn(token, arch)
        for readme in ("README.md",):
            text = (ROOT / readme).read_text(encoding="utf-8")
            self.assertIn("ARCHITECTURE.md", text, readme)
            self.assertIn("DESIGN.md", text, readme)
        self.assertFalse((ROOT / "MEMORY_TEST_SPEC.md").exists())

    def test_version_synced_across_all_sources(self):
        # ARCHITECTURE: the single version source is server/version.py;
        # pyproject.toml and the service worker must agree (audit INF-6 —
        # the sw.js half was already locked by test_pwa, pyproject was not).
        import tomllib

        from server.version import APP_VERSION

        pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
        self.assertEqual(pyproject["project"]["version"], APP_VERSION)
        sw = (ROOT / "web" / "sw.js").read_text(encoding="utf-8")
        m = re.search(r'SHELL_VERSION = "([^"]+)"', sw)
        self.assertIsNotNone(m)
        self.assertEqual(m.group(1), APP_VERSION)


class StaticMarkupTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html = (WEB / "index.html").read_text(encoding="utf-8")

    def test_every_button_has_explicit_type(self):
        buttons = re.findall(r"<button\b[^>]*>", self.html)
        self.assertGreater(len(buttons), 30)
        missing = [b for b in buttons if not re.search(r'\btype="button"', b)]
        self.assertEqual(missing, [], "buttons without type=button")

    def test_no_duplicate_ids(self):
        ids = re.findall(r'\bid="([^"]+)"', self.html)
        dupes = sorted({i for i in ids if ids.count(i) > 1})
        self.assertEqual(dupes, [], "duplicate element ids")

    def test_settings_heading_hierarchy(self):
        self.assertNotIn('<h3 class="set-title"', self.html)
        self.assertNotIn('<h4 class="adv-group"', self.html)
        self.assertIn('<h2 class="set-title"', self.html)
        self.assertIn('<h3 class="adv-group"', self.html)

    def test_version_is_in_about_not_on_main_screen(self):
        self.assertNotIn('id="app-version"', self.html)
        self.assertIn('id="about-card"', self.html)
        self.assertIn('id="about-version"', self.html)
        self.assertIn('href="https://github.com/mig-08"', self.html)
        self.assertIn("MIT", self.html)
        free_js = (WEB / "js" / "views" / "settings.js").read_text(encoding="utf-8")
        self.assertIn('$("about-version")', free_js)
        self.assertIn("state.app_version", free_js)
        self.assertRegex(
            self.html, r'<img id="lan-qr-img" src="[^"]+" alt="QR code"\s*/?>'
        )

    def test_settings_scrolls_full_height_with_its_title(self):
        start = self.html.index('id="view-settings"')
        end = self.html.index('id="about-card"')
        chunk = self.html[start:end]
        # the header moved inside the scroll container so cards can scroll
        # all the way to the window top edge
        scroll_at = chunk.index('class="view-scroll"')
        head_at = chunk.index('class="view-head"')
        self.assertLess(scroll_at, head_at)
        css = (WEB / "css" / "style.css").read_text(encoding="utf-8")
        self.assertIn("#view-settings .view-scroll", css)

    def test_icon_only_buttons_have_static_names(self):
        for marker in (
            'id="model-chip"',
            'id="btn-theme"',
            'id="btn-collapse"',
            'id="btn-send"',
            'id="btn-stop"',
            'id="btn-wiz-chat-send"',
            'id="btn-wiz-chat-stop"',
            'id="btn-chat-head"',
        ):
            tag = re.search(rf"<button\b[^>]*{re.escape(marker)}[^>]*>", self.html)
            self.assertIsNotNone(tag, marker)
            self.assertIn("aria-label=", tag.group(0), marker)


class FrontendFixTests(unittest.TestCase):
    def test_characters_imports_state(self):
        js = (WEB / "js" / "views" / "characters.js").read_text(encoding="utf-8")
        self.assertIn("import { state, setState, applyState }", js)

    def test_palette_radiogroup_uses_aria_checked(self):
        settings = (WEB / "js" / "views" / "settings.js").read_text(encoding="utf-8")
        self.assertIn('setAttribute("aria-checked"', settings)
        self.assertNotIn("aria-pressed", settings)
        self.assertIn('"ArrowRight"', settings)
        css = (WEB / "css" / "style.css").read_text(encoding="utf-8")
        self.assertIn('.pal-card[aria-checked="true"]', css)

    def test_profile_picker_is_a_themed_custom_control(self):
        html = (WEB / "index.html").read_text(encoding="utf-8")
        self.assertNotIn('id="profile-select"', html)
        self.assertIn('id="profile-trigger"', html)
        self.assertIn('aria-haspopup="listbox"', html)
        self.assertIn('id="profile-menu"', html)
        self.assertIn('role="listbox"', html)
        js = (WEB / "js" / "main.js").read_text(encoding="utf-8")
        for token in (
            "openProfileMenu",
            "closeProfileMenu",
            "focusProfileOption",
            "profile-option",
            "aria-expanded",
        ):
            self.assertIn(token, js)
        css = (WEB / "css" / "style.css").read_text(encoding="utf-8")
        self.assertIn(".profile-trigger {", css)
        self.assertIn(".profile-menu {", css)
        self.assertIn(".profile-option.active {", css)
        self.assertIn("var(--accent-soft)", css)
        self.assertIn("var(--shadow-float)", css)

    def test_player_character_ui_wiring(self):
        html = (WEB / "index.html").read_text(encoding="utf-8")
        for token in (
            'id="chat-cast"',
            'id="btn-user-character"',
            'id="btn-char-active"',
            'id="cast-user-slot"',
            'id="cast-npc-slot"',
            'id="btn-user-add"',
            'data-i18n="ch.user"',
            'data-i18n="ch.npc"',
        ):
            self.assertIn(token, html)
        for gone in ("persona-card", "cfg-persona-name", "persona-avatar-file"):
            self.assertNotIn(gone, html)
        chat = (WEB / "js" / "views" / "chat.js").read_text(encoding="utf-8")
        for token in (
            "function castAvatarEl(",
            "function renderCastStack(",
            "function updateCharChip(",
            "cards.slice(0, max)",
            'el("span", "cast-more", "+" + (cards.length - max))',
            "pickPlayerCharacter(ctx.goView)",
            "playerName()",
        ):
            self.assertIn(token, chat)
        chars = (WEB / "js" / "views" / "characters.js").read_text(encoding="utf-8")
        for token in (
            "offerCreateInWizard",
            "export async function pickPlayerCharacter",
            'post("/api/characters/player"',
            'value: "__none__"',
            "is-player",
            "lb.role_player",
            "ch.confirm_clear_player",
            "ch.player_cleared",
        ):
            self.assertIn(token, chars)
        lorebook = (WEB / "js" / "views" / "lorebook.js").read_text(encoding="utf-8")
        for token in (
            "pickPlayerCharacter(ctx.goView)",
            "btn-user-add",
            "function worldCharacters()",
            "charCardEl(c, { isPlayer: c.id === pid })",
            "lb.kind_characters",
        ):
            self.assertIn(token, lorebook)
        self.assertRegex(
            lorebook,
            r"function matchesChar\(c\) \{\s*if \(activeTag && !\(c\.tags \|\| \[\]\)\.includes\(activeTag\)\) return false;",
        )
        store_js = (WEB / "js" / "store.js").read_text(encoding="utf-8")
        self.assertIn("player_character:", store_js)
        self.assertIn("export function playerName", store_js)
        self.assertNotIn("personaName", store_js)
        main_js = (WEB / "js" / "main.js").read_text(encoding="utf-8")
        self.assertIn("s.characters_len !== worldChars", main_js)
        api_py = (ROOT / "server" / "api.py").read_text(encoding="utf-8")
        self.assertIn("characters_len=len(story_cards) + (1 if player else 0)", api_py)
        avatars = (WEB / "js" / "avatars.js").read_text(encoding="utf-8")
        self.assertNotIn("profileAvatarUrl", avatars)
        settings = (WEB / "js" / "views" / "settings.js").read_text(encoding="utf-8")
        self.assertNotIn("persona", settings.lower())
        css = (WEB / "css" / "style.css").read_text(encoding="utf-8")
        for token in (
            ".chat-cast",
            ".cast-stack .cast-avatar + .cast-avatar",
            ".cast-more",
            ".cast-user",
            ".card.is-player",
        ):
            self.assertIn(token, css)
        # Single- and multi-select pickers share one wrapping grid: cards with
        # long descriptions must never squeeze into a single horizontal row.
        self.assertRegex(
            css,
            r"\.card-opts\s*\{[^}]*display:\s*grid[^}]*"
            r"grid-template-columns:\s*repeat\(auto-fit,\s*minmax\(170px,\s*1fr\)\)",
        )
        self.assertNotIn(".card-opts.multi", css)
        i18n = _i18n_text()
        for key in (
            "ch.user",
            "ch.npc",
            "ch.user_title",
            "ch.user_select",
            "ch.no_characters_title",
            "ch.no_characters_hint",
            "ch.user_selected",
            "chat.hero_change",
            "lb.kind_characters",
            "lb.role_player",
            "ch.confirm_clear_player",
            "ch.player_cleared",
        ):
            self.assertIn(f'"{key}"', i18n)

    def test_avatar_crop_editor_and_immediate_refresh(self):
        av = (WEB / "js" / "avatars.js").read_text(encoding="utf-8")
        self.assertIn("export async function cropAvatarFile", av)
        self.assertIn("export function avatarCropRect", av)
        self.assertIn("export function clampAvatarPan", av)
        self.assertIn("avatar-crop-stage", av)
        self.assertIn("avatar-crop-range", av)
        self.assertNotIn("processAvatarFile", av)
        lorebook = (WEB / "js" / "views" / "lorebook.js").read_text(encoding="utf-8")
        self.assertIn("c.avatar_ver", lorebook)
        css = (WEB / "css" / "style.css").read_text(encoding="utf-8")
        self.assertIn(".avatar-crop-stage", css)
        self.assertIn(".avatar-crop-canvas", css)
        chars = (WEB / "js" / "views" / "characters.js").read_text(encoding="utf-8")
        self.assertIn("char-avatar-pick", chars)
        self.assertIn("char-avatar-remove", chars)
        self.assertIn("char-avatar-preview", chars)
        self.assertIn("applyAvatarChange", chars)
        self.assertNotIn("setCharAvatar", chars)
        self.assertNotIn("removeCharAvatar", chars)
        self.assertIn(".char-avatar-preview", css)

    def test_scene_director_part1_wiring(self):
        scene_py = (ROOT / "server" / "scene.py").read_text(encoding="utf-8")
        for token in (
            "def get_scene",
            "def set_scene",
            "def director_plan",
            "def mentioned_ids",
            "MAX_SCENE_CHARACTERS",
            "MAX_SPEAKERS",
        ):
            self.assertIn(token, scene_py)
        api = (ROOT / "server" / "api.py").read_text(encoding="utf-8")
        self.assertIn('path == "/api/scene"', api)
        self.assertIn("scene=scene.get_scene()", api)
        self.assertIn("scene.director_plan(text)", api)
        prompts = (ROOT / "server" / "prompts.py").read_text(encoding="utf-8")
        self.assertIn("SCENE_RULES", prompts)
        self.assertIn("scene_rules", prompts)
        backup = (ROOT / "server" / "backup.py").read_text(encoding="utf-8")
        self.assertIn('"scene",', backup)
        html = (WEB / "index.html").read_text(encoding="utf-8")
        self.assertIn('id="cfg-scene-director"', html)
        settings = (WEB / "js" / "views" / "settings.js").read_text(encoding="utf-8")
        self.assertIn("scene_director", settings)
        chat = (WEB / "js" / "views" / "chat.js").read_text(encoding="utf-8")
        self.assertIn('post("/api/scene"', chat)
        roadmap = (ROOT / "ROADMAP.md").read_text(encoding="utf-8")
        self.assertIn("v0.4.25", roadmap)
        self.assertIn("Part 2", roadmap)

    def test_scene_actors_part2_wiring(self):
        actors_py = (ROOT / "server" / "actors.py").read_text(encoding="utf-8")
        for token in (
            "def actor_messages",
            "def public_transcript",
            "def is_silence",
            "def clean_actor_text",
            "def format_segments",
            "MAX_ACTOR_TOKENS",
            "MAX_ACTOR_CHARS",
        ):
            self.assertIn(token, actors_py)
        api_src = (ROOT / "server" / "api.py").read_text(encoding="utf-8")
        for token in (
            "def _scene_actor_turn",
            "use_actors",
            'extra["segments"]',
            'done_extra["segments"]',
            "scene_actor",
            "scene_narrator",
        ):
            self.assertIn(token, api_src)
        changelog = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
        self.assertIn("Part 2", changelog)

    def test_scene_ui_part3_wiring(self):
        html = (WEB / "index.html").read_text(encoding="utf-8")
        self.assertIn('id="btn-scene-next"', html)
        chat = (WEB / "js" / "views" / "chat.js").read_text(encoding="utf-8")
        for token in (
            "function segmentedMsgEl",
            "function messageSegments",
            "function syncSceneNextButton",
            "onStage",
            "scene_next",
            "chat.scene_location",
            "chat.scene_time",
        ):
            self.assertIn(token, chat)
        api_js = (WEB / "js" / "api.js").read_text(encoding="utf-8")
        self.assertIn('event === "stage"', api_js)
        css = (WEB / "css" / "style.css").read_text(encoding="utf-8")
        self.assertIn(".msg.segmented", css)
        store = (WEB / "js" / "store.js").read_text(encoding="utf-8")
        self.assertIn("m.segments", store)
        server_api = (ROOT / "server" / "api.py").read_text(encoding="utf-8")
        self.assertIn('"/api/scene/next"', server_api)
        self.assertIn('"scene_next"', server_api)

    def test_message_avatar_rail_and_lightbox_wiring(self):
        ui = (WEB / "js" / "ui.js").read_text(encoding="utf-8")
        for token in (
            "export function imageLightbox",
            "avatar-lightbox-backdrop",
            "avatar-lightbox-frame",
            "avatar-lightbox-close",
            "trapFocus(modal)",
        ):
            self.assertIn(token, ui)
        chat = (WEB / "js" / "views" / "chat.js").read_text(encoding="utf-8")
        for token in (
            "function avatarButton(",
            "function charAvatarButton(",
            "function messageAvatarEntries(",
            "function roleplaySideEl(",
            "function markDialogueLines(",
            "const CHAT_HEAD_HIDE_DELAY = 500;",
            "function initChatHead(",
            "function scheduleChatHeadCollapse(",
            "function collapseChatHead(",
            'chatHeadActions.addEventListener("pointerenter"',
            'chatHeadActions.addEventListener("pointerleave"',
            "initChatHead();",
            "function editAttribution(",
            "msg-avatar-btn",
            "msg-side",
            "msg-side-person",
            "imageLightbox({",
            "chat.avatar_open",
            "roleplaySideEl([{ name: who, avatar }])",
            "roleplaySideEl(messageAvatarEntries(isUser, m))",
            "function bindMessageTap(",
            "function isTouchUi(",
            "tools-open",
            "messageToolsEl(m, false, true)",
            "messageToolsEl(m, isUser, true)",
            "msg-tools-info",
            "msg-tools-time",
            "chat.edited_by_model",
            "if (idx === segments.length - 1) bubble.appendChild(tools);",
        ):
            self.assertIn(token, chat)
        css = (WEB / "css" / "style.css").read_text(encoding="utf-8")
        for token in (
            "--msg-avatar-size: 44px",
            "--msg-avatar-radius: 13px",
            "--msg-gap: 10px",
            "--msg-inset: 12px",
            "--rp-indent: calc(var(--msg-avatar-size) + var(--msg-gap));",
            ".msg-side",
            ".msg-avatar-btn",
            ".msg-side .who",
            ".msg-side .msg-meta",
            ".msg-side-person",
            "display: flow-root",
            "flex-direction: row;",
            "text-transform: uppercase;",
            "letter-spacing: 0.13em;",
            "padding: var(--msg-inset)",
            "padding: 8px;",
            "padding: 8px 12px 12px;",
            "font-size: calc(10.5px * var(--font-scale, 1))",
            "min-width: 35px",
            ".msg-row .bubble > .msg-tools",
            ".msg.tools-open .msg-tools",
            ".msg-tools-info",
            "mask-image: linear-gradient",
            ".avatar-lightbox",
            ".avatar-lightbox-frame",
            ".avatar-lightbox-close",
            "cursor: zoom-in",
            "aspect-ratio: 1",
            "pointer-events: none",
            "pointer-events: auto",
            "--hairline: color-mix(in srgb, var(--border) 58%, var(--text3) 42%);",
            "#view-chat .msg.user .bubble",
            "#view-chat .msg.user .bubble::before {",
            "#view-chat .msg.assistant:not(.segmented) .msg-row > .bubble::before,",
            "#view-chat .msg.segmented .segment-row:not(.director) .bubble::before",
            "width: fit-content;",
            "max-width: min(100%, calc((64ch + var(--rp-indent) + 30px) * var(--text-width-scale, 1)));",
            "background: var(--panel);",
            "border: 1px solid var(--border);",
            "border-radius: 12px;",
            "top: calc(var(--msg-avatar-size) + 14px);",
            "top: calc(var(--msg-avatar-size) + 26px);",
            "left: calc(var(--msg-avatar-size) / 2 - 0.5px);",
            "right: calc(var(--msg-avatar-size) / 2 - 0.5px + 14px);",
            "flex-direction: row-reverse;",
            "justify-content: flex-end;",
            "padding-right: var(--rp-indent);",
            "font-size: calc(16.5px * var(--font-scale, 1));",
            "line-height: 1.72;",
            "p.speech",
            "padding-left: 0.62em;",
            "text-indent: -0.62em;",
            "#view-chat .head-actions .chat-head-toggle {",
            "#view-chat .view-head.head-collapsed .head-actions > :not(.chat-head-toggle, .chat-cast) {",
            "#view-chat .composer {",
            "max-width: calc(700px * var(--text-width-scale, 1));",
            "border-radius: 14px;",
        ):
            self.assertIn(token, css)
        self.assertRegex(
            css,
            r"\.md,\s*\.plain\s*\{[^}]*font-family:\s*Georgia[^}]*font-size:\s*calc\(15\.5px \* var\(--font-scale, 1\)\)",
        )
        self.assertNotIn("#view-chat .msg + .msg::before", css)
        self.assertNotIn("#view-chat .msg + .msg::after", css)
        self.assertIn('classList.toggle("mode-roleplay", rp)', chat)
        i18n = _i18n_text()
        self.assertIn('"chat.avatar_open"', i18n)
        self.assertIn("Увеличить аватар: {0}", i18n)
        self.assertIn("Enlarge avatar: {0}", i18n)
        for key in (
            "chat.edited_by_model",
            "chat.edited_by_user",
            "chat.fixed_by_model",
        ):
            self.assertIn(f'"{key}"', i18n)

    def test_world_hints_and_tags_fold_wiring(self):
        html = (WEB / "index.html").read_text(encoding="utf-8")
        css = (WEB / "css" / "style.css").read_text(encoding="utf-8")
        lore = (WEB / "js" / "views" / "lorebook.js").read_text(encoding="utf-8")
        for token in (
            'id="lb-hints"',
            'id="lb-tags-fold"',
            'id="lb-tags-meta"',
            'class="world-fold-summary"',
            'data-i18n="lb.hint_toggle"',
            'data-i18n="lb.tags_toggle"',
            'id="lb-match-hint"',
            'id="lb-import-hint"',
        ):
            self.assertIn(token, html)
        for token in (
            ".world-fold {",
            ".world-fold-summary {",
            ".world-fold[open] > .world-fold-summary::after",
            ".world-fold-meta {",
            "#lb-tags.tag-filter {",
            "min-height: 44px;",
        ):
            self.assertIn(token, css)
        for token in (
            "hintsFoldEl",
            "tagsFoldEl",
            "tagsMetaEl",
            "worldFoldMq",
            "syncWorldFolds",
            "compactWorldView()",
            "tagsFoldEl.open = false",
            "tagsMetaEl.textContent",
        ):
            self.assertIn(token, lore)
        locales = sorted((WEB / "js" / "locales").glob("*.js"))
        self.assertEqual(len(locales), 14)
        for path in locales:
            text = path.read_text(encoding="utf-8")
            for key in ("lb.hint_toggle", "lb.tags_toggle"):
                self.assertEqual(text.count(f'"{key}":'), 1, f"{path.name}:{key}")

    def test_user_image_attachments_wiring(self):
        html = (WEB / "index.html").read_text(encoding="utf-8")
        css = (WEB / "css" / "style.css").read_text(encoding="utf-8")
        chat = (WEB / "js" / "views" / "chat.js").read_text(encoding="utf-8")
        store = (WEB / "js" / "store.js").read_text(encoding="utf-8")
        ui = (WEB / "js" / "ui.js").read_text(encoding="utf-8")
        assets = WEB / "js" / "attachments.js"
        self.assertTrue(assets.exists(), "attachments.js missing")
        att = assets.read_text(encoding="utf-8")
        for token in (
            'id="btn-attach"',
            'id="chat-file"',
            'id="chat-attachments"',
            'accept="image/png,image/jpeg,image/webp"',
            'data-i18n-aria="chat.attach_image"',
            "multiple",
        ):
            self.assertIn(token, html)
        for token in (
            ".attach-btn {",
            ".composer-attachments {",
            ".pending-image {",
            ".msg-images {",
            ".msg-image-btn {",
            ".avatar-lightbox.photo .avatar-lightbox-frame {",
        ):
            self.assertIn(token, css)
        for token in (
            "prepareImageFile",
            "MAX_ATTACHMENTS",
            "msgImagesEl(",
            "renderPendingImages(",
            "addImageFiles(",
            "pendingImages = []",
            'startStream("chat", { message: text, images })',
            "params.images || []",
            "renderPendingImages();",
        ):
            self.assertIn(token, chat)
        for token in (
            "export const MAX_ATTACHMENTS",
            "export function fitImageSize",
            "export function attachmentUrl",
            "export async function prepareImageFile",
        ):
            self.assertIn(token, att)
        self.assertIn("Array.isArray(m.images)", store)
        self.assertIn('spec.photo ? " photo" : ""', ui)
        locales = sorted((WEB / "js" / "locales").glob("*.js"))
        self.assertEqual(len(locales), 14)
        for path in locales:
            text = path.read_text(encoding="utf-8")
            for key in (
                "chat.attach_image",
                "chat.remove_image",
                "chat.image_attached",
                "err.image_too_many",
                "err.image_too_large",
            ):
                self.assertEqual(text.count(f'"{key}":'), 1, f"{path.name}:{key}")
        server_att = (ROOT / "server" / "attachments.py").read_text(encoding="utf-8")
        for token in (
            "MAX_IMAGES = 4",
            "MAX_TOTAL_DATA_CHARS = 1_600_000",
            "ALLOWED_MIMES",
            "def clean_images(",
            "def llm_message(",
            "def with_images(",
            "def append_to_last_user(",
        ):
            self.assertIn(token, server_att)

    def test_touch_message_actions_wiring(self):
        ui = (WEB / "js" / "ui.js").read_text(encoding="utf-8")
        self.assertNotIn("export function actionSheet", ui)
        self.assertNotIn("action-sheet", ui)
        chat = (WEB / "js" / "views" / "chat.js").read_text(encoding="utf-8")
        for token in (
            "function messageActions(",
            "function messageToolsEl(",
            "function roleplaySideEl(",
            "function editAttribution(",
            "function bindMessageTap(",
            "function closeTouchTools(",
            "function isTouchUi(",
            "openToolsMsg",
            "tools-open",
            "activeSpeechId",
            "resetSpeechUi",
            "bubble.appendChild(messageToolsEl(m, isUser, true));",
        ):
            self.assertIn(token, chat)
        self.assertNotIn("messageActionsTrigger", chat)
        self.assertNotIn("actionSheet", chat)
        self.assertNotIn("msg-actions-trigger", chat)
        css = (WEB / "css" / "style.css").read_text(encoding="utf-8")
        for token in (
            ".msg-row .bubble > .msg-tools",
            "position: absolute;",
            "right: 6px;",
            "bottom: 6px;",
            ".messages .msg-row .msg-tools",
            ".messages .msg.tools-open .msg-tools",
            ".card > .msg-tools",
            ".card.tools-open > .msg-tools",
            ".msg-tools-info",
            "@media (hover: hover) and (pointer: fine)",
            "touch-action: manipulation",
            "border-radius: 16px;",
            "env(safe-area-inset-bottom)",
        ):
            self.assertIn(token, css)
        self.assertNotIn(".msg-actions-trigger", css)
        self.assertNotIn(".action-sheet", css)
        i18n = _i18n_text()
        self.assertNotIn('"chat.actions_title"', i18n)
        self.assertIn('"chat.avatar_open"', i18n)

    def test_chat_chrome_icons_floating_header_and_shared_send_stop(self):
        html = (WEB / "index.html").read_text(encoding="utf-8")
        css = (WEB / "css" / "style.css").read_text(encoding="utf-8")
        chat = (WEB / "js" / "views" / "chat.js").read_text(encoding="utf-8")
        wiz = (WEB / "js" / "views" / "wizard.js").read_text(encoding="utf-8")
        # sidebar handle moved after nav (mobile in-flow below buttons) and
        # closer to the sidebar edge on desktop
        self.assertLess(
            html.index('id="btn-collapse"'), html.index('class="side-bottom"')
        )
        self.assertIn(".side-toggle {\n  position: absolute;\n  left: 4px;", css)
        self.assertIn("left: 2px;", css)
        self.assertIn("body.side-collapsed #btn-collapse", css)
        self.assertIn(
            "#btn-collapse.side-toggle,\n  body.side-collapsed #btn-collapse {", css
        )
        # scroll-to-bottom thick arrow with a tail (two paths, no text glyph)
        bottom = re.search(
            r'<button[^>]*id="btn-bottom"[^>]*>(.*?)</button>', html, re.DOTALL
        )
        self.assertIsNotNone(bottom)
        self.assertIn("<svg", bottom.group(1))
        self.assertGreaterEqual(bottom.group(1).count("<path"), 2)
        self.assertNotIn("↓", bottom.group(1))
        self.assertIn('stroke-width="2.4"', bottom.group(1))
        self.assertRegex(css, r"\.scroll-bottom svg \{\s*display: block;\s*\}")
        # voice-input icon is a simple waveform SVG in both composers, no emoji
        self.assertEqual(html.count("🎤"), 0)
        self.assertIn('id="btn-mic"', html)
        self.assertIn('id="btn-wiz-mic"', html)
        self.assertIn("M3.5 6.5v3M6.5 4v8M9.5 5v6M12.5 6.5v3", html)
        self.assertRegex(css, r"\.mic-btn svg \{\s*display: block;\s*\}")
        # floating chat header + dynamic top inset
        self.assertIn("#view-chat .view-head {", css)
        self.assertIn("--chat-head-space", css)
        self.assertIn("function syncChatHeadSpace()", chat)
        self.assertIn("y - chatHeadSpace", chat)
        self.assertIn("ResizeObserver", chat)
        self.assertIn('class="view-head head-collapsed"', html)
        self.assertIn('id="chat-head-actions"', html)
        self.assertIn('id="btn-chat-head"', html)
        self.assertIn('aria-controls="chat-head-actions"', html)
        self.assertIn('aria-expanded="false"', html)
        self.assertIn('data-i18n-aria="chat.head_toggle"', html)
        self.assertIn('"chat.head_toggle"', _i18n_text())
        self.assertIn('chatHeadActions.addEventListener("pointerenter"', chat)
        self.assertIn('chatHeadActions.addEventListener("pointerleave"', chat)
        self.assertIn("scheduleChatHeadCollapse", chat)
        self.assertIn("scheduleChatHeadCollapse(true)", chat)
        self.assertIn("collapseChatHead()", chat)
        self.assertIn(":not(.chat-head-toggle, .chat-cast)", css)
        # send and stop share one grid slot; never visible together
        self.assertEqual(html.count('class="send-slot"'), 2)
        self.assertRegex(css, r"\.send-slot \{\s*display: grid;")
        self.assertRegex(css, r"\.send-slot > \.send-btn \{\s*grid-area: 1 / 1;\s*\}")
        self.assertIn('sendBtn.classList.toggle("hidden", state.busy)', chat)
        self.assertIn('chatSendBtn.classList.toggle("hidden", value)', wiz)
        self.assertIn('chatStopBtn.classList.toggle("hidden", !value)', wiz)
        self.assertIn('post("/api/stop", {})', wiz)
        self.assertIn("res.stopped", wiz)

    def test_name_font_default_everyday_translucent_toggle_and_composer_rhythm(self):
        html = (WEB / "index.html").read_text(encoding="utf-8")
        css = (WEB / "css" / "style.css").read_text(encoding="utf-8")
        chat = (WEB / "js" / "views" / "chat.js").read_text(encoding="utf-8")
        wiz = (WEB / "js" / "views" / "wizard.js").read_text(encoding="utf-8")
        storage = (ROOT / "server" / "storage.py").read_text(encoding="utf-8")
        settings = (WEB / "js" / "views" / "settings.js").read_text(encoding="utf-8")
        # default palette is everyday and listed first
        self.assertIn('PALETTES = (\n    "everyday",\n    "mono",', storage)
        self.assertRegex(
            settings, r'const PALETTES = \[\s*"everyday",\s*"mono",\s*"romantic"'
        )
        self.assertIn('return pal if pal in PALETTES else "everyday"', storage)
        self.assertIn('data-palette="everyday"', html)
        self.assertIn('return (prof && prof.palette) || "everyday";', settings)
        # names use a dedicated subtle font; in roleplay they lead the turn
        # header beside the avatar in small caps, long words break/fit
        self.assertIn("--font-name:", css)
        self.assertRegex(
            css,
            r"\.who,\s*\.story-who,\s*\.ws-who,\s*\.card-title(?:,\s*\.director-label)? \{",
        )
        self.assertIn("font-family: var(--font-name);", css)
        self.assertIn("text-transform: uppercase;", css)
        self.assertIn("letter-spacing: 0.13em;", css)
        self.assertIn("overflow-wrap: anywhere;", css)
        self.assertIn("function fitSideNames(root)", chat)
        self.assertIn("node.scrollWidth > max + 0.5", chat)
        self.assertIn('node.classList.add("who-tight")', chat)
        self.assertIn("fitSideNames(messagesEl)", chat)
        # collapse handle is translucent / blurred over content
        self.assertIn(
            "background: color-mix(in srgb, var(--bg2) 14%, transparent);", css
        )
        self.assertIn("backdrop-filter: blur(2px);", css)
        # composer narrower than messages with larger bottom inset, messages
        # reserve dynamic space matching the dock; placeholder autosizes at
        # startup and on width changes in both chats
        self.assertIn("max-width: calc(780px * var(--text-width-scale, 1));", css)
        self.assertIn("max-width: calc(700px * var(--text-width-scale, 1));", css)
        self.assertIn("max(0px, env(safe-area-inset-left))", css)
        self.assertIn("padding: 14px 18px 22px;", css)
        self.assertIn('"chat.input_ph_short"', chat)
        self.assertIn('"chat.input_ph_rp_short"', chat)
        self.assertIn('"wizard.chat_ph_short"', wiz)
        self.assertIn('"wizard.chat_ph_rp_short"', wiz)
        self.assertIn("--chat-composer-space", css)
        self.assertIn("--wiz-composer-space", css)
        self.assertIn("function syncComposerSpace()", chat)
        self.assertIn("function syncWizComposerSpace()", wiz)
        self.assertIn("if (!inputEl || !inputEl.offsetParent) return;", chat)
        self.assertIn("if (!chatInputEl || !chatInputEl.offsetParent) return;", wiz)
        self.assertIn("  syncChatHeadSpace();\n  autosize();", chat)
        self.assertIn("autosizeWiz();\n  syncWizComposerSpace();", wiz)

    def test_touch_handle_scroll_autocheck_and_continue_variety(self):
        html = (WEB / "index.html").read_text(encoding="utf-8")
        css = (WEB / "css" / "style.css").read_text(encoding="utf-8")
        chat = (WEB / "js" / "views" / "chat.js").read_text(encoding="utf-8")
        settings = (WEB / "js" / "views" / "settings.js").read_text(encoding="utf-8")
        i18n = _i18n_text()
        api = (ROOT / "server" / "api.py").read_text(encoding="utf-8")
        storage = (ROOT / "server" / "storage.py").read_text(encoding="utf-8")
        scene_src = (ROOT / "server" / "scene.py").read_text(encoding="utf-8")
        actors = (ROOT / "server" / "actors.py").read_text(encoding="utf-8")
        # touch handle: 35px (20% under 44), centered icon, same fixed spot
        # open/closed, sidebar rail keeps it clear of nav buttons
        self.assertIn(
            "#btn-collapse.side-toggle,\n  body.side-collapsed #btn-collapse {", css
        )
        self.assertIn("display: inline-flex;", css)
        self.assertIn(".side-toggle {\n    width: 35px;\n    height: 35px;", css)
        # the handle overlays menu text; nav buttons stay untouched (no rail)
        self.assertNotIn("padding-left: 30px;", css)
        self.assertIn("padding: 8px 12px 12px;", css)
        # keyboard scrolling is half the previous speed again (0.2 viewport)
        self.assertIn(
            "Math.max(20, Math.round((scroller.clientHeight || 400) * 0.2))",
            (WEB / "js" / "main.js").read_text(encoding="utf-8"),
        )
        # UI/title text shares the name font; chat header has no fade band
        self.assertIn(
            "font-family: var(--font-name);\n  font-size: calc(15px * var(--font-scale, 1));",
            css,
        )
        self.assertIn("background: transparent;\n}\n#view-chat .view-head h1", css)
        # wizard card conversion/editing and autonomous lorebook updates
        wops = (ROOT / "server" / "wizard_ops.py").read_text(encoding="utf-8")
        llm = (ROOT / "server" / "llm.py").read_text(encoding="utf-8")
        wizard_py = (ROOT / "server" / "wizard.py").read_text(encoding="utf-8")
        for token in (
            "def _convert_entry_to_card",
            "def _edit_existing_card",
            "def _do_card",
            "created_cards",
            "edited_cards",
        ):
            self.assertIn(token, wops)
        self.assertIn("def edit_character_card(current, instruction", llm)
        self.assertIn("existing=None", llm)
        self.assertIn("existing=extract_existing", wizard_py)
        self.assertIn(
            "replace_existing",
            (ROOT / "web" / "js" / "views" / "wizard.js").read_text(encoding="utf-8"),
        )
        api_py = (ROOT / "server" / "api.py").read_text(encoding="utf-8")
        self.assertIn('body.get("replace_existing")', api_py)
        # scroll-to-bottom floats above the live dock height and drives
        # auto-scroll; never overlaps the composer
        self.assertIn("bottom: calc(var(--chat-dock-h, 112px) + 14px);", css)
        self.assertIn('setProperty("--chat-dock-h", h + "px")', chat)
        self.assertIn("function onMessagesScroll()", chat)
        self.assertIn("let autoScroll = true;", chat)
        self.assertIn("autoScroll = true;\n    messagesEl.scrollTo(", chat)
        # streaming/rebuild never yanks a reader who scrolled up; the wizard
        # chat follows the same rule instead of jumping to the bottom
        self.assertIn("if (autoScroll) stickToBottom();", chat)
        self.assertIn("else messagesEl.scrollTop = prevTop;", chat)
        self.assertIn("if (e.deltaY < 0) autoScroll = false;", chat)
        wizard_js = (WEB / "js" / "views" / "wizard.js").read_text(encoding="utf-8")
        self.assertIn("if (wizAutoScroll) wizStickBottom();", wizard_js)
        self.assertIn("else chatMsgsEl.scrollTop = prevTop;", wizard_js)
        self.assertIn('chatMsgsEl.addEventListener("scroll", wizOnScroll);', wizard_js)
        self.assertIn(
            "if (autoScroll) stickToBottom();\n    else messagesEl.scrollTop = prevTop;",
            chat,
        )
        # auto spelling mode: button menu (touch-friendly rows), settings
        # switch, server config flag and post-generation proofreading
        self.assertIn('id="cfg-auto-check"', html)
        self.assertIn("F.autoCheck.checked = !!cfg.auto_lang_check;", settings)
        self.assertIn("auto_lang_check: F.autoCheck.checked,", settings)
        self.assertIn("function openCheckMenu(anchor, m)", chat)
        self.assertIn("document.body.appendChild(menu);", chat)
        self.assertIn('post("/api/config", { auto_lang_check: !auto })', chat)
        self.assertRegex(css, r"\.action-menu-item \{\s*min-height: 44px;")
        self.assertIn('"auto_lang_check": False,', storage)
        self.assertIn('"auto_lang_check" in body', api)
        self.assertIn("def _auto_language_check(reply, cfg, segments=None):", api)
        self.assertIn('"language_auto_fixed"', api)
        for key in (
            "chat.check_now",
            "chat.auto_check_on",
            "chat.auto_check_off",
            "chat.auto_check_enabled",
            "chat.auto_check_disabled",
            "chat.lang_auto_fixed_toast",
            "settings.auto_check",
            "settings.auto_check_note",
        ):
            self.assertIn(key, i18n)
        # Continue scene varies speaker pick, random hint and sampling
        self.assertIn("def _continuation_speakers(present, recent):", scene_src)
        self.assertIn("continuation=True", api)
        self.assertIn("CONTINUATION_HINTS = {", actors)
        self.assertIn("def continuation_cfg(cfg):", actors)
        self.assertIn("Do not repeat wording", actors)

    def test_unified_text_controls_in_story_wizard_and_world_cards(self):
        chat = (WEB / "js" / "views" / "chat.js").read_text(encoding="utf-8")
        wiz = (WEB / "js" / "views" / "wizard.js").read_text(encoding="utf-8")
        lb = (WEB / "js" / "views" / "lorebook.js").read_text(encoding="utf-8")
        chars = (WEB / "js" / "views" / "characters.js").read_text(encoding="utf-8")
        ui = (WEB / "js" / "ui.js").read_text(encoding="utf-8")
        css = (WEB / "css" / "style.css").read_text(encoding="utf-8")
        # story: collapsed user direction + borderless reply, no role avatars
        self.assertNotIn("story-msg-avatar", chat)
        self.assertNotIn("story-avatar", chat)
        self.assertIn("function storyUserLine", chat)
        self.assertIn("story-pair", chat)
        self.assertIn("mode-story", chat)
        self.assertIn("bubble.appendChild(messageToolsEl(m, isUser, true));", chat)
        self.assertIn("bindMessageTap(wrap);", chat)
        # wizard: same in-bubble overlay, time inside, tap toggle, no avatars
        for token in (
            "function bindWizMessageTap(wrap)",
            "function closeWizTools()",
            "openWizTools",
            "bubble.appendChild(tools)",
            "row.appendChild(bubble)",
            'el("div", "msg-tools-info")',
            'el("span", "msg-tools-time", ts)',
            "b.dataset.action = action",
            "bindWizMessageTap(wrap)",
        ):
            self.assertIn(token, wiz)
        self.assertNotIn("msg-avatar", wiz)
        self.assertNotIn("story-avatar", wiz)
        # world cards: compact icon actions in the same bottom-right overlay,
        # helper shared via ui.js; touch tap toggles
        self.assertIn("export function compactActionBtn(", ui)
        self.assertIn("export function bindTouchReveal(wrap)", ui)
        for src in (lb, chars):
            self.assertIn('"msg-tools card-actions"', src)
            self.assertIn("bindTouchReveal(card)", src)
            self.assertIn("compactActionBtn(", src)
        for token in (
            ".card > .msg-tools {",
            ".card:hover > .msg-tools",
            ".card:focus-within > .msg-tools",
            ".card.tools-open > .msg-tools",
            ".messages .msg.tools-open .msg-tools",
        ):
            self.assertIn(token, css)

    def test_rp_director_descriptions_wiring(self):
        html = (WEB / "index.html").read_text(encoding="utf-8")
        css = (WEB / "css" / "style.css").read_text(encoding="utf-8")
        chat = (WEB / "js" / "views" / "chat.js").read_text(encoding="utf-8")
        settings = (WEB / "js" / "views" / "settings.js").read_text(encoding="utf-8")
        i18n = _i18n_text()
        actors_py = (ROOT / "server" / "actors.py").read_text(encoding="utf-8")
        api_py = (ROOT / "server" / "api.py").read_text(encoding="utf-8")
        self.assertIn('id="cfg-director-freq"', html)
        self.assertIn(
            '"director_freq": "sometimes"',
            (ROOT / "server" / "storage.py").read_text(encoding="utf-8"),
        )
        self.assertIn("F.directorFreq.value =", settings)
        self.assertIn("director_freq: F.directorFreq.value,", settings)
        self.assertIn("cfg.director_freq", settings)
        for token in (
            "def should_describe",
            "def director_messages",
            "def director_cfg",
            "def clean_director_text",
            "DIRECTOR_HINTS",
            "DIRECTOR_CHANCES",
        ):
            self.assertIn(token, actors_py)
        self.assertIn("actors.should_describe(history, cfg)", api_py)
        self.assertIn('const isDirector = seg.kind === "director";', chat)
        self.assertIn('"chat.director"', i18n)
        self.assertIn(".msg.segmented .segment-row.director .bubble", css)
        self.assertIn(".segment-row.director .director-label", css)
        self.assertIn("margin: 22px auto 4px;", css)
        self.assertIn(
            "#view-chat .msg.segmented .segment-row.director .bubble > .md",
            css,
        )
        self.assertIn("font-style: italic;", css)

    def test_memory_ui_part4_wiring(self):
        html = (WEB / "index.html").read_text(encoding="utf-8")
        self.assertIn('id="btn-memory-inspect"', html)
        lorebook_js = (WEB / "js" / "views" / "lorebook.js").read_text(encoding="utf-8")
        for token in (
            "function openMemoryModal",
            "/api/memory",
            "memory.editor_label",
            "api/memory/clear",
        ):
            self.assertIn(token, lorebook_js)
        i18n = _i18n_text()
        for key in (
            "memory.open",
            "memory.title",
            "memory.summary",
            "memory.editor_label",
            "memory.editor_note",
            "memory.invalid_json",
            "memory.saved",
            "memory.cleared",
            "memory.clear_btn",
            "memory.clear_confirm",
        ):
            self.assertIn(f'"{key}"', i18n)
        store = (WEB / "js" / "store.js").read_text(encoding="utf-8")
        self.assertIn("memory:", store)
        self.assertIn("s.memory", store)
        api_py = (ROOT / "server" / "api.py").read_text(encoding="utf-8")
        for token in (
            '"/api/memory"',
            '"/api/memory/clear"',
            "def _after_turn",
            "chronicle.maybe_update",
            "chronicle.public_context",
            "memory=chronicle.get_memory()",
        ):
            self.assertIn(token, api_py)
        chronicle_py = (ROOT / "server" / "chronicle.py").read_text(encoding="utf-8")
        for token in (
            "def maybe_update",
            "def apply_chronicle",
            "def compact_memory",
            "def public_context",
            "def actor_memory_text",
            "def normalize_memory",
            "source_msg_ids",
        ):
            self.assertIn(token, chronicle_py)
        storage_py = (ROOT / "server" / "storage.py").read_text(encoding="utf-8")
        self.assertIn("memory_store = JsonStore", storage_py)
        self.assertIn("MEMORY_DEFAULT", storage_py)
        backup_py = (ROOT / "server" / "backup.py").read_text(encoding="utf-8")
        self.assertIn('"memory"', backup_py)
        semantic_py = (ROOT / "server" / "semantic.py").read_text(encoding="utf-8")
        self.assertIn("def memory_chunks", semantic_py)
        self.assertIn("def retrieve_scene_chunks", semantic_py)
        actors_py = (ROOT / "server" / "actors.py").read_text(encoding="utf-8")
        self.assertIn("memory_text", actors_py)
        self.assertTrue((ROOT / "scripts" / "eval_memory.py").exists())
        self.assertTrue((ROOT / "server" / "eval_memory.py").exists())

    def test_character_editor_has_import_button(self):
        chars = (WEB / "js" / "views" / "characters.js").read_text(encoding="utf-8")
        self.assertIn('id: "import-card"', chars)
        self.assertIn("ch.import_card", chars)
        self.assertIn('post("/api/characters/parse"', chars)
        self.assertIn("extraActions", chars)
        self.assertIn("character_book", chars)
        ui = (WEB / "js" / "ui.js").read_text(encoding="utf-8")
        self.assertIn("spec.extraActions", ui)
        self.assertIn("extraBtn.dataset.extraAction", ui)
        self.assertIn("dataset.field", ui)
        server_api = (ROOT / "server" / "api.py").read_text(encoding="utf-8")
        self.assertIn('path == "/api/characters/parse"', server_api)
        main = (ROOT / "server" / "main.py").read_text(encoding="utf-8")
        self.assertIn('"/api/characters/parse"', main)

    def test_library_picker_cards_have_hover_actions(self):
        chars = (WEB / "js" / "views" / "characters.js").read_text(encoding="utf-8")
        self.assertIn('id: "edit"', chars)
        self.assertIn('id: "duplicate"', chars)
        self.assertIn('id: "export"', chars)
        self.assertIn('id: "delete"', chars)
        self.assertIn("/api/characters/duplicate", chars)
        self.assertIn("/api/characters/library/delete", chars)
        css = (WEB / "css" / "style.css").read_text(encoding="utf-8")
        self.assertIn(".card-opt-wrap:hover .card-opt-actions", css)
        self.assertIn(".card-opt-wrap:focus-within .card-opt-actions", css)

    def test_hover_hidden_action_fields_wait_before_hiding(self):
        css = (WEB / "css" / "style.css").read_text(encoding="utf-8")
        chat = (WEB / "js" / "views" / "chat.js").read_text(encoding="utf-8")
        self.assertRegex(css, r"--hover-hide-delay:\s*500ms;")
        self.assertRegex(
            css,
            r"\.msg-tools\s*\{[^}]*transition:[^;]*var\(--hover-hide-delay\)",
        )
        self.assertRegex(
            css,
            r"\.card-opt-actions\s*\{[^}]*transition:[^;]*var\(--hover-hide-delay\)",
        )
        self.assertRegex(
            css,
            r"\.msg:hover \.msg-tools,[^{]*\{[^}]*transition-delay:\s*0s;",
        )
        self.assertRegex(
            css,
            r"\.card-opt-wrap:hover \.card-opt-actions,\s*"
            r"\.card-opt-wrap:focus-within \.card-opt-actions\s*\{[^}]*transition-delay:\s*0s;",
        )
        self.assertIn("const CHAT_HEAD_HIDE_DELAY = 500;", chat)
        self.assertIn('chatHeadActions.matches(":hover")', chat)

    def test_update_lorebook_button_locks_while_waiting(self):
        chat = (WEB / "js" / "views" / "chat.js").read_text(encoding="utf-8")
        self.assertIn("lorebookUpdating", chat)
        self.assertIn('btn.classList.toggle("is-busy", lorebookUpdating)', chat)
        self.assertIn("syncUpdateLorebookButton();", chat)
        self.assertRegex(chat, r"async function updateLorebook\(\)[\s\S]*?finally\s*\{")

    def test_markdown_sentinel_is_not_control_char(self):
        js = (WEB / "js" / "markdown.js").read_text(encoding="utf-8")
        self.assertIn(r'return "\uE000"', js)
        self.assertIn(r"/\uE000(\d+)\uE000/g", js)
        self.assertNotIn(r'return "\u0000"', js)

    def test_card_picker_buttons_get_the_card_class(self):
        js = (WEB / "js" / "ui.js").read_text(encoding="utf-8")
        self.assertIn('card.className = "card-opt"', js)
        self.assertIn("card-search", js)
        self.assertIn("aria-pressed", js)
        self.assertIn("exclusive", js)

    def test_library_add_reuses_cards_and_startup_dedupes(self):
        chars = (ROOT / "server" / "characters.py").read_text(encoding="utf-8")
        api_py = (ROOT / "server" / "api.py").read_text(encoding="utf-8")
        main_py = (ROOT / "server" / "main.py").read_text(encoding="utf-8")
        self.assertIn("def add_many_to_story(cids):", chars)
        self.assertIn("def dedupe_library():", chars)
        self.assertIn("characters.add_many_to_story(raw_ids)", api_py)
        self.assertNotIn("characters.copy_many_to_story", api_py)
        self.assertIn("characters.dedupe_library()", main_py)

    def test_library_picker_is_multi_select_and_searchable(self):
        js = (WEB / "js" / "views" / "characters.js").read_text(encoding="utf-8")
        self.assertIn("multiple: true", js)
        self.assertIn("searchable: true", js)
        self.assertIn('post("/api/characters/add_to_story", { ids: chosen })', js)
        self.assertIn('"ch.added_many"', js)

    def test_keyboard_focus_and_reduced_motion_styles(self):
        css = (WEB / "css" / "style.css").read_text(encoding="utf-8")
        self.assertIn("button:focus-visible", css)
        self.assertIn(".card-opt:focus-visible", css)
        self.assertIn("@media (prefers-reduced-motion: reduce)", css)
        self.assertIn("body.side-collapsed #btn-collapse", css)
        self.assertIn(".msg:focus-within .msg-tools", css)
        self.assertNotIn(".app-version", css)
        # pointer clicks blur buttons so the next Shift never paints a ring
        main = (WEB / "js" / "main.js").read_text(encoding="utf-8")
        self.assertIn("if (!e.detail) return;", main)
        self.assertIn("btn.blur()", main)
        self.assertNotIn("renderAppVersion", main)
        # story recap lines must not dim text with opacity below AA
        self.assertNotIn("opacity: 0.66", css)

    def test_typing_anywhere_uses_one_global_rule(self):
        tf = (WEB / "js" / "typefocus.js").read_text(encoding="utf-8")
        self.assertIn("export function typeKeyIntoField", tf)
        self.assertIn("export function isEditableElement", tf)
        self.assertIn("export function chooseTypeTarget", tf)
        self.assertIn("data-type-focus", tf)
        self.assertIn("isVisibleInViewport", tf)
        self.assertIn("handleTypeToFocus", tf)
        main = (WEB / "js" / "main.js").read_text(encoding="utf-8")
        self.assertIn("initTypeToFocus()", main)
        # no per-view private type-to-focus listeners survive
        for name in ("chat.js", "lorebook.js", "wizard.js"):
            view = (WEB / "js" / "views" / name).read_text(encoding="utf-8")
            self.assertNotIn("typeKeyIntoField", view)
        # primary fields declare their priority over secondary fields
        html = (WEB / "index.html").read_text(encoding="utf-8")
        for marker in (
            'id="input"',
            'id="lb-filter"',
            'id="wiz-chat-input"',
            'id="wiz-answer"',
        ):
            tag = re.search(
                rf"<(?:input|textarea)\b[^>]*{re.escape(marker)}[^>]*>", html
            )
            self.assertIsNotNone(tag, marker)
            self.assertIn('data-type-focus="100"', tag.group(0), marker)
        sw = (WEB / "sw.js").read_text(encoding="utf-8")
        self.assertIn("/js/typefocus.js", sw)

    def test_view_head_title_hides_when_actions_do_not_fit(self):
        css = (WEB / "css" / "style.css").read_text(encoding="utf-8")
        main = (WEB / "js" / "main.js").read_text(encoding="utf-8")
        self.assertIn("white-space: nowrap;\n  flex: 0 0 auto;", css)
        self.assertRegex(css, r"\.view-head h1\.title-hidden \{\s*display: none;\s*\}")
        for token in (
            "function fitViewHeadTitle(head)",
            "function actionsNaturalWidth(actions)",
            "function titleNaturalWidth(h1)",
            "function syncViewHeadTitles()",
            "function initViewHeadFit()",
            "title-hidden",
        ):
            self.assertIn(token, main)
        self.assertIn("initViewHeadFit();", main)
        self.assertIn("scheduleViewHeadFit();", main)
        self.assertIn("ResizeObserver(scheduleViewHeadFit)", main)
        self.assertIn("MutationObserver(scheduleViewHeadFit)", main)

    def test_input_placeholders_only_mention_queue_shortcut(self):
        i18n = _i18n_text()
        html = (WEB / "index.html").read_text(encoding="utf-8")
        locales = sorted((WEB / "js" / "locales").glob("*.js"))
        self.assertEqual(len(locales), 14)
        for path in locales:
            text = path.read_text(encoding="utf-8")
            for key in (
                "chat.input_ph",
                "chat.input_ph_rp",
                "wizard.chat_ph",
                "wizard.chat_ph_rp",
                "chat.input_ph_short",
                "chat.input_ph_rp_short",
                "wizard.chat_ph_short",
                "wizard.chat_ph_rp_short",
            ):
                self.assertEqual(text.count(f'"{key}":'), 1, f"{path.name}:{key}")
            self.assertNotIn("Enter —", text)
            self.assertIn("Ctrl+↵ —", text)
            # Enter-to-send and Shift+Enter hints are intentionally omitted:
            # only the description and the queue shortcut stay in placeholders.
            self.assertNotIn("Shift", text)
            self.assertNotIn(" (↵ —", text)
            self.assertNotIn("（↵ —", text)
        self.assertNotIn("Enter —", html)
        self.assertNotIn("Ctrl+Enter", html)
        self.assertNotIn("Shift+↵", html)
        self.assertNotIn(" (↵ —", html)
        self.assertIn("Ctrl+↵ —", html)
        self.assertEqual(i18n.count("Ctrl+↵ —"), 56)
        self.assertNotIn("Shift+↵", i18n)
        for key in (
            "chat.input_ph_short",
            "chat.input_ph_rp_short",
            "wizard.chat_ph_short",
            "wizard.chat_ph_rp_short",
        ):
            self.assertEqual(i18n.count(f'"{key}":'), 14, key)

    def test_composer_and_queue_stay_editable_while_generating(self):
        chat = (WEB / "js" / "views" / "chat.js").read_text(encoding="utf-8")
        wiz = (WEB / "js" / "views" / "wizard.js").read_text(encoding="utf-8")
        queue = (WEB / "js" / "queue.js").read_text(encoding="utf-8")
        css = (WEB / "css" / "style.css").read_text(encoding="utf-8")
        # Generation locks Send/Stop, never the composer: the user can keep
        # typing and Ctrl+Enter messages into the live queue.
        self.assertNotIn("inputEl.disabled = state.busy", chat)
        self.assertIn("sendBtn.disabled = state.busy", chat)
        self.assertNotIn("chatInputEl.disabled = value", wiz)
        self.assertIn("chatSendBtn.disabled = value", wiz)
        self.assertIn("async function sendWizChat() {\n  if (busy) return;", wiz)
        self.assertIn("queue.enqueue(text);", chat)
        self.assertIn("wqueue.enqueue(text);", wiz)
        self.assertIn("queue.drain()", chat)
        self.assertIn("wqueue.drain()", wiz)
        # Queue rows support reorder, inline editing, restore and delete.
        for token in (
            "function startEdit(id)",
            "function saveEdit(id)",
            "function cancelEdit()",
            "function move(i, d)",
            "function remove(id)",
            "function cancel(id)",
            "b.dataset.action = action;",
            '"chat.queue_edit"',
            '"common.save"',
            '"common.cancel"',
            '"common.edit"',
        ):
            self.assertIn(token, queue)
        for action in (
            "up",
            "down",
            "edit",
            "restore",
            "delete",
            "save",
            "cancel-edit",
        ):
            self.assertIn(f'"{action}"', queue)
        self.assertIn(".q-input {", css)
        i18n = _i18n_text()
        for key in (
            "chat.queue_up",
            "chat.queue_down",
            "chat.queue_edit",
            "chat.queue_cancel",
            "chat.queue_delete",
        ):
            self.assertEqual(i18n.count(f'"{key}":'), 14, key)

    def test_interface_font_scale_and_text_width_preferences(self):
        html = (WEB / "index.html").read_text(encoding="utf-8")
        settings = (WEB / "js" / "views" / "settings.js").read_text(encoding="utf-8")
        main = (WEB / "js" / "main.js").read_text(encoding="utf-8")
        display = (WEB / "js" / "display.js").read_text(encoding="utf-8")
        css = (WEB / "css" / "style.css").read_text(encoding="utf-8")
        # Interface card exposes both browser-local display preferences.
        self.assertIn('id="cfg-font-scale"', html)
        self.assertIn('id="cfg-text-width"', html)
        for value in ('value="100"', 'value="110"', 'value="125"', 'value="150"'):
            self.assertIn(value, html)
        for value in ('value="150"', 'value="200"'):
            self.assertIn(value, html)
        self.assertIn("settings.font_scale", html)
        self.assertIn("settings.text_width", html)
        i18n = _i18n_text()
        for key in (
            "settings.font_scale",
            "settings.font_scale_note",
            "settings.text_width",
            "settings.text_width_note",
        ):
            self.assertEqual(i18n.count(f'"{key}":'), 14, key)
        # Browser-local storage mirrors the theme; applied before first paint.
        self.assertIn('FONT_SCALES = ["100", "110", "125", "150"]', display)
        self.assertIn('TEXT_WIDTHS = ["100", "150", "200"]', display)
        self.assertIn('FONT_SCALE_KEY = "cm3-font-scale"', display)
        self.assertIn('TEXT_WIDTH_KEY = "cm3-text-width"', display)
        self.assertIn('applyVar("--font-scale", v, root);', display)
        self.assertIn('applyVar("--text-width-scale", v, root);', display)
        self.assertIn("applyFontScale();\n  applyTextWidth();", main)
        self.assertIn("F.fontScale.addEventListener", settings)
        self.assertIn("F.textWidth.addEventListener", settings)
        self.assertIn('setFontScale("100");', settings)
        self.assertIn('setTextWidth("100");', settings)
        # CSS scales every pixel font through --font-scale and widens the
        # chat column/composer through --text-width-scale.
        self.assertIn("font-size: calc(15px * var(--font-scale, 1));", css)
        self.assertIn("calc(700px * var(--text-width-scale, 1))", css)
        self.assertIn("calc(780px * var(--text-width-scale, 1))", css)
        self.assertIn(
            "calc((64ch + var(--rp-indent)) * var(--text-width-scale, 1))", css
        )
        self.assertNotRegex(css, r"font-size:\s*[0-9]+(?:\.[0-9]+)?px;")

    def test_wallpaper_pad_is_beside_the_preview(self):
        html = (WEB / "index.html").read_text(encoding="utf-8")
        css = (WEB / "css" / "style.css").read_text(encoding="utf-8")
        # The arrow pad lives inside .wp-row directly after the preview; the
        # action buttons moved out so their width cannot wrap the pad below it.
        self.assertNotIn('class="wp-side"', html)
        row = html[
            html.index('<div class="wp-row">') : html.index('<div class="wp-actions">')
        ]
        self.assertIn('id="wp-preview"', row)
        self.assertIn('class="wp-pad"', row)
        self.assertEqual(row.count('class="wp-pad"'), 1)
        self.assertNotIn(".wp-side {", css)
        self.assertIn(".wp-pad {\n  display: grid;\n  flex: none;", css)

    def test_wallpaper_veil_is_scoped_to_active_wallpaper(self):
        css = (WEB / "css" / "style.css").read_text(encoding="utf-8")
        for token in (
            "body.wp-on #view-chat.mode-roleplay .msg.assistant:not(.segmented) .msg-row > .bubble",
            "body.wp-on #view-chat.mode-roleplay .msg.user .bubble",
            "body.wp-on #view-chat.mode-roleplay .msg.segmented .segment-row.director .bubble",
            "body.wp-on #view-chat.mode-story .story-pair",
            "background: color-mix(in srgb, var(--panel) 86%, transparent);",
            "background: color-mix(in srgb, var(--bg) 86%, transparent);",
            "body.wp-on #view-chat .recap-card",
        ):
            self.assertIn(token, css)
        # No wallpaper -> no body.wp-on -> the Scenario turn stays borderless.
        self.assertIn(
            "#view-chat .msg .bubble {\n  width: 100%;\n  max-width: 100%;\n  padding: 0;\n  background: transparent;",
            css,
        )

    def test_story_collapsed_direction_and_scene_context(self):
        chat = (WEB / "js" / "views" / "chat.js").read_text(encoding="utf-8")
        css = (WEB / "css" / "style.css").read_text(encoding="utf-8")
        actors = (ROOT / "server" / "actors.py").read_text(encoding="utf-8")
        lorebook = (ROOT / "server" / "lorebook.py").read_text(encoding="utf-8")
        api = (ROOT / "server" / "api.py").read_text(encoding="utf-8")
        # Story mode: collapsed user direction in the turn header, horizontal
        # hairline, no role labels/medallions/vertical rail.
        for token in (
            "function storyUserLine(m, expanded = false)",
            'el("button", "story-toggle")',
            'toggle.setAttribute("aria-expanded"',
            'line.classList.toggle("expanded", open)',
            'el("div", "story-pair")',
            "pair.appendChild(storyUserLine(m, false))",
            'classList.toggle("mode-story", !rp)',
        ):
            self.assertIn(token, chat)
        for token in (
            "#view-chat.mode-story .story-line::after",
            "#view-chat.mode-story .story-line.expanded .story-text",
            "#view-chat.mode-story .msg.assistant .msg-row > .bubble::before",
            "to right,",
        ):
            self.assertIn(token, css)
        self.assertNotIn("story-who", chat)
        self.assertNotIn("story-avatar", chat)
        # Scene location/time are edited in both modes and fed to story prompts.
        self.assertIn('name: "location"', chat)
        self.assertIn('name: "time"', chat)
        self.assertIn('await post("/api/characters/active", { ids });', chat)
        self.assertIn(
            'await post("/api/scene", { present: ids, location, time })', chat
        )
        self.assertIn("def story_scene_context(lang, scene_state):", actors)
        self.assertIn("story_scene_context", lorebook)
        self.assertEqual(api.count("scene_state=scene.get_scene()"), 2)
        self.assertNotIn(
            'scene_state=scene.get_scene() if mode == "roleplay" else None', api
        )

    def test_spellcheck_and_language_tools_are_wired(self):
        html = (WEB / "index.html").read_text(encoding="utf-8")
        for textarea in (
            'id="input"',
            'id="wiz-chat-input"',
            'id="wiz-answer"',
            'id="cfg-sys"',
        ):
            self.assertIn(textarea, html)
        self.assertGreaterEqual(html.count('spellcheck="true"'), 4)
        ui = (WEB / "js" / "ui.js").read_text(encoding="utf-8")
        self.assertIn("input.spellcheck = true", ui)
        self.assertIn("storyLanguage()", ui)
        chat = (WEB / "js" / "views" / "chat.js").read_text(encoding="utf-8")
        self.assertIn("chat.check_lang", chat)
        self.assertIn("undoLanguageFix", chat)
        self.assertIn("markSuspicious", chat)
        self.assertTrue((WEB / "js" / "langcheck.js").is_file())
        store = (WEB / "js" / "store.js").read_text(encoding="utf-8")
        self.assertIn("export function storyLanguage", store)
        server_api = (ROOT / "server" / "api.py").read_text(encoding="utf-8")
        self.assertIn('path == "/api/history/check"', server_api)
        self.assertIn('path == "/api/history/undo_language"', server_api)

    def test_locked_restart_preserves_typed_password(self):
        # Regression: after a locked server reload, the 3s theme probe and
        # status polling answered 423 and re-ran showLock(), wiping the field.
        main_js = (WEB / "js" / "main.js").read_text(encoding="utf-8")
        self.assertIn("function lockVisible()", main_js)
        self.assertRegex(
            main_js,
            r"function showLock\(\) \{[\s\S]*?if \(lockVisible\(\)\) return;",
        )
        self.assertRegex(
            main_js,
            r"async function resyncTheme\(\) \{\s*if \(lockVisible\(\)\) return;",
        )
        self.assertRegex(
            main_js,
            r"async function pollStatus\(\) \{\s*if \(lockVisible\(\)\) return;",
        )
        self.assertIn(
            "initTypeToFocus(); // typing anywhere on the lock screen lands in #lock-pass",
            main_js,
        )
        audit = (ROOT / "scripts" / "ui_audit.mjs").read_text(encoding="utf-8")
        self.assertIn("locked restart keeps typed password", audit)

    def test_stop_waits_for_server_and_keeps_user_message(self):
        chat = (WEB / "js" / "views" / "chat.js").read_text(encoding="utf-8")
        self.assertIn("chat.stopping", chat)
        self.assertIn("res.stopped === 0", chat)
        self.assertIn("stopFallbackTimer", chat)
        self.assertNotIn('if (payload && payload.id == null && op === "chat")', chat)
        api = (WEB / "js" / "api.js").read_text(encoding="utf-8")
        self.assertIn("keeps the user's message", api)
        server_api = (ROOT / "server" / "api.py").read_text(encoding="utf-8")
        self.assertIn('"user_kept": True', server_api)
        llm = (ROOT / "server" / "llm.py").read_text(encoding="utf-8")
        self.assertIn("def _open_stream_response", llm)


if __name__ == "__main__":
    unittest.main()
