# Changelog

## [0.5.0-beta.3] — 2026-12-23

### Changed

- **Brand serif font** — the app wordmark uses a text-optimized Noto Serif
  Bold face (21px) with the dot of the "i" replaced by the Lorewick flame mark
  (still plain "Lorewick" text for screen readers, search and copy-paste),
  while the landing page keeps Noto Serif Display for large headings; both SIL
  OFL and bundled locally as WOFF2 files so they render identically offline on
  Windows, Linux and macOS without external requests.
- **Refined icon set** — the UI now uses a polished Duotone icon family
  (Phosphor Icons, MIT; see `THIRD_PARTY_NOTICES.md`) with soft tonal fills
  and rounded geometry in the Lorewick palette. Icons are defined once in
  `web/js/icons.js`, compiled into one hidden SVG sprite and referenced with
  `<use>`, so they inherit theme and palette colors, look identical on
  Windows/Linux/macOS, and support hover motion without extra assets.

### Fixed

- **Hover-revealed action fields linger briefly** — the chat actions bar,
  message/card/wizard toolbars and card option actions now keep a 500 ms grace
  period after the pointer leaves before closing (the left sidebar toggle still
  responds immediately), so merely passing the pointer over controls no longer
  makes their fields disappear instantly.

## [0.5.0-beta.2] — 2026-12-23

### Fixed

- **Fast local server scan on Windows** — the fixed loopback allowlist and
  remembered connections are now probed in parallel with a short 0.6 s TCP
  connect timeout instead of sequentially at 1.5 s each, so scanning takes
  about a second instead of ~30 seconds when ports are closed.

## [0.5.0-beta.1] — 2026-12-23

First public beta release of Lorewick.

### Added

- **Wizard NPC / full-character conversion** — requests like “make Anna an
  NPC” or “turn Anna into a full character” (including localized phrasings)
  now deterministically convert the matching lorebook entry into a full
  character card instead of asking the model to record “X is now an NPC” as a
  lorebook fact. The wizard hints list example phrasings, and ordinary
  statements like “Anna is an NPC at the tavern” are not treated as commands.

### Fixed

- **Windows launcher on newer Python** — `run.cmd` now probes `py -3`,
  `python3.1x` and the standard python.org install folders, checks the exact
  exit code (`!ERRORLEVEL! EQU 0`) so negative error codes from Python 3.15's
  new `py` manager cannot be mistaken for success, and states that Python 3.12
  is only the minimum (3.13, 3.14, 3.15+ are supported).

### Changed

- **Stale PWA cache purge** — the service worker now deletes every
  non-current shell cache on activation and fetches shell files with HTTP
  cache bypass, so an old cached UI (from an earlier build) cannot keep
  showing old branding after an update.
- **Vector UI icons** — navigation, toolbar and action icons are now drawn
  with a built-in SVG set instead of system emoji, so they look identical on
  Windows 10, Windows 11, Linux and macOS (Windows 10 has no glyph for newer
  emoji such as the magic wand).
- **Windows verified** — tested in practice on Windows 10 with Python 3.15:
  `run.cmd`, first run, UI, lorebook and wizard flows.
- **Rebrand to Lorewick** — the application now uses the Lorewick name and a
  new visual identity everywhere: the sidebar mark and wordmark, the page
  title, the PWA manifest, favicons and app icons, localized UI strings,
  documentation, release archives, server headers and CLI output.
- **Visible metadata** — exports and backup manifests now identify the app
  as Lorewick; export filenames use the `lorewick_` prefix, automatic and
  manual backups use `lorewick-auto-` / `lorewick-backup-` names, and the
  backup format is `lorewick-backup` v2.
- **English-first public docs** — the localized README was removed, the
  remaining documentation is in English, and language descriptions use neutral
  wording ("English by default, with 13 additional interface locales").
- **Names everywhere** — environment variables are now `LOREWICK_*`
  (`LOREWICK_DATA_DIR`, `LOREWICK_PUBLIC_URL`, `LOREWICK_PYTHON`,
  `LOREWICK_NO_PAUSE`), installed builds use per-user `Lorewick`/`lorewick`
  data directories, and the dev package/release archive are named
  `lorewick`.

### Removed

- **Legacy data importer** — the old `--import` command and its module were
  removed; only current backups are imported.
- **Old branding** — all previous-era branding, icons, UI copy and docs
  were replaced; technical identifiers no longer use the old name.

## [0.4.61] — 2026-12-22

### Added

- **Story scene place and time** — the scene modal in story mode now edits
  location and a free-form time label alongside the story cast (the same
  fields roleplay already had). Values live in `scene.json`, appear in the
  header cast tooltip, reach the chronicler/backups, and are injected into
  the narrator prompt as localized `Scene location` / `Scene time` context
  without inventing a player-hero line.
- **Interface display preferences** — Settings → Interface now has a font
  size selector (100 / 110 / 125 / 150%) and a text-field width selector
  (100 / +50 / +100%). They apply live through `--font-scale` and
  `--text-width-scale` in both chats (including the Wizard), persist in
  `localStorage`, and reset with the rest of the settings. Pixel font sizes
  across the UI, chat column/composer/queue widths and prose measures scale
  together; the new `web/js/display.js` module is in the PWA shell.
- **Live composer and full queue control** — input stays editable while a
  generation is running in both chats; `Ctrl+Enter` parks messages in the
  queue, and the queue supports reordering (↑/↓), inline editing (✎ with
  Enter/Escape and save/cancel buttons), returning to the input (↩) and
  deleting (🗑) while busy. Wizard input no longer clears text if Enter is
  pressed while busy.
- **Readable chat over any wallpaper** — when a wallpaper picture is active
  (`body.wp-on`), roleplay message cards and story user/reply pairs sit on
  palette-matched translucent panels (86% panel, subtle border and shadow)
  so bright or busy images can no longer swallow text; without a wallpaper
  the layers are absent and the layouts are unchanged. The wallpaper arrow
  pad was moved directly beside the preview tile, with choose/remove below.

### Changed

- **Story reading layout** — story mode restores the collapsed user
  direction as a single-line `▸/▾` header above its reply, separated by a
  thin horizontal hairline (same token/fade as the roleplay vertical rail).
  Story turns no longer show “You/Model” labels, medallions or the vertical
  rail; prose stays borderless book serif and turn spacing grew to 34px on
  desktop (22px on mobile). Images reveal on expand and message actions stay
  available.
- **Chat fixes** — streaming/rebuilding no longer yanks a reader who scrolled
  up; arrow-key scrolling is twice as slow; placeholders keep only the main
  description plus the `Ctrl+↵` queue hint; the World badge counts only the
  current story's cast (plus the roleplay hero), not the whole library.
- **Windows compatibility** — static assets now resolve from URL path
  components instead of `os.path.normpath` of a leading `/`, which previously
  produced `C:\...` and refused every CSS/JS file on Windows. The HTTP
  listener uses exclusive binds on Windows instead of `SO_REUSEADDR` so a
  busy port is still reported clearly, `run.cmd` ships with CRLF line endings,
  and path comparisons are case-normalized for Windows filesystems. Added
  `ntpath`-simulated static path tests and Windows port-error/bind tests.

## [0.4.60] — 2026-12-22

### Added

- **Scene time metadata** — `scene.json` now carries a free-form `time` label
  (“evening”, “an hour later”, “day 2, morning”) edited next to scene location
  in the roleplay scene picker. It is passed as canonical context to the GM,
  narrator, actors and director (`Scene time: ...` in the localized prompt
  packs), shown in the scene tooltip, stored in structured memory
  (`last_scene.time`) and backups, and included in chronicler boundary/scene
  notes. It is intentionally a user-authored label, not a parsed clock or
  automatic calendar, so time never drifts or contradicts itself.
- **Stable hero identity across switches** — every roleplay user message stores
  a frozen snapshot (`hero: {id, name, avatar, avatar_ver}`). Old user turns
  keep their old hero name/avatar and edit attribution after selecting another
  hero, renaming or deleting a card; legacy unmarked turns are backfilled with
  the outgoing hero on the first switch. New turns belong to the new hero.
- **Multi-hero prompt continuity** — roleplay user messages are labelled
  `Hero: text` in model requests; GM/narrator/actor/director prompts include a
  “Player hero continuity” note telling NPCs not to transfer another hero's
  words, deeds, reputation or relationships onto the current hero. Actor
  transcripts, chronicler prompts, recap transcripts and exports use per-turn
  hero names, so frequent switching does not confuse NPCs; dedupe/backup import
  remap frozen hero ids.

### Changed

- **Chat header** — the scene cast widget stays visible in the collapsed
  header; every non-toggle hide path (mouse leave, outside tap, scroll,
  background click) now waits the same 200ms before folding, while the
  explicit toggle button still collapses immediately.
- **Tests and UI audit** — added multi-hero/backfill/prompt tests, scene-time
  roundtrip/prompt/chronicler tests, and browser audit checks for hero
  switching, cast visibility, delayed folding and the scene time field.

## [0.4.59] — 2026-12-22

### Added

- **Roleplay «Scenario» chat design** — borderless book-like NPC turns with
  44px avatar medallions, small-caps speaker names beside the avatar, hairline
  vertical rules under both NPC and player medallions, hanging-indent dialogue
  paragraphs, centered borderless director remarks with ornament lines, a
  mirrored player card on the right and Georgia prose at 16.5px/1.72. The chat
  action field folds into a compact toggle (hover/focus/keyboard/tap) and chat
  scrolling folds it away; World hints and tags became compact folds with
  desktop-open/touch-collapsed defaults.
- **Image attachments for user messages** — up to four JPEG/PNG/WebP images
  per message, resized/re-encoded in the browser, validated server-side
  (MIME, magic bytes, base64, per-image/total budgets), stored on the user
  message, rendered as thumbnails with a photo lightbox, and converted into
  OpenAI-compatible multimodal `image_url` content for the model, actor and
  director prompts with an in-story scene cue. Failed generations restore both
  text and pictures to the composer.

### Changed

- **Default palette restored to "Everyday" (`everyday`)** — it is first in
  the palette list and the fallback/default across storage, new profiles,
  settings reset, the boot script, HTML, docs and tests.
- **More breathing room between turns** — desktop roleplay turn spacing
  increased from 20px to 26px and segmented speaker rows from 17px to 20px;
  mobile media rules were intentionally left untouched for a later pass.
- **Compact touch placeholders and responsive chrome** — short composer
  placeholders on touch devices and the near-transparent sidebar handle
  treatment from the chat redesign; UI audit updated for the new layout,
  default palette, folding header/world hints, scenario typography and image
  attachments.

## [0.4.58] — 2026-12-21

### Added

- **Launchers** — `run.cmd` for Windows and `run.sh` for Linux/macOS find
  Python 3.12+, prefer a bundled `python/` runtime (Windows) or
  `LOREWICK_PYTHON`, pass all arguments through, and print clear install
  hints when Python is missing or too old. `run.py` now also checks the Python
  version before importing the server.
- **Data directory resolution** (`server/paths.py`) — `--data-dir PATH` →
  `LOREWICK_DATA_DIR` → portable `./data` (`portable.flag` marker or an
  existing `data/` folder, so upgrades never orphan old stories) → OS per-user
  data directory (`%LOCALAPPDATA%\Lorewick` on Windows,
  `~/.local/share/lorewick`/XDG on Linux, `~/Library/Application
  Support/Lorewick` on macOS). `run.py` resolves it before imports and the
  server prints `Data directory: ...` on every start. `build_release.py` ships
  the launchers and marker.

### Fixed

- **Friendlier startup failures** — a busy port now prints the exact port and
  suggests `--port N` (Windows WSAEADDRINUSE included); permission/data-dir
  errors are caught before Python prints a traceback and suggest `--data-dir`
  or `LOREWICK_DATA_DIR`; the lock message shows the real lock-file path;
  the LAN bind fallback no longer masks an occupied port.
- **README troubleshooting and phone guidance** (EN + RU) — Python 3.12+,
  busy port, data-folder permissions, firewall/LAN/QR, `--no-browser`, phone
  as a client with PWA/offline/microphone requiring localhost or HTTPS, and
  where data lives for portable vs installed builds.
- Tests: cross-platform data-dir resolution, `--data-dir` precedence,
  clean permission error, busy-port hint, shell launcher syntax/version
  guard, and release archive contents.

## [0.4.57] — 2026-12-20

### Changed

- **Roleplay chat separation** — roleplay turns no longer stretch full width
  in one dense column: NPC replies lean left (max-width 86%), the player's
  turns lean right (max-width 80%), bubbles size to content, and the vertical
  gap between turns grew from 14px to 22px (18px ≤760px, 16px ≤600px).
  Opposing gutters make it much easier to tell who is speaking; responsive
  roleplay bubbles stay readable on narrow screens.
- **Unified chat prose** — the player's plain-text bubbles (`.plain`) now use
  the same Georgia serif family and 15.5px size as NPC markdown (`.md`), so
  user and NPC messages no longer differ in font size/type in roleplay or
  story mode.
- UI audit verifies left/right bubble offsets, vertical spacing and matching
  user/NPC prose styles; DESIGN.md documents the new rhythm.

## [0.4.56] — 2026-12-20

### Fixed

- **World tag chips now filter character cards** — `matchesChar()` ignored the
  selected tag and applied only the text search, so clicking a tag in "World"
  filtered lore entries but left every character card visible. Character
  matching now checks `activeTag` exactly like lore entries (including the
  selected player hero card), and the no-results state follows the filtered
  character list.
- UI audit adds tagged player/NPC cards and verifies clicking tag chips shows
  only matching characters (hero-only tag hides NPCs; NPC-only tag hides the
  player card); static test locks the `matchesChar` tag check.

## [0.4.55] — 2026-12-20

### Fixed

- **Player picker card layout** — single-select cards in the "User"
  picker now use the same `auto-fit minmax(170px, 1fr)` wrapping grid as the
  multi-select NPC picker. Long names and descriptions no longer squeeze into
  one horizontal row: cards keep their width and wrap onto new rows as needed
  (the old narrow-screen-only column override was removed).
- **Selected player character disappeared from World list** — the roleplay
  player hero is now included in the World view list together with story
  NPCs, marked with a Player badge (`.card.is-player`). Search, tag/kind
  filters, empty-state checks, avatar updates and world re-render signatures
  include the player card. Removing the player card from World clears the
  player selection via `/api/characters/player` (the card itself stays in the
  library) instead of only trying to remove it from the NPC story roster.
- Added `lb.kind_characters`, `lb.role_player`, `ch.confirm_clear_player` and
  `ch.player_cleared` across all 14 locales; UI audit verifies the shared
  wrapping grid, the visible Player card in World and the Player badge.

## [0.4.54] — 2026-12-20

### Changed

- **Unified character model — one shared library, explicit player/NPC roles.**
  Removed the separate “Your persona” settings section, profile `persona_name`
  registry field, `persona.png` avatars and the `/api/profile/persona` /
  `/api/profile/avatar*` endpoints. Startup migration strips legacy
  `persona_name` fields and deletes leftover `persona.png` files; old backups
  ignore persona metadata.
- **Roleplay player hero is a normal character card.** A new per-profile
  `player_character.json` (`storage.player_character_store`) points at the
  library card chosen as the player's hero; `POST /api/characters/player`
  validates it, removes that card from the current story roster, active cast
  and scene (so the same card can never be hero and NPC in one story), and
  clearing/deleting the card clears the choice. Different stories can choose
  different heroes. Story mode ignores the player card entirely.
- **Player card drives roleplay identity and prompts.** The hero card's name,
  avatar, description, personality, scenario and own lore are injected into
  the GM/narrator/actor/director context; user messages, edit attribution and
  the side avatar use the hero card. Story mode has no player avatar/persona.
- **World controls for roles.** World now shows **User** (single-select
  player picker over the full library, hidden in story mode) and **NPC**
  (multi-select picker for story NPCs). If the library is empty, both offer
  creating characters in the Wizard.
- **Avatar-only chat header cast widget.** Replaced the single text chip with
  two separate click zones: the player's hero avatar on the left (roleplay
  only) and an overlapping NPC avatar stack on the right (max 3 visible plus
  `+N` overflow). Character names and scene location stay in tooltips and
  `aria-label` only.
- **Backups** now archive `player_character.json` and remap its card id on
  import; obsolete persona export/import code and avatar handling are gone.
  All 14 web and server prompt locales updated for the new labels/keys.
- Tests: player selection/removal/NPC guard, scene/active exclusion, hero
  context injection, legacy persona cleanup, removed persona routes, backup
  player binding, UI wiring and browser audit checks for the avatar-only
  header cast, overflow `+1`, player picker and story-mode controls.

All notable changes to this project are documented in this file.
The format is based on [Keep a Changelog](https://keepachangelog.com/).

## [0.4.53] — 2026-12-20

### Fixed

- **Duplicate character cards in the library and Characters picker** — adding
  an existing library card to another story (`/api/characters/add_to_story`)
  now attaches that same card id to `story_characters` instead of cloning it
  into a new library file. Reusing a card across stories no longer creates
  same-name copies in the global library (which showed up as duplicates in a
  fresh story's Characters picker).
- **Automatic cleanup of existing accidental copies** — `dedupe_library()`
  runs idempotently at normal server startup (newest-updated card per
  normalized name wins, portrait is preserved/filled). Every profile's story
  roster, active cast, scene, structured memory and history speaker metadata
  are remapped to the canonical card id before duplicate files are removed,
  so existing 0.4.x libraries are cleaned on restart without losing stories.
- Tests: adding existing cards reuses ids without growing the library; dedupe
  covers avatars and all reference kinds; UI audit asserts batch add leaves
  the library count/names unchanged.

## [0.4.52] — 2026-12-20

### Changed

- **Roleplay director message style** — the director beat now uses the same
  full-width bubble as characters (same radius, padding, shadow and serif
  prose) instead of a separate accent-left plaque with italic muted text. Its
  colours are accent-tinted (background `--panel` 82% / `--accent` 18%, accent
  border) and the “Director” label uses the character-name font in
  `--accent-strong`. The only structural difference is that the director has
  no avatar or avatar rail. Contrast checked across all 18 palette/theme
  combinations; browser UI audit verifies the shared bubble metrics and
  colour difference.

## [0.4.51] — 2026-12-20

### Fixed

- **Lock screen password field was cleared while typing after a server
  restart.** On a fresh locked start the 3-second theme probe and status
  polling still hit `/api/*`, received 423 and re-dispatched `cm3-locked`,
  so `showLock()` reset `#lock-pass` mid-code (usually after a couple of
  digits). `showLock()` is now idempotent while already visible, background
  theme/status probes skip work while the lock screen is shown, and
  type-to-focus is initialised before the lock check so typing anywhere on
  the lock screen reaches the password field. Regression covered by the
  browser UI audit (`locked restart keeps typed password across background
  probes`) and a static wiring test.

## [0.4.50] — 2026-12-20

### Fixed

- **Code audit remediation (AUDIT.md, stages 1–4).** P0: context labels and
  persona lines now come from locale packs with EN fallback — generation no
  longer crashes for 12 of the 14 locales. Privacy lock enforced on the SSE
  endpoint; BM25 document frequency precomputed (~160× faster on long
  histories); map-reduce chapter summarization — `commit + clear_after` can
  no longer drop the history tail; `langcheck.js` added to the PWA precache
  (offline start works); LLM redirects never leave loopback and drop
  `Authorization` on origin change; stop interrupts header waits and retry
  backoff; memory/scene/character mutations and exports are generation-gated;
  backup import normalizes messages and rolls back partial imports; `.bak`
  updates are atomic, `lock.json` is fsynced and owner-only from creation;
  early POST refusals close the connection; profile/card id collisions
  regenerate instead of overwriting. Frontend: Stop/check race token,
  signature resets after edits, SSE idle watchdog, caught post-turn refresh,
  AA-compliant danger-button token in all 18 palette/theme combos, clipboard
  fallback for plain-HTTP LAN, live-region toasts, inert lock screen.

### Changed

- **Honest verification contour.** Ruff: explicit `select` incl. security (S)
  rules with a documented per-file ledger; mypy baseline ratchet gate
  (`scripts/mypy_gate.py`); UI audit runs in GitHub CI; `ci.sh` fails on
  skipped blocking checks (`--lenient` escape); Prettier formatted the whole
  web tree and `format:check` is blocking; test isolation via per-run
  `mkdtemp`; release test uses a synthetic tree (green on a fresh clone);
  version-sync test covers `pyproject.toml`; release CLI refuses a version
  mismatch. Tests: 904 Python (+47 regression: locales, lock/SSE, BM25,
  map-reduce, client abort, malicious backups, import rollback, atomicity,
  collisions, contrast) + 61 Node; coverage 87%.

## [0.4.49] — 2026-12-20

### Changed

- **Audit-ready project documentation** — added `ARCHITECTURE.md` (principles,
  module map, data flows, trust boundaries, intentional non-defects and an
  auditor checklist), linked it from both READMEs, refreshed data/project
  layouts, pruned the completed stages from `ROADMAP.md`, and fixed the stale
  "two UI languages" bullet in the localized README.
- **Housekeeping** — removed stale one-off test-spec/report artifacts and
  generated caches from the working tree; added `.mypy_cache/` and
  `.pytest_cache/` to `.gitignore`; removed unused `lighthouse` dev dependency;
  checked in `package-lock.json` for reproducible dev tooling.
- **CI honesty/reproducibility** — GitHub workflow now mirrors the local web
  lint steps (`npm ci`, ESLint/Stylelint/html-validate), coverage report
  enforces the floor (85%, actual ~86%), and comments/baselines for mypy and
  coverage are current. Release ZIPs now ship `ARCHITECTURE.md`, `DESIGN.md`
  and `ROADMAP.md` alongside the READMEs.
- Tests verify that architecture docs are linked/complete and that the
  removed stale artifacts stay gone.

## [0.4.48] — 2026-12-20

### Fixed

- **Wizard "add character card" command** — phrases like "add character card Anna" are now
  recognized as explicit
  card creation (including a name extracted from the request), so the wizard
  creates a full SillyTavern V2 card instead of silently adding a lorebook
  entry.
- **"Automatic (most prominent)" character draft** — candidates already having
  a full character card (including aliases and library cards outside the
  story) are excluded from `character_candidates()` and from automatic
  priority sorting, so the next most prominent character without a card is
  drafted instead.
- **Duplicate protection for wizard writes** — lorebook upsert/merge now
  normalizes titles (diacritics, case, punctuation) and detects phrase/CJK
  variants, while never merging unrelated characters just because they share
  a generic key. Wizard facts that match an existing story card update its
  description (replacing on full revisions, appending new details) instead of
  creating a lorebook twin; `finish()` follows the same rule.
- **No duplicate character cards** — creating/converting a card with an
  existing name updates the existing library card and attaches it to the
  story (including the wizard UI save path via `replace_existing`), with a
  hint that a genuinely different character needs a distinct name. Prompts
  and the wizard system message now tell the model to reuse exact existing
  titles and ask the user for a different name when a new character collides.
- Tests added for command card creation, auto-draft skipping, card/lorebook
  duplicate handling, full-description replacement, finish dedupe and import
  replacement.

## [0.4.47] — 2026-12-20

### Added

- **Second localization wave** — six more languages: Ukrainian (uk), Turkish
  (tr), Simplified Chinese (zh-Hans), Japanese (ja), Korean (ko) and
  Indonesian (id). Total: 14 fully supported locales. Each has a complete UI
  dictionary (`web/js/locales/<code>.js`, 533 keys) and a model-facing prompt
  pack (`server/locales/<code>.json`, 66 keys) covering story/roleplay rules,
  language directives/contracts, few-shot exemplars, hints, actors,
  director, wizard, proofreading, summaries and export labels.
- **Language aliases and speech codes** — aliases such as zh / zh-CN →
  zh-Hans, uk-UA → uk, ja-JP → ja; speech/dictation use uk-UA, tr-TR, zh-CN,
  ja-JP, ko-KR, id-ID.
- **CJK-safe language hygiene** — `language_check` now understands script
  profiles per locale: CJK/kana/Hangul native scripts are preserved for
  zh-Hans/ja/ko, other Cyrillic-native locales behave consistently, and only
  suspicious/foreign scripts are reported or removed as appropriate.
- Tests: all locales included in UI key/placeholder parity, server prompt
  pack parity, speech mapping and CJK/Ukrainian language-hygiene checks.

## [0.4.46] — 2026-12-20

### Added

- **Core eight-language localization** — English (canonical source) and additional locales,
  Spanish, Brazilian Portuguese, German, French, Italian and Polish. New
  locale modules live in `web/js/locales/<code>.js` (one dictionary per
  language, 533 UI keys with placeholder parity); `i18n.js` loads them all,
  normalizes aliases (pt/pt_br → pt-BR, es-MX → es, …) and falls back to
  English. Settings → Language / Story language expose all eight codes.
- **Server prompt packs** — `server/locale_pack.py` + `server/locales/*.json`
  provide localized story/roleplay style rules, language directives/contracts,
  few-shot exemplars, hints, scene rules, rewrite/continue/check prompts,
  actor/director prompts, wizard system/fallback questions, mock replies,
  summary/recap prompts and export labels for the six new languages (with
  English fallback for missing keys). `story_lang` accepts all eight codes;
  speech/dictation/export follow the selected locale; utility prompts carry an
  explicit target-language line.
- Tests/audit: i18n parity/placeholder checks across all eight dictionaries,
  server pack structure/placeholder checks, locale wiring and speech mapping.

## [0.4.45] — 2026-12-20

### Changed

- **Unified message style in Story and Wizard** — story chat now uses the same
  full-width bubble column and in-bubble overlay toolbar as roleplay (no
  avatars, no separate book-page pair frame; name line above each bubble,
  time/editor attribution inside the disappearing toolbar). Wizard free chat
  uses the same `msg-row` bubble + overlay toolbar with time inside and
  tap-to-toggle on touch; it also has no avatars. Desktop reveals the toolbar
  on hover/focus, touch on tap, and both keep the 20%-smaller controls.
- **World & Characters cards use the same overlay action toolbar** — lorebook
  entry cards and character cards now have compact icon-only Edit/Export/Delete
  buttons in the same `.msg-tools` overlay pinned bottom-right inside the card
  (hover/focus on desktop, tap on touch via the shared touch-reveal helper);
  the old text action row below the card is gone.
- **Story avatars removed** (as requested: only roleplay keeps avatars; wizard
  and story have none).
- Tests/audit: updated static wiring and browser checks for story/wizard
  bubbles + overlay controls + time info without avatars, card overlay
  actions, and existing roleplay/touch behavior.

## [0.4.44] — 2026-12-20

### Added

- **Roleplay director descriptions** — a new separate `director` segment in
  roleplay replies: short atmospheric beats about the place, background,
  visible details or small events, never speaking/acting for the hero or
  characters. It appears randomly (~30% by default) with a one-turn cooldown
  and a forced beat after four turns without descriptions; the next beat is
  chosen before or after the character rows by RNG. The random focus
  (sensory place, off-screen sound, background movement, object detail,
  visible reaction, small obstacle, passing time, world life) and a ban on
  repeating recent director texts keep the descriptions fresh; sampling is
  warmed (`director_cfg`).
- **Settings → Scene descriptions (roleplay)** — off / rare (15%) / sometimes
  (30%, default) / often (45%), persisted as `director_freq` (validated and
  backed up). The director beat is dropped when all actors stay silent and
  the narrator/GM fallback produces the description, so narration is never
  duplicated; mock mode skips director calls so tests stay deterministic.
- **Own director field in the UI** — segmented roleplay messages render the
  director beat as its own full-width block with a small “Director”
  label, italic muted prose and an accent left border, without a character
  avatar or speaker metadata; message tools stay on the last segment.
- Tests: trigger chance/cooldown/force, director prompt/hint/clean/sampling,
  segment ordering and silent-actor fallback, config validation/backup,
  static UI/settings wiring.

## [0.4.43] — 2026-12-20

### Changed

- **View titles hide when the action frame does not fit** — on any view
  (chat/story, roleplay, World, Wizard, Settings) and in any theme/mode, the
  `view-head` title now disappears completely instead of squeezing, clipping
  or wrapping the right-hand action frame when title + actions do not fit on
  one row. The fit is recalculated on resize, view switch, language/state
  changes and toggled buttons (`syncViewHeadTitles` in `main.js`); when there
  is enough room again the title returns.
- Tests: static wiring check for the title-fit logic and CSS.

## [0.4.42] — 2026-12-20

### Changed

- **Enter key icon in composer hints** — the word `Enter` in all chat and
  wizard placeholder hints (both languages, including the static HTML
  defaults) is replaced with the plain-text return symbol `↵`, inheriting the
  placeholder font/style: `↵ — send, Ctrl+↵ — queue, Shift+↵ — new line`.
- Tests: static check that every composer placeholder uses the symbol and no
  `Enter —` hint remains.

## [0.4.41] — 2026-12-20

### Changed

- **Slower arrow-key scrolling** — Up/Down in chat/lorebook/wizard/settings
  now scrolls at half the previous step (`Math.max(40, 0.4 × viewport)`
  instead of `80 / 0.8`).
- **Name font across the interface** — the base UI font now uses `--font-name`
  (the same Trebuchet/Segoe/Noto stack as message names), so view titles like
  "Roleplay"/"Settings", section headings and labels match the names; story
  prose (`.md`) stays Georgia/serif.
- **Mobile sidebar handle overlays menu text again** — removed the extra left
  rail so the navigation buttons are completely untouched; the handle keeps
  its shared fixed edge position and 35px touch size.
- **Lighter top chat edge** — the floating chat header no longer paints the
  opaque-to-transparent fade band; like the bottom composer dock, messages
  scroll behind it with only the shared 16px edge mask, plus a subtle text
  halo behind the title for readability.
- **Wizard moves lorebook characters into full cards and edits cards on
  request** — free-chat commands like "make a card for Anna from this
  lorebook entry" / "move … into a card" draft a complete SillyTavern V2 card
  from the entry + world context, add it to the story and remove the plain
  entry. Requests to change any active character card ("change Boris's card:
  …", "fill in the card …") call the model to update card fields
  without losing untouched data. The “Character card” picker also includes
  matching lorebook entry content; new toasts report created/edited cards.
- **Wizard updates the lorebook autonomously** — the fact extractor now
  receives the current lorebook entries and may rewrite existing characters,
  places, rules or plot entries when the dialogue changes facts or advances
  the story (not only append new entries); it also explicitly knows it can
  create/edit character cards on request.
- Tests: keyboard delta static check; card conversion, card editing, LLM card
  edit prompt/parse, lorebook-entry draft and autonomous lorebook-update
  tests; updated audits for transparent header/name-font titles and untouched
  mobile nav.

## [0.4.40] — 2026-12-20

### Changed

- **Mobile sidebar handle matches in both states** — the expand/collapse
  handle is fixed at the same left-edge, vertically-centred spot whether the
  drawer is open or closed (only the chevron flips). The icon is explicitly
  centred in its frame (`inline-flex`), the touch size is 35px (20% below the
  44px baseline), and the mobile sidebar reserves a narrow left rail so the
  handle never covers the Settings/navigation row.
- **Spelling check gets an auto mode** — the `Aa` message-toolbar button now
  opens a compact touch-friendly menu: "Check this message" or "Auto mode:
  on/off". Auto mode persists in config (`auto_lang_check`), can also be
  toggled in Settings → Interface, and runs the proofreader on every new chat
  reply (including actor segments) before saving; a failure never breaks the
  generation. Corrections stay undoable from the message tools/badge.
- **Scroll-to-bottom is an auto-scroll control and never covers the composer**
  — the floating arrow's offset tracks the live composer-dock height
  (`--chat-dock-h`), so it always sits above the input with a gap in every
  layout (including a tall multi-line textarea and the queue). Scrolling up
  pauses following; clicking the arrow jumps to the bottom and resumes
  following growing replies.
- **Continue scene varies its output** — the roleplay scene continuation now
  picks a random fresh speaker (preferring characters who did not speak in the
  last turns), injects a random continuation direction, explicitly asks not to
  repeat earlier wording/hooks, and warms sampling (higher temperature jitter,
  presence/frequency penalty) for that beat.
- Tests/audit: backend tests for auto proofreading, config toggle, failure
  fallback, segmented corrections, speaker rotation, random hints and warming;
  static wiring checks; browser checks for the mobile handle geometry/35px
  touch target/centering/nav clearance, scroll-button clearance and
  auto-scroll jump, and the touch spelling menu toggling auto mode.

## [0.4.39] — 2026-12-20

### Changed

- **Centered names with a dedicated name font** — names under roleplay avatars
  (hero, user, every speaker) are centered with the avatar, use a subtle
  `--font-name` (Trebuchet/Segoe/Noto Sans) instead of the story serif, wrap
  on spaces, and shrink a very long single-word name until it fits the avatar
  width (`fitSideNames`). Story lines, message meta, cast bubbles and character
  card titles share the name font.
- **Black & white palette is the default** — `mono` is now the default palette
  for new/unset stories and the first card in Settings → Palette.
- **Translucent sidebar handle** — the collapsed/collapse toggle uses a 68%
  background plus `backdrop-filter: blur(6px)` so it no longer blocks reading
  the text underneath.
- **Narrower composer with a deeper bottom inset** — composer and queue are
  780px wide (messages stay 820px) and the bottom dock padding grew from 10px
  to 22px. The transcript reserves `--chat-composer-space` /
  `--wiz-composer-space` measured from the live dock, and textarea autosizing
  runs on startup, resize, visual viewport changes and every chat render.
- **Mobile placeholder no longer clipped** — both the main chat and wizard
  chat size the empty textarea immediately so the full placeholder/description
  is visible before typing, and it grows back to the full height when cleared.
- Tests/audit: static checks for the new tokens/wiring and browser checks for
  name centering/font/wrapping/shrinking, mono default, translucent toggle,
  composer geometry and mobile placeholder behavior in both chats.

## [0.4.38] — 2026-12-20

### Changed

- **Sidebar handle closer to the edge + mobile placement** — the collapse /
  expand arrow moved from `left: 12px` to `4px` inside the sidebar (15px
  from the viewport edge in both open and collapsed modes). On mobile the
  closed drawer handle is fixed at the left edge, vertically centred; when
  the drawer opens over it, the handle moves into the sidebar flow directly
  below the navigation buttons with a small indent.
- **Streaming/floating top header** — the chat header with action buttons is
  now absolutely positioned over the transcript (gradient fade at the top);
  messages scroll behind it like behind the bottom composer. Its height is
  tracked with `ResizeObserver` (`--chat-head-space`), so the first message
  starts below it and pinned turns account for it.
- **Thicker auto-scroll arrow with a tail** — the scroll-to-bottom button now
  uses a bold round-cap SVG arrow (shaft + head, stroke 2.4) matching the
  sidebar chevron language instead of the text glyph.
- **Simpler voice-input icon** — microphone emoji replaced by a minimalist
  4-bar waveform SVG in chat and wizard composers.
- **Send/Stop share one slot** — both buttons occupy the same grid cell in
  `.send-slot`; the busy state hides Send and shows Stop in its place (never
  side by side). Added the same Stop button and `/api/stop` handling to the
  wizard chat, including `stopped` response handling.
- Tests/audit: new browser checks for edge/mobile sidebar toggle, floating
  header geometry, thick arrow SVG, waveform icons, shared send/stop slot at
  rest and while a stream is intercepted, and mobile drawer handle behavior.

## [0.4.37] — 2026-12-20

### Fixed

- **Equal top/side insets for avatars** — roleplay bubbles now use one
  `--msg-inset: 12px` padding on every side; the avatar rail is aligned to
  `flex-start` (characters) / `flex-end` (user) instead of centering the avatar
  inside the wider label column, so the distance from the bubble top and from
  the side is identical (12px + border) for every avatar, single or multi-hero.
- **Sidebar model chip spacing** — bottom sidebar padding is 12px (same as the
  side padding, previously 5px) and `.model-chip` uses uniform 8px padding
  (previously 8px × 12px), so the model button sits evenly from the sidebar
  side and bottom.
- Documented the symmetry rule in `DESIGN.md`; UI audit now asserts equal
  hero/user top-vs-side insets and the model chip inset.
- Release: `0.4.37`.

## [0.4.36] — 2026-12-20

### Changed

- **Aligned full-column bubbles with floated avatar rails** — in roleplay
  every user and assistant bubble now spans the same chat column (identical
  left/right edges on one visually straight line). The avatar rail (avatar +
  name, or several labelled heroes) floats inside the bubble on the left for
  characters / right for the user: short text sits beside the avatar, while
  long replies wrap around and frame the avatar. Split/segmented replies use
  the same full-width bubble per segment.
- **Chat control buttons 20% smaller everywhere** — message toolbar buttons,
  variant switcher and Continue button are scaled down to 80% in story,
  roleplay and wizard chats: toolbar font 13 → 10.5px, padding 3×10 → 2×8px,
  overlay padding 4 → 3px, info text 11 → 9px; variant/continue desktop
  targets 30 → 24px; touch targets 44 → 35px.
- Tests/audit: bubble edge alignment across all roleplay messages, floating
  avatar rails left/right inside bubbles, long edited reply wrapping around
  two hero avatars, time/edit info + 10.5px toolbar font, touch 35px targets
  and 320px no-overflow.

## [0.4.35] — 2026-12-20

### Changed

- **Soft top/bottom edges on all scrollable pages** — `.messages` and
  `.view-scroll` share one CSS mask (`mask-image: linear-gradient(...)`) so
  scrolled content fades smoothly under the top/bottom edge instead of being
  cut by a hard line.
- **Time + last-editor info live in the disappearing message toolbar** —
  the separate below-message `.msg-time` row is gone. Roleplay toolbars now
  show the message time and, when the text was changed, who changed it last
  (`edited: <persona>` / `edited: AI`, or `fixed: AI` for language cleanup)
  inside the same bottom-right overlay strip as the action buttons. The API
  records `edited_by` (`user`/`model`) and `edited_name` (persona name for
  manual edits) on history edit, edit-last and rewrite.
- **Full-size labelled hero avatars** — multi-character legacy replies no
  longer render a tiny unnamed avatar stack with one “GM” label. Every hero
  avatar is the same stepped size as the user's avatar (84/64/52px) with its
  own name underneath; message time/edit attribution moved to the toolbar.
- Tests: API attribution fields, multi-hero full-size avatar labels/geometry,
  toolbar time+edit info, user toolbar time, touch in-bubble toolbar, and
  static checks for the shared scroll mask.

## [0.4.34] — 2026-12-19

### Changed

- **Message controls now overlay text inside the bubble** — in roleplay the
  toolbar is absolutely pinned to the bubble’s bottom-right corner (semi-
  transparent blurred strip) instead of sitting below the message; variants
  and the continue row remain message-level extras below. On fine-pointer
  desktops the toolbar is invisible/non-clickable until the message is hovered
  or focused, and it takes no separate layout row.
- **Touch message actions: tap-to-toggle, no trigger button** — removed the
  “⋯” trigger and bottom action sheet from touch mode. A single tap anywhere
  on a roleplay message opens the same icon toolbar inside the bubble at the
  bottom-right (overlapping the text); the next tap on the message (or a tap
  elsewhere) hides it. Toolbar buttons are 44px touch targets and stop taps
  from toggling the panel.
- **Avatar corners match messages** — roleplay avatars are now 16px-rounded
  squares (same radius as bubbles) instead of circles; the lightbox frame
  matches; stacked mini-avatars use a smaller matching corner radius.
- **Message time moved below the message** — time sits at the left edge just
  under the bubble (4px indent), including segmented replies; it stays hidden
  and collapsed until the message is hovered/focused on desktop and is never
  shown on pure touch screens.
- Tests/audit: in-bubble bottom-right overlay geometry, desktop hover-only
  controls, hover-only time position, rounded avatar radius equality, touch
  no-trigger + tap-open/second-tap-close, 44px buttons and 320px no-overflow.

## [0.4.33] — 2026-12-19

### Added

- **Roleplay avatar rail** — character avatars sit on the left and the user's
  avatar on the right, attached to the top edge of the message bubble instead
  of sitting above it. The speaker's name is below the avatar and the message
  time/badges below the name; segmented replies get the same rail per speaker.
  This replaces the old meta line above roleplay bubbles (story mode keeps
  its compact book layout).
- **Larger, clickable avatars + lightbox** — avatars are now 3 stepped sizes
  by viewport width: 84px desktop, 64px ≤1023px, 52px ≤600px (side rail
  92/72/58px). Clicking/tapping any roleplay avatar opens an enlarged
  lightbox (image or big initials fallback, name caption, Escape/backdrop/
  close button, focus trap and focus return to the avatar button).
- **Desktop controls are removed until hover/focus** — on fine-pointer
  devices the message toolbar collapses to zero height, is non-clickable and
  invisible until the message is hovered or keyboard-focused; touch devices
  still use the 44px “⋯” bottom action sheet. Message controls for segmented
  replies remain in the shared footer below all speakers.
- Tests/audit: roleplay avatar layout geometry (top alignment, name/time
  order, left/right sides), three responsive sizes (84 → 64 → 52px), avatar
  lightbox open/Escape/focus, desktop hover-only toolbar with zero hidden
  height, and all touch checks.

## [0.4.32] — 2026-12-19

### Fixed

- **Segmented replies: message-level controls moved to a shared footer** —
  for roleplay turns with multiple speaker segments the desktop toolbar,
  touch “⋯” trigger, variant switcher and truncation/continue row used to be
  rendered inside the LAST speaker’s bubble/meta, making it look like only
  that character had edit/delete controls (and mixing turn-level controls into
  one character's bubble). They now live in a dedicated `.msg-footer` below
  all speaker rows: each speaker row is clean and uniform, while the shared
  footer clearly belongs to the whole assistant turn.
- Audit/static tests assert the segmented message has exactly one shared
  footer with controls and none inside `.segment-row`.

## [0.4.31] — 2026-12-19

### Added

- **Touch message actions (mobile bottom sheet)** — chat messages on touch
  screens now show a compact 44px “⋯” trigger in the message meta instead of
  the multi-button hover toolbar. Tapping it opens a labelled bottom action
  sheet (Edit, Copy, Check spelling, Read aloud, Regenerate, Rewrite, Delete)
  with large 48px rows, a separated destructive action, Cancel, safe-area
  padding, scrollable max-height and focus trap/return; Escape/backdrop close
  it. Speech state works from the sheet, and the busy lock disables the
  trigger while a generation runs.
- **Touch/hybrid detection and styling** — the sheet/trigger activates for
  `(hover: none)`, `(pointer: coarse)` and `(any-pointer: coarse)` (hybrid
  touch laptops/tablets); hover transforms are scoped to
  `(hover: hover) and (pointer: fine)`, controls get `touch-action:
  manipulation` and pressed states, and the toolbar wraps instead of
  overflowing. The language-check note remains visible in the bubble on
  touch. Wizard message tools stay on their own visible row.
- Tests: static wiring checks and browser audit with a real touch/mobile
  Playwright context (390×844 + 320px): 44px trigger, hidden toolbar, no
  overflow, labelled sheet, focus trap/Escape return, edit action, axe clean.

## [0.4.30] — 2026-12-19

### Fixed

- **Gemma 4 thinking switch** — Gemma 4 models (including Unsloth
  `gemma-4-12b` GGUF ids) are now detected as hybrid-thinking models, so
  the "Thinking: off" setting sends `chat_template_kwargs:
  {"enable_thinking": false}`. Without it the model spent its whole token
  budget on `reasoning_content`, leaving `/api/chat` replies and actor calls
  empty or truncated. Added detection/payload tests.

## [0.4.29] — 2026-12-19

### Added

- **Structured story memory (Part 4 of the scene/actors plan)** — per-profile
  `memory.json` with `scenes`, compacted `chapters`, per-character state
  (`location`, `mood`, `goals`, `relationships`, `knows`), `threads`,
  `last_scene` and `source_msg_ids` for every auto-extracted fact. The
  chronicler runs once per 8 new messages (or on a scene location/cast
  boundary after at least 4 new messages), makes one cheap JSON call with a
  compacted transcript, folds older scenes into chapters (`MAX_SCENES=30`,
  `CHAPTER_MERGE=10`, `MAX_CHAPTERS=12`), and falls back to a plain-text
  scene summary when the model returns broken JSON. Memory errors never
  break chat.
- **Auto facts in the lorebook** — durable facts from the chronicler go to
  the lorebook tagged `auto`; matching manual entries are never overwritten,
  repeated titles update the existing auto entry instead of duplicating it,
  and `source_msg_ids` records the source messages for each fact.
- **Witness-only character state + private knowledge** — chronicler character
  updates apply only to characters present in the summarised messages;
  `knows` stays in that character's own state, while public/narrator context
  and other actors' prompts never receive it. Actor prompts now include the
  character's own bounded memory (`actor_memory_text`), and the system prompt
  gets a bounded public memory block (recent scenes, relevant scenes/chapters,
  present-character state, open threads).
- **Memory hierarchy & retrieval** — raw messages → scenes → chapters →
  recap. Scene and chapter summaries are indexed in `memory_index.json`
  alongside raw messages (shared embeddings/BM25 cache) and searched via
  `semantic.retrieve_scene_chunks` / chronicle relevance retrieval, so facts
  folded into older chapters remain recallable. Context budgets are enforced
  (2200 chars public, 2400 per actor, 10000 transcript).
- **Memory inspector/editor UI** — a **Memory** button in the World header
  opens the structured memory JSON with summary counts; Save validates and
  persists edits, **Clear memory** resets it (lorebook entries stay).
  Endpoints: `GET /api/memory`, `POST /api/memory`, `POST /api/memory/clear`;
  `/api/state` includes `memory`; clearing history / commit-with-clear also
  clears structured memory. `memory.json` is included in backups (with
  character-id remapping) and old archives/profiles migrate to defaults.
- **Offline eval stand** — `python3 scripts/eval_memory.py` runs a
  deterministic 280-message (configurable 200–500) scenario with a scripted
  chronicler and checks recall, contradiction dedupe, manual lore protection,
  witness-only updates, secret isolation, context budgets, latency and call
  counts, printing JSON with `--json`.
- Tests: `tests/test_chronicle.py` (storage, normalization/migration,
  prompts/fallback, chronicler threshold/scene boundary/errors, lorebook
  dedupe/manual protection, compaction, context privacy/budgets, semantic
  scene indexing, API, backup roundtrip, eval stand) and Part 4 wiring;
  browser audit covers the memory inspector, save and clear actions.

## [0.4.28] — 2026-12-19

### Added

- **Segmented roleplay replies (Part 3 of scene/actors plan)** — assistant
  turns with `segments` render one row per speaker/narration: each speaker
  gets its own avatar, name, meta time and bubble; narration uses the GM die
  avatar and a muted bubble; message tools/variants/continue sit on the last
  segment. Old messages and older variants still fall back to plain markdown;
  editing/proofreading/continuing clears stale segments on the server.
- **Scene panel improvements** — in roleplay the character chip shows the
  current scene cast (`No one in the scene` when empty), its tooltip includes
  the scene location when set, and the picker now edits both the present cast
  (story roster, up to 8) and the **Scene location** field. Location is
  persisted through `POST /api/scene` and shown in the chip tooltip.
- **Explicit “Continue scene” button** in the roleplay header (visible when
  the last message is an assistant reply, disabled while busy). It runs the
  new `scene_next` operation / `/api/scene/next` for exactly one extra actor
  beat (or narrator beat if nobody speaks) — no background loops. Added
  `continue_scene` hints to actor/narrator prompts and a `stage` SSE event
  ("Vika replies…", "The Master describes the scene…") shown in the streaming
  bubble/status, with `meta.scene` plan details; `api.js` dispatches `stage`.
- Tests: actor tests for `scene_next`, stage frames and clearing segments on
  edit; static wiring checks; browser audit coverage for the roleplay scene
  panel (cast + location + roster), segmented replies with avatars, the
  Continue scene button and its extra beat.

## [0.4.27] — 2026-12-19

### Added

- **Actor subagents + narrator fallback (Part 2 of scene/actors plan)** —
  in roleplay scene-director mode each selected speaker gets a separate model
  call with only its own card/character_book, public scene transcript, scene
  location/present names and a strict 1–2 line turn contract; it can answer
  exactly `SILENCE` (`PASS` / localized silent marker also accepted) to stay quiet. Actor calls
  are token-capped (260) and replies are cleaned of accidental `Name:`
  prefixes and clipped to 700 chars. Other characters' card data is never
  in an actor's prompt.
- **Narrator only when needed** — if no character was selected or every
  actor stays silent, the game master/narrator runs instead (without actor
  cards in the system prompt) and is told to describe the world's reaction
  and consequences, ending with a hook for the hero. Typical turn = 1–2
  actor calls; empty/quiet scene = 1 narrator call.
- **Segmented turn assembly** — one assistant message stores `segments`
  (`speaker` with `speaker_id`/`name`/`text`, or `narration`) and
  `speaker_ids`; content is formatted as `**Name:** text`. `character_id`/
  `character_ids` point only to characters who actually spoke; `done` SSE /
  JSON payloads include `segments`/`speaker_ids`, `meta` includes the scene
  plan, delta text reassembles the final reply, Stop cancels the whole actor
  chain and preserves partial segments, regenerate keeps variants and new
  segments, and actor/narrator calls are journaled (`scene_actor`,
  `scene_narrator`).
- Tests: `tests/test_actors.py` (silence detection, prefix/length cleanup,
  public transcript, actor isolation, silent actor, all-silent narrator
  fallback without cards, empty scene, stop partial, streaming delta
  reassembly/done payload, regenerate variants) plus full suite.

## [0.4.26] — 2026-12-19

### Added

- **Roleplay scene + deterministic director (Part 1 of scene/actors plan)** —
  new per-profile `scene.json` stores the current place and present character
  roster. On first use it is seeded from the old active cast (or all story
  cards when there is no active cast). A story character mentioned in the
  user's message — including inflected forms of names in non-English locales and
  optional card aliases — automatically enters the scene.
- The scene director picks up to 2 speakers per roleplay turn (mentioned
  characters first, then filling from present order), so the single model
  call receives only the relevant cards instead of a fixed active cast.
  Assistant replies store the selected `character_id`/`character_ids`, and
  the chat avatar stack reflects who was actually selected.
- **Scene rules prompt** for multi-character scenes: play only the listed
  cards, one short beat per reply, 2–3 short lines total, silence allowed,
  never speak for the hero, end with a hook for the player. The current scene
  is exposed in `/api/state` and editable via `POST /api/scene`; the roleplay
  character chip edits the scene roster, Settings → Advanced has a
  `scene_director` toggle (default on for roleplay), `scene.json` is carried
  in backups (ids remapped on import) and cleaned when cards leave a story /
  are deleted.
- Roadmap: `ROADMAP.md` records the full scene/actors/memory plan; baseline
  before these changes is tagged `v0.4.25` (`8e0de23`). Tests:
  `tests/test_scene.py` (initialization, scene validation, mention
  detection with endings, director selection/limits, roleplay prompt and
  metadata, fallback when director is off, config/state, backup) plus static
  wiring checks.

## [0.4.25] — 2026-12-18

### Changed

- **Avatar lives in the character editor** — the New/Edit character modal
  now shows the character's avatar at the top (existing image or initials
  fallback). Clicking/tapping the avatar field opens the image picker and
  the pan/zoom crop editor to set or change it; a **Remove avatar** button
  appears next to it when a portrait exists. Changes are staged in the
  editor and applied only on Save (Cancel discards them), for both new
  cards (avatar uploads right after creation) and existing cards.
- **Card actions simplified** — the separate “Avatar / Change avatar” and
  “Remove avatar” buttons were removed from character cards in World; the
  card now has only Edit, Export and Delete. The same editor avatar flow is
  available in the Wizard's drafted-card editor too.
- Tests: static wiring checks and browser audit coverage for the avatar
  field in Edit (pick → crop → preview → remove → pick → Save), immediate
  World card update, and removing the avatar on save.

## [0.4.24] — 2026-12-18

### Fixed

- **New avatar no longer waits for a page reload** — the World view's render
  signature now includes each card's avatar flag and version, so uploading
  or removing a character portrait repaints the card immediately. Avatar
  version tokens also include ctime and inode, so replacing a file with the
  same byte size in the same clock tick still busts the cache. Persona and
  chat-message avatars refresh immediately as well.

### Added

- **Interactive avatar crop editor** — after choosing an image for a
  character or the user persona, a modal opens with a square preview:
  drag the picture (mouse or touch) to pan, zoom 1×–4× with the mouse wheel
  or slider, reset, and use arrow keys / `+` / `-` when the stage is
  focused. Apply encodes the chosen region to the same compact 256×256 PNG
  before upload; Cancel/backdrop/Escape discards it. Both character and
  persona uploads use the same editor, with localized RU/EN labels/hints.
- Crop math is pure and unit-tested (`avatarCropRect`, `clampAvatarPan`);
  browser audit covers slider/wheel/drag changes, applying the crop, the
  persona preview updating without reload, and a World character card
  showing its new portrait immediately.

## [0.4.23] — 2026-12-18

### Added

- **Import button in the character editor** — the New character / Edit
  character modal now has an **Import character** button beside Cancel and
  Save. It accepts a JSON character card (V2 or legacy V1) or a PNG card
  with a `chara` chunk, fills every editor field from the file (name, tags,
  description, personality, scenario, first message, examples, notes,
  system prompt, creator, version) and leaves the form open so the user can
  tweak anything before saving. Import errors show a localized toast.
- **Preview/parse API** — `POST /api/characters/parse` normalizes a JSON or
  PNG card into canonical V2 shape without saving it; the card's hidden
  data (`character_book`, alternate greetings, wrapper extensions) is kept
  and merged with the edited fields on Create/Save, so imported lore is not
  lost. The route is covered by the large-body allowlist for PNG cards.
- Form modals support optional `extraActions` (rendered next to Cancel /
  Save) and every field gets `data-field` for programmatic filling; action
  row wraps on narrow screens.
- Tests: parse JSON/PNG/reject-bad-file API tests, static wiring checks, and
  browser audit for the import button in Edit plus the full New character
  flow (import JSON → edit name → save → hidden `character_book` survives).

## [0.4.22] — 2026-12-18

### Changed

- **One global type-to-focus rule for the whole app** — typing a printable
  character when no text field is focused now inserts it into the best
  visible text input/textarea/search/password field across every tab,
  panel, sidebar widget and modal. Per-view keyboard listeners were removed
  from Chat, World and Wizard; the single listener lives in
  `web/js/typefocus.js`.
- **Priority and visibility** — fields can declare `data-type-focus`
  priority (higher wins; chat composer, World search and active Wizard
  input are marked `100`) and ties resolve by DOM order. Only fields visible
  in the viewport and not clipped by scroll containers or closed
  `<details>` sections are considered, so scrolled Settings pages pick the
  field the user actually sees. Behind an open modal the topmost modal is
  the scope; the lock screen keeps its own password field. Non-text
  controls (checkbox, range, file, number, select) never steal typing, and
  focused text/number/select fields keep their native key behavior.
- Focused field receives the character at the caret (or appends when it was
  not focused), fires a normal `input` event so autosize/filter/autosave
  listeners react, and respects `maxlength`.
- Tests: `web/js/tests/typefocus.test.mjs`, updated static checks, and
  browser audit coverage for Chat priority (composer beats a lower-priority
  filter field), Settings, scrolled viewport selection, World and both
  Wizard tabs.

## [0.4.21] — 2026-12-18

### Changed

- **Story selector replaced with a themed custom picker** — the native
  `<select>` dropdown no longer shows OS-colored options. The sidebar now
  has a project-styled trigger button (convex button face, palette tokens,
  mode icon, ellipsis and rotating chevron) and a floating `listbox` menu of
  story buttons: active row in the palette accent, muted hover/focus rows,
  readable check mark, soft shadow and scroll for long story lists. Colors
  come only from theme variables, so every palette follows both day and
  night modes automatically.
- **Keyboard and accessibility** — the picker exposes `aria-haspopup`,
  `aria-expanded`, `role="option"`, `aria-selected` and a localized listbox
  name; ArrowUp/Down, Home/End, Escape and Tab work as expected, toggle via
  click, outside-click closes it, and it locks while a generation is running.
- Tests: static check in `tests/test_tooling.py` and browser audit coverage
  for light/dark styling, Escape focus return, axe and live story switching.

## [0.4.20] — 2026-12-18

### Added

- **Hover actions in the character picker** — cards in the World →
  “Characters” picker now reveal compact edit / duplicate / export / delete
  buttons on hover (and keyboard focus; always visible on touch devices).
  Edit opens the nested card editor and returns to the refreshed picker;
  duplicate copies the card with its portrait in the library (`Name (copy)`);
  export downloads the JSON card; delete confirms and removes the card from
  the library and every story binding, cleaning active-character references
  across profiles.
- **New library endpoints** — `POST /api/characters/duplicate` and
  `POST /api/characters/library/delete`; the existing remove-from-story
  route stays untouched so removing a character from one story still keeps
  the library card.
- **Stacked modals** — Escape, Tab trapping and focus restoration now apply
  only to the topmost modal, so the nested editor and delete confirmation
  inside the picker close without dismissing the picker underneath.
- The World header button is now labelled **Characters** (was
  singular).
- Tests: duplicate/delete API + cross-profile cleanup, static frontend check,
  and browser audit coverage for hover reveal, nested Escape, duplicate and
  confirmed delete.

### Fixed

- The mutation-guard busy-generation test mock now honours the cancellation
  token like the real LLM client, removing a 10-second timeout race under
  coverage.

## [0.4.19] — 2026-12-18

### Fixed

- **“Update lorebook” button stays locked while the model is working** —
  the chat header button immediately becomes disabled with a pressed/busy
  look and `aria-busy="true"` until `/api/lorebook/update_from_chat` returns;
  repeated clicks during the wait do nothing and cannot start a second
  request. The busy state survives chat re-renders triggered by other state
  updates and clears on success or error.
- Tests: browser audit coverage for the busy state + duplicate-click guard,
  and a static frontend regression check in `tests/test_tooling.py`.

## [0.4.18] — 2026-12-18

### Added

- **Character avatars** — upload, replace or remove a portrait for any
  character card right from the World view (the old plain card shows
  initials/emoji as a fallback). Images are center-cropped to a square and
  re-encoded to a compact 256×256 PNG in the browser before upload; the
  server validates the PNG signature and size, stores the file atomically
  next to the card and bumps a version token for cache-busting. Removing a
  card removes its portrait too.
- **Per-story user persona** — Settings now has a “Your persona” card with a
  display name and an avatar, stored with the active story/profile
  (`profiles/<id>/persona.png`). The name is shown next to your messages and
  included in the roleplay/story system prompt so the model addresses your
  character correctly.
- **Avatars beside messages** — roleplay bubbles show a round avatar for
  both the player persona and the active character(s), with a compact stack
  for group scenes and a GM die fallback when no card is active. Story mode
  keeps its book look: a small avatar appears in the collapsed user line and
  next to the assistant meta. Assistant replies remember the active
  `character_id`/`character_ids`, so switching characters later does not
  change old messages.
- **Backups** — persona names and persona avatars now travel inside the
  backup archive (`profiles/<id>/persona.png`, `persona_name` per profile),
  alongside character portraits; export/import round-trips are covered by
  tests. Avatars are rejected unless they are valid PNG payloads within the
  size limit, and all upload routes get the larger body allowance.
- Tests: `tests/test_avatars.py`, avatar unit tests
  (`web/js/tests/avatars.test.mjs`), backup/persona round-trip, and browser
  audit coverage for persona upload and message avatars.

## [0.4.17] — 2026-12-18

### Added

- **Browser spellcheck in writing fields** — chat composer, wizard chat and
  questionnaire, system prompt and dynamic modal textareas use the browser/OS
  spellchecker (`spellcheck="true"`); the field `lang` follows the story
  language. Zero weight, works offline.
- **Strict language-purity contract** in story/roleplay prompts and wizard
  system prompts (plus a stronger last-message note): no foreign-script
  glyphs or filler words; foreign words only for proper names/terms.
- **Automatic language hygiene for model replies** (`server/language_check.py`):
  unambiguous foreign-script insertions (CJK, Hangul, Arabic, etc.) are
  removed before saving, while code spans/URLs and character names/lorebook
  terms are protected. The original is kept, the message gets a “Corrected”
  badge, an Undo button and an undo toast. Suspicious words in the locale's other
  common script are never removed silently — they get a dotted underline with an explanation tooltip.
- **Per-message “Check spelling and foreign insertions” button** — the
  configured local model proofreads one message (user or model) and updates
  it in place without truncating the following messages; the message shows
  “Checking…”, the composer locks, Stop can cancel the request, and the
  correction can be undone. Applied to both user and assistant messages.
- Tests: `tests/test_language_check.py`, `web/js/tests/langcheck.test.mjs`,
  browser E2E coverage of auto-clean → check → undo.

## [0.4.16] — 2026-12-18

### Fixed

- **Settings scroll to the very edge of the window** — the Settings title now
  lives inside the page's scroll container, so the scroll area spans the full
  viewport height. Cards are no longer clipped below a fixed 54px header strip;
  they travel up to the screen edge, and the bottom padding is reduced to a
  normal gutter instead of the composer's 90px reserve. Mobile safe-area
  paddings preserved.

## [0.4.15] — 2026-12-18

### Fixed

- **Stopping a reply no longer removes your message** — pressing Stop in chat
  now keeps the user's message committed in history even when no token had
  arrived yet, and keeps any partial reply as before (ChatGPT / OpenCode /
  SillyTavern behavior). Regenerate/rewrite stops still restore the old reply.
- **Stop is immediate even while the model is silent** — streaming requests
  are cancellable during connect/header wait, body read and between SSE lines;
  cancellation shuts the socket down non-blockingly instead of waiting for the
  next model chunk. A reasoning model thinking for minutes no longer holds the
  generation lock until the first token.
- **No more stop/edit/resend race** — the chat UI now keeps the SSE stream
  open and waits for the server's `stopped` frame (retrying `/api/stop` if it
  arrived before the token registered, with a 5 s fallback), then refreshes
  the settled history. This prevents the stale refresh and old rollback from
  making an edited/resend message disappear. A "Stopping…" status is shown.
- Tests cover stop during header wait, silent SSE headers, mid-stream stop,
  non-stream stop, keeping the user message and immediate edit + resend.

## [0.4.13] — 2026-12-18

### Fixed

- **Automatic day/night theme now follows the OS on Linux desktops** —
  OpenCode reads the XDG portal `org.freedesktop.appearance color-scheme`
  over D-Bus; we added the same server-side probe
  (`server/system_theme.py`, stdlib only) with fallbacks to
  `org.x.apps.portal` / `org.gnome.desktop.interface` `color-scheme` and
  GTK theme names (`gsettings`, `GTK_THEME`). The new `/api/system-theme`
  route feeds the `auto` theme; the browser's `prefers-color-scheme` stays as
  the cross-platform fallback. This fixes Cinnamon/Mint, where Chrome's
  media query stayed light while the OS was dark.
- Theme sync runs on boot, on focus/visibility and every 3 seconds; explicit
  Dark/Light choices still override the system. Tests cover portal values,
  gsettings/GTK fallbacks, caching and the browser probe transition.

## [0.4.12] — 2026-12-18

### Added

- **Multi-select existing characters in World** — the Character button opens a
  searchable multi-select picker; several library cards can be selected and
  copied into the story in one go. The exclusive “New character” card stays
  available. The modal is capped at 86vh with internal scrolling, clamped
  descriptions, selection count and empty-selection validation.
- **Batch character API** — `POST /api/characters/add_to_story` accepts
  `ids: [...]` (the old single `id` still works); every id is validated before
  any copy is made, so a bad id never leaves a partial import.
- **Type-to-focus in World and Wizard** — typing anywhere in World fills the
  search field; in Wizard it fills the free-chat composer or the questionnaire
  textarea, depending on the active tab.
- **Settings → About** — app version, description, author, GitHub link, MIT
  licence, technology stack and local-data note. The version was removed from
  the main screen/sidebar.

### Fixed

- **No more Shift focus frame** — pointer clicks now blur buttons (keyboard
  activation keeps its `:focus-visible` ring), so clicking a sidebar/nav
  button and pressing Shift never paints an outline. Model chip and theme
  button are aligned back at the bottom of the sidebar.
- Modal card contrast/layout regressions covered by the browser audit; audit
  now also checks About/version, Shift-frame, World/Wizard type-to-focus, and
  a 24-card library picker (fit, scroll, search, multi-select, batch add).

## [0.4.11] — 2026-12-18

### Added

- **Design standards** in `DESIGN.md`: token roles, WCAG contrast thresholds,
  typography, spacing/radius rhythm, motion and verification commands.
- **Zero-dependency contrast test** (`tests/test_design.py`) covering all
  9 palettes × 2 themes, including active states and primary-button labels.
- **Browser audit** (`scripts/ui_audit.mjs`, `npm run audit:ui`): Playwright +
  axe-core on every tab in light/dark, the new-chat modal, 320px overflow and
  clean console; optional step in `scripts/ci.sh`.

### Fixed

- **Choice cards in modals were unstyled** (new chat / character picker):
  they never received the `card-opt` class, so frames looked like raw browser
  buttons and selection/multi-select state was not painted. Now they use the
  designed cards, check badges and proper multi-select.
- **Palette contrast across all 18 themes** — adjusted light/dark tokens
  (`--text2`, `--text3`, `--danger`, `--ok`, `--accent`, `--accent-strong`,
  primary-button gradients) and added `--btn-pri-text`; all text/UI pairs
  pass AA with margin.
- **Keyboard focus is visible again** — `:focus-visible` accent rings for
  buttons/cards while mouse clicks and arrow-key scrolling still leave no
  frame; message tools appear on keyboard focus; global reduced-motion rule.
- **Mobile sidebar handle no longer covers settings text** — when collapsed
  it sits in the header row beside the title and the title shifts clear.
- **Settings polish** — checkbox rows put notes on their own line, checkboxes
  follow the palette accent, slider outputs use tabular numbers, the API-key
  clear button no longer stretches full width.
- **Readability fixes** — story recap lines use `--text3` instead of low
  opacity, long words wrap in markdown, letter-spacing uses `em`, and the
  World search placeholder fits its field in EN/RU.

## [0.4.10] — 2026-12-18

### Added

- **Dev-only web lint toolchain** (never runtime, never shipped): ESLint 9
  with `eslint-plugin-no-unsanitized`, Stylelint 16 + standard config,
  html-validate, Prettier config, pinned Node 18-compatible versions in
  `package.json`; `scripts/ci.sh` runs available linters automatically.

### Fixed

- **Character library actions no longer crash** — `views/characters.js` used
  `state` without importing it (ReferenceError when adding/deleting a card).
- **Markup hygiene** — every static button has `type="button"`, duplicate
  `id` removed, settings heading order is h1→h2→h3, labels wrap one control
  each, icon-only buttons have accessible names, generic `div` no longer has
  `aria-label`, QR image markup has a valid placeholder `src`.
- **Palette picker is a real ARIA radiogroup** — `aria-checked` instead of
  invalid `aria-pressed`, plus arrow/Home/End keyboard navigation.
- **Markdown code sentinel** no longer uses a control character; removed
  unused imports; documented escape-first `innerHTML` call sites for
  `no-unsanitized`.

## [0.4.09] — 2026-12-18

### Added

- The running app version is now shown in the sidebar (`v0.4.09`), fed by
  `/api/state` (`app_version`), so it is visible without opening settings or
  the terminal.

## [0.4.08] — 2026-12-18

### Fixed

- Arrow-key scrolling / Ctrl+arrow view switching no longer leaves any focus
  frame: previously focused buttons are blurred on arrow navigation and
  button focus outlines are fully suppressed (inputs keep their focus glow).
  The PWA shell version is bumped so updated JS/CSS are delivered.

## [0.4.07] — 2026-12-18

### Fixed

- **Automatic day/night theme follows the OS again** — robust
  `prefers-color-scheme` listener (with legacy `addListener` fallback),
  periodic/focus re-check, and the settings select now reflects the actual
  stored preference after the sidebar quick toggle.
- **Keyboard navigation in every view** — ↑/↓ scroll the active view
  (chat/world/wizard/settings), Shift+↑/↓ no longer leaves a white focus
  frame, and `Ctrl/Cmd+↑/↓` cycles chat → world → wizard → settings.
- **Character picker and new-story dialog styling** — cleaner card frames,
  accent focus ring instead of browser white outline, aligned text, clear
  selected checkmark; multi-select and deselect still work.

## [0.4.6] — 2026-12-17

### Added

- **Media and company (Stage 6)** — browser read-aloud (`speechSynthesis`)
  on model replies with the optional `tts_voice` choice in Advanced settings
  → Speech; browser Web Speech dictation in the composer (localhost/HTTPS,
  inserted without sending, `Permissions-Policy: microphone=(self)`).
- PNG character-card portraits stored beside the card, shown in World and in
  the active-character chip, and carried through backups.
- Group scenes for up to 4 character cards: ensemble prompt block with an
  explicit instruction to play all voices and never speak for the user,
  `active_character`/`active_characters` in state, multi-select picker, chip
  with `A + B` names, first_mes from the first card, backup remapping.
- MCP/plugins, external image endpoints and local TTS/Whisper servers
  documented as deliberately deferred.

## [0.4.5] — 2026-12-17

### Added

- **Windows support & safe file ops (Stage 5)** — `server/osutil.py` with
  `msvcrt`/`fcntl` locking and no-throw `safe_chmod`; storage, lock and
  backups no longer fail on Windows chmod limitations.
- **Installable PWA** — manifest, stdlib-generated PNG icons, service worker
  for the static shell only (`/api/*` and SSE never cached), and one-click
  “Update” toast without automatic reload.
- **Mobile UX** — `viewport-fit=cover`, safe-area insets, `--app-height`
  tracking the visual keyboard, 16 px inputs to avoid iOS zoom, 44 px touch
  targets.
- **HTTPS links** — optional `LOREWICK_PUBLIC_URL` switches QR and LAN URL
  to a reverse-proxy HTTPS address; README explains Caddy.
- **Automatic backups** — at startup and daily into `data/backups/`, keeping
  the last 5 unencrypted copies; failures are logged only; status shown in
  Settings → Backup.
- **SillyTavern JSONL** — pure parse/export with swipe ↔ variants mapping,
  `/api/chats/import_st` creates a new story, `.jsonl` handled by World
  Import, `SillyTavern JSONL` added to the export dialog.

## [0.4.4] — 2026-12-17

### Added

- **Semantic memory (Stage 4)** — embeddings client through the existing
  OpenAI-compatible `/embeddings` endpoint with automatic embedding-model
  choice, 5 s timeout, 10-minute failure cooldown, and silent BM25 fallback.
- Derived per-profile `memory_index.json` (not in backups): ~900-char chunks,
  hashes, incremental updates, base64 float32 vectors, rebuild after damage.
- Hybrid retrieval over old messages outside the model window: BM25 (4-char
  language stems) + cosine, at most 4 fragments / 2000 characters, injected as
  a “Relevant moments” system-prompt section before the style block.
- Lifecycle: indexes are per-profile, cleared on history clear/commit-clear,
  rebuilt after edits/deletes, and old backups without an index restore and
  rebuild cleanly.

## [0.4.3] — 2026-12-17

### Added

- **Answer variants (Stage 3)** — regenerating or rewriting the last model
  reply keeps previous texts in `variants`/`variant_index`; a compact
  `‹ 1 / 2 ›` switcher under the reply flips between them. The API route
  `/api/history/variant` is guarded against edits during generation; edits
  update the selected variant and preserve the rest.
- **In-chat search** — pure `web/js/search.js` (`searchHistory`, AND words,
  case-insensitive EN/RU, snippets, limits) plus a search dialog opened by
  the 🔍 button or `Ctrl/Cmd+K`; clicking a result scrolls and flashes the
  message.
- **EPUB 3 export** — `exporter` builds a valid EPUB archive with `zipfile`
  (uncompressed `mimetype` first, OPF/nav/XHTML/CSS, escaped XML, optional
  lorebook); the existing export dialog downloads it as base64 via `Blob`.

## [0.4.2] — 2026-12-17

### Added

- **Smarter lorebook matching (Stage 2)** — keys now match recent user and
  model messages (last 8 by default, per-entry `scan_depth`) with word
  boundaries, inflected endings, phrases, and safe non-regex matching.
  Internal fields `secondary_keys`, `selective`, `insertion_order` are kept
  through edits, SillyTavern World Info import/export, and backups.
- **Context budget & ordering** — at most 16 active entries and 6000
  characters; constants come first and are never dropped; insertion order
  breaks ties; oversized entries are skipped without blocking the rest.
- **Character books share the same matching** (secondary keys, selective,
  `case_sensitive`, model messages, insertion order, limit 20).
- **SillyTavern World Info roundtrip** now preserves `keysecondary`,
  `selective`, and `order`; `disable: true` entries are skipped on import.
- One calm explanatory line in the World header (EN/RU); no new fields or
  settings in the UI.

## [0.4.1] — 2026-12-17

### Added

- **Automatic story memory (Stage 1)** — the full history is always kept;
  `max_history_msgs` now means the model window only. Earlier events are
  compressed into a per-profile `recap.json` (`server/memory.py`,
  `llm.summarize_recap`) after successful turns, injected into the system
  prompt before the style block, cleared when the old history changes, and
  included in backups (old archives without a recap restore cleanly).
- **“Earlier in the story” card** — a collapsible, read-only recap card at
  the top of the chat (EN/RU), updated from `/api/state`.
- History-depth setting copy now explains the window + recap behavior; the
  old “old messages are hidden” toast is gone.

## [0.4.0] — 2026-12-17

Post-audit P1/P2 pass: all 33 tasks from the post-audit task list landed,
plus the release-pass fixes below.

### Fixed (release pass)

- **Interface-password UI matches the server again**
  (`web/js/views/settings.js`, `web/js/i18n.js`): the settings form still
  accepted 4-character passwords and the placeholder said "min 4" while
  P1-11 made the minimum 8. The client check and both EN/RU placeholders now
  say 8; the server remains the authority.
- **A second instance cannot write before the lock refuses it**
  (`server/storage.py`, `server/main.py`): `_bootstrap()`, config migration
  and active-profile activation ran at storage import time, before `main()`
  called `acquire_data_lock()`. The lock is now taken at import (outside
  `unittest`) before any migration/bootstrap/activation, and a refused
  process leaves every data file untouched. New regression test.
- **`HEAD` requests work, and the `Server` header no longer leaks the
  Python version** (`server/main.py`): `do_HEAD` answers like GET without a
  body (health checks, `curl -I`); the header is `Lorewick/<version>`.
  +3 tests.
- Stale `_guard()` docstring no longer claims `/api/state` includes the API
  key (stripped since P1-12).

### Docs

- Retired the one-off task and audit lists (`TASKS*.md`, `TEST_REPORT.md`)
  from the tree once 0.4.0 closed them out; they remain in git history.

### Added

- **Coverage is measured and watched** (task P2-12): the local CI
  (`scripts/ci.sh`) runs the suite through coverage.py and prints the report
  (89% today; floor 88 in pyproject.toml, non-blocking until it stabilizes);
  the GitHub workflow does the same once it is un-parked, and
  `coverage html` is documented for local review.

- **Releases are built, not hand-zipped** (task P2-11):
  `python3 scripts/build_release.py` cuts `releases/lorewick-<ver>.zip`
  from `server/version.py` — and refuses to ship `data/`, caches or
  anything secret-looking (tested).

- **Stopping a generation shows the result right away** (task P2-10):
  the stopped turn (and any partial reply) re-renders immediately
  instead of waiting for the 15 s poll.
- **History trimming is no longer silent** (task P2-10): when old
  messages fall out of the history limit, the UI says so once —
  "Old messages are hidden — the story keeps the latest N".

- **api.py routes are grouped** (task P2-09): the single 400-line
  `_route` dispatch became seven small handler functions by domain
  (meta/lock, chat, lorebook+wizard, data export, profiles, wallpaper,
  characters+worldinfo). No URL or payload changed; mypy baseline also
  dropped 75→74.

- **Type hints landed in the core modules** (task P2-08, first
  increment): `chat`/`stream_chat`/`CancelToken` in llm.py and the main
  storage helpers are now typed; llm.py and storage.py are mypy-clean.
  The mypy baseline moved 76→75 errors and stays tracked, non-blocking,
  until the remaining modules are annotated.

- **Profile lookups go through one helper** (task P2-07): the five
  per-profile getters no longer re-sort the whole profile list on
  every call — behaviour is byte-for-byte the same.

- **The operation journal now rotates** (task P2-06): `journal.jsonl`
  is capped at 1 MiB — past that it is archived as `journal.jsonl.1`
  (five generations kept, oldest dropped), so years of use no longer
  grow one file without bound.

- **Idle chat streams now keep a pulse** (task P2-05): while the model
  is thinking, the server sends an SSE comment ping every 15 s (plus a
  `retry: 3000` hint at stream start), so mobile networks and proxies
  stop dropping silent connections.

- **The HTTP server grew a spine** (task P2-04): HTTP/1.1 keep-alive
  (connection reuse), a 30 s socket timeout so stalled clients can't
  park worker threads forever, and a 32-thread cap that answers 503
  under overload. SSE streams end cleanly with the connection.

- **Text responses are gzipped** (task P2-03): HTML/CSS/JS/JSON answers
  are compressed for clients that accept gzip (`Vary` included), which
  noticeably shrinks the first load and every LAN transfer.

- **Static files revalidate instead of re-downloading** (task P2-02):
  CSS/JS/icons now carry an ETag and `Cache-Control: no-cache`, so a
  repeat page load costs a few 304s instead of ~15 full downloads; API
  answers stay `no-store`.

- **A dead model server no longer slows every page down** (task P2-01):
  the model list (and its failure) is cached for 20 s, so the 15 s status
  poll and state responses answer instantly; only an explicit state
  fetch asks the server right now.

- **Browser backup import has a friendly size limit** (task P1-21):
  files over 45 MiB are refused up front with the exact command line to
  use instead, instead of dying with an opaque HTTP 413. The READMEs
  document the cap and the CLI route.

### Fixed

- **Editing a message mid-history now says how much it destroys**
  (`web/js/views/chat.js`, task P1-20): the edit still drops everything
  after the edited message, but only after a confirmation naming the exact
  count — with correct locale-aware pluralisation (1/2-4/5+).

- **A damaged lorebook entry can no longer crash generation**
  (`server/lorebook.py`, `server/backup.py`, task P1-19): imported
  entries are normalized (types coerced, missing ids/timestamps filled),
  and the generation path reads entries defensively, so already-corrupted
  files degrade gracefully instead of raising KeyError.

- **A profile's active character survives backup export/import**
  (`server/backup.py`, task P1-18): the card binding now travels with the
  profile, and on a machine without the original cards the imported
  binding is remapped to the freshly created card — it can never dangle.

- **Screen readers hear the generation state** (`web/js/views/chat.js`,
  task P1-17): a polite live region announces "Generating…/Reply
  ready/stopped/error"; the message list switched to `role="log"` with
  `aria-live="off"` so streaming tokens never spam. Manual NVDA/Orca
  pass: focus the chat, send a message — the start/end states should be
  heard once each, no per-token announcements.

- **Keyboard navigation can no longer escape a modal** (`web/js/ui.js`,
  task P1-16): both dialog constructors now carry `role="dialog"`,
  `aria-modal` and a labelled title, trap Tab/Shift+Tab inside the open
  dialog, lock background scrolling, focus the first control on open, and
  return focus to the element that opened the dialog.

- **Accessible names for icon buttons, labelled search, skip-link**
  (frontend, task P1-15): emoji-only buttons announced themselves as
  "🗑" — they now carry real `aria-label`s (static via the new
  `data-i18n-aria`, dynamic ones set where the title is computed). The
  world-search input got a screen-reader label, and the first tab stop is
  now a "Skip to main content" link that jumps past the navigation.

### Security

- **Server discovery no longer follows redirects off loopback**
  (`server/scanner.py`, task P1-14): urllib follows redirects by default,
  so a local service could bounce the probe to an external URL or a cloud
  metadata address. The scanner now probes through a custom opener that
  follows only loopback targets and refuses (and journals) anything else;
  legitimate loopback redirects still work.

- **New backup exports are owner-only** (`server/backup.py`, task P1-13):
  `export_to_file()` chmods the file to `0600` right after the atomic
  replace (tolerant of exotic filesystems), so personal stories in
  exported `.cmbk` files are no longer world-readable on a shared machine.
  Existing files are untouched — only new exports are tightened.

- **API key no longer leaves the server** (`server/api.py`, task P1-12):
  every config-bearing response (`/api/state`, `/api/config`, …) had the
  whole config dict, key included. Now the key is stripped and replaced by
  an `api_key_set` flag. Settings shows the field empty with a "key saved"
  placeholder, sends a typed key only when actually edited (an empty field
  can never wipe the stored one), and gained a "Clear key" button.

### Changed

- **Interface password hardened** (`server/lock.py`, task P1-11): minimum
  length 4→8 for new passwords (existing ones still unlock — verification
  never length-checks), PBKDF2 iterations 200k→600k (old `lock.json`
  files keep their stored count), and a failed-unlock rate ladder: after
  5 wrong attempts a 5 s cooldown, after 10 a 30 s one (`429
  err.lock_rate_limited`, answered before the password is even derived).
  Waiting always allows another try — never a permanent lockout. EN/RU
  texts updated; tests run against an injected clock (no real sleeps).

### Added

- **CSP and Permissions-Policy on every response** (`server/main.py`, task
  P1-10): a second line of defence after the escape-first markdown
  renderer — even a renderer bug could not load or connect anywhere but
  `'self'`; camera/microphone/geolocation are switched off. Both the
  regular and the SSE response paths carry the headers
  (`test_csp_and_permissions_policy_on_every_response`).

- **Second-instance protection** (task P1-09): `storage.acquire_data_lock()`
  takes an exclusive flock on `data/.lock` at startup (held for the process
  lifetime; released by the OS on exit/crash). A second `run.py` on the same
  data directory prints "Lorewick is already running (data/.lock)…" and
  exits 1 instead of silently overwriting the first instance's files.
  Windows path uses `msvcrt.locking`.

### Fixed

- **History rolled back only on known errors** (`server/api.py`, task
  P1-08): any other exception after the user message was appended (e.g. a
  `KeyError` in the lorebook) left an orphaned message in the transcript.
  The generation danger zone is now wrapped in a catch-all: restore the
  pre-turn snapshot, journal `generate_error`, re-raise. The restore is
  guarded to happen exactly once — known paths (LLMError, stop, empty
  reply) keep their inline handling without double-restoring.
  Regression tests: `tests/test_api_e2e.py` (442/442 suite).

- **`JsonStore` memory could outrun disk** (`server/storage.py`, task
  P1-07): `set()` replaced memory before writing and `update()` mutated
  the live data in place — a failed write (disk full, read-only dir)
  left the API erroring while reads kept returning the never-saved
  state. Writes now go through `_write_data(data)`: memory adopts the
  new value only after the fsync+rename succeeds, `update()` works on a
  copy, and a half-written `.tmp` is cleaned up on failure.

- **Data edits could race an in-flight generation** (`server/api.py`,
  task P1-06): history edit/delete/edit_last/clear, lorebook
  add/update/delete, profile lorebook copy and settings reset now return
  `409 err.generation_busy` while the model is generating — a stop-pressed
  rollback can no longer overwrite (or resurrect) a manual edit made
  mid-turn. Cosmetic routes (wallpaper, appearance, config, stop, lock,
  wizard form state) stay responsive. The UI disables per-message
  edit/delete buttons while busy. Regression tests:
  `tests/test_mutation_guard.py` (438/438 suite).

- **Settings could be silently lost on concurrent saves** (`server/api.py`,
  task P1-05): `_save_config` used `get() → mutate → set()` — two tabs
  (or autosave plus a language switch) racing on `/api/config` made the
  last write replace the whole config and drop the other writer's field.
  The patch is now validated against a snapshot and applied atomically
  via `config_store.update()` under the store lock. Regression test:
  `tests/test_config_concurrency.py` (barrier-forced collisions; proven
  to fail under the old pattern and pass with the fix).

### Added

- CI linter steps (task P1-03): `.github/workflows/tests.yml` and
  `scripts/ci.sh` now run `ruff check` and `ruff format --check`
  (blocking) plus mypy (non-blocking until P2-08, baseline 76 errors),
  with a pip cache keyed on `pyproject.toml`. Negative check verified:
  a deliberately broken test fails the script (exit 1), so the pre-push
  hook refuses to push.
- JS unit tests (task P1-04): `web/js/tests/*.test.mjs` — 29 tests on
  `node:test` (zero npm dependencies) covering the markdown
  escape-first contract, EN/RU i18n key parity and `{0}` placeholders,
  and SSE frame parsing. The SSE parse is now the exported pure
  `parseSSEFrame()` in `api.js` (no behaviour change). A dev-only
  `package.json` (`"type": "module"`) enables `node --test web/js/tests/`,
  wired into `scripts/ci.sh` and the CI workflow.

- Development tooling configuration (`pyproject.toml`, task P1-02): project
  metadata (version kept in sync with `server/version.py`), ruff (target
  py312, line-length 88) with a documented ignore ledger of deliberate
  deferrals, mypy configuration, coverage (`source = ["server"]`).
- README: "Development" section (EN/RU) — how to run tests, the local CI
  script and the linters.

### Fixed

- **Latent race when opening the browser** (`server/main.py`, ruff B023):
  the startup `threading.Timer` lambda captured `url` by reference — a LAN
  rebind within 0.8 s of boot could open a stale address. The URL is now
  bound at creation time via `args=(url,)`. Manual check per audit rule 7:
  the browser opens the correct URL on start and after a rebind.
- `run.py` and `tests/run_tests.py` are now executable (EXE001: they carry
  shebangs).
- Small lint cleanups: two unused test locals removed, `sniff_image` uses a
  single `startswith` call with a tuple (PIE810).

### Changed

- Whole codebase formatted with `ruff format` (mechanical, no behaviour
  change; the suite is green before and after).
- mypy baseline recorded: 76 errors in 10 files — tracked, not enforced,
  until the incremental typing task P2-08.

## [0.3.7] — 2026-12-16

Post-audit hardening: the three P0 findings from the full code inspection.

### Fixed

- **A profile switch during generation could split a turn across two
  stories** (`server/api.py`, `web/js/main.js`): `activate_profile()`
  re-binds the global history/lorebook stores, and `/api/profile/switch`
  was not serialized with the generation queue — the model's reply (and a
  rollback) could land in the newly selected profile while the original
  one kept an orphaned user message. Generation now captures its profile
  store for the whole turn, and profile create/delete/switch/backup-import
  acquire the generation queue in non-blocking mode: during a reply they
  answer `409` with `err.generation_busy` instead of re-binding the stores.
  The profile select is disabled while the UI is busy and snaps back if the
  server refuses. +2 regression tests (`tests/test_gen_queue.py`).
- **The backup KDF work factor was taken from an untrusted header without
  bounds** (`server/backup.py`): a crafted `.cmbk` with a huge iteration
  count could pin a CPU core for hours, while one with a tiny count
  weakened the password KDF. The count is now validated before PBKDF2 runs
  (100k–2M), and the default was raised to 600k rounds. +2 tests
  (`tests/test_backup.py`).
- **Test isolation depended on the entry point** (`server/storage.py`):
  a plain `python -m unittest discover -s tests` bypassed `tests/__init__.py`
  and could write into the live `./data` directory (it once did — caught in
  the 0.3.6 test pass). `server.storage` now refuses to start under `unittest`
  unless `LOREWICK_DATA_DIR` is set, so the wrong command fails loudly
  instead of touching user data. +2 tests (`tests/test_storage.py`).

### Docs

- `TASKS_AUDIT.md` / `TASKS_AUDIT.ru.md`: executor-ready instructions for
  every remaining audit finding (P1/P2), written for smaller models.

## [0.3.6] — 2026-12-15

Usability round from a full web-UI test pass with a real model: bugs found
by live testing fixed, plus the design concerns it raised (backup scope,
story language, generation feedback). Closed by a pre-release bug audit
(server + frontend) — the remaining real bugs are fixed below.

### Fixed

- Stop did nothing outside the streaming chat and left the generation
  queue blocked (`server/llm.py`, `server/api.py`, `server/wizard.py`):
  non-streaming generations (JSON `/api/chat`, the wizard question, the
  fact extractor, story commit) ran `llm.chat()` without a cancel token,
  so POST /api/stop was a no-op and `_GEN_LOCK` stayed held for the full
  timeout + retries — minutes of every other tab frozen on one press.
  `chat()` now takes a cancel token (explicit or the ambient one installed
  by the request dispatcher): the blocking request runs where the stop
  flag is polled, so a stop interrupts within ~200 ms — even while the
  model server is silent inside `urlopen()` — and the cancelled request
  settles as a clean `{stopped: true}`. The wizard answers with its backup
  question instead of failing; one request = one token, so the stop
  counter is honest.
- A failed generation on a full history destroyed the oldest message
  (`server/api.py`): `append_message` trims from the front when the
  history is at `max_history_msgs`, and the rollback-by-length then kept
  the failed user message and lost the trimmed one for good. The chat
  rollback is now a full-history snapshot — the story comes back exactly.
- Stop presses mid-flight no longer wedge the UI (`web/js/views/chat.js`):
  stopping before the first token returned the drafted text to the input
  box (symmetric with an error), and a stream that closed without a
  terminal frame recovers from the stuck "busy" state with an explanatory
  note instead of a dead send button.
- The app no longer stays dead when the page opens before the server is
  up (`web/js/main.js`): a failed boot retries on its own instead of
  waiting for a manual reload.
- LAN access with a non-ASCII token answered nothing at all
  (`server/main.py`): `secrets.compare_digest` raises TypeError on
  non-ASCII strings and the request died without a response; tokens are
  now compared as UTF-8 bytes.
- Oversized PNG character cards were rejected with 413
  (`server/main.py`): `/api/characters/import_png` now shares the
  generous import limit — a wild PNG card embeds full character art and
  routinely exceeds the plain body limit.
- A negative `Content-Length` hung the worker thread (`server/main.py`):
  it is rejected with 400 up front instead of blocking on `read(-1)`.
- Wrong-typed profile/lorebook/card values no longer 500 the server
  (`server/api.py`, `server/lorebook.py`, `server/characters.py`): a
  non-string profile name, `title=5` or `keys="a,b"` on a lorebook entry,
  a non-numeric `insertion_order` on an imported card, and a card file
  without `meta` are coerced or defaulted at the boundary — one bad field
  can no longer crash later generations or updates.
- The model dropdown marked a saved-but-missing model with a bare "·" and
  nothing else (`web/js/views/settings.js`): with an unstable server model
  list (models appearing and disappearing) the marker read as noise. It now
  comes with an explanation note — the saved model is not in the server's
  current list, generation may fail until a model is picked from the list.
- The Send button lost its accessible name after a generation
  (`web/js/tooltip.js`, `web/js/i18n.js`): the tooltip layer blanks the
  native `title` while a bubble is shown and restores it on `focusout` —
  but Chromium fires no `focusout` when a focused button becomes
  `disabled`, so after the first generation the button stayed nameless
  forever (screen readers and the hover hint went silent). The tooltip now
  watches its target for `disabled`/`hidden`/detachment and restores the
  name immediately; a `pointerout` that truly leaves the target now closes
  the bubble too. Icon-only buttons additionally mirror their name into
  `aria-label`, so the accessible name never depends on the `title` alone.

### Changed

- Backup format v2 (`server/backup.py`): the character library and the app
  settings (minus the API key, LAN infrastructure and the schema version)
  now travel with the backup. Import adds archived cards to the library
  (exact duplicates skipped — re-import stays idempotent) and fills only
  default/missing config keys, so user choices always win; v1 files remain
  readable. The Settings texts and the import summary state what the file
  contains and report the card count.
- Story language is now a separate setting (`story_lang`, `server/storage.py`,
  `server/api.py`, Settings → Interface): "" follows the interface language
  as before, "en"/"ru" is an explicit override (e.g. an English interface with a story in
  another language). All story-facing language resolution (prompts, summarizer,
  extractor, wizard, mock, lorebook labels, character block, rewrite) goes
  through `storage.story_lang()`; interface language resolution is unchanged.
- The provider list no longer offers two entries for port 8080: llama.cpp
  and Strata merged into one ("llama.cpp / Strata (localhost:8080)"); a
  saved `strata` provider self-heals to the merged entry via URL matching.
- Story-mode composer placeholder asks "What happens next?…" instead of the
  generic "Write a message…" — the user's line is the scene direction the
  narrator continues, and the placeholder now says so.

### Added

- Elapsed-time chip during generation (`web/js/views/chat.js`): the reply's
  meta row ticks "12s" / "1m 5s" while the model writes — a slow generation
  (minutes per reply on small machines) is now visibly alive, not a frozen
  spinner. Localized EN/RU.
- Regression tests for the pre-release fixes (`tests/test_stop_nonstream.py`,
  `tests/test_api_e2e.py`, `tests/test_gen_queue.py`): stop interrupts a
  silent non-streaming server fast, the cancelled request settles cleanly,
  the wizard survives a stop, the generation lock is released at once, and
  the full-history rollback restores the trimmed oldest message. 425 tests.

### Housekeeping

- Release archives moved out of the project root into `releases/`
  (gitignored); README (EN/RU) updated for the new backup scope and the
  separate story language.

## [0.3.5] — 2026-12-15

Reliability round found by a full stress-test pass (long history, real
paid model, failure and reload scenarios). Two data-losing bugs fixed.

### Fixed

- Empty replies from reasoning models no longer abort a turn
  (`server/llm.py`): hybrid models (Qwen4, DeepSeek-R1 family) can spend
  the whole `max_tokens` budget on `reasoning_content` and return an empty
  `content`, which made the server roll the user message back and the
  client bounce the text into the input box. `chat()` and `stream_chat()`
  now double `max_tokens` (capped at 8192) and retry on an empty reply.
- Profile delete/rename no longer act on a stale id (`web/js/main.js`):
  the id is resolved from the visible profile selector instead of client
  state that can lag an in-flight switch, and the confirm dialog now names
  the victim profile. A delete right after switching profiles used to
  destroy the wrong story (history + lorebook) with no warning.

## [0.3.4] — 2026-12-14

UI/UX refinement round: a palette system, per-story wallpapers, themed
tooltips and settings regrouped into sections.

### Added

- Palette system: 9 visual styles (Everyday, Monochrome, Romantic,
  Anime, Neon, Bookish, Gothic, Yarobot, Ocean), each with light and
  dark variants. The style is bound per story profile, not globally,
  and is included in app backups; a one-time boot migration carries an
  old browser-only choice onto the active profile.
- Per-story wallpapers: every profile can carry its own background
  picture (upload, pan/zoom position), rendered as a blurred cover fill
  with a sharp masked overlay and a palette-tinted scrim. Visible in
  chat, lorebook and wizard, hidden in settings; the picture lives
  next to the profile data and travels with app backups.
- Themed tooltips: a custom layer replaces the native `title` bubble —
  styled from palette tokens (opaque panel, accent-tinted border, float
  shadow), 240 ms dwell, flips and clamps at the edges, fine pointers
  only, reduced-motion respected. `title` stays the i18n and
  screen-reader source.
- Settings grouped into sections: Interface / Model / Network & data
  cards, with the advanced block in its own collapsible card.

### Changed

- Top bars align across views: the view head and the sidebar share one
  baseline, action buttons sit level with the sidebar top on every
  settings tab, and the brand, title and actions fit one line.
- Palette swatch grid no longer overflows: names ellipsize, dots keep
  their fixed size inside the card.
- Romantic dark is lifted from a gloomy vault to an open rose dusk
  (lighter background and panel, brighter accent).

## [0.3.3] — 2026-12-13

SillyTavern character cards: a global card library, one merged "World"
view, a master skill that drafts cards, and chat integration.

### Added

- Character cards per the SillyTavern V2 spec: a global library
  (`data/characters/`), normalization of every card shape seen in the wild
  (official `char_card_v2`, `chara_card_v2`/2.0 dialects, flat V1), strict
  validation and pure-spec export. Unknown fields are never destroyed.
- Card lore stays in the card's native `character_book`; the profile
  lorebook remains the world book — duplication is impossible by
  construction, and the character's lore takes precedence when stacking.
- World Info bridge: the lorebook imports/exports the SillyTavern standalone
  World Info JSON (our tags are dropped on export — a documented one-way
  loss). Card import accepts up to 64 MiB bodies.
- One merged "World" view (lorebook + characters): kind filter chips
  (all / lore entries / characters), a single search over both, per-card
  edit/export/delete, and one smart Import button that auto-detects a card
  vs a world book.
- Master skill «Character card»: the wizard drafts the V2 fields
  (name, description, personality, scenario, first message, example
  dialogue, tags) from everything told to it; the user confirms them in
  the standard card editor before anything is saved. Mock-safe: offline or
  unparseable output degrades to a description-only draft.
- Chat integration: an active-character chip in the chat head (per-profile
  choice), the card block injected before the world lorebook (card fields +
  constant/key-matched book entries by `insertion_order`), the card's
  `system_prompt` overriding the narrator role in story mode (the
  roleplay GM contract stays protected), and `first_mes` seeding a fresh
  chat — a SillyTavern rule.

### Changed

- The sidebar badge counts the whole world (lore entries + characters).
- The world view's empty state mentions cards and file import.

## [0.3.2] — 2026-12-13

UI unification round plus model-server presets.

### Added

- Model-server presets in Settings: 15 entries including Unsloth Studio
  (127.0.0.1:8888), Strata, llama.cpp, Jan, vLLM, Ooba and Kobold.
- The port scanner now probes 8888 (Unsloth Studio); the 8080 label reads
  "/ Strata".

### Changed

- Brand is plain "Lorewick" — the digit 3 is gone from every display.
- View titles ("Story", "Lorebook", …) match the brand typography:
  17px / 0.4px letter-spacing / 700.
- Send button: circular 30px (37px on mobile), chevron always pointing up,
  no hover/press animation; during generation it only tints red.
- Head card and composer share the sidebar's panel surface: same background,
  18px radius, floating shadow, no inner highlight.
- One 10px gutter around the whole window: head card, message area, scroll
  area, tag filters, wizard tabs/hint, toasts and the scroll-to-bottom
  button; the composer's bottom edge now aligns with the sidebar's.

## [0.3.1] — 2026-12-12

Full-data backup: every chat and lorebook in ONE file, optionally
encrypted, restorable by future versions.

### Added

- **Full-data backup** — Settings → Backup (and the CLI): export writes
  all profiles (history, lorebook, wizard state) plus remembered model
  servers into a single file; import adds the archived chats as NEW
  profiles — existing data is never overwritten, and the pre-import
  active profile is restored afterwards.
- **Backup format "lorewick-backup" v1** (`server/backup.py`): an
  unencrypted backup is a plain ZIP (manifest + registry + per-profile
  JSON files), openable by any tool; an encrypted one wraps the same ZIP
  in a small container. The format is versioned so future releases can
  always restore old backups. Anti zip-bomb limits on import (member
  count, declared and actual decompressed sizes, profile count).
- **Optional password encryption, stdlib-only** — PBKDF2-HMAC-SHA256
  (200k rounds) derives domain-separated encryption/MAC keys; the ZIP
  travels as XOR with an HMAC-SHA256 counter-mode keystream under
  encrypt-then-MAC, so a wrong password or any tampering is detected
  cleanly before decryption. `config.json` (may hold API keys), the
  journal and LAN settings are never exported.
- **CLI**: `--backup-export FILE` / `--backup-import FILE` /
  `--backup-password PASS` — run and exit, never start the server; an
  encrypted archive prompts for the password on a terminal.
- `server/version.py` — `APP_VERSION` as the single source of truth
  (banner, scanner User-Agent, backup manifest).

### Changed

- Backup imports accept a larger request body (64 MiB instead of the
  default 2 MiB limit).

### Tests

- 19 new tests (`tests/test_backup.py`): crypto round-trips and failure
  modes, format validation, export→wipe→import content equality,
  duplicate imports, corrupt members, API routes. Suite: 313/313.

## [0.3] — 2026-12-12

First release prepared for publication. A ground-up rebuild with the same
zero-dependency philosophy (Python 3 standard library only on
the backend, vanilla ES modules on the frontend).

### Added

- **Lorebook memory** — a structured story bible (characters, locations,
  plot entries) with key-based activation injected into every prompt.
- **Two chat types** — 📖 Story (the model writes prose) and 🎲 Roleplay
  (dialogue-forward), chosen per profile at creation.
- **Streaming generation** with stop/resume, regenerate, edit, delete and
  branch operations; pair frames and a tool row in the chat UI.
- **Reasoning ("thinking") control** — three-state switch (server default /
  on / off) for toggle families (Qwen3/4, QwQ, DeepSeek R1/V3+, GLM) and an
  effort level for effort families (OpenAI o-series, gpt-oss, GPT-5+);
  unknown models get no wire parameter.
- **Model server scan** — remembered connections, one-click selection,
  live model list with a refresh button.
- **Local network access** — opt-in LAN mode with a secret-token gate,
  QR code for phones/tablets, live rebind without restart, adaptive layout.
- **Multilingual UI** — English by default plus additional locales, one setting drives UI and story
  language.
- **Legacy import** — imported profiles and data from the earlier version
  (removed in 0.5.0).
- **Mock mode** — the full pipeline runs against a deterministic mock
  model, no server needed for development and tests.

### Security

- Loopback-only binding by default; LAN mode is opt-in and token-gated.
- Host/Origin checks, JSON content-type enforcement, request body limits.

### Fixed (during the pre-release audit)

- `/api/reasoning` ignored the stored config, so the settings form always
  showed the thinking control as "off" and Save silently clobbered the
  stored `thinking` / `reasoning_effort` values.
- The thinking checkbox conflated "unset" with "force off" — replaced with
  an explicit three-state select; "server default" now stores `null`.
- Save/Connect no longer accept an empty model while the provider list is
  non-empty (the dropdown placeholder was saved as a real model).
- The provider select no longer lies when the saved URL matches no preset —
  a "Custom address" option is shown and URL/provider sync both ways.
- `chronicle_text` dropped the whole chronicle when the first chapter
  exceeded the budget; now only the oversized chapter is skipped.

### Known limits

- No authentication by design — do not port-forward the LAN mode to the
  internet.
- If the prompt exceeds the model server's context window, the oldest part
  is lost server-side; mitigate by lowering `max_history_msgs` / `max_tokens`.