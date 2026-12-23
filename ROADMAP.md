# Lorewick — roadmap

A living document: it lists only what is **not done yet**, plus the rules by
which the project evolves. Completed work is recorded in `CHANGELOG.md`.
Architecture and invariants live in `ARCHITECTURE.md`, visual standards in
`DESIGN.md`.

## State

Phases 1–7 are closed (0.4.1–0.4.29 and later releases up to the current
version in `server/version.py`): automatic and semantic memory, the lorebook,
variants/search/EPUB, phone/Windows/PWA, read-aloud and dictation, scene,
director, actor sub-agents, structured memory and the eval bench, plus
localization into 14 languages and interface unification. The base version
of phase 7 is `v0.4.25`; parts 1–4 (scene, Part 2 — actor sub-agents, UI and
memory) are complete and described in `CHANGELOG.md`.

## Release numbering

Versions use the `0.4.XX` format: a two-digit patch number at the end (for
example, `0.4.07` / `0.4.49`). While the project is in the `0.x` line:

- **PATCH (`0.4.XX → 0.4.YY`)** — the next fix/small step with
  backward-compatible changes and data;
- **MINOR (`0.4.XX → 0.5.0`)** — only for a major milestone (a noticeable
  change in capabilities or data format);
- **MAJOR (`1.0.0`)** — a stable release once the data format and public
  interface are fixed.

The version lives in `server/version.py` (`APP_VERSION`) and is synchronized
with `pyproject.toml` and `web/sw.js`; the release ZIP is
`releases/lorewick-<version>.zip`.

## Change rules

- the core is Python stdlib + vanilla JS, with no pip/npm runtime
  dependencies;
- everything external (models, embeddings, images, TTS) is optional and
  only through an already configured OpenAI-compatible HTTP endpoint or
  browser APIs;
- strict CSP: no CDN, external fonts or external scripts;
- new settings only when mandatory or genuinely necessary; hide them in the
  collapsed "Advanced settings" block where possible and keep the main
  screen and first-run flow uncluttered; everything else works with sensible
  defaults;
- the `data/` and backup formats are versioned; old copies stay readable;
- one task = one small commit with tests, a green `scripts/ci.sh` and an
  entry in `CHANGELOG.md`.

## Deferred / not now

- accounts and multi-user support, cloud sync, telemetry;
- encrypting the whole `data/` directory on disk (currently only exported
  backups are encrypted) — a separate decision about keys and unlocking;
- heavy libraries (vector databases, memory frameworks, UI frameworks);
- illustration generation via an external image endpoint and local TTS/STT
  servers (Kokoro/Piper/Whisper) — not required for the core and not part of
  the base flow; if they arrive, only in advanced settings and off by
  default;
- MCP/plugins and a stdio tool client — tools connect to the LLM server
  separately, while the core stays simple;
- native mobile apps, a content marketplace, MCP as a foundation.

## Working order

Risky experiments are recorded here before code; every step is a separate
commit with tests and a version. Before starting a large task, check
`ARCHITECTURE.md`: violating its principles requires a separate discussion
and an update to that document.
