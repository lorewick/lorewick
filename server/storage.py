"""Storage layer: atomic JSON files, operation journal, config, profiles.

Design principles (hardened, power-loss resilient):
- every write goes tmp -> fsync -> os.replace (atomic rename), so a power cut
  never leaves a half-written file;
- the previous good version is kept as .bak (rotated atomically as well)
  and used automatically when the main file turns out to be corrupt;
- every operation is appended to journal.jsonl (append + fsync) as an audit
  trail;
- profile ids are validated against a strict pattern before they ever reach
  the filesystem (anti path-traversal);
- the data directory is chmod 700 where possible (it may hold API keys).

Data layout:
    data/config.json            app settings (single, shared)
    data/profiles.json          profile registry {active, items:[...]}
    data/journal.jsonl          audit trail
    data/profiles/<id>/         one folder per story:
        history.json            chat transcript
        lorebook.json           world-knowledge entries
        wizard.json             wizard form state
        wizard_chat.json        wizard free-chat transcript
"""

import json
import os
import re
import shutil
import sys
import threading
import time
import uuid

from . import osutil, paths, prompts


def _refuse_real_data_under_unittest():
    """Fail loudly instead of letting a test runner write into ./data.

    Test isolation used to depend on ``tests/run_tests.py`` importing the
    ``tests`` package before any ``server.*`` module: a plain
    ``python -m unittest discover -s tests`` skipped that package, and the
    suite once overwrote a live profile and config (see CHANGELOG.md, 0.3.7).
    The check lives here, at the one place where the data directory is
    chosen, so every entry point is protected. Tests that need the real
    directory can still opt in explicitly with LOREWICK_DATA_DIR.
    """
    if os.environ.get("LOREWICK_DATA_DIR"):
        return
    if "unittest" not in sys.modules:
        return
    raise RuntimeError(
        "Refusing to use the real ./data directory under unittest. "
        "Run the suite with `python3 tests/run_tests.py`, or set "
        "LOREWICK_DATA_DIR to a temporary directory."
    )


_refuse_real_data_under_unittest()

# The data directory can be overridden (used by tests for isolation).
DATA_DIR = paths.resolve_data_dir()

# the lock file stays open for the whole process lifetime (P1-09)
_data_lock_fd = None
_data_lock_error = None


def acquire_data_lock():
    """Refuse to run a second instance on the same data/ (P1-09).

    JsonStore's threading locks do not cross processes: two servers with
    the same LOREWICK_DATA_DIR on different ports would silently
    overwrite each other's files. An exclusive, non-blocking flock on
    data/.lock prevents that; the OS releases it when the process exits
    or crashes, so no stale lock is ever left behind. Raises RuntimeError
    when another instance holds the lock.
    """
    global _data_lock_fd
    os.makedirs(DATA_DIR, exist_ok=True)
    fd = open(os.path.join(DATA_DIR, ".lock"), "a+")  # kept open on purpose (P1-09)
    try:
        osutil.lock_exclusive_nonblocking(fd)
    except OSError:
        fd.close()
        raise RuntimeError(
            "Lorewick is already running (lock file: "
            f"{os.path.join(DATA_DIR, '.lock')}). Stop the other instance or "
            "choose another data directory (--data-dir PATH or "
            "LOREWICK_DATA_DIR)."
        ) from None
    _data_lock_fd = fd
    return True


def ensure_data_lock():
    """Acquire the data-dir lock unless this process already holds it.

    Module import takes the lock before `_bootstrap()` can write anything
    (P1-09); a failure is remembered in `_data_lock_error` so `main()` can
    report it cleanly without having touched the data. Under `unittest` the
    import-time acquisition is skipped and tests call `acquire_data_lock()`
    explicitly when they exercise the lock.
    """
    if _data_lock_fd is not None:
        return True
    if _data_lock_error is not None:
        raise _data_lock_error
    return acquire_data_lock()


# P1-09: take the lock before anything below can write (config migration,
# profile bootstrap, active-profile activation). Under unittest the lock
# stays manual so tests can exercise it directly; a failure is remembered
# so main() reports it cleanly without having touched the data.
if "unittest" not in sys.modules:
    try:
        ensure_data_lock()
    except RuntimeError as e:
        _data_lock_error = e


def new_id(n: int = 12) -> str:
    """Short random hex id (collision chance is negligible at app scale)."""
    return uuid.uuid4().hex[:n]


class JsonStore:
    """One JSON file with locking, atomic writes and .bak recovery."""

    def __init__(self, name, default, directory=None):
        self.path = os.path.join(directory or DATA_DIR, name + ".json")
        self.bak_path = self.path + ".bak"
        self.default = default
        self._lock = threading.RLock()
        os.makedirs(DATA_DIR, exist_ok=True)
        self._data = self._load()

    def _load(self):
        """Read the file; fall back to the backup on corruption; else default."""
        for path in (self.path, self.bak_path):
            try:
                with open(path, encoding="utf-8") as f:
                    return json.load(f)
            except FileNotFoundError:
                continue
            except (json.JSONDecodeError, OSError):
                continue  # corrupt file — try .bak
        return json.loads(json.dumps(self.default))  # deep copy

    def get(self):
        with self._lock:
            return json.loads(json.dumps(self._data))

    def set(self, data):
        # P1-07: persist first, adopt into memory only on success — a failed
        # write (disk full, read-only dir) must not leave memory holding a
        # "saved" state the file never got.
        with self._lock:
            self._write_data(data)
            self._data = data

    def update(self, fn):
        """fn(mutates a copy); the copy replaces memory only after the write
        succeeded, so a failed write (or an exception inside fn) leaves both
        memory and disk untouched (P1-07)."""
        with self._lock:
            new = json.loads(json.dumps(self._data))
            fn(new)
            self._write_data(new)
            self._data = new

    def _write_data(self, data):
        tmp = self.path + ".tmp"
        # BE-14: the backup is rotated atomically too (tmp -> fsync ->
        # os.replace). Truncating .bak in place would leave a corrupt backup
        # behind after a power cut — exactly when it is needed most.
        bak_tmp = self.bak_path + ".tmp"
        try:
            with open(self.path, encoding="utf-8") as f:
                cur = f.read()
            # Only refresh the backup when the current file still parses: if
            # it is corrupt (power loss), the existing .bak is the good copy
            # and must not be overwritten with garbage.
            json.loads(cur)
            with open(bak_tmp, "w", encoding="utf-8") as f:
                f.write(cur)
                f.flush()
                os.fsync(f.fileno())
            # keep the backup's permissions identical to the main file's
            osutil.safe_chmod(bak_tmp, os.stat(self.path).st_mode & 0o777)
            os.replace(bak_tmp, self.bak_path)
        except (OSError, json.JSONDecodeError):
            # best effort: a failed .bak refresh must never break the main
            # write below; drop the half-written tmp, keep the old good .bak
            try:
                os.unlink(bak_tmp)
            except OSError:
                pass
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=1)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, self.path)
        except OSError:
            # never leave a half-written tmp file behind (P1-07)
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
        log_operation("write", os.path.basename(self.path))


class Journal:
    """Operation journal: append-only jsonl, fsync on every line.

    P2-06: size-based rotation — when the file would grow past max_bytes
    it is renamed to journal.jsonl.1 (older archives shift to .2, .3, …,
    the oldest beyond `keep` is dropped). Rotation happens inside the same
    lock as the append, and load_journal never rotates (step 2).
    """

    def __init__(self, path=None, max_bytes=1024 * 1024, keep=5):
        self.path = path or os.path.join(DATA_DIR, "journal.jsonl")
        self.max_bytes = max_bytes
        self.keep = keep
        self._lock = threading.Lock()
        os.makedirs(DATA_DIR, exist_ok=True)

    def log(self, op, detail=""):
        rec = {"ts": round(time.time(), 3), "op": op, "detail": str(detail)[:500]}
        line = json.dumps(rec, ensure_ascii=False) + "\n"
        with self._lock:
            try:
                size = os.path.getsize(self.path)
            except OSError:
                size = 0
            if self.max_bytes and size + len(line.encode("utf-8")) > self.max_bytes:
                self._rotate()
            with open(self.path, "a", encoding="utf-8") as f:
                f.write(line)
                f.flush()
                os.fsync(f.fileno())

    def _rotate(self):
        """journal.jsonl → .1 → .2 …; archives beyond `keep` are dropped.
        Best effort: a failed rotation must never break the append that
        follows it (the journal is an audit trail, not a database)."""
        try:
            oldest = f"{self.path}.{self.keep}"
            if os.path.exists(oldest):
                os.remove(oldest)
            for i in range(self.keep - 1, 0, -1):
                src = f"{self.path}.{i}"
                if os.path.exists(src):
                    os.replace(src, f"{self.path}.{i + 1}")
            if os.path.exists(self.path):
                os.replace(self.path, f"{self.path}.1")
        except OSError:
            pass


_journal = Journal()


def log_operation(op, detail=""):
    _journal.log(op, detail)


def load_journal(limit=200):
    try:
        with open(_journal.path, encoding="utf-8") as f:
            lines = f.readlines()[-limit:]
        return [json.loads(line) for line in lines]
    except (OSError, json.JSONDecodeError):
        return []


# --- config (single, shared by the whole app) ---

config_store = JsonStore(
    "config",
    {
        "version": 2,
        "api_url": "http://localhost:1234/v1",  # OpenAI-compatible endpoint
        "api_key": "",  # Bearer key for external APIs (OpenRouter/OpenAI etc.)
        "provider": "local",  # provider preset id (see PROVIDERS in web/js)
        "model": "",
        "lang": "en",  # UI language: "en" (default) or "ru"
        # Story language — the language the model writes in. "" (default) =
        # follow the interface "lang"; "en"/"ru" = an explicit override, so a
        # user can read the interface in one language and get the story in
        # another (e.g. English UI + Russian story).
        "story_lang": "",
        # Sampling: defaults tuned for literary prose — enough "warmth" without
        # mush. top_p and frequency_penalty suppress word/phrase repetition over
        # a long story.
        "temperature": 0.9,
        "top_p": 0.95,
        "frequency_penalty": 0.2,
        "max_tokens": 1024,
        # Stream tokens to the browser as they arrive (SSE). Servers that do not
        # support streaming fall back automatically (see llm.stream_chat).
        "stream": True,
        # Reasoning ("thinking") control — meaningful only for model families
        # that support it (server/reasoning.py detects by model id); None = not
        # set, nothing goes on the wire. "thinking" is the boolean switch of
        # hybrid template models, "reasoning_effort" the level of effort models.
        "thinking": None,
        "reasoning_effort": None,
        "mock": False,  # real model by default; mock is an explicit opt-in
        # Local network access (opt-in, see main.py _gate): when true the server
        # accepts LAN clients, and every /api/* call from them must carry the
        # access token. The token is generated on first enable and shown as a QR
        # code in Settings (Settings → Local network).
        "lan": False,
        "lan_token": "",
        # Language-neutral by design: the story language follows the "lang"
        # setting (style rules and exemplars in prompts.py are localized). The
        # default narrator role lives in prompts.py (single source of truth).
        "system_prompt": prompts.role_prompt("story", "en"),
        "max_history_msgs": 40,
        "max_story_chars": 4000,
        # Roleplay scene director: pick relevant present characters from the
        # story roster per turn instead of a fixed active cast (Part 1).
        "scene_director": True,
        # Auto spelling/insertion check: run the proofreader on every new
        # model reply before saving it (undo stays available per message).
        "auto_lang_check": False,
        # Roleplay scene descriptions (director beats): off / rare /
        # sometimes / often. Random with a cooldown so dialogue stays primary.
        "director_freq": "sometimes",
        # Voice URI/name for browser speechSynthesis; "" = auto by story lang.
        "tts_voice": "",
    },
)


# --- remembered connections ---
# Local server addresses the user connected to themselves (loopback only —
# the filter lives in scanner.remember). scan_local re-checks them, so an
# "eject" never loses a server the app has seen before. Most recent first.

connections_store = JsonStore("connections", [])


def remember_connection(url):
    """Add a URL to the remembered list (dedup, most recent first)."""
    url = str(url or "").strip().rstrip("/")
    if not url:
        return
    connections_store.update(lambda d: _remember_in(d, url))


def _remember_in(data, url):
    if url in data:
        data.remove(url)
    data.insert(0, url)
    del data[8:]  # keep the eight most recent


def _migrate_config():
    """Config migrations run at startup.

    Fills missing keys with defaults — only missing ones: values the user has
    chosen are never overwritten. (Lorewick starts from a clean v2 schema;
    older configs are not migrated here.)
    """
    cfg = config_store.get()
    changed = False
    filled = [k for k, v in config_store.default.items() if k not in cfg]
    for k in filled:
        cfg[k] = config_store.default[k]
    if filled:
        log_operation("config_migrate", "added defaults: " + ", ".join(filled))
        changed = True
    if cfg.get("version") != 2:
        cfg["version"] = 2
        changed = True
    if changed:
        config_store.set(cfg)
        log_operation("config_migrate", "done")


if _data_lock_error is None:
    _migrate_config()


# Supported interface/story locales. pt-BR is the only regional variant for
# now; aliases like "pt", "pt_br", "es-MX" normalize to the canonical code.
LANGS = (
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
)
_LOWER_LANGS = {code.lower(): code for code in LANGS}
_LANG_ALIASES = {
    "pt": "pt-BR",
    "pt-br": "pt-BR",
    "pt_br": "pt-BR",
    "en-us": "en",
    "en-gb": "en",
    "ru-ru": "ru",
    "es-es": "es",
    "es-mx": "es",
    "de-de": "de",
    "fr-fr": "fr",
    "it-it": "it",
    "pl-pl": "pl",
    "uk-ua": "uk",
    "tr-tr": "tr",
    "zh": "zh-Hans",
    "zh-cn": "zh-Hans",
    "zh-hans": "zh-Hans",
    "zh-sg": "zh-Hans",
    "ja-jp": "ja",
    "ko-kr": "ko",
    "id-id": "id",
}


def lang_code(value):
    """Canonical locale code (“en”, “pt-BR”, …) or None for unknown/empty."""
    raw = str(value or "").strip().replace("_", "-").lower()
    if not raw:
        return None
    if raw in _LANG_ALIASES:
        return _LANG_ALIASES[raw]
    if raw in _LOWER_LANGS:
        return _LOWER_LANGS[raw]
    base = raw.split("-")[0]
    if base in _LANG_ALIASES:
        return _LANG_ALIASES[base]
    return _LOWER_LANGS.get(base)


def normalize_lang(value):
    return lang_code(value) or "en"


def story_lang(cfg=None):
    """The language the model writes the story in.

    An explicit "story_lang" setting ("en"/"ru") wins; otherwise the story
    follows the interface "lang". Kept as one function so every story-facing
    call site (prompts, summarizer, extractor, wizard, mock) resolves the
    language identically."""
    cfg = cfg if cfg is not None else config_store.get()
    explicit = lang_code(cfg.get("story_lang"))
    if explicit:
        return explicit
    return normalize_lang(cfg.get("lang"))


# --- profiles (stories) ---
# Each profile is a separate folder data/profiles/<id>/ with its own
# history.json, lorebook.json, wizard.json, wizard_chat.json. The registry is
# data/profiles.json. All stores are atomic, so profiles survive a power loss.

# Chat modes: every profile is created in exactly one mode and keeps it for
# life (the mode decides prompts, wizard questions and the chat view):
# - "story":    the user writes the plot, the model plays it out as a book;
# - "roleplay": the user is a character in the world, the model is the GM.
MODES = ("story", "roleplay")


def normalize_mode(mode):
    """Valid mode id, or None when the value is not a known mode."""
    m = str(mode or "").strip().lower()
    return m if m in MODES else None


PROFILES_DIR = os.path.join(DATA_DIR, "profiles")
_registry_lock = threading.RLock()
_registry = JsonStore("profiles", {"active": "", "items": []})

# A profile id is "p" + 8 hex chars. Anything else is rejected before it can
# reach the filesystem — an id like "../../x" would otherwise escape
# PROFILES_DIR and let a request create or DELETE arbitrary directories.
_PID_RE = re.compile(r"^p[0-9a-f]{8}$")


def _valid_pid(pid):
    return isinstance(pid, str) and bool(_PID_RE.match(pid)) and _profile_exists(pid)


def _profile_dir(pid):
    d = os.path.join(PROFILES_DIR, pid)
    os.makedirs(d, exist_ok=True)
    return d


def _profile_exists(pid):
    with _registry_lock:
        return any(p["id"] == pid for p in _registry.get()["items"])


def _new_profile_id(data):
    """BE-15: 32-bit ids collide at library scale (~1% at 10k items) and a
    collision used to silently overwrite an existing profile. Regenerate
    until neither the registry nor the profiles directory knows the id."""
    taken = {str(i.get("id")) for i in (data.get("items") or [])}
    while True:
        pid = "p" + uuid.uuid4().hex[:8]
        if pid not in taken and not os.path.isdir(os.path.join(PROFILES_DIR, pid)):
            return pid


def _bootstrap():
    """First start: make sure at least one profile exists and is active.
    Also backfills the "mode" field on early profiles (all story mode)."""
    if _data_lock_error is not None:
        return  # another instance owns this data dir — never write to it
    with _registry_lock:
        data = _registry.get()
        filled = False
        if not data.get("items"):
            pid = _new_profile_id(data)
            data["items"] = [
                {
                    "id": pid,
                    "name": "New story",
                    "mode": "story",
                    "created": round(time.time(), 3),
                    "last_opened": round(time.time(), 3),
                }
            ]
            data["active"] = pid
            _registry.set(data)
            _profile_dir(pid)
            log_operation("profile_bootstrap", pid)
        elif not data.get("active") or not _profile_exists(data["active"]):
            data["active"] = data["items"][0]["id"]
            _registry.set(data)
        legacy_persona = False
        legacy_persona_file = False
        for p in data.get("items") or []:
            if not normalize_mode(p.get("mode")):
                p["mode"] = "story"
                filled = True
            if "persona_name" in p:
                p.pop("persona_name", None)
                filled = True
                legacy_persona = True
            pid = p.get("id")
            if isinstance(pid, str) and _valid_pid(pid):
                try:
                    os.remove(os.path.join(PROFILES_DIR, pid, "persona.png"))
                except OSError:
                    pass
                else:
                    legacy_persona_file = True
        if filled:
            _registry.set(data)
        if legacy_persona or legacy_persona_file:
            log_operation(
                "profile_persona_cleanup", "removed legacy persona fields/files"
            )


# P1-09: _bootstrap() above already ran after the lock was taken at import;
# if the lock failed, skip the activation write too (main() will exit).
if _data_lock_error is None:
    _bootstrap()


def list_profiles():
    """Profile list: active first, the rest by creation date."""
    _bootstrap()
    data = _registry.get()
    active = data.get("active") or ""
    return sorted(
        data["items"],
        key=lambda p: (
            p["id"] != active,
            -(p.get("last_opened") or 0),
            p.get("created") or 0,
        ),
    )


def active_profile_id():
    return _registry.get().get("active") or ""


def get_profile(pid):
    """One profile item by id, or None (P2-07: the single lookup helper
    every per-profile getter goes through). Bootstraps first, exactly like
    the list_profiles()-based lookups it replaces."""
    _bootstrap()
    for p in _registry.get().get("items", []):
        if p.get("id") == pid:
            return p
    return None


def profile_name(pid):
    p = get_profile(pid)
    return (p.get("name") or pid) if p else pid


def create_profile(name, mode="story"):
    """Creates a profile in the given chat mode and activates it.

    mode must be one of MODES ("story" | "roleplay") — an invalid mode is a
    programming error, not a user choice, so it raises ValueError (→ 400)."""
    m = normalize_mode(mode)
    if not m:
        raise ValueError(f"unknown chat mode: {mode!r} (expected one of {MODES})")
    name = (name or "").strip()[:120] or (
        "New story" if m == "story" else "New roleplay"
    )
    with _registry_lock:
        data = _registry.get()
        pid = _new_profile_id(data)
        data["items"].append(
            {
                "id": pid,
                "name": name,
                "mode": m,
                "created": round(time.time(), 3),
                "last_opened": round(time.time(), 3),
            }
        )
        data["active"] = pid
        _registry.set(data)
    _profile_dir(pid)
    log_operation("profile_create", f"{pid} ({name}, mode={m})")
    return pid


def profile_mode(pid):
    """The chat mode of a profile ("story" when unset — see _bootstrap)."""
    p = get_profile(pid)
    if p is None:
        return "story"
    return normalize_mode(p.get("mode")) or "story"


def active_mode():
    """The chat mode of the currently active profile."""
    return profile_mode(active_profile_id())


# --- appearance: palette style + wallpaper (bound to a profile) ---
# Both belong to the story, not to the browser: a backup carries them, and
# switching profiles switches the look. The palette is a registry field; the
# wallpaper is a binary file (wallpaper.img) next to the profile's JSON files
# plus a pan offset in the registry.

# Palette styles, in display order — the FIRST one is the default. Keep in
# sync with PALETTES in web/js/views/settings.js and the [data-palette]
# blocks in web/css/style.css.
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

# Wallpapers are re-encoded in the browser before upload (longest side 1920px,
# JPEG), so real files stay far below the cap; the cap is a flood guard.
WALLPAPER_MAX_BYTES = 8 * 1024 * 1024
WALLPAPER_FILENAME = "wallpaper.img"
# Pan offsets are pixels; the client clamps them to the viewport when it
# renders, so this is only a sanity bound on what gets stored.
PAN_MAX = 4000
# Wallpaper zoom multiplier over the cover fit (the settings slider sends
# 50–200 %). 1.0 is the picture exactly filling the smaller screen axis.
SCALE_MIN = 0.5
SCALE_MAX = 2.0


def image_mime(data):
    """MIME type from magic bytes, or None for anything not a known image
    format (JPEG / PNG / GIF / WebP — the formats a browser can render)."""
    if not isinstance(data, (bytes, bytearray)) or len(data) < 12:
        return None
    d = bytes(data[:12])
    if d.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if d.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if d.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    if d[:4] == b"RIFF" and d[8:12] == b"WEBP":
        return "image/webp"
    return None


def _update_item(pid, fn):
    """Apply fn(item) to one registry entry (under the registry lock)."""
    with _registry_lock:
        data = _registry.get()
        for p in data["items"]:
            if p["id"] == pid:
                fn(p)
                break
        _registry.set(data)


def profile_palette(pid):
    """Palette style of a profile — "everyday" when unset/unknown."""
    p = get_profile(pid)
    if p is None:
        return "everyday"
    pal = p.get("palette")
    return pal if pal in PALETTES else "everyday"


def set_profile_palette(pid, palette):
    """Bind a palette style to a profile. Unknown ids raise ValueError."""
    if not _valid_pid(pid):
        raise ValueError(f"unknown profile id: {pid!r}")
    if palette not in PALETTES:
        raise ValueError(f"unknown palette: {palette!r} (expected one of {PALETTES})")
    _update_item(pid, lambda p: p.__setitem__("palette", palette))
    log_operation("profile_palette", f"{pid}: {palette}")
    return palette


def _pan_int(v):
    try:
        v = int(v)
    except (TypeError, ValueError):
        return 0
    return max(-PAN_MAX, min(PAN_MAX, v))


def _scale_float(v):
    try:
        v = float(v)
    except (TypeError, ValueError):
        return 1.0
    return max(SCALE_MIN, min(SCALE_MAX, v))


def _wp_update(pid, fn):
    """Merge fn(dict) into the profile's wallpaper meta (x/y/scale live in
    one dict, so a pan press must not drop the zoom and vice versa)."""
    if not _valid_pid(pid):
        raise ValueError(f"unknown profile id: {pid!r}")

    def upd(p):
        w = p.get("wallpaper")
        w = dict(w) if isinstance(w, dict) else {}
        fn(w)
        p["wallpaper"] = w

    _update_item(pid, upd)


def profile_pan(pid):
    """Wallpaper pan offset {x, y} in pixels (0, 0 when unset)."""
    p = get_profile(pid)
    if p is None:
        return {"x": 0, "y": 0}
    w = p.get("wallpaper")
    if isinstance(w, dict):
        return {"x": _pan_int(w.get("x")), "y": _pan_int(w.get("y"))}
    return {"x": 0, "y": 0}


def set_profile_pan(pid, x, y):
    """Store the wallpaper pan offset (clamped to ±PAN_MAX). Not journaled:
    every arrow press would otherwise spam the audit trail. The zoom is kept."""

    def upd(w):
        w["x"] = _pan_int(x)
        w["y"] = _pan_int(y)

    _wp_update(pid, upd)
    return profile_pan(pid)


def profile_scale(pid):
    """Wallpaper zoom multiplier (1.0 when unset or unknown)."""
    p = get_profile(pid)
    if p is None:
        return 1.0
    w = p.get("wallpaper")
    if isinstance(w, dict):
        return _scale_float(w.get("scale"))
    return 1.0


def set_profile_scale(pid, scale):
    """Store the wallpaper zoom (clamped to SCALE_MIN..SCALE_MAX). Not
    journaled, like the pan offset."""
    _wp_update(pid, lambda w: w.__setitem__("scale", _scale_float(scale)))
    return profile_scale(pid)


def wallpaper_path(pid):
    return os.path.join(_profile_dir(pid), WALLPAPER_FILENAME)


def save_wallpaper(pid, data):
    """Store wallpaper bytes for a profile (atomic tmp→fsync→replace).
    Validates size and magic bytes; returns the MIME type."""
    if not _valid_pid(pid):
        raise ValueError(f"unknown profile id: {pid!r}")
    if not isinstance(data, (bytes, bytearray)) or not data:
        raise ValueError("empty wallpaper")
    if len(data) > WALLPAPER_MAX_BYTES:
        raise ValueError(f"wallpaper too large (limit {WALLPAPER_MAX_BYTES} bytes)")
    mime = image_mime(data)
    if mime is None:
        raise ValueError("unsupported image format (JPEG, PNG, GIF or WebP expected)")
    path = wallpaper_path(pid)
    tmp = path + ".tmp"
    with open(tmp, "wb") as f:
        f.write(bytes(data))
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)
    log_operation("wallpaper_set", f"{pid} ({mime}, {len(data)} bytes)")
    return mime


def read_wallpaper(pid):
    """Wallpaper bytes of a profile, or None when it has none."""
    try:
        with open(wallpaper_path(pid), "rb") as f:
            return f.read()
    except OSError:
        return None


def clear_wallpaper(pid):
    """Delete the profile's wallpaper file. Returns True when one existed."""
    if not _valid_pid(pid):
        raise ValueError(f"unknown profile id: {pid!r}")
    path = wallpaper_path(pid)
    existed = os.path.exists(path)
    try:
        os.unlink(path)
    except OSError:
        pass
    if existed:
        log_operation("wallpaper_clear", pid)
    return existed


def rename_profile(pid, name):
    name = (name or "").strip()[:120]
    if not name or not _valid_pid(pid):
        return None
    with _registry_lock:
        data = _registry.get()
        for p in data["items"]:
            if p["id"] == pid:
                p["name"] = name
                break
        _registry.set(data)
    log_operation("profile_rename", f"{pid} -> {name}")
    return name


def delete_profile(pid):
    """Delete a profile entirely. If the active one is removed, the first
    remaining profile is activated; the app always keeps at least one story,
    so deleting the last one creates a fresh replacement."""
    if not _valid_pid(pid):
        raise ValueError(f"unknown profile id: {pid!r}")
    with _registry_lock:
        data = _registry.get()
        data["items"] = [p for p in data["items"] if p["id"] != pid]
        if data.get("active") == pid:
            data["active"] = data["items"][0]["id"] if data["items"] else ""
        _registry.set(data)
    shutil.rmtree(os.path.join(PROFILES_DIR, pid), ignore_errors=True)
    if os.path.exists(os.path.join(PROFILES_DIR, pid)):
        log_operation("profile_delete_err", f"folder still present: {pid}")
    log_operation("profile_delete", pid)
    _bootstrap()
    return active_profile_id()


def read_profile_file(pid, name):
    """Read a profile file (e.g. "lorebook") without activating the profile."""
    if not _valid_pid(pid):
        raise ValueError(f"unknown profile id: {pid!r}")
    return JsonStore(name, [], _profile_dir(pid)).get()


def copy_lorebook(src_pid, dst_pid, include_stories=True):
    """Copies the lorebook of the source profile into the target profile.

    The target entries are replaced — for a freshly created story this means
    "start from the source lorebook". The copy is fully independent: content,
    keys and tags are preserved, but later edits in either profile never
    affect the other. Story chapters (entries tagged "story") are copied
    only when include_stories is set. Returns the number of entries copied.
    """
    entries = read_profile_file(src_pid, "lorebook")
    if not _profile_exists(dst_pid):
        raise ValueError(f"profile not found: {dst_pid}")
    if src_pid == dst_pid:
        raise ValueError("source and target must be different profiles")
    if not include_stories:
        entries = [e for e in entries if "story" not in (e.get("tags") or [])]
    # If the live in-memory store is bound to the target profile, write through
    # it (memory and disk stay in sync); otherwise write the file directly —
    # activate_profile() re-reads it from disk on the next switch.
    dst_dir = _profile_dir(dst_pid)
    if lorebook_store is not None and os.path.normcase(
        os.path.realpath(lorebook_store.path)
    ) == os.path.normcase(os.path.realpath(os.path.join(dst_dir, "lorebook.json"))):
        lorebook_store.set(entries)
    else:
        JsonStore("lorebook", [], dst_dir).set(entries)
    log_operation("lorebook_copy", f"{src_pid} -> {dst_pid}: {len(entries)} entries")
    return len(entries)


# --- active stores of the current profile (re-bound on profile switch) ---

history_store = None
lorebook_store = None
wizard_store = None
wizard_chat_store = None
character_store = None  # {"id": ...} — the active character card of a profile
recap_store = None  # automatic story recap (recap.json, version 1)
memory_index_store = None  # derived semantic index (never in backups)
story_characters_store = None  # card ids added to this story (local cast)
scene_store = None  # current scene: present character ids + location
memory_store = None  # structured story memory: scenes, states, threads (Part 4)
player_character_store = None  # chosen player character card id for roleplay

_WIZARD_DEFAULT = {"active": False, "step": 0, "answers": {}, "finished": False}
RECAP_DEFAULT = {"version": 1, "text": "", "covered_id": "", "updated": 0.0}
RECAP_MAX_CHARS = 4000
SCENE_DEFAULT = {
    "version": 1,
    "initialized": False,
    "present": [],
    "location": "",
    "time": "",
    "updated": 0.0,
}
MEMORY_DEFAULT = {
    "version": 1,
    "last_msg_id": "",
    "scenes": [],
    "chapters": [],
    "characters": {},
    "threads": [],
    "source_msg_ids": {},
    "last_scene": {"present": [], "location": ""},
    "updated": 0.0,
}
MEMORY_INDEX_DEFAULT = {
    "version": 1,
    "embed_sig": "",
    "embed_model": "",
    "dim": 0,
    "failed_at": 0.0,
    "chunks": [],
}


def activate_profile(pid: str) -> None:
    """Make profile pid current: the stores point at its folder."""
    global history_store, lorebook_store, wizard_store, wizard_chat_store
    global character_store, recap_store, memory_index_store, story_characters_store
    global scene_store, memory_store, player_character_store
    if _data_lock_error is not None:
        raise _data_lock_error
    if not pid:
        _bootstrap()
        pid = active_profile_id()
    if not _valid_pid(pid):
        raise ValueError(f"unknown profile id: {pid!r}")
    d = _profile_dir(pid)
    history_store = JsonStore("history", [], d)
    lorebook_store = JsonStore("lorebook", [], d)
    wizard_store = JsonStore("wizard", dict(_WIZARD_DEFAULT), d)
    wizard_chat_store = JsonStore("wizard_chat", [], d)
    character_store = JsonStore("character", {"id": ""}, d)
    recap_store = JsonStore("recap", dict(RECAP_DEFAULT), d)
    memory_index_store = JsonStore("memory_index", dict(MEMORY_INDEX_DEFAULT), d)
    story_characters_store = JsonStore("story_characters", [], d)
    scene_store = JsonStore("scene", dict(SCENE_DEFAULT), d)
    memory_store = JsonStore("memory", dict(MEMORY_DEFAULT), d)
    player_character_store = JsonStore("player_character", {"id": ""}, d)
    with _registry_lock:
        data = _registry.get()
        data["active"] = pid
        for p in data["items"]:
            if p["id"] == pid:
                p["last_opened"] = round(time.time(), 3)
        _registry.set(data)
    log_operation("profile_switch", pid)


if _data_lock_error is None:
    activate_profile(active_profile_id())


# --- automatic story recap (per-profile recap.json) ---


def get_recap():
    if recap_store is None:
        return dict(RECAP_DEFAULT)
    return recap_store.get()


def set_recap(text, covered_id):
    if recap_store is None:
        raise RuntimeError("no active profile")
    data = {
        "version": 1,
        "text": str(text or "")[:RECAP_MAX_CHARS],
        "covered_id": str(covered_id or ""),
        "updated": time.time(),
    }
    recap_store.set(data)
    return data


def clear_recap():
    if recap_store is None:
        return dict(RECAP_DEFAULT)
    data = dict(RECAP_DEFAULT)
    recap_store.set(data)
    return data


def recap_for(pid):
    """Read another profile's recap without touching the active store."""
    if not _valid_pid(pid):
        return dict(RECAP_DEFAULT)
    return JsonStore("recap", dict(RECAP_DEFAULT), _profile_dir(pid)).get()


# --- history helpers ---


def append_message(
    role: str,
    content: str,
    store=None,  # deliberately untyped: history_store starts as None at import
    **extra: object,
) -> dict[str, object]:
    """Append a transcript message with id+ts. The full history is kept;
    max_history_msgs is only the model window (see recent_messages).

    Returns the stored message (deep copy). Every message gets a stable id —
    the frontend addresses messages by it (edit/delete/regenerate).
    """
    store = store if store is not None else history_store
    msg = {
        "id": new_id(),
        "role": role,
        "content": content,
        "ts": round(time.time(), 3),
    }
    msg.update(extra)
    store.update(lambda d: d.append(msg))
    return msg


def recent_messages(history, limit):
    """The last `limit` messages (all when limit <= 0) — the model window."""
    if not history:
        return []
    try:
        n = int(limit)
    except (TypeError, ValueError):
        n = 40
    if n <= 0:
        return list(history)
    return list(history[-n:])


def find_message_index(history: list[dict[str, object]], ref: object) -> int:
    """Resolve a message reference to an index: by id (str) or index (int).

    Raises ValueError when the message does not exist. Ids win over indexes —
    an id is stable, an index shifts when history is trimmed.
    """
    if isinstance(ref, str) and ref:
        for i, m in enumerate(history):
            if m.get("id") == ref:
                return i
        raise ValueError("message not found")
    try:
        idx = int(str(ref))
    except (TypeError, ValueError):
        raise ValueError("message not found") from None
    if not (0 <= idx < len(history)):
        raise ValueError("message not found")
    return idx


# The data directory may hold the API key (config.json) — keep it private
# to the owner where the filesystem allows it.
osutil.safe_chmod(DATA_DIR, 0o700)
