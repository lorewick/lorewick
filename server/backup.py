"""Full-data backup: every chat and lorebook in ONE file, optionally encrypted.

The format ("lorewick-backup", version 2) is deliberately simple and
versioned so that future releases of the app can always restore old backups
(version 1 files — without the character library and the config — are read
by the same code):

An UNENCRYPTED backup is a plain ZIP archive (deflate), openable by any tool.
It contains:

    manifest.json      format + version + app info + profile list + counts
    profiles.json      profile registry snapshot (items; "active" is ignored)
    connections.json   remembered model-server URLs
    config.json        app settings WITHOUT the API key (it is never archived)
    characters/<cid>.json   character card library (SillyTavern V2 specs)
    characters/<cid>.png    optional portrait from an imported PNG card
    profiles/<id>/history.json      chat transcript
    profiles/<id>/lorebook.json     world-knowledge entries
    profiles/<id>/wizard.json       wizard form state
    profiles/<id>/wizard_chat.json  wizard free-chat transcript
    profiles/<id>/wallpaper.img     wallpaper image (binary; palette and the
                                    pan offset ride along in the registry)

An ENCRYPTED backup wraps the same ZIP in a small container:

    magic    b"CHMBKUP\\x01"            8 bytes: tag + container version
    flags    1 byte                     0x01 = encrypted payload
    salt     16 bytes                   PBKDF2 salt
    iters    4 bytes, big-endian uint   PBKDF2-HMAC-SHA256 iteration count
                                       (untrusted; bounded 100k..2M before use)
    nonce    16 bytes                   keystream nonce
    ct       N bytes                    ZIP bytes XOR keystream
    mac      32 bytes                   HMAC-SHA256 over everything above

Crypto is stdlib-only (the zero-dependency invariant allows no AES library):

    material  = PBKDF2-HMAC-SHA256(password, salt, iters)
    enc_key   = HMAC-SHA256(material, b"lorewick-enc-v1")
    mac_key   = HMAC-SHA256(material, b"lorewick-mac-v1")
    keystream = HMAC-SHA256(enc_key, nonce || counter) concatenated

HMAC-SHA256 is a PRF, so counter-mode use of it is a sound stream cipher for
this purpose; the MAC is encrypt-then-MAC and is verified BEFORE anything is
decrypted, so a wrong password or any tampering is detected cleanly.

Scope: story content, the character library and the app settings (minus the
API key). The operation journal and LAN settings are NOT exported; import
adds the archived profiles as new chats — it never overwrites existing data,
the archived config fills only default/missing keys, archived cards join the
global library (exact duplicates are skipped), and the active profile is
restored afterwards.
"""

import hashlib
import hmac
import io
import json
import os
import re
import secrets
import struct
import time
import zipfile
from datetime import UTC, datetime

from . import characters, locale_pack, lorebook, osutil, storage
from .version import APP_VERSION

FORMAT = "lorewick-backup"
VERSION = 2  # v2 adds the character library + config;
# v1 files (without them) are still readable
MAGIC = b"CHMBKUP\x01"  # tag + container version
_KDF_ITERATIONS = 600_000  # PBKDF2-HMAC-SHA256 rounds for backups
# The iteration count is read from an untrusted header. Bound it BEFORE
# running PBKDF2: a crafted file must not be able to pin a CPU core for hours
# (huge count) or silently weaken the KDF to a single round (tiny count).
_KDF_MIN_ITERATIONS = 100_000
_KDF_MAX_ITERATIONS = 2_000_000
_MAX_PROFILES = 1000
_MAX_MEMBERS = 5000  # zip members (anti zip-bomb)
_MAX_TOTAL_UNCOMPRESSED = 512 * 1024 * 1024
_MAX_MEMBER_UNCOMPRESSED = 64 * 1024 * 1024
_PROFILE_FILES = (
    "history",
    "lorebook",
    "wizard",
    "wizard_chat",
    "character",
    "player_character",
    "story_characters",
    "recap",
    "scene",
    "memory",
)
_PROFILE_PATH_RE = re.compile(r"^profiles/([^/]+)/([a-z_]+)\.json$")
# wallpaper images are binary members (not JSON) — handled beside
# _PROFILE_FILES
_WALLPAPER_PATH_RE = re.compile(r"^profiles/([^/]+)/wallpaper\.img$")
# character cards live in their own folder (global library, not per profile)
_CHARACTER_PATH_RE = re.compile(r"^characters/([^/]+)\.json$")
_CHARACTER_AVATAR_PATH_RE = re.compile(r"^characters/([^/]+)\.png$")
# a well-formed library card id (mirror of characters._CID_RE): archived
# character bindings are only trusted when they look like one (P1-18)
_CID_LIKE = re.compile(r"^c[0-9a-f]{8}$")
# config keys that never travel in a backup: the schema version, the API key
# (a secret), and LAN infrastructure (token/bind are machine-local)
_CONFIG_EXCLUDE = ("version", "api_key", "lan", "lan_token")


class BackupError(Exception):
    """Anything wrong with a backup file: format, password, tampering, limits."""


# ---------------------------------------------------------------- crypto


def _validate_kdf_iterations(iters):
    """Reject an absurd/weak work factor from an untrusted header.

    The check happens before PBKDF2: 2^32-1 rounds would keep a worker busy
    for hours, and 1 round would make the password trivial to brute-force.
    """
    if not (_KDF_MIN_ITERATIONS <= iters <= _KDF_MAX_ITERATIONS):
        raise BackupError(
            f"unsupported backup KDF work factor: {iters} "
            f"(expected {_KDF_MIN_ITERATIONS}..{_KDF_MAX_ITERATIONS})"
        )


def _derive_keys(password, salt, iters):
    """Password → (encryption key, MAC key), domain-separated."""
    material = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iters)
    enc_key = hmac.new(material, b"lorewick-enc-v1", hashlib.sha256).digest()
    mac_key = hmac.new(material, b"lorewick-mac-v1", hashlib.sha256).digest()
    return enc_key, mac_key


def _xor_keystream(enc_key, nonce, data):
    """data XOR HMAC-SHA256-CTR keystream (symmetric: encrypt == decrypt)."""
    n = len(data)
    out = bytearray(data)
    blocks = (n + 31) // 32
    for i in range(blocks):
        pos = i * 32
        chunk = data[pos : pos + 32]
        ks = hmac.new(enc_key, nonce + struct.pack(">I", i), hashlib.sha256).digest()
        x = int.from_bytes(chunk, "big") ^ int.from_bytes(ks, "big")
        x &= (1 << (len(chunk) * 8)) - 1  # last chunk may be partial
        out[pos : pos + len(chunk)] = x.to_bytes(len(chunk), "big")
    return bytes(out)


def is_encrypted(data):
    """True when the bytes start with the encrypted-container magic."""
    return isinstance(data, (bytes, bytearray)) and bytes(data[: len(MAGIC)]) == MAGIC


def _encrypt(zip_bytes, password):
    salt = secrets.token_bytes(16)
    nonce = secrets.token_bytes(16)
    header = MAGIC + b"\x01" + salt + struct.pack(">I", _KDF_ITERATIONS) + nonce
    enc_key, mac_key = _derive_keys(password, salt, _KDF_ITERATIONS)
    ct = _xor_keystream(enc_key, nonce, zip_bytes)
    mac = hmac.new(mac_key, header + ct, hashlib.sha256).digest()
    return header + ct + mac


# ---------------------------------------------------------------- export


def _read_json_file(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, json.JSONDecodeError):
        return None  # missing or corrupt — skipped from the archive


def _store_is_bound_to(store, pid, name):
    """True when the live in-memory store really is this profile's file.
    create_profile() activates a profile WITHOUT re-binding the stores (only
    activate_profile() does), so a stale binding would otherwise silently
    export another profile's content — the backup must never do that."""
    if store is None:
        return False
    want = os.path.join(storage.PROFILES_DIR, pid, name + ".json")
    return os.path.normcase(os.path.realpath(store.path)) == os.path.normcase(
        os.path.realpath(want)
    )


def _read_profile_files(pid):
    """Parsed content of the profile's files. The active profile is read from
    its in-memory stores (guaranteed current — and it may hold recovered data
    when the main file is corrupt and .bak was loaded); the others from disk
    (every write is atomic and synchronous, so disk is current there too)."""
    active = storage.active_profile_id()
    stores = {
        "history": storage.history_store,
        "lorebook": storage.lorebook_store,
        "wizard": storage.wizard_store,
        "wizard_chat": storage.wizard_chat_store,
        "character": storage.character_store,  # P1-18: the card binding too
        "player_character": storage.player_character_store,
        "story_characters": storage.story_characters_store,
        "recap": storage.recap_store,
        "scene": storage.scene_store,
        "memory": storage.memory_store,
    }
    out = {}
    d = os.path.join(storage.PROFILES_DIR, pid)
    for name in _PROFILE_FILES:
        store = stores.get(name)
        if pid == active and _store_is_bound_to(store, pid, name):
            out[name] = store.get()
        else:
            content = _read_json_file(os.path.join(d, name + ".json"))
            if content is not None:
                out[name] = content
    return out


def _build_zip():
    """Collect the data dir into ZIP bytes + the manifest. Raises BackupError
    only on internal inconsistencies (e.g. unreadable registry)."""
    profiles = storage.list_profiles()
    if len(profiles) > _MAX_PROFILES:
        raise BackupError(f"too many profiles to export (limit {_MAX_PROFILES})")
    items, files_all, wallpapers = [], {}, {}
    counts = {"messages": 0, "lorebook_entries": 0}
    for p in profiles:
        pid = p["id"]
        files = _read_profile_files(pid)
        for fname, content in files.items():
            files_all[f"profiles/{pid}/{fname}.json"] = content
        history = files.get("history")
        lorebook = files.get("lorebook")
        counts["messages"] += len(history) if isinstance(history, list) else 0
        counts["lorebook_entries"] += len(lorebook) if isinstance(lorebook, list) else 0
        item = {
            "id": pid,
            "name": p.get("name") or pid,
            "mode": storage.normalize_mode(p.get("mode")) or "story",
            "created": p.get("created"),
            "last_opened": p.get("last_opened"),
        }
        # appearance travels with the story: palette style + pan offset are
        # registry fields; the picture itself goes in as a binary member below
        if p.get("palette") in storage.PALETTES:
            item["palette"] = p["palette"]
        if isinstance(p.get("wallpaper"), dict):
            item["wallpaper"] = {
                "x": p["wallpaper"].get("x", 0),
                "y": p["wallpaper"].get("y", 0),
                "scale": storage._scale_float(p["wallpaper"].get("scale")),
            }
        items.append(item)
        wp = storage.read_wallpaper(pid)
        if wp:
            wallpapers[pid] = wp
    manifest = {
        "format": FORMAT,
        "version": VERSION,
        "app": "Lorewick",
        "app_version": APP_VERSION,
        "created": datetime.now(UTC).isoformat(timespec="seconds"),
        "profiles": [
            {"id": it["id"], "name": it["name"], "mode": it["mode"]} for it in items
        ],
        "counts": counts,
    }
    # the character library travels with the backup (cards are irreplaceable
    # user content); each card is stored as its plain V2 spec JSON
    card_members = {}
    avatar_members = {}
    for c in characters.list_cards():
        try:
            card_members[f"characters/{c['id']}.json"] = characters.get_card(c["id"])[
                "card"
            ]
        except ValueError:
            continue  # unreadable card — skipped, never fatal
        avatar = characters.read_avatar(c["id"])
        if avatar:
            avatar_members[c["id"]] = avatar
    counts["characters"] = len(card_members)
    counts["avatars"] = len(avatar_members)
    manifest["counts"] = counts
    # settings travel too, minus the API key (a secret) and LAN infrastructure
    cfg_archived = {
        k: v for k, v in storage.config_store.get().items() if k not in _CONFIG_EXCLUDE
    }
    registry = {"active": "", "items": items}
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=1))
        z.writestr("profiles.json", json.dumps(registry, ensure_ascii=False, indent=1))
        z.writestr(
            "connections.json",
            json.dumps(storage.connections_store.get(), ensure_ascii=False),
        )
        z.writestr(
            "config.json", json.dumps(cfg_archived, ensure_ascii=False, indent=1)
        )
        for name in sorted(card_members):
            z.writestr(
                name, json.dumps(card_members[name], ensure_ascii=False, indent=1)
            )
        for cid in sorted(avatar_members):
            z.writestr(f"characters/{cid}.png", avatar_members[cid])
        for name in sorted(files_all):
            z.writestr(name, json.dumps(files_all[name], ensure_ascii=False, indent=1))
        for pid, wp in sorted(wallpapers.items()):
            z.writestr(f"profiles/{pid}/wallpaper.img", wp)
    return buf.getvalue(), manifest


def build_backup(password=None):
    """Full data dir → one backup file (bytes) + the manifest. When a password
    is given the ZIP is wrapped in the encrypted container."""
    zip_bytes, manifest = _build_zip()
    if password:
        return _encrypt(zip_bytes, password), manifest
    return zip_bytes, manifest


# --- automatic unencrypted backups -----------------------------------------

AUTO_KEEP = 5
AUTO_INTERVAL = 24 * 60 * 60
_AUTO_RE = re.compile(r"^lorewick-auto-(\d{8})-(\d{6})\.zip$")


def auto_dir():
    return os.path.join(storage.DATA_DIR, "backups")


def _auto_files():
    directory = auto_dir()
    try:
        names = os.listdir(directory)
    except OSError:
        return []
    out = []
    for name in names:
        m = _AUTO_RE.match(name)
        if not m:
            continue
        path = os.path.join(directory, name)
        try:
            ts = datetime.strptime(m.group(1) + m.group(2), "%Y%m%d%H%M%S").timestamp()
        except (ValueError, OSError):
            try:
                ts = os.path.getmtime(path)
            except OSError:
                ts = 0.0
        out.append((path, ts))
    out.sort(key=lambda it: it[1], reverse=True)
    return out


def autobackup_info(now=None):
    files = _auto_files()
    return {
        "count": len(files),
        "latest": files[0][1] if files else 0.0,
    }


def auto_backup(now=None, force=False):
    """Create a daily automatic backup in data/backups/ (best effort)."""
    now = time.time() if now is None else float(now)
    try:
        files = _auto_files()
        count = len(files)
        latest = files[0][1] if files else 0.0
        if not force and files and now - latest < AUTO_INTERVAL:
            return {"created": False, "count": count, "latest": latest}
        data, _manifest = build_backup(None)
        directory = auto_dir()
        os.makedirs(directory, exist_ok=True)
        stamp = datetime.fromtimestamp(now).strftime("%Y%m%d-%H%M%S")
        filename = f"lorewick-auto-{stamp}.zip"
        path = os.path.join(directory, filename)
        tmp = path + ".tmp"
        try:
            with open(tmp, "wb") as f:
                f.write(data)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, path)
        finally:
            if os.path.exists(tmp):
                try:
                    os.unlink(tmp)
                except OSError:
                    pass
        osutil.safe_chmod(path, 0o600)
        files = _auto_files()
        for old_path, _ in files[AUTO_KEEP:]:
            try:
                os.unlink(old_path)
            except OSError:
                pass
        kept = min(len(files), AUTO_KEEP)
        latest = files[0][1] if files else now
        storage.log_operation("auto_backup", f"{filename} ({len(data)} bytes)")
        return {"created": True, "count": kept, "latest": latest}
    except Exception as e:
        try:
            storage.log_operation("auto_backup_error", f"{type(e).__name__}: {e}"[:200])
        except Exception:
            pass
        info = autobackup_info()
        return {"created": False, "count": info["count"], "latest": info["latest"]}


def backup_filename(encrypted):
    """Suggested file name: .zip when plain (openable anywhere), .cmbk when
    encrypted (the container is not a ZIP)."""
    return f"lorewick-backup-{time.strftime('%Y-%m-%d')}." + (
        "cmbk" if encrypted else "zip"
    )


def export_to_file(path, password=None):
    """Write a backup to disk atomically; returns a small info dict."""
    data, manifest = build_backup(password)
    tmp = path + ".tmp"
    with open(tmp, "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)
    try:
        # P1-13: backups carry personal stories — on a shared machine they
        # must not be world-readable (same pattern as lock.py)
        osutil.safe_chmod(path, 0o600)
    except OSError:
        pass  # exotic filesystems: better a readable backup than a crash
    storage.log_operation(
        "backup_export",
        f"{os.path.basename(path)} ({len(data)} bytes, "
        f"{'encrypted' if password else 'plain'})",
    )
    return {
        "filename": os.path.basename(path),
        "bytes": len(data),
        "encrypted": bool(password),
        "profiles": len(manifest["profiles"]),
    }


# ---------------------------------------------------------------- import


def _read_member(z, info):
    """Read one zip member with a hard cap on the DECOMPRESSED size (a lying
    central directory must not be able to exhaust memory)."""
    total = 0
    chunks = []
    with z.open(info) as f:
        while True:
            chunk = f.read(65536)
            if not chunk:
                break
            total += len(chunk)
            if total > _MAX_MEMBER_UNCOMPRESSED:
                raise BackupError("archive member is too large")
            chunks.append(chunk)
    return b"".join(chunks)


def _member_json(z, infos_by_name, name, default):
    info = infos_by_name.get(name)
    if info is None:
        return default
    try:
        return json.loads(_read_member(z, info).decode("utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError) as e:
        raise BackupError(f"corrupt {name} in backup") from e


def read_backup(data, password=None):
    """Parse a backup file (bytes) into {manifest, items, connections, files}.

    Accepts both a plain ZIP and the encrypted container; a password is
    required for the latter. Raises BackupError on anything wrong — including
    a wrong password or tampered bytes (the MAC catches both)."""
    if not isinstance(data, (bytes, bytearray)) or not data:
        raise BackupError("empty backup file")
    data = bytes(data)
    if data.startswith(MAGIC):
        zip_bytes = _decrypt_container(data, password)
    else:
        zip_bytes = data
    try:
        z = zipfile.ZipFile(io.BytesIO(zip_bytes))
    except (zipfile.BadZipFile, OSError) as e:
        raise BackupError("not a valid backup archive") from e
    with z:
        infos = z.infolist()
        if len(infos) > _MAX_MEMBERS:
            raise BackupError("archive has too many members")
        if sum(i.file_size for i in infos) > _MAX_TOTAL_UNCOMPRESSED:
            raise BackupError("archive decompresses to an unreasonable size")
        infos_by_name = {i.filename: i for i in infos}
        if "manifest.json" not in infos_by_name:
            raise BackupError("not a Lorewick backup (manifest.json missing)")
        manifest = _member_json(z, infos_by_name, "manifest.json", None)
        if not isinstance(manifest, dict) or manifest.get("format") != FORMAT:
            raise BackupError("not a Lorewick backup archive")
        ver = manifest.get("version")
        if not isinstance(ver, int) or ver < 1 or ver > VERSION:
            raise BackupError(f"unsupported backup version: {ver!r}")
        registry = _member_json(z, infos_by_name, "profiles.json", {"items": []})
        items = []
        for it in (registry.get("items") or []) if isinstance(registry, dict) else []:
            if isinstance(it, dict) and it.get("id"):
                items.append(it)
        if len(items) > _MAX_PROFILES:
            raise BackupError("backup contains too many profiles")
        connections = _member_json(z, infos_by_name, "connections.json", [])
        if not isinstance(connections, list):
            connections = []
        # archived app settings (version 2+; absent in version 1 backups).
        # The API key is never archived, so it can never come back here.
        config_archived = _member_json(z, infos_by_name, "config.json", None)
        if config_archived is not None and not isinstance(config_archived, dict):
            config_archived = None
        # character cards (version 2+): any member under characters/ — the
        # content is validated on import, the archived id is only a member name
        cards = []
        # parallel list: the archived member-name cid per card, so a profile's
        # active-character binding can be remapped to the fresh library id the
        # import assigns (create_card never reuses ids) — P1-18
        card_ids = []
        bad_cards = 0
        avatars = {}
        bad_avatars = 0
        for info in infos:
            m = _CHARACTER_PATH_RE.match(info.filename)
            if not m:
                continue
            try:
                raw = json.loads(_read_member(z, info).decode("utf-8"))
            except (json.JSONDecodeError, UnicodeDecodeError):
                bad_cards += 1
                continue
            if isinstance(raw, dict):
                cards.append(raw)
                card_ids.append(m.group(1))
            else:
                bad_cards += 1
        for info in infos:
            m = _CHARACTER_AVATAR_PATH_RE.match(info.filename)
            if not m:
                continue
            try:
                raw = _read_member(z, info)
            except BackupError:
                bad_avatars += 1
                continue
            if len(raw) > characters.AVATAR_MAX_BYTES or not raw.startswith(
                characters.PNG_SIGNATURE
            ):
                bad_avatars += 1
                continue
            avatars[m.group(1)] = raw
        # per-profile file map: archived id → {file name: parsed content}.
        # Ids are used as dict keys only — import creates fresh profile ids,
        # so an archive can never write to arbitrary paths.
        files = {}
        corrupt = []  # (profile id, file name) of unreadable members
        for info in infos:
            m = _PROFILE_PATH_RE.match(info.filename)
            if not m or m.group(2) not in _PROFILE_FILES:
                continue
            try:
                content = json.loads(_read_member(z, info).decode("utf-8"))
            except (json.JSONDecodeError, UnicodeDecodeError):
                corrupt.append((m.group(1), m.group(2)))
                continue  # reported as skipped on import, never fatal
            files.setdefault(m.group(1), {})[m.group(2)] = content
        # binary wallpaper members: size + magic bytes are checked here, an
        # unreadable one is reported as skipped, never fatal
        wallpapers = {}
        for info in infos:
            m = _WALLPAPER_PATH_RE.match(info.filename)
            if not m:
                continue
            try:
                raw = _read_member(z, info)
            except BackupError:
                corrupt.append((m.group(1), "wallpaper"))
                continue
            if len(raw) > storage.WALLPAPER_MAX_BYTES or not storage.image_mime(raw):
                corrupt.append((m.group(1), "wallpaper"))
                continue
            wallpapers[m.group(1)] = raw
        return {
            "manifest": manifest,
            "items": items,
            "connections": connections,
            "files": files,
            "wallpapers": wallpapers,
            "corrupt": corrupt,
            "cards": cards,
            "card_ids": card_ids,
            "bad_cards": bad_cards,
            "avatars": avatars,
            "bad_avatars": bad_avatars,
            "config": config_archived,
        }


def _decrypt_container(data, password):
    """Verify the MAC, then decrypt the container body → ZIP bytes."""
    fixed = len(MAGIC) + 1 + 16 + 4 + 16 + 32
    if len(data) < fixed:
        raise BackupError("corrupt backup file")
    if data[len(MAGIC)] != 0x01:
        raise BackupError("unsupported backup encryption flag")
    if not password:
        raise BackupError("this backup is password-encrypted")
    off = len(MAGIC) + 1
    salt = data[off : off + 16]
    off += 16
    iters = struct.unpack(">I", data[off : off + 4])[0]
    off += 4
    _validate_kdf_iterations(iters)
    nonce = data[off : off + 16]
    off += 16
    header, body, mac = data[:off], data[off:-32], data[-32:]
    enc_key, mac_key = _derive_keys(password, salt, iters)
    expect = hmac.new(mac_key, header + body, hashlib.sha256).digest()
    if not hmac.compare_digest(expect, mac):
        raise BackupError("wrong password or corrupt backup file")
    return _xor_keystream(enc_key, nonce, body)


# ------------------------------------------------------------ cards + config


def _config_value(k, v):
    """Validate one archived config value exactly like _save_config does;
    None means invalid (keep the current value)."""
    from . import api as _api  # lazy: api imports backup at module load
    from . import reasoning as _reasoning

    if k in ("temperature", "top_p", "presence_penalty", "frequency_penalty"):
        try:
            v = float(v)
        except (TypeError, ValueError):
            return None
        lo, hi = _api._NUM_RANGES.get(k, (float("-inf"), float("inf")))
        return max(lo, min(hi, v))
    if k in ("max_tokens", "max_history_msgs", "max_story_chars"):
        try:
            v = int(v)
        except (TypeError, ValueError):
            return None
        lo, hi = _api._NUM_RANGES.get(k, (float("-inf"), float("inf")))
        return max(lo, min(hi, v))
    if k in ("mock", "stream", "scene_director", "auto_lang_check"):
        return bool(v)
    if k == "lang":
        return locale_pack.normalize(v)
    if k == "story_lang":
        if not str(v or "").strip():
            return ""
        return locale_pack.lang_code(v)
    if k == "api_url":
        s = str(v).strip()
        if s and not re.match(r"^https?://\S+$", s, re.IGNORECASE):
            return None
        return s
    if k == "thinking":
        return v if (v is None or isinstance(v, bool)) else None
    if k == "reasoning_effort":
        s = (str(v or "").strip().lower()) or None
        return s if (s is None or s in _reasoning.EFFORT_LEVELS) else None
    if k == "tts_voice":
        return str(v or "").strip()[:200] if isinstance(v, str) else ""
    if k == "director_freq":
        s = str(v or "").strip().lower()
        return s if s in ("off", "rare", "sometimes", "often") else None
    return str(v)  # provider, model, system_prompt — plain strings


def _apply_archived_config(archived):
    """Fill missing/default config keys from the archive — values the user
    already chose are never overwritten (the _migrate_config philosophy).
    The API key is never archived, so a restored connection on a new machine
    keeps its URL/model/parameters and only a key (if any) is re-typed."""
    if not isinstance(archived, dict):
        return []
    defaults = storage.config_store.default
    cfg = storage.config_store.get()
    applied = []
    for k, v in archived.items():
        if k in _CONFIG_EXCLUDE or k not in defaults:
            continue
        cur = cfg.get(k)
        if cur != defaults.get(k):  # user choice wins over the archive
            continue
        val = _config_value(k, v)
        if val is None or val == cur:
            continue
        cfg[k] = val
        applied.append(k)
    if applied:
        storage.config_store.set(cfg)
        storage.log_operation("backup_config", "restored: " + ", ".join(applied))
    return applied


def _import_cards(cards, card_ids=(), avatars=None):
    """Add archived character cards to the global library. A card identical
    to one already in the library is skipped — re-importing the same backup
    is idempotent; invalid cards are reported, never fatal.

    Returns (added, bad, id_map): id_map maps the archived member-name cid
    to the library cid that holds that card after import (the fresh one on
    create, the existing one on duplicate). Profile character bindings are
    stored by id and create_card never reuses ids, so without this map a
    restored binding would dangle on a machine without the original cards."""
    spec_to_cid = {}
    for c in characters.list_cards():
        try:
            spec = json.dumps(
                characters.export_card(c["id"]), sort_keys=True, ensure_ascii=False
            )
            spec_to_cid[spec] = c["id"]
        except ValueError:
            continue
    added = bad = 0
    id_map = {}
    avatars = avatars or {}
    for i, raw in enumerate(cards):
        old_id = card_ids[i] if i < len(card_ids) else None
        try:
            card = characters.normalize_card(raw)
            characters.validate_card(card)
        except characters.CharacterError:
            bad += 1
            continue
        spec = json.dumps(card, sort_keys=True, ensure_ascii=False)
        final_cid = None
        if spec in spec_to_cid:
            final_cid = spec_to_cid[spec]
            if old_id:
                id_map[old_id] = final_cid
        else:
            final_cid = characters.create_card(raw)
            spec_to_cid[spec] = final_cid
            if old_id:
                id_map[old_id] = final_cid
            added += 1
        if (
            old_id
            and old_id in avatars
            and final_cid
            and not characters.read_avatar(final_cid)
        ):
            try:
                characters.save_avatar(final_cid, avatars[old_id])
            except OSError:
                pass
    return added, bad, id_map


# The only roles a transcript ever holds: storage.append_message and the
# wizard store "user"/"assistant"; system prompts are prepended at context
# build time (api._generate) and never live in history.json/wizard_chat.json.
_MESSAGE_ROLES = ("user", "assistant")


def _normalize_messages(messages):
    """Coerce archived transcript messages (history / wizard_chat) into the
    shape generation reads — BE-7. Same lenient policy as lorebook entries
    (P1-19): salvage every usable turn instead of
    rejecting the whole backup over one damaged element — the raw history is
    the source of truth, and a single bad message must not make the rest of
    the story unrestorable.

    Per element: non-dicts and messages without a known role are dropped and
    counted (the caller reports them in "skipped" — the loss is never
    silent); a missing or non-string content is coerced to text instead of
    dropping the turn (generation reads m["content"] as plain text); missing
    id/ts are generated exactly like storage.append_message does. Extra
    fields (variants, segments, edited, ...) are kept verbatim: they are
    app-generated metadata, every reader accesses them defensively via
    .get()/isinstance, and keeping them makes a valid backup round-trip
    unchanged.

    Returns (normalized_messages, dropped_count).
    """
    out = []
    dropped = 0
    for m in messages:
        if not isinstance(m, dict) or m.get("role") not in _MESSAGE_ROLES:
            dropped += 1
            continue
        content = m.get("content")
        if not isinstance(content, str):
            content = "" if content is None else str(content)
        msg = dict(m)
        mid = m.get("id")
        msg["id"] = mid if isinstance(mid, str) and mid else storage.new_id()
        ts = m.get("ts")
        if isinstance(ts, bool) or not isinstance(ts, (int, float)):
            ts = round(time.time(), 3)
        msg["ts"] = ts
        msg["content"] = content
        out.append(msg)
    return out, dropped


def _rollback_import(before_ids, prev_active):
    """Undo a failed import: delete every profile created since the snapshot
    and re-activate the pre-import profile. Best effort per step — a cleanup
    failure (the disk may still be full) must neither mask the original
    error nor stop the remaining cleanup.

    Only fresh ids are touched: import writes exclusively to profiles it
    created itself, so existing data can never be deleted here. The snapshot
    diff also catches a create_profile() that failed AFTER inserting its
    registry entry (e.g. the folder mkdir raised). delete_profile removes
    both the registry entry and the folder; the final activate_profile
    re-binds the in-memory stores, which create_profile left pointing at the
    last created (now deleted) profile.
    """
    for p in storage.list_profiles():
        if p["id"] in before_ids:
            continue
        try:
            storage.delete_profile(p["id"])
        except Exception:
            pass  # keep cleaning the rest; the original error is re-raised
    try:
        storage.activate_profile(prev_active or storage.active_profile_id())
    except Exception:
        pass  # stores stay stale at worst; the import error still propagates


def import_backup(data, password=None):
    """Import a backup file (bytes): every archived profile becomes a NEW
    profile (fresh id), existing data is never touched, and the previously
    active profile is re-activated afterwards. A failure mid-import rolls
    back the freshly created profiles and restores the active one (BE-7).
    Returns a summary dict."""
    parsed = read_backup(data, password)
    items = parsed["items"]
    if not items:
        raise BackupError("backup contains no profiles")
    prev_active = storage.active_profile_id()
    added = messages = entries = 0
    skipped = []
    # character cards join the global library first (exact duplicates
    # skipped); the id_map remaps each profile's active-character binding
    # to the library ids that hold those cards after import (P1-18)
    cards_added, cards_bad, cid_map = _import_cards(
        parsed.get("cards") or [],
        parsed.get("card_ids") or [],
        parsed.get("avatars") or {},
    )
    if cards_bad:
        skipped.append(f"{cards_bad} unreadable character card(s)")
    if parsed.get("bad_cards"):
        # JSON broken inside the archive — never fatal, just reported
        skipped.append(f"{parsed['bad_cards']} unreadable character card file(s)")
    if parsed.get("bad_avatars"):
        skipped.append(f"{parsed['bad_avatars']} unreadable character avatar(s)")
    # BE-7: the creation loop is transactional — on any failure the fresh
    # profiles are removed again and the pre-import active profile is
    # restored, then the error propagates. Library cards added above are
    # intentionally kept: they are deduplicated, so a retry stays idempotent.
    before_ids = {p["id"] for p in storage.list_profiles()}
    try:
        for it in items:
            old_id = str(it["id"])
            name = str(it.get("name") or "")[:120]
            mode = storage.normalize_mode(it.get("mode")) or "story"
            new_pid = storage.create_profile(name, mode)  # activates, we fix below
            # appearance travels with the story: palette style + pan offset are
            # registry fields, the picture is a binary member of the archive
            if it.get("palette") in storage.PALETTES:
                storage.set_profile_palette(new_pid, it["palette"])
            wpmeta = it.get("wallpaper")
            if isinstance(wpmeta, dict):
                storage.set_profile_pan(new_pid, wpmeta.get("x", 0), wpmeta.get("y", 0))
                storage.set_profile_scale(new_pid, wpmeta.get("scale", 1))
            wp = (parsed.get("wallpapers") or {}).get(old_id)
            if wp:
                try:
                    storage.save_wallpaper(new_pid, wp)
                except ValueError:
                    skipped.append(f"{name}/wallpaper")
            d = os.path.join(storage.PROFILES_DIR, new_pid)
            archived_files = parsed["files"].get(old_id) or {}
            character_binding = None
            for fname in _PROFILE_FILES:
                content = (parsed["files"].get(old_id) or {}).get(fname)
                if content is None:
                    continue
                if fname == "wizard":
                    if not isinstance(content, dict):
                        skipped.append(f"{name}/{fname}")
                        continue
                elif fname == "recap":
                    if not isinstance(content, dict):
                        skipped.append(f"{name}/{fname}")
                        continue
                    content = {
                        "version": 1,
                        "text": str(content.get("text") or "")[
                            : storage.RECAP_MAX_CHARS
                        ],
                        "covered_id": str(content.get("covered_id") or ""),
                        "updated": float(content.get("updated") or 0.0)
                        if isinstance(content.get("updated"), (int, float))
                        else 0.0,
                    }
                elif fname == "player_character":
                    if not isinstance(content, dict):
                        skipped.append(f"{name}/{fname}")
                        continue
                    old_cid = content.get("id")
                    mapped = (
                        cid_map.get(old_cid, old_cid)
                        if isinstance(old_cid, str)
                        else ""
                    )
                    content = {
                        "id": mapped
                        if isinstance(mapped, str) and _CID_LIKE.match(mapped)
                        else ""
                    }
                elif fname == "character":
                    if not isinstance(content, dict):
                        skipped.append(f"{name}/{fname}")
                        continue
                    # P1-18: remap the binding to the library id this import
                    # assigned. A cid-shaped id missing from the map is kept as
                    # is — the card may already live in this machine's library
                    # (same-machine restore); anything else is dropped so the
                    # file can never hold garbage.
                    raw_ids = []
                    if isinstance(content.get("id"), str):
                        raw_ids.append(content["id"])
                    if isinstance(content.get("ids"), list):
                        raw_ids.extend(x for x in content["ids"] if isinstance(x, str))
                    mapped = []
                    for old_cid in raw_ids:
                        cid = cid_map.get(old_cid, old_cid)
                        if cid and _CID_LIKE.match(cid) and cid not in mapped:
                            mapped.append(cid)
                        if len(mapped) >= 4:
                            break
                    if not mapped:
                        content = {"id": ""}
                    elif len(mapped) == 1:
                        content = {"id": mapped[0]}
                    else:
                        content = {"id": mapped[0], "ids": mapped}
                    character_binding = content
                elif fname == "story_characters":
                    if not isinstance(content, list):
                        skipped.append(f"{name}/{fname}")
                        continue
                    mapped = []
                    for old_cid in content:
                        if not isinstance(old_cid, str):
                            continue
                        cid = cid_map.get(old_cid, old_cid)
                        if cid and _CID_LIKE.match(cid) and cid not in mapped:
                            mapped.append(cid)
                    content = mapped
                elif fname == "scene":
                    if not isinstance(content, dict):
                        skipped.append(f"{name}/{fname}")
                        continue
                    mapped = []
                    for old_cid in content.get("present") or []:
                        if not isinstance(old_cid, str):
                            continue
                        cid = cid_map.get(old_cid, old_cid)
                        if cid and _CID_LIKE.match(cid) and cid not in mapped:
                            mapped.append(cid)
                    updated = content.get("updated")
                    try:
                        updated = float(updated or 0.0)
                    except (TypeError, ValueError):
                        updated = 0.0
                    content = {
                        "version": 1,
                        "initialized": bool(content.get("initialized", False)),
                        "present": mapped[:8],
                        "location": str(content.get("location") or "").strip()[:200],
                        "time": str(content.get("time") or "").strip()[:200],
                        "updated": updated,
                    }
                elif fname == "memory":
                    if not isinstance(content, dict):
                        skipped.append(f"{name}/{fname}")
                        continue
                    from . import chronicle

                    content = chronicle.normalize_memory(content, cid_map=cid_map)
                elif not isinstance(content, list):
                    skipped.append(f"{name}/{fname}")
                    continue
                if fname == "lorebook":
                    # P1-19: coerce every entry before it is written — a damaged
                    # or old-format entry must not crash generation later
                    content = lorebook.normalize_entries(content)
                elif fname in ("history", "wizard_chat"):
                    # BE-7: the same lenient policy for transcripts — a damaged
                    # message must not make every later generation turn crash
                    content, dropped_msgs = _normalize_messages(content)
                    if dropped_msgs:
                        skipped.append(
                            f"{name}/{fname}: {dropped_msgs} invalid message(s) dropped"
                        )
                    if fname == "history":
                        for msg in content:
                            hero = msg.get("hero")
                            if not isinstance(hero, dict):
                                continue
                            old_cid = hero.get("id")
                            if not isinstance(old_cid, str) or old_cid not in cid_map:
                                continue
                            mapped = dict(hero)
                            mapped["id"] = cid_map[old_cid]
                            msg["hero"] = mapped
                default = (
                    {"active": False, "step": 0, "answers": {}, "finished": False}
                    if fname == "wizard"
                    else {"id": ""}
                    if fname == "character"
                    else {"id": ""}
                    if fname == "player_character"
                    else dict(storage.RECAP_DEFAULT)
                    if fname == "recap"
                    else dict(storage.SCENE_DEFAULT)
                    if fname == "scene"
                    else dict(storage.MEMORY_DEFAULT)
                    if fname == "memory"
                    else []
                )
                storage.JsonStore(fname, default, d).set(content)
                if fname == "history":
                    messages += len(content)
                elif fname == "lorebook":
                    entries += len(content)
            if "story_characters" not in archived_files and character_binding:
                ids = []
                for key in ("id", "ids"):
                    value = character_binding.get(key)
                    values = value if isinstance(value, list) else [value]
                    for old_cid in values:
                        if not isinstance(old_cid, str):
                            continue
                        cid = cid_map.get(old_cid, old_cid)
                        if cid and _CID_LIKE.match(cid) and cid not in ids:
                            ids.append(cid)
                storage.JsonStore("story_characters", [], d).set(ids[:4])
            added += 1
    except Exception as e:
        try:
            storage.log_operation(
                "backup_import_error", f"{type(e).__name__}: {e}"[:200]
            )
        except Exception:
            pass  # the journal itself may be unwritable (disk full)
        _rollback_import(before_ids, prev_active)
        raise
    # unreadable (corrupt) members are reported, never fatal
    name_by_id = {
        str(it["id"]): str(it.get("name") or it["id"])
        for it in items
        if isinstance(it, dict) and it.get("id")
    }
    for old_id, fname in parsed.get("corrupt") or []:
        skipped.append(f"{name_by_id.get(old_id, old_id)}/{fname}")
    # remembered model servers: merge, archive order wins, cap kept by the store
    conns = [
        u.strip() for u in parsed["connections"] if isinstance(u, str) and u.strip()
    ]
    for url in reversed(conns):
        storage.remember_connection(url)
    # archived settings fill only default/missing keys — user choices win
    config_applied = _apply_archived_config(parsed.get("config"))
    # restore the pre-import active profile (create_profile activates each new
    # one; the user's current chat must not change under their fingers)
    storage.activate_profile(
        prev_active if prev_active else storage.active_profile_id()
    )
    storage.log_operation(
        "backup_import",
        f"{added} profiles, {messages} messages, "
        f"{entries} lorebook entries, {cards_added} cards, "
        f"config keys: {len(config_applied)}",
    )
    return {
        "profiles": added,
        "messages": messages,
        "lorebook_entries": entries,
        "connections": len(conns),
        "characters": cards_added,
        "config_restored": len(config_applied),
        "skipped": skipped,
        "created": parsed["manifest"].get("created"),
        "app_version": parsed["manifest"].get("app_version"),
    }


def import_from_file(path, password=None):
    """Read a backup file from disk and import it (CLI entry point)."""
    with open(path, "rb") as f:
        data = f.read()
    return import_backup(data, password)
