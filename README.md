# Lorewick

![Lorewick](brand/lorewick-logo.png)

[Website](https://lorewick.github.io/lorewick/) · [Releases](https://github.com/lorewick/lorewick/releases) · [GitHub](https://github.com/lorewick/lorewick)

> **Beta — 0.5.0.** Lorewick is in beta: interfaces and data formats may still
> evolve. Linux and Windows are tested in practice; macOS is not yet verified.

A local chat application with a **lorebook memory**: the app keeps a structured
story bible (characters, locations, plot entries) and injects the relevant
entries into every prompt, so a long roleplay/story chat stays coherent.

Local-first, zero-dependency, private by design: your stories, lorebooks
and model connection stay on your machine.

- **Backend:** Python 3.12, standard library only (no pip installs, ever)
- **Frontend:** vanilla JavaScript ES modules — no bundler, no build step
- **Data:** plain JSON files in `data/` (portable builds) or the OS per-user data directory (installed builds) — easy to back up, diff, or migrate; the exact path is printed on startup

## Platform status

| Platform | Status |
| --- | --- |
| **Linux** | **Tested in practice** — automated suite and manual runs. |
| **Windows** | **Tested in practice** — Windows 10 with Python 3.15: `run.cmd`, data paths, locking, interface and wizard flows. |
| **macOS** | **Not yet verified in practice** — shares the Unix code paths with Linux. |

## Two chat types

The type is chosen when you create a chat and is fixed for the profile
(older profiles count as story):

- **📖 Story** — you write the plot, the model plays it out as a book, turn
  by turn. Your messages are plot directions, not conversation with the
  model; in the chat view your line appears as a dim note attached above the
  scene it produced (click to expand). The system prompt is user-tweakable
  in Settings.
- **🎲 Roleplay** — you play one character (the hero); the model is the game
  master: the world, the NPCs and the events. It carries its own built-in
  contract (never act or speak for the player's character), its own style
  rules, its own world-setup questionnaire (hero → world → NPCs → tone →
  boundaries → start) and its own chat look.

Each type has its own prompts, lorebook-filling wizard, UI hints and
message-editor behavior.

## Quick start

```bash
# Linux / macOS (finds Python 3.12+ and starts the server)
./run.sh

# Windows (double-click run.cmd, or from cmd / PowerShell)
run.cmd
```

You can also start it directly with `python3 run.py` (Windows: `py run.py`)
once Python 3.12+ is installed. That's it: the server binds to
`127.0.0.1:8766`, prints the URL and the data directory, and opens your
browser at `http://127.0.0.1:8766/`.

| Option                 | Meaning                                                                           |
| ---------------------- | --------------------------------------------------------------------------------- |
| `--port N`             | listen on another port (also reads `$PORT`)                                       |
| `--no-browser`         | start without opening a browser window                                            |
| `--data-dir PATH`      | store stories/config in PATH (overrides the default; also `$LOREWICK_DATA_DIR`) |
| `--backup-export FILE` | write a full backup to FILE and exit (add `--backup-password PASS` to encrypt it) |
| `--backup-import FILE` | import a backup file and exit (`--backup-password PASS` if it is encrypted)       |

**Where data lives:** portable/source builds (they include `portable.flag`)
keep stories next to the app in `./data`. An installed build (without the
marker) uses the per-user directory: `%LOCALAPPDATA%\Lorewick` on Windows,
`~/.local/share/lorewick` on Linux (or `$XDG_DATA_HOME/lorewick`) and
`~/Library/Application Support/Lorewick` on macOS. An existing `./data`
folder is always kept as-is so upgrading never orphans your stories. The
resolved path is printed at startup as `Data directory: ...`; override it with
`--data-dir PATH` or `LOREWICK_DATA_DIR`.

On first launch you get one profile named "New story" and a short setup
wizard. Point the app at any **OpenAI-compatible model server**
(Settings → Model connection) — Ollama, LM Studio, llama.cpp server,
vLLM, or a cloud provider — or leave **Mock mode** on to explore the UI
without a model.

## Troubleshooting

- **Python not found / too old:** Python **3.12+** is required. Check with
  `python3 --version` (`py -3 --version` on Windows); `run.sh`/`run.cmd`
  search for 3.12 automatically and print install hints if none is found.
- **Port already in use:** start with another port:
  `python3 run.py --port 8767` (Windows: `run.cmd --port 8767`). Stop any
  other Lorewick instance or program using 8766.
- **Cannot write the data folder:** check the `Data directory:` line printed
  at startup; choose a writable folder with `--data-dir PATH` (or set
  `LOREWICK_DATA_DIR` to it).
- **Phone cannot connect:** the server runs on the PC and the phone is a
  browser client on the same Wi-Fi. Enable **Settings → Local network** and
  scan the QR code (the link carries the access token); allow Python through
  the computer's firewall / private network. Never forward the port to the
  internet.
- **PWA, offline shell or microphone do not work on the phone:** they need a
  secure browser context — `localhost` on the PC or HTTPS via the Caddy
  recipe below. Plain LAN HTTP still works for chatting, but not for
  install/offline/dictation.
- **Running headless / remote:** use `--no-browser` so no browser window is
  opened; the URL is still printed.

## Documentation

- [`ARCHITECTURE.md`](ARCHITECTURE.md) — system design, non-negotiable
  principles, data flows, security boundaries and an auditor checklist.
- [`DESIGN.md`](DESIGN.md) — visual/accessibility standards and design tokens.
- [`ROADMAP.md`](ROADMAP.md) — pending work and release/versioning rules.
- [`CHANGELOG.md`](CHANGELOG.md) — release history.
- [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md) — third-party notices and licenses.

## Features

- **Streaming chat** — Server-Sent Events; Send and Stop share one slot (Stop
  replaces Send while a reply is generated, including wizard chat); failed or
  aborted generations roll back cleanly (no half-written history). The
  floating top action bar and bottom composer let messages scroll behind
  them. A new
  turn is pinned to the top of the screen so your request and the start of
  the reply stay visible; story mode shows each user direction as a collapsed
  single-line header above its reply, separated by a thin hairline (click to
  expand), with borderless book prose and no role labels, and a floating ↓
  button jumps back to the last message.
- **Automatic story memory** — old messages never disappear from the chat:
  the model gets the latest messages plus an automatically updated recap of
  earlier events, shown in a collapsible “Earlier in the story” card. Nothing
  to configure.
- **Semantic memory** — old scenes outside the model window are retrieved for
  the current message: if the model server supports `/v1/embeddings`, meaning
  is used, otherwise word search (BM25) works automatically. The derived
  index rebuilds itself, is never included in backups, and nothing needs to
  be configured.
- **Structured story memory** — next to the recap, a per-story chronicler
  maintains `memory.json`: short scene summaries folded into chapters,
  per-character location/mood/goals/relationships and private knowledge,
  open plot threads, and source message ids for every extracted fact.
  Durable facts are added to the lorebook tagged `auto` (manual entries are
  never overwritten) and only witnesses of a scene get character-state
  updates. The chronicler runs every 8 new messages or across a scene
  boundary; broken JSON degrades to a plain summary and never breaks chat.
  A **Memory** button in World inspects and edits the structured memory; it
  is included in backups and old stories migrate to empty defaults.
- **Lorebook** — entries with title, keys, tags, and a _constant_ flag;
  matched entries are injected into the system prompt automatically.
  Keys are searched in recent user and model messages with word boundaries and
  inflected-word endings; SillyTavern world books keep their secondary keys,
  `selective` and insertion order. No settings needed. Entries can be
  extracted from the chat or the story wizard with one click.
- **Story wizard** — an interactive questionnaire that builds the story
  bible step by step (works with or without a live model); roleplay chats
  get their own step set (hero, world, NPCs, tone, boundaries, start). In
  free chat the wizard also keeps the world book current — it rewrites
  existing characters, places and plot entries when facts change — and can
  create a full card on request, move a plain lorebook character into a card
  (filling it from the world context) or edit any active character card.
  The wizard avoids duplicates: matching names/variants update existing
  entries/cards, the automatic "most prominent" draft skips heroes that
  already have cards, and a new character with a taken name is met with a
  request to choose a different name.
- **Roleplay scene director + actor subagents** — in roleplay the game
  master picks up to two relevant present characters for each reply from the
  story roster; each selected character answers in its own isolated call
  (own card only, public scene transcript) with a short 1–2 line budget or
  stays silent. If nobody speaks, the narrator/GM describes the world's
  reaction. Replies are assembled into one message with speaker/narration
  segments and actual-speaker metadata; optional **director descriptions**
  (off/rare/sometimes/often, default sometimes ~30%) add short atmospheric
  beats in the same bubble style as characters but with accent-tinted colours
  and no avatar, chosen randomly with a cooldown and a random focus so scenes
  stay fresh; in roleplay all bubbles share one
  aligned full-width column and each speaker's avatar floats inside the bubble
  (left for heroes / right for the user, name below, stepped 52/64/84px,
  click to enlarge; long text wraps around the avatar), the scene picker edits present characters + location + free-form scene time (e.g. “evening”, “an hour later”) in both roleplay and story, and a **Continue scene** header button requests one explicit extra beat —
  picking a random fresh speaker, a random direction and warmer sampling so
  repeated presses do not repeat the same beat.
  Toggle in Settings → Advanced; scene state lives in the story's
  `scene.json` and backups.
- **Touch message actions** — on phones/tablets a single tap on a roleplay
  message reveals its icon toolbar inside the bubble at the bottom-right
  (overlapping the text) with 44px targets; a second tap hides it. Desktops
  show the same overlay toolbar on hover/focus only; the message time and
  last-editor attribution appear inside that strip.
- **Spelling and insertion check** — every message has a proofreading action
  (`Aa`): check it manually or turn on **Auto mode** from the same touch-friendly
  menu (or Settings → Interface) to proofread each new reply before saving.
  Foreign-script insertions are also cleaned automatically; corrections are
  always undoable from the message tools.
- **Type anywhere** — one global rule across every tab and dialog: if you
  start typing while no text field is focused, the character goes into the
  visible priority field (chat composer, Wizard input, World search,
  Settings field on screen). Fields scrolled out of view or inside closed
  sections are ignored; typing in a focused field always stays native.
- **History tools** — edit, delete, regenerate any message, rewrite the
  last reply, switch between story profiles, copy a lorebook between them.
  Regenerating or rewriting the last reply keeps the old text as an answer
  variant (`‹ 1 / 2 ›`), so nothing is lost.
- **History search** — the 🔍 button or `Ctrl/Cmd+K` searches the current
  story in the browser (all words by AND, case-insensitive), lists snippets,
  and jumps to the highlighted message.
- **EPUB export** — in addition to TXT/Markdown/JSON/HTML, the export dialog
  builds a valid EPUB 3 book (with optional lorebook) using only the stdlib.
- **Character cards** — SillyTavern V2 spec cards in one shared global
  library: import a PNG card (the JSON rides in a `tEXt` chunk) or a JSON
  file, edit, export and delete per card in the merged **World** view
  (lorebook + characters, one search, kind filters). A card's own lore
  (`character_book`) stacks on top of the profile lorebook. Cards keep their
  portrait (imported from a PNG card or uploaded/replaced/removed in World,
  shown there, in the header cast widget and beside chat messages; included
  in backups). The **NPC** picker offers hover actions on every card — edit,
  duplicate in the library, export JSON or delete the card everywhere — and
  adds cards to the current story. The card editor shows the avatar at the
  top: click it to choose or change the image (pan/zoom crop), or remove it
  with the button beside it; changes apply on Save. It also has an
  **Import character** button next to Cancel/Save that fills the editor from
  a JSON or PNG card (fields stay editable before saving, hidden character
  lore is preserved). In roleplay the **Player** button selects one library
  card as your hero; selecting it removes that card from the NPC roster and
  scene, so the same card can never be both hero and NPC in one story.
  Different stories may choose different heroes. Story mode has NPCs only
  (no player picker, no persona).
- **Player card & avatars** — the roleplay hero is an ordinary character
  card: its name, avatar, description, personality and scenario drive your
  messages, the user avatar rail and the GM/actor prompts. Card avatars open
  an interactive crop editor (drag to pan, wheel/slider to zoom 1×–4×) and
  are saved locally as compact square PNGs; changes show up immediately
  without reloading. The chat header shows two avatar-only click zones —
  your hero on the left and the NPC cluster on the right — with overlapping
  NPC avatars, at most three visible plus a `+N` overflow badge; names stay
  in tooltips/accessible labels. In roleplay each message shows the hero or
  character portrait, with a stacked set for group scenes; story mode hides
  user directions in a collapsible hairline header and keeps borderless prose
  with no role labels or avatars. Old replies remember which character(s) answered.
- **Read aloud and dictation** — a 🔊 button on model replies uses browser
  `speechSynthesis` (voice follows the story language; optional voice choice
  lives in Advanced settings → Speech). The 🎤 composer button (localhost /
  HTTPS) inserts browser Web Speech dictation into the input without sending
  it; the browser may use its vendor's cloud recognition service. No
  auto-read and no speed controls.
- **Export** — JSON, Markdown, or a styled HTML archive of the current
  story (or the lorebook only), in the interface language.
- **Full backup** — every chat, lorebook, character card and app setting
  in ONE file (Settings → Backup, or `--backup-export` /
  `--backup-import` from the command line). Without a password the file
  is a plain ZIP that any tool can open; with a password it is encrypted.
  Import adds the archived chats as new profiles and the cards to the
  library — existing data is never overwritten. The format is versioned
  (`lorewick-backup` v2), so future releases can always restore old
  backups (v1 files, without the library and settings, are read too).
  The API key is never archived; restored settings fill only default or
  missing keys, so your own choices always win. Browser import accepts
  files up to 45 MiB (the archive travels as base64); for larger files
  import from the command line: `python3 run.py --backup-import FILE`.
- **Local model scan** — probes a fixed allowlist of documented default
  ports of ~20 popular local AI servers (LM Studio, Ollama, llama.cpp,
  vLLM, Jan, GPT4All, KoboldCpp, …) plus the addresses you connected to
  before (loopback only); every find has a **Select** button that
  connects to it in one click.
- **Local network access** — an opt-in switch in Settings rebinds the
  server to the LAN and shows a QR code: scan it with a phone or tablet
  camera and the app opens with access already granted (the link carries a
  secret token). The server switches its bind address live — no restart.
  The interface adapts to phone and tablet screens.
- **Reasoning ("thinking") control** — for model families that support it,
  the settings offer exactly the right control: a three-state thinking
  switch — server default / on / off (Qwen3/4, QwQ, Gemma 4, DeepSeek R1/V3+, GLM)
  — or a reasoning-effort level (OpenAI o-series, gpt-oss, GPT-5+).
  "Server default" sends no parameter at all, so the model server decides;
  unknown models get no wire parameter either. The sidebar chip shows the
  active model and its thinking state; clicking it jumps to the connection
  settings.
- **Connect / Eject** — one button applies the connection settings and
  verifies the model server answers; the other clears the connection
  (address, API key, model) without touching mock mode.
- **Interface lock** — an optional password (Settings → Security): the
  interface asks for it after every server start, and the sidebar lock
  button closes the app until it is typed again. Stored as a PBKDF2
  hash; the stories themselves stay unencrypted.
- **Palettes & wallpapers** — 9 visual styles bound per story, everyday
  palette by default (each with
  light and dark variants), a per-story background picture with pan/zoom,
  and palette-themed tooltips.
- **Multilingual UI** — English by default, with 13 additional interface
  locales for both the interface and the story. One setting drives the
  interface language; the story language follows it unless you set a
  separate one in Settings. Existing messages are never translated.
- **Themes** — auto (follows the OS) / light / dark, remembered locally.
- **Audit journal** — every significant operation is appended to
  `data/journal.jsonl`.

## Security model

The app has no authentication, so the HTTP layer is hardened instead:

- binds to **loopback only** by default — never reachable from the network;
  the optional LAN mode is opt-in and token-gated: non-loopback clients must
  carry the random access token on every `/api/*` call (401 without it),
  the token can be rotated in one click, and the internet still cannot reach
  the app (no port forwarding involved);
- **Host / Origin checks** — blocks DNS-rebinding and cross-site requests;
- `POST /api/*` requires `Content-Type: application/json` (a foreign page
  cannot produce it without a CORS preflight, which the server never answers);
- request body limit (2 MiB by default; larger image-upload routes and the
  64 MiB backup import are allowlisted explicitly) and proper HTTP
  status codes (400/403/404/413/415/500/503);
- static file serving is sandboxed to `web/` with realpath checks;
- security headers on every response (`nosniff`, `X-Frame-Options: DENY`,
  `no-referrer`, `no-store`);
- the model scanner only probes a hardcoded allowlist of ports plus
  previously connected loopback addresses (remote addresses are never
  remembered or probed);
- encrypted backups use stdlib-only crypto (PBKDF2-HMAC-SHA256 with
  600k rounds → domain-separated enc/MAC keys, HMAC-SHA256 keystream,
  encrypt-then-MAC — a wrong password or any tampering is detected
  before decryption starts). The work factor read from an imported file is
  bounded before PBKDF2 runs, so a crafted backup cannot turn into a CPU
  denial of service or a near-zero-round KDF.

## HTTPS for a phone (Caddy)

Lorewick runs on your PC; the phone is a browser client pointing at that
PC over the local network. Service worker, installing to the home screen, the
offline shell (PWA) and microphone dictation require a secure context:
`localhost` or HTTPS. The app never manages its own certificates — put a
reverse proxy such as Caddy in front:

```caddyfile
chat.example.lan {
    reverse_proxy 127.0.0.1:8766
}
```

Start with the public address (the QR code and the LAN link in the console
use it):

```bash
LOREWICK_PUBLIC_URL=https://chat.example.lan python3 run.py
```

Windows PowerShell:

```powershell
$env:LOREWICK_PUBLIC_URL="https://chat.example.lan"; py run.py
```

Make sure the phone trusts Caddy's certificate (install Caddy's root CA into
the device's trusted store). Without HTTPS everything still works over LAN
HTTP as before — just without install-as-app and offline mode.

## Windows, phone and PWA

- **Windows:** double-click `run.cmd` (or run `py run.py` from PowerShell /
  cmd). `run.cmd` prefers a bundled `python\python.exe`, then `py -3.12`,
  `py -3` and `python`, checks the version and pauses on errors when opened
  by double-click. Data lives in `data\` for portable builds or
  `%LOCALAPPDATA%\Lorewick` for installed builds; the single-instance lock
  uses `msvcrt`, and file permissions never require `chmod` (unsupported
  operations are skipped silently).
- **Phone as a client:** start the server on the PC, enable **Settings →
  Local network**, let the PC firewall allow Python on a private network, and
  open the QR link on the phone (same Wi-Fi). On `localhost` or HTTPS the app
  installs to the home screen (manifest + service worker); on plain LAN HTTP
  it remains a normal browser tab without PWA/offline/microphone. Offline
  covers the static shell only; `/api/*` and model streams are never cached.
  A new version is offered with an “Update” toast and never reloads the chat
  on its own.
- **Automatic backups:** at startup and once a day an unencrypted copy is
  written to `backups/` inside the data directory; the last 5 are kept.
  Encrypted external copies remain a manual export.
- **SillyTavern JSONL:** the “Import” button in the World screen accepts
  `.jsonl` (creates a new story, swipes become answer variants), and the
  export dialog has a `SillyTavern JSONL` format.

## MCP and plugins

MCP/plugins are deliberately not part of the core: Lorewick stays
zero-dependency and simple. Tools connect to the LLM server separately, not
to the app. Image generation through an external endpoint and local
TTS/Whisper servers are deferred too — they are not required for the core.

## Data layout

Portable builds keep this folder next to the app (`./data`); installed builds
use the per-user data directory described in Quick start.

```
data/
  config.json          # version 2: model connection + generation settings
  profiles.json        # registry: id, name, chat mode, active profile
  connections.json     # remembered local model server addresses
  characters/          # global character card library (<id>.json + optional <id>.png portrait)
  journal.jsonl        # append-only audit log
  backups/             # automatic backups (latest 5)
  profiles/<id>/
    history.json       # chat messages (stable ids, editable)
    lorebook.json      # world book entries
    wizard.json        # wizard progress
    wizard_chat.json   # wizard conversation transcript
    character.json     # active card binding for the story
    story_characters.json  # cards added to this story
    scene.json         # roleplay scene state
    memory.json        # structured long-term memory
    recap.json         # automatic recap of old messages
    memory_index.json  # derived semantic index (not in backups)
    player_character.json  # roleplay player's chosen hero card ({"id": ...})
    wallpaper.img      # optional per-story background picture
```

All files are written atomically (tmp + fsync + rename) and the storage
layer keeps rotating backups, recovering automatically from corruption.
Override the location with `--data-dir PATH` or `LOREWICK_DATA_DIR`.

## Tests

```bash
python3 tests/run_tests.py            # full suite
python3 tests/run_tests.py storage    # only modules matching "storage"
```

Always run the suite through `tests/run_tests.py`: it isolates a temporary
data directory. A bare `python3 -m unittest discover` used to touch (and
reset) the real `data/`; since 0.3.7 `server.storage` refuses to start under
`unittest` unless `LOREWICK_DATA_DIR` is set, so the wrong command now
fails loudly instead of damaging user data.

Zero dependencies, isolated temporary data directory, an in-process mock
model server for transport tests — nothing touches your real data or real
model servers. The i18n parity check runs the dictionary through `node`
(optional; the test skips gracefully without it).

## Development

The application itself stays zero-dependency; the tools below are optional
dev/CI aids and are never required to run Lorewick.

```bash
# tests — the only supported runner (it isolates the data directory)
python3 tests/run_tests.py [substring-filter]

# local CI: tests + JS syntax check (also wired into the git pre-push hook)
scripts/ci.sh

# cut a release ZIP — version comes from server/version.py, and data/
# (plus caches and secrets) can never leak into it
python3 scripts/build_release.py    # → releases/lorewick-<version>.zip
python3 scripts/eval_memory.py      # offline long-story memory eval stand

# style / types (config: pyproject.toml)
pip install --user ruff mypy coverage
ruff check server tests run.py
ruff format --check server tests run.py
mypy server   # incremental baseline; informational in CI until typing is done

# coverage: ci.sh reports it automatically; for a browsable review
coverage html -d coverage_html   # → coverage_html/index.html

# web lint (dev-only, Node 18+; the app itself stays zero-dependency)
npm ci               # installs the pinned dev tools from package-lock.json
npm run lint         # ESLint + Stylelint + html-validate
npm run audit:ui     # Playwright + axe: all tabs, light/dark, 320px (system Chrome)
npm run format       # Prettier for touched web files (not enforced repo-wide yet)
```

The visual standards (tokens, contrast thresholds, typography, spacing) are
documented in `DESIGN.md` and enforced by `tests/test_design.py`. The module
map and invariants live in `ARCHITECTURE.md`.

## Project layout

```
run.py               # entry point
server/              # stdlib-only backend (module map: ARCHITECTURE.md)
web/                 # vanilla JS/ESM frontend + CSS + locales (no build step)
tests/               # Python unittest suite (run through tests/run_tests.py)
web/js/tests/        # Node unit tests for pure frontend helpers
scripts/             # local CI, UI audit, release ZIP, eval stand, icons
ARCHITECTURE.md      # architecture, principles, audit checklist
DESIGN.md            # visual/accessibility standards
ROADMAP.md           # pending work and release rules
CHANGELOG.md         # release history
```

## License

MIT — see [LICENSE](LICENSE).
