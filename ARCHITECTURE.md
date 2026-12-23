# Lorewick — Architecture and Principles

A document for developers and code auditors. It captures not only how the
project is structured, but also the rules that **must not be violated** without
an explicit decision and an update to this file. Visual standards are described
separately in `DESIGN.md`, the roadmap in `ROADMAP.md`, and the changelog in
`CHANGELOG.md`.

## 1. What This Is

Lorewick is a local, single-user chat application with lorebook memory.
The user runs a story or roleplay with any OpenAI-compatible model; the
application stores the world bible, character cards, long-term memory, and
assembles context for each model response.

Two profile modes:

- **Story** — the user sets the plot; the model writes the story. The system
  prompt can be changed in settings.
- **Roleplay** — the user plays the hero, the model is the game master. The
  built-in contract forbids speaking and acting for the hero; additionally, the
  scene, director inserts, and isolated actor subagents operate.

## 2. Inviolable Principles

| Principle | What it means | Where it is enforced |
| --- | --- | --- |
| **Zero runtime dependencies** | Python 3.12 stdlib + vanilla ESM/JS. No pip/npm packages, CDNs, bundlers, or build step at runtime. | `run.py`, `server/*.py`, `web/js/*.js`, `tests/test_release.py` |
| **Single version source** | `server/version.py::APP_VERSION`; `pyproject.toml` and `web/sw.js` are synchronized with it. | `tests/test_tooling.py`, `scripts/build_release.py` |
| **Local-first and privacy** | Loopback only by default; LAN is enabled explicitly and protected by a token. No accounts, telemetry, or cloud sync. The API key is never returned in `/api/state` and never appears in exports or backups. | `server/main.py`, `server/api.py`, `server/backup.py`, `server/scanner.py`, `tests/test_security.py` |
| **Data is plain JSON files** | Everything lives in `data/` and is portable; writes are atomic (`tmp → fsync → os.replace`), with `.bak` rotation, an operations journal, and recovery from corruption. | `server/storage.py`, `tests/test_storage.py` |
| **Raw history is the source of truth** | Recap, the semantic index, `memory.json`, scenes, and the lorebook are derived/compressible layers. The index is rebuilt and is not included in backups. | `server/memory.py`, `server/semantic.py`, `server/chronicle.py`, `server/backup.py` |
| **Explicit privacy boundaries** | Cards, others' secrets, and isolated character knowledge do not leak into public context or other actors' prompts; context budgets are checked on the server, not only in the prompt. | `server/actors.py`, `server/chronicle.py`, `server/scene.py`, `server/eval_memory.py`, `tests/test_actors.py` |
| **Escape-first frontend** | Any user/server text is escaped before insertion into the DOM. `innerHTML`/`insertAdjacentHTML` are allowed only with validated data and a local `eslint-disable` comment. A strict CSP forbids external scripts/fonts/connections. | `web/js/markdown.js`, `eslint.config.mjs`, `server/main.py`, `tests/test_security.py` |
| **UI language and story language are independent** | English is the canonical source of UI strings. 14 locales: UI dictionaries in `web/js/locales/<code>.js` and server prompt packs in `server/locales/<code>.json` with key and placeholder validation. | `web/js/i18n.js`, `server/locale_pack.py`, `tests/test_i18n.py`, `tests/test_prompts.py` |
| **Deterministic before the model** | Explicit wizard CRUD commands (add/delete/modify/find, create card) are processed deterministically before model fact extraction. Name/variant matches update existing entities rather than creating duplicates. | `server/wizard_ops.py`, `server/wizard.py`, `server/lorebook.py`, `server/characters.py` |
| **Tests are isolated** | Only via `python3 tests/run_tests.py` (or `scripts/ci.sh`): a fresh temporary `LOREWICK_DATA_DIR` (`mkdtemp` per run), a mock model, and no access to the working `data/` or real servers. | `tests/__init__.py`, `tests/run_tests.py` |
| **Design and accessibility are part of the contract** | Tokens, contrast, focus, 320px, and `prefers-reduced-motion` are verified by tests and browser audit. | `DESIGN.md`, `tests/test_design.py`, `scripts/ui_audit.mjs` |

### What Is Intentionally Not a Defect

- **`mock=True` by default in tests** — an offline run without a model; in the
  production config, `mock=False` is the default.
- **Broad `except Exception` at API/HTTP/LLM boundaries** — the top level is
  obligated to turn a failure into a correct HTTP code/rollback rather than
  crash the server. This is recorded in the exceptions ledger in
  `pyproject.toml` (every exception has a reason).
- **Legacy support** — old data formats (SillyTavern V1, v1 backups, old field
  names) are read and migrated; this is a compatibility requirement, not
  superfluous code.
- **`unsafe-inline` in the `style-src` CSP** — forced by necessity: JS and
  markup use inline styles (avatars, wallpapers, panels). `script-src` remains
  `'self'` only.
- **Some operations are intentionally best-effort** — backup rotation, journal
  writing, and updating recap/memory after a turn must not break an
  already-saved response; errors are logged to `journal.jsonl`.
- **Comments with identifiers like `P1-*`/`P2-*`**, if they still occur, are
  historical internal audit labels, not external requirements; the reference
  points are this document and the tests.

## 3. Module Map

### Backend (`server/`, stdlib only)

| Module | Responsibility |
| --- | --- |
| `main.py` | HTTP server: loopback/LAN, Host/Origin/Content-Type/body guards, CSP and security headers, gzip, SSE transport, static files from `web/`, CLI flags in `run.py`. |
| `api.py` | Group-based `/api/*` router and the single generation pipeline (`_generate`): context assembly, LLM/actor calls, rollback on failure, editing/variants, export/backup routes. |
| `storage.py` | Atomic JSON stores, profiles, `config.json`, `connections.json`, `journal.jsonl` journal, `.bak` rotation, second-instance lock, active profile store objects. |
| `paths.py` | Data directory selection before importing storage: `--data-dir` → `LOREWICK_DATA_DIR` → portable `./data` (marker `portable.flag` or existing folder) → OS user directory; clear path errors. |
| `llm.py` | OpenAI-compatible client (`/models`, `/chat/completions`, streaming SSE, embeddings, mock mode, cancellation, retries), fact/card and draft extraction. |
| `prompts.py` + `locale_pack.py` | Assembly of style blocks, roleplay contracts, language directives; loading and injection of server prompt packs for 14 locales. |
| `lorebook.py` | World entries, keys/secondary keys, history-based activation, deduplication, `build_context()` — the final system prompt. |
| `characters.py` | SillyTavern V2 cards, PNG `chara` chunk, shared library, portraits, player hero selection (`player_character.json`), duplicate lookup by name/aliases. |
| `worldinfo.py` | Import/export of SillyTavern World Info (standalone JSON). |
| `memory.py` | Automatic recap of older messages (`recap.json`) and its budgets. |
| `semantic.py` | Derived `memory_index.json`: chunks, BM25 + embeddings, hybrid search for relevant moments. |
| `chronicle.py` | Structured memory (`memory.json`): scenes/chapters, character states, threads, `source_msg_ids`, auto-facts into the lorebook; compaction. |
| `scene.py` | Scene state (`scene.json`: cast, location, free-text time label), character presence, deterministic director and director inserts. |
| `actors.py` | Isolated actor and narrator calls, `SILENCE`, line cleanup, response segments. |
| `wizard.py` + `wizard_ops.py` | Wizard: questionnaire, free chat, fact extraction/normalization, deterministic CRUD commands, and card handling. |
| `language_check.py` | Deterministic language hygiene for responses: per-locale script profiles, removal of foreign-language insertions, spell checking. |
| `reasoning.py` | Detection of model "thinking" support and request parameters. |
| `backup.py` | Full backup (`lorewick-backup` v2): plain ZIP or PBKDF2/HMAC encryption, import with id remapping, migration of old backups. |
| `exporter.py` + `stchat.py` | Export to TXT/Markdown/HTML/JSON/EPUB 3 and SillyTavern JSONL. |
| `scanner.py` | Discovery of local OpenAI-compatible servers restricted to a loopback port allowlist. |
| `lock.py` | Interface password: PBKDF2 hash, rate-limit ladder, compatibility with old hashes. |
| `qr.py` | stdlib QR encoder for the LAN link. |
| `system_theme.py`, `osutil.py`, `errors.py`, `version.py` | System theme, cross-platform file operations, shared `ApiError`, version. |
| `eval_memory.py` | Offline eval harness for long history: recall, contradictions, secret leaks, budgets, latency. |

### Frontend (`web/`, vanilla ESM, no build)

| File | Responsibility |
| --- | --- |
| `index.html`, `css/style.css` | Markup and design tokens/themes/palettes; static i18n keys. |
| `js/main.js` | Entry point: theme, i18n, navigation, profiles, status, view wiring. |
| `js/api.js` | JSON/SSE client and a pure SSE frame parser. |
| `js/store.js`, `js/ui.js`, `js/tooltip.js`, `js/typefocus.js` | State, modals/toasts/forms, tooltips, global "type with keyboard" rule. |
| `js/views/chat.js` | Feed, composer, streaming, queue, editing/variants/regeneration, roleplay bubbles and panels. |
| `js/views/lorebook.js`, `js/views/characters.js`, `js/avatars.js` | "World" screen: lorebook entries, cards, search/filters, editor and avatar cropping. |
| `js/views/wizard.js` | Wizard free chat and questionnaire, card draft. |
| `js/views/settings.js` | Model connection, language/theme, advanced settings, backup, security, LAN. |
| `js/i18n.js`, `js/locales/*.js` | UI dictionaries for 14 languages, alias normalization, `applyI18n`. |
| `js/markdown.js`, `js/search.js`, `js/queue.js`, `js/cast.js`, `js/wallpaper.js`, `js/pwa.js` | Escape-first markdown, search, queue, cast, wallpapers, service worker. |
| `js/speech.js`, `js/dictation.js`, `js/langcheck.js` | Speech synthesis, dictation, client-side highlighting of foreign-language insertions. |
| `sw.js`, `manifest.webmanifest`, `icons/` | PWA shell; `/api/*` is not cached. |

### Infrastructure

- `tests/run_tests.py`, `tests/test_*.py`, `web/js/tests/*.test.mjs` — Python
  unittest and Node tests.
- `scripts/ci.sh` — local CI (the same set of checks as in
  `.github/workflows/tests.yml`): tests, coverage, JS tests/syntax, linters,
  prettier, UI audit, ruff, mypy gate. Skipping a blocking tool makes the run
  incomplete (non-zero exit code; `--lenient` is for partial dev runs).
- `scripts/mypy_gate.py` + `scripts/mypy_baseline.txt` — mypy ratchet gate: the
  error count must not grow; lowering the baseline requires an explicit
  `--update` after fixes.
- `scripts/ui_audit.mjs` — Playwright + axe: all tabs, themes, 320px, console,
  accessibility.
- `scripts/eval_memory.py` — CLI for `server/eval_memory.py`.
- `scripts/build_release.py` — builds a ZIP and verifies that `data/`, caches,
  secrets, and bytecode did not end up in the archive.
- `scripts/gen_icons.py` — reproducible generation of PWA PNG icons.

## 4. Data Flows

### HTTP Request

```
browser (web/js/api.js)
  → server/main.py: parse path, limits, Host/Origin, Content-Type, token, CSP
  → server/api.py::handle()
  → group router (_routes_meta/chat/lorebook_wizard/data/profiles/...)
  → storage / llm / backup / wizard / ...
```

`POST /api/generate/stream` is served as an SSE stream; errors after the first
mutation are rolled back, and the client receives an error event rather than a
half-written history.

### A Single Generation Turn (`api._generate`)

1. Snapshot of the profile, config, and mode; if needed, a deterministic
   scene/director plan.
2. Recording the user message (for operations that add it).
3. Context assembly: role/card/cast, active lorebook, chronicle chapters,
   `memory_text` from `chronicle.public_context`, recap, relevant moments from
   `semantic`, then **at the end** the style block and the turn hint
   (`lorebook.build_context`).
4. A normal model response or the roleplay chain: director description (if
   selected), isolated actor calls, and on silence — the narrator.
5. Language cleanup/spell check when settings are enabled, segment parsing,
   saving the response and variants.
6. Best-effort post-updates: recap (`memory.maybe_update`) and chronicler
   (`chronicle.maybe_update`).

### Memory

```
history.json (source of truth)
  ├─ recent window (max_history_msgs) → prompt
  ├─ recap.json → compressed retelling of older messages
  ├─ memory_index.json → BM25/embeddings search for relevant moments (derived)
  ├─ memory.json → scenes, chapters, states, threads, source_msg_ids
  └─ lorebook.json → manual entries + chronicler auto-facts
```

`memory.json` and `scene.json` are included in backups; `memory_index.json` is
rebuilt and is not archived. Private character knowledge is considered only for
witnesses/actors who are allowed to know it.

### Wizard and Cards

- Explicit commands (`handle_command` in `wizard_ops.py`) run before fact
  extraction and work deterministically.
- Facts from free chat and `finish()` go through normalization; a matching
  title/alias/variant updates the existing entry or card rather than creating a
  duplicate.
- Cards: V2 JSON + portrait; creating/converting with an already existing name
  updates the existing card and adds it to the story.

## 5. Storage and Compatibility

```
data/
  config.json          # application settings (v2)
  profiles.json        # profile registry {active, items:[...]}
  connections.json     # remembered loopback model addresses
  journal.jsonl        # append-only journal (+ rotation .1, .2, ...)
  characters/          # <cid>.json + <cid>.png (portrait)
  backups/             # auto-backups (last 5)
  profiles/<pid>/
    history.json       # messages (stable ids)
    lorebook.json      # world entries
    wizard.json        # questionnaire progress
    wizard_chat.json   # wizard dialog
    character.json     # active profile card
    story_characters.json  # cards added to the story
    scene.json         # scene and presence
    memory.json        # structured memory
    recap.json         # retelling
    memory_index.json  # derived index (not in backup)
    player_character.json  # selected player hero in roleplay ({"id": ...})
    wallpaper.img      # profile wallpaper (optional)
```

Rules:

- All JSON writes are atomic; a corrupted file is restored from `.bak` or
  recreated with a safe default value.
- `config.json`, `memory.json`, the `backup` format, profiles, and migrations
  are versioned; old data is read without losing user histories.
- The data directory is chosen by `server/paths.py` in the order: `--data-dir PATH`
  → `LOREWICK_DATA_DIR` → portable `./data` (marker `portable.flag` or an
  already existing `data/` folder) → OS user directory (`%LOCALAPPDATA%\Lorewick`,
  `~/.local/share/lorewick` + XDG, `~/Library/Application Support/Lorewick`).
  `run.py` resolves the path before importing `server.main`; on startup it
  prints `Data directory: ...`. Under `unittest` without `LOREWICK_DATA_DIR`,
  `storage` refuses to start so it does not touch the working `data/`.
- Secrets (API key) do not appear in `state`, exports, or backups; data files
  are created with private permissions where the OS supports it.

## 6. Security (trust boundaries)

- **Network:** loopback by default; LAN is an explicit TCP mode with a token for
  every `/api/*` request from a non-loopback client. Host/Origin checks,
  mandatory `application/json` on POST, body limits, timeouts, stream limits,
  and static files only from `web/` after a realpath check.
- **Browser:** strict CSP (`script-src 'self'`, no CDN), `nosniff`,
  `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`; escape-first
  markdown rendering; UI audit checks the console/accessibility.
- **Model/network:** the scanner uses only a hardcoded loopback port allowlist
  and previously saved loopback addresses; redirects do not leave loopback; the
  API key is never logged or sent to the client.
- **Data:** second-instance lock; backups are optionally encrypted with stdlib
  crypto (PBKDF2-HMAC-SHA256 600k, domain separation, encrypt-then-MAC,
  work-factor limit from the file); backup import does not overwrite existing
  chats and cards.
- **Interface:** optional password (PBKDF2 hash, rate-limit, compatibility
  with old short passwords).

## 7. Localization

- UI: `web/js/i18n.js` + `web/js/locales/<code>.js` (14 languages). Keys,
  placeholders `{0}`, `{n}`, `{name}`, and non-empty values are validated by
  `tests/test_i18n.py`; `applyI18n` fills in static markup.
- Server: `server/locale_pack.py` + `server/locales/<code>.json` (14 languages,
  including en/ru as canonical and compatible with the legacy tables in
  `prompts.py`). Packs are injected into style, directives, checks,
  actors/director, wizard, summaries, and export; key/placeholder parity is
  validated by tests.
- The story language (`story_lang`) is independent of the interface language
  (`lang`). `language_check.py` knows the locale scripts (Latin, Cyrillic, CJK,
  kana, hangul) and does not strip the native script; suspicious insertions are
  shown/cleaned according to the setting, always with the option to undo.
- Aliases (`pt-BR`, `pt_br`, `zh-CN`, `uk-UA`, …) are normalized in `i18n.js`,
  `storage.py`, and `locale_pack.py`; an unknown code safely falls back to `en`.

## 8. Testing, CI, and Release

```bash
python3 tests/run_tests.py [substring]   # full/partial Python suite
node --test web/js/tests/                # JS unit tests
npm run lint                             # ESLint + Stylelint + html-validate
npm run audit:ui                         # Playwright + axe (requires Chrome)
scripts/ci.sh                            # full local CI
```

- Python tests run **only** through `tests/run_tests.py` and never in parallel:
  `tests/__init__.py` provides a fresh temporary directory (`mkdtemp` per run,
  removed on exit) and enables the mock model.
- `scripts/ci.sh` is the source of truth for local verification; the GitHub
  workflow repeats the same set of checks (including the browser UI audit as a
  separate job). The coverage threshold is fixed in `pyproject.toml`; mypy
  remains an informational tool, but its baseline is protected by the ratchet
  gate in `scripts/mypy_gate.py` (growth in the error count blocks CI).
- One stage = code + tests + green `scripts/ci.sh` + an entry in `CHANGELOG.md`
  + a synchronized version `0.4.XX` in `server/version.py`, `pyproject.toml`,
  `web/sw.js`; the release is built by `python3 scripts/build_release.py`.
- Visual/accessibility requirements — `DESIGN.md` and `tests/test_design.py`;
  the browser audit `scripts/ui_audit.mjs` checks tabs, themes, 320px, and the
  console.

## 9. Where to Start an Audit

1. Read this file and `DESIGN.md` (principles and boundaries).
2. Review `server/main.py` + `server/api.py` (entry, limits, rollbacks,
   routes) and `server/storage.py` (atomicity/recovery).
3. Check the turn pipeline: `api._generate` → `lorebook.build_context` →
   `actors`/`chronicle`/`semantic`/`memory`.
4. Check trust boundaries: `main.py` guards, `backup.py` import/export,
   `characters.py` PNG/JSON import, `scanner.py` loopback.
5. Check localization: `i18n.js`/`locales`, `locale_pack.py`/`locales`,
   `language_check.py`.
6. Run `scripts/ci.sh`; if unsure about the UI — `npm run audit:ui`.
7. Compare findings against the "What Is Intentionally Not a Defect" section
   and the tests: if a behavior is locked in by a test as a deliberate
   requirement, first check `CHANGELOG.md`/`ARCHITECTURE.md`, then propose a
   change together with a test.

When making changes, remember: **do not touch the working `data/`**, do not add
runtime dependencies, do not weaken security/localization checks, and do not
leave CI red.
