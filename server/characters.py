"""Character cards: the SillyTavern Character Card V2 spec model + storage.

A card is a persona: name, description, personality, scenario, greetings and
examples — plus `character_book`, the spec's own slot for the character's
private lore (keyword-triggered entries). Lorewick keeps the two kinds of
lore strictly apart, so nothing is ever stored twice:

- character lore → lives in the card's `character_book` (this module);
- world lore     → lives in the profile lorebook (lorebook.py), the ST
  "world book" equivalent. At injection time the two stack, and per the
  spec the character book takes precedence over the world book.

Accepted import shapes, all normalized to canonical V2 on save:
- official V2:    {"spec": "char_card_v2", "spec_version": "1.0", "data": {…}}
- in-the-wild V2: spec "chara_card_v2" / spec_version "2.0" (same wrapper)
- legacy V1:      card fields at the top level, no wrapper
Unknown properties are never destroyed — the spec rule is that frontends MAY
ignore them but MUST NOT delete them, so they are carried through untouched.

Storage: data/characters/<cid>.json, one file per card:
    {"meta": {"id", "created", "updated"}, "card": {…spec JSON…}}
The card is stored in spec shape, so export is a plain copy of it.
"""

import base64
import json
import os
import re
import threading
import time
import uuid

from . import osutil, storage

SPEC = "char_card_v2"
SPEC_VERSION = "1.0"
AVATAR_MAX_BYTES = 4 * 1024 * 1024
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
# spec strings seen in the wild for this same format
_SPEC_ALIASES = ("char_card_v2", "chara_card_v2")

# Known V2 `data` fields. Text fields are trimmed strings; list fields hold
# strings. Anything else the card carries is preserved as-is (spec rule).
_TEXT_FIELDS = (
    "name",
    "description",
    "personality",
    "scenario",
    "first_mes",
    "mes_example",
    "creator_notes",
    "system_prompt",
    "post_history_instructions",
    "creator",
    "character_version",
)
_LIST_FIELDS = ("alternate_greetings", "tags")

_CHARACTERS_DIR = os.path.join(storage.DATA_DIR, "characters")
MAX_ACTIVE_CARDS = 4
# A card id is "c" + 8 hex chars; anything else is rejected before it can
# reach the filesystem (anti path-traversal, same rule as profile ids).
_CID_RE = re.compile(r"^c[0-9a-f]{8}$")
_lock = threading.RLock()


class CharacterError(ValueError):
    """Invalid card data (maps to HTTP 400)."""


def _text(value):
    return value.strip() if isinstance(value, str) else ""


def _str_list(value):
    """Coerce to a list of strings: a bare string becomes one item, other
    items are dropped rather than crashing the import."""
    if isinstance(value, str):
        return [value] if value.strip() else []
    if not isinstance(value, list):
        return []
    return [v for v in value if isinstance(v, str)]


def normalize_name(value):
    """Normalized lookup key for duplicate card detection (same rules as
    lorebook.normalize_title: casefold, ё=е, punctuation/space collapsed)."""
    text = str(value or "").casefold().replace("ё", "е")
    text = re.sub(r"[^\w\s]", " ", text, flags=re.UNICODE).replace("_", " ")
    return " ".join(text.split())


def name_matches(a, b):
    """Conservative name comparison for duplicate detection: exact normalized
    match, whole-phrase containment, or CJK/no-space substring containment."""
    a = normalize_name(a)
    b = normalize_name(b)
    if not a or not b:
        return False
    if a == b:
        return True
    if f" {a} " in f" {b} " or f" {b} " in f" {a} ":
        return True
    if len(a) >= 2 and len(b) >= 2:
        if re.search(r"[\u2e80-\u9fff\uac00-\ud7af]", a + b):
            return a in b or b in a
    return False


def card_aliases(data):
    """String aliases stored in a card data object (tolerates bad shapes)."""
    raw = (data or {}).get("aliases")
    if isinstance(raw, str):
        raw = [raw]
    if not isinstance(raw, list):
        return []
    return [str(x).strip() for x in raw if str(x).strip()]


def card_names():
    """Normalized names and aliases of every card in the global library."""
    names = set()
    for c in list_cards():
        try:
            data = get_card(c["id"])["card"].get("data") or {}
        except ValueError:
            continue
        for raw in [data.get("name"), c.get("name")] + card_aliases(data):
            n = normalize_name(raw)
            if n:
                names.add(n)
    return names


def find_card_by_name(name, cards=None):
    """Return the library card summary whose name/alias matches `name`, or None.

    Matching is conservative (ordinary dialect: exact/containment; CJK also
    substring at >=2 chars) so distinct characters are not merged by accident.
    """
    target = normalize_name(name)
    if not target:
        return None
    pool = cards if cards is not None else list_cards()
    best = None
    best_score = 0
    for c in pool:
        if not isinstance(c, dict) or not c.get("id"):
            continue
        try:
            data = get_card(c["id"])["card"].get("data") or {}
        except ValueError:
            continue
        for raw in [data.get("name"), c.get("name")] + card_aliases(data):
            cn = normalize_name(raw)
            if not cn:
                continue
            score = 0
            if cn == target:
                score = 100
            elif name_matches(cn, target):
                score = 80
            if score > best_score:
                best_score = score
                best = c
    return best if best_score else None


def _default_book():
    return {
        "name": "",
        "description": "",
        "scan_depth": 5,
        "token_budget": 2048,
        "recursive_scanning": False,
        "extensions": {},
        "entries": [],
    }


def _default_book_entry():
    return {
        "keys": [],
        "secondary_keys": [],
        "content": "",
        "enabled": True,
        "insertion_order": 100,
        "case_sensitive": False,
        "selective": False,
        "constant": False,
        "position": "before_char",
        "extensions": {},
    }


def _normalize_book(book):
    """character_book → spec shape with defaults filled; unknown keys kept."""
    if not isinstance(book, dict):
        raise CharacterError("character_book must be an object")
    out = _default_book()
    out.update({k: v for k, v in book.items() if k != "entries"})
    out["name"] = _text(book.get("name"))
    out["description"] = _text(book.get("description"))
    if not isinstance(out.get("extensions"), dict):
        out["extensions"] = {}
    raw_entries = book.get("entries")
    if raw_entries is None:
        raw_entries = []
    if not isinstance(raw_entries, list):
        raise CharacterError("character_book.entries must be an array")
    entries = []
    for raw in raw_entries:
        if not isinstance(raw, dict):
            raise CharacterError("character_book entry must be an object")
        entry = _default_book_entry()
        entry.update(
            {k: v for k, v in raw.items() if k != "keys" and k != "secondary_keys"}
        )
        entry["keys"] = _str_list(raw.get("keys"))
        entry["secondary_keys"] = _str_list(raw.get("secondary_keys"))
        content = raw.get("content")
        entry["content"] = content.strip() if isinstance(content, str) else ""
        entry["enabled"] = bool(raw.get("enabled", True))
        entry["constant"] = bool(raw.get("constant", False))
        # insertion_order must be an int: coerce at normalize time so a bad
        # value ("high", null, …) cannot crash every later generation
        try:
            entry["insertion_order"] = int(entry.get("insertion_order", 100))
        except (TypeError, ValueError):
            entry["insertion_order"] = 100
        if not isinstance(entry.get("extensions"), dict):
            entry["extensions"] = {}
        entries.append(entry)
    out["entries"] = entries
    return out


def normalize_card(raw):
    """Any accepted shape → canonical V2 spec dict ({spec, spec_version, data}).

    Raises CharacterError when the payload is not an object at all.
    """
    if not isinstance(raw, dict):
        raise CharacterError("card must be a JSON object")
    spec = str(raw.get("spec") or "")
    data = raw.get("data")
    if isinstance(data, dict):
        source = data
    elif spec in _SPEC_ALIASES:
        raise CharacterError("card with a spec field must carry a data object")
    else:
        # flat legacy shape: every top-level key except the wrapper ones is data
        source = {k: v for k, v in raw.items() if k not in ("spec", "spec_version")}
    card = {"spec": SPEC, "spec_version": SPEC_VERSION}
    data_out = {}
    for field in _TEXT_FIELDS:
        data_out[field] = _text(source.get(field, ""))
    for field in _LIST_FIELDS:
        data_out[field] = _str_list(source.get(field))
    # unknown data fields survive untouched (spec: MUST NOT destroy)
    for key, value in source.items():
        if key not in data_out and key != "character_book":
            data_out[key] = value
    if source.get("character_book") is not None:
        data_out["character_book"] = _normalize_book(source["character_book"])
    card["data"] = data_out
    if isinstance(raw.get("extensions"), dict):
        card["extensions"] = raw["extensions"]
    return card


def validate_card(card):
    """Checks a normalized card; raises CharacterError on invalid content."""
    data = card.get("data")
    if not isinstance(data, dict):
        raise CharacterError("card.data must be an object")
    if not _text(data.get("name")):
        raise CharacterError("card name is required")
    book = data.get("character_book")
    if book is not None:
        _normalize_book(book)  # type-check + defaults, discards nothing


# ------------------------------------------------------------------ storage


def _directory():
    os.makedirs(_CHARACTERS_DIR, exist_ok=True)
    return _CHARACTERS_DIR


def _valid_cid(cid):
    return isinstance(cid, str) and bool(_CID_RE.match(cid))


def _card_path(cid):
    if not _valid_cid(cid):
        raise ValueError(f"unknown character id: {cid!r}")
    return os.path.join(_directory(), cid + ".json")


def avatar_path(cid):
    if not _valid_cid(cid):
        raise ValueError(f"unknown character id: {cid!r}")
    return os.path.join(_directory(), cid + ".png")


def read_avatar(cid):
    try:
        with open(avatar_path(cid), "rb") as f:
            return f.read()
    except (OSError, ValueError):
        return b""


def avatar_version(cid):
    try:
        st = os.stat(avatar_path(cid))
    except (OSError, ValueError):
        return ""
    return f"{st.st_size:x}-{st.st_mtime_ns:x}-{st.st_ctime_ns:x}-{st.st_ino:x}"


def save_avatar(cid, data):
    path = avatar_path(cid)
    if not isinstance(data, (bytes, bytearray)):
        return False
    raw = bytes(data)
    if not raw.startswith(PNG_SIGNATURE) or len(raw) > AVATAR_MAX_BYTES:
        return False
    os.makedirs(_directory(), exist_ok=True)
    tmp = path + ".tmp"
    try:
        with open(tmp, "wb") as f:
            f.write(raw)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except OSError:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    osutil.safe_chmod(path, 0o600)
    return True


def clear_avatar(cid):
    """Delete a character's portrait. Returns True when one existed."""
    path = avatar_path(cid)
    existed = os.path.exists(path)
    try:
        os.unlink(path)
    except OSError:
        pass
    return existed


def _read(cid):
    path = _card_path(cid)
    try:
        with open(path, encoding="utf-8") as f:
            payload = json.loads(f.read())
    except FileNotFoundError as e:
        raise ValueError(f"unknown character id: {cid!r}") from e
    except (OSError, ValueError) as e:
        raise ValueError(f"unreadable character card: {cid!r}") from e
    if not isinstance(payload, dict) or not isinstance(payload.get("card"), dict):
        raise ValueError(f"corrupt character card: {cid!r}")
    return payload


def _summary(cid):
    try:
        payload = _read(cid)
    except ValueError:
        return None
    data = payload["card"].get("data") or {}
    book = data.get("character_book") or {}
    return {
        "id": cid,
        "name": _text(data.get("name")) or cid,
        "description": _text(data.get("description"))[:200],
        "tags": _str_list(data.get("tags")),
        "greetings": len(_str_list(data.get("alternate_greetings"))),
        "book_entries": len(book.get("entries") or []),
        "created": payload.get("meta", {}).get("created") or 0,
        "updated": payload.get("meta", {}).get("updated") or 0,
        "avatar": bool(avatar_version(cid)),
        "avatar_ver": avatar_version(cid),
    }


def list_cards():
    """Global card library summaries, most recently updated first."""
    with _lock:
        try:
            names = sorted(os.listdir(_directory()))
        except OSError:
            return []
    out = []
    for name in names:
        if not name.endswith(".json"):
            continue
        cid = name[:-5]
        if not _valid_cid(cid):
            continue
        summary = _summary(cid)
        if summary is not None:
            out.append(summary)
    out.sort(key=lambda c: -c["updated"])
    return out


def list_library_cards():
    """Alias for the full global library (used by the 'add existing' picker)."""
    return list_cards()


def player_card_id():
    """Card id selected as the player's hero for the active roleplay story."""
    store = storage.player_character_store
    raw = store.get() if store is not None else None
    cid = (
        raw.get("id") if isinstance(raw, dict) else raw if isinstance(raw, str) else ""
    )
    cid = str(cid or "").strip()
    if not cid or not _valid_cid(cid):
        return ""
    try:
        _read(cid)
    except ValueError:
        return ""
    return cid


def player_card_summary():
    cid = player_card_id()
    return _summary(cid) if cid else None


def player_card_data():
    cid = player_card_id()
    if not cid:
        return None
    try:
        data = _read(cid)["card"].get("data") or {}
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def player_card_name():
    return _text((player_card_data() or {}).get("name"))


def player_snapshot():
    """Compact identity snapshot for the current player's hero.

    Stored on each user message in roleplay so past messages keep the hero who
    wrote them even after switching the active card or deleting/editing it.
    """
    summary = player_card_summary()
    if not isinstance(summary, dict):
        return {"id": "", "name": "", "avatar": False, "avatar_ver": ""}
    return {
        "id": str(summary.get("id") or ""),
        "name": _text(summary.get("name")),
        "avatar": bool(summary.get("avatar")),
        "avatar_ver": str(summary.get("avatar_ver") or ""),
    }


def hero_of_message(msg):
    """The stored hero snapshot of a user message, or None for legacy rows."""
    if not isinstance(msg, dict):
        return None
    raw = msg.get("hero")
    if not isinstance(raw, dict):
        return None
    cid = str(raw.get("id") or "").strip()
    if cid and not _valid_cid(cid):
        cid = ""
    return {
        "id": cid,
        "name": _text(raw.get("name")),
        "avatar": bool(raw.get("avatar")),
        "avatar_ver": str(raw.get("avatar_ver") or ""),
    }


def message_hero_name(msg, fallback=""):
    """Name of the hero attached to a user message (fallback for legacy rows)."""
    hero = hero_of_message(msg)
    if hero is not None:
        return hero["name"] or str(fallback or "")
    return str(fallback or "")


def _freeze_legacy_user_heroes(snapshot):
    """Stamp unlabelled legacy user turns with the hero active before a switch.

    Older histories had no per-message hero metadata and used the current
    player character everywhere. On the first switch, freeze those turns with
    the outgoing hero (or an empty snapshot when no hero was selected), so
    they never silently change identity to the newly chosen hero.
    """
    store = storage.history_store
    if store is None:
        return False
    try:
        history = store.get()
    except Exception:
        return False
    if not isinstance(history, list):
        return False
    if not any(
        isinstance(m, dict) and m.get("role") == "user" and "hero" not in m
        for m in history
    ):
        return False

    def _upd(d):
        for m in d:
            if isinstance(m, dict) and m.get("role") == "user" and "hero" not in m:
                m["hero"] = dict(snapshot)

    store.update(_upd)
    storage.log_operation(
        "history_hero_backfill", str(snapshot.get("name") or "(none)")
    )
    return True


def set_player_character(cid):
    """Choose the player's card for this story (empty clears the choice).

    A character can be either the player's hero or an NPC in one story, never
    both: selecting it removes it from the story roster / active cast / scene.
    Before switching, unlabelled legacy user messages are frozen with the
    outgoing hero snapshot so old turns keep their author.
    """
    cid = str(cid or "").strip()
    store = storage.player_character_store
    if cid:
        if not _valid_cid(cid):
            raise ValueError(f"unknown character id: {cid!r}")
        _read(cid)
    if storage.active_mode() == "roleplay":
        _freeze_legacy_user_heroes(player_snapshot())
    if not cid:
        if store is not None:
            store.set({"id": ""})
        storage.log_operation("player_character_clear", "")
        return ""
    remove_from_story(cid)
    if store is not None:
        store.set({"id": cid})
    storage.log_operation("player_character_set", cid)
    return cid


def story_card_ids():
    """Cards explicitly added to the active story (new stories start empty)."""
    store = storage.story_characters_store
    raw = store.get() if store is not None else []
    ids = []
    if isinstance(raw, list):
        for value in raw:
            if isinstance(value, str) and _valid_cid(value) and value not in ids:
                ids.append(value)
    if not ids:
        # old profiles had no story_characters.json: keep their active card
        active = _stored_active_ids()
        ids = [cid for cid in active if cid not in ids]
    player_id = player_card_id()
    if player_id:
        ids = [cid for cid in ids if cid != player_id]
    return ids


def list_story_cards():
    """Cards belonging to the active story, most recently updated first."""
    ids = set(story_card_ids())
    if not ids:
        return []
    return [c for c in list_cards() if c["id"] in ids]


def add_to_story(cid):
    cid = str(cid or "").strip()
    if not _valid_cid(cid):
        raise ValueError(f"unknown character id: {cid!r}")
    if cid == player_card_id():
        raise ValueError("character is already selected as the player")
    _read(cid)
    store = storage.story_characters_store
    if store is not None:
        ids = story_card_ids()
        if cid not in ids:
            ids.append(cid)
        store.set(ids)
    return story_card_ids()


def remove_from_story(cid):
    cid = str(cid or "").strip()
    store = storage.story_characters_store
    if store is not None:
        ids = [x for x in story_card_ids() if x != cid]
        store.set(ids)
    try:
        active = active_ids()
        if cid in active:
            set_active_group([x for x in active if x != cid])
    except Exception:
        pass
    try:
        from . import scene as scene_mod

        scene_mod.remove_from_active_scene(cid)
    except Exception:
        pass
    return story_card_ids()


def duplicate_card(cid, new_name=""):
    """Duplicate a card (with portrait) in the global library only."""
    card = export_card(cid)
    if new_name:
        card.setdefault("data", {})["name"] = str(new_name)[:200]
    new_cid = create_card(card)
    avatar = read_avatar(cid)
    if avatar:
        try:
            save_avatar(new_cid, avatar)
        except OSError:
            pass
    storage.log_operation("character_duplicate", f"{cid} -> {new_cid}")
    return new_cid


def copy_card(cid, new_name=""):
    """Duplicate a card (with portrait) and add the copy to the active story."""
    new_cid = duplicate_card(cid, new_name)
    add_to_story(new_cid)
    return new_cid


def add_many_to_story(cids):
    """Attach existing library cards to the active story in one request.

    Cards are shared by id across stories (never cloned into new library
    copies). Every id is validated before any binding is written, so an
    invalid id in the batch never leaves a partial import behind.
    """
    if isinstance(cids, str) or not isinstance(cids, (list, tuple)):
        raise ValueError("ids must be a list")
    clean = []
    for raw in cids:
        cid = str(raw or "").strip()
        if not _valid_cid(cid):
            raise ValueError(f"unknown character id: {cid!r}")
        if cid not in clean:
            clean.append(cid)
    if not clean:
        raise ValueError("at least one character id is required")
    player_id = player_card_id()
    for cid in clean:
        if cid == player_id:
            raise ValueError("character is already selected as the player")
        _read(cid)
    for cid in clean:
        add_to_story(cid)
    return clean


def get_card(cid):
    with _lock:
        return _read(cid)


def create_card(raw):
    """Import/normalize a raw card payload and store it; returns the cid."""
    card = normalize_card(raw)
    validate_card(card)
    with _lock:
        # BE-15: never silently overwrite an existing card on an id collision
        while True:
            cid = "c" + uuid.uuid4().hex[:8]
            path = os.path.join(_directory(), cid + ".json")
            if not os.path.exists(path):
                break
        tmp = path + ".tmp"
        now = round(time.time(), 3)
        payload = {"meta": {"id": cid, "created": now, "updated": now}, "card": card}
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=1)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    storage.log_operation("character_create", f"{cid} ({card['data']['name']})")
    return cid


def extract_card_from_png(data):
    """Pulls the card JSON out of a PNG character card.

    This is how cards are shipped in the wild (SillyTavern and every card
    catalog): the JSON sits base64-encoded in a tEXt chunk named "chara".
    Returns the raw card payload — `create_card` normalizes it as usual.
    """
    if not data.startswith(b"\x89PNG\r\n\x1a\n"):
        raise CharacterError("not a PNG file")
    i = 8
    n = len(data)
    while i + 8 <= n:
        length = int.from_bytes(data[i : i + 4], "big")
        ctype = data[i + 4 : i + 8]
        chunk = data[i + 8 : i + 8 + length]
        i += 12 + length  # length + type + data + crc
        if ctype == b"tEXt":
            key, _, value = chunk.partition(b"\0")
            if key == b"chara":
                return _card_from_chunk(value)
        elif ctype == b"IEND":
            break
    raise CharacterError("no 'chara' chunk — this PNG is not a character card")


def _card_from_chunk(value):
    """tEXt payload: base64 JSON (the usual case) or plain JSON."""
    text = value.decode("utf-8", "replace")
    card = None
    try:
        card = json.loads(base64.b64decode(text, validate=False).decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        pass
    if card is None:
        try:
            card = json.loads(text)
        except ValueError:
            raise CharacterError("'chara' chunk does not hold JSON") from None
    if not isinstance(card, dict):
        raise CharacterError("'chara' chunk does not hold a card object")
    return card


def update_card(cid, fields):
    """Merge `fields` (a data-object subset) into the stored card."""
    if not isinstance(fields, dict):
        raise CharacterError("fields must be an object")
    with _lock:
        payload = _read(cid)
        data = payload["card"].setdefault("data", {})
        for key, value in fields.items():
            if key in _TEXT_FIELDS:
                data[key] = _text(value)
            elif key in _LIST_FIELDS:
                data[key] = _str_list(value)
            elif key == "character_book":
                if value is None:
                    data.pop("character_book", None)
                else:
                    data["character_book"] = _normalize_book(value)
            else:
                data[key] = value  # unknown field: preserved, not destroyed
        validate_card(payload["card"])
        # a hand-edited or old card file may lack "meta" (or have a non-dict):
        # list_cards tolerates that, so the write path must too
        meta = payload.get("meta")
        if not isinstance(meta, dict):
            meta = {}
            payload["meta"] = meta
        meta["updated"] = round(time.time(), 3)
        path = _card_path(cid)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=1)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    storage.log_operation("character_update", cid)
    return payload


def _remove_card_files(cid):
    """Remove a card JSON (with temp/backup siblings) and its portrait."""
    path = _card_path(cid)
    for suffix in ("", ".bak", ".tmp"):
        try:
            os.remove(path + suffix)
        except OSError:
            pass
    avatar = os.path.join(_directory(), cid + ".png")
    for suffix in ("", ".tmp"):
        try:
            os.remove(avatar + suffix)
        except OSError:
            pass


def delete_card(cid):
    with _lock:
        storage.log_operation("character_delete", cid)
        _remove_card_files(cid)
    # a deleted card cannot remain the selected player character
    try:
        store = storage.player_character_store
        if store is not None:
            raw = store.get()
            current = raw.get("id") if isinstance(raw, dict) else ""
            if current == cid:
                store.set({"id": ""})
    except Exception:
        pass
    # never leave a dangling active selection
    try:
        ids = active_ids()
        if cid in ids:
            set_active_group([x for x in ids if x != cid])
    except Exception:
        pass  # store not bound (e.g. foreign data dir) — nothing to clear


def export_card(cid):
    """The pure spec JSON of a card (no meta wrapper)."""
    return json.loads(json.dumps(_read(cid)["card"]))


def _clear_card_refs_active(cid):
    """Drop a card id from the active profile's story/active bindings."""
    try:
        store = storage.player_character_store
        if store is not None:
            raw = store.get()
            if isinstance(raw, dict) and raw.get("id") == cid:
                store.set({"id": ""})
    except Exception:
        pass
    try:
        ids = story_card_ids()
        if cid in ids and storage.story_characters_store is not None:
            storage.story_characters_store.set([x for x in ids if x != cid])
    except Exception:
        pass
    try:
        bound = active_ids()
        if cid in bound:
            set_active_group([x for x in bound if x != cid])
    except Exception:
        pass


def _clear_card_refs_dir(pid, cid):
    """Drop a card id from another profile's files without activating it."""
    d = os.path.join(storage.PROFILES_DIR, pid)
    if not os.path.isdir(d):
        return
    ids_store = storage.JsonStore("story_characters", [], d)
    ids = ids_store.get()
    if isinstance(ids, list) and cid in ids:
        ids_store.set([x for x in ids if x != cid])
    pl_store = storage.JsonStore("player_character", {"id": ""}, d)
    pl = pl_store.get()
    if isinstance(pl, dict) and pl.get("id") == cid:
        pl_store.set({"id": ""})
    ch_store = storage.JsonStore("character", {"id": ""}, d)
    data = ch_store.get()
    if not isinstance(data, dict):
        return
    raw = []
    primary = data.get("id")
    if isinstance(primary, str) and primary.strip():
        raw.append(primary.strip())
    extra = data.get("ids")
    if isinstance(extra, list):
        raw.extend(x.strip() for x in extra if isinstance(x, str) and x.strip())
    if cid not in raw:
        return
    kept = []
    for x in raw:
        if x != cid and x not in kept:
            kept.append(x)
        if len(kept) >= MAX_ACTIVE_CARDS:
            break
    if not kept:
        ch_store.set({"id": ""})
    elif len(kept) == 1:
        ch_store.set({"id": kept[0]})
    else:
        ch_store.set({"id": kept[0], "ids": kept})


def delete_card_everywhere(cid):
    """Delete a library card (file + portrait) and clean every story binding."""
    cid = str(cid or "").strip()
    _read(cid)  # validates the id and raises for a missing card
    active_pid = storage.active_profile_id()
    for p in storage.list_profiles():
        pid = p.get("id")
        if not isinstance(pid, str) or not storage._valid_pid(pid):
            continue
        if pid == active_pid:
            _clear_card_refs_active(cid)
        else:
            _clear_card_refs_dir(pid, cid)
    try:
        from . import scene as scene_mod

        scene_mod.remove_card_from_profiles(cid)
    except Exception:
        pass
    delete_card(cid)
    storage.log_operation("character_delete_library", cid)


def _map_card_ids(values, id_map, limit=0):
    """Map old card ids to canonical ones, dropping duplicates (order kept)."""
    out = []
    for raw in values if isinstance(values, list) else []:
        if not isinstance(raw, str):
            continue
        cid = raw.strip()
        cid = id_map.get(cid, cid)
        if cid and cid not in out:
            out.append(cid)
            if limit and len(out) >= limit:
                break
    return out


def _merge_memory_state(old, new):
    """Merge two character-state snapshots that collapse into one card id."""
    if not isinstance(old, dict) or not isinstance(new, dict):
        return old if isinstance(old, dict) else new

    def updated(state):
        try:
            return float(state.get("updated") or 0.0)
        except (TypeError, ValueError):
            return 0.0

    merged = dict(old)
    if updated(new) >= updated(old):
        merged.update(new)
    for key in ("goals", "relationships", "knows"):
        values = []
        for source in (old, new):
            raw = source.get(key)
            if isinstance(raw, list):
                for item in raw:
                    if isinstance(item, str) and item and item not in values:
                        values.append(item)
        if values:
            merged[key] = values
    return merged


def _remap_profile_refs(pid, id_map):
    """Rewrite every card-id reference in one profile's files."""
    d = os.path.join(storage.PROFILES_DIR, pid)
    if not os.path.isdir(d):
        return 0
    changed = 0
    player_id = ""
    if os.path.isfile(os.path.join(d, "player_character.json")):
        store = storage.JsonStore("player_character", {"id": ""}, d)
        raw = store.get()
        if isinstance(raw, dict):
            cid = raw.get("id") if isinstance(raw.get("id"), str) else ""
            mapped = id_map.get(cid, cid) if cid else ""
            if mapped != cid:
                out = dict(raw)
                out["id"] = mapped if _valid_cid(mapped) else ""
                store.set(out)
                changed += 1
            if _valid_cid(mapped):
                player_id = mapped
    if os.path.isfile(os.path.join(d, "story_characters.json")):
        store = storage.JsonStore("story_characters", [], d)
        raw = store.get()
        if isinstance(raw, list):
            mapped = _map_card_ids(raw, id_map)
            if player_id:
                mapped = [x for x in mapped if x != player_id]
            if mapped != raw:
                store.set(mapped)
                changed += 1
    if os.path.isfile(os.path.join(d, "character.json")):
        store = storage.JsonStore("character", {"id": ""}, d)
        raw = store.get()
        if isinstance(raw, dict):
            ids = []
            if isinstance(raw.get("id"), str):
                ids.append(raw["id"])
            if isinstance(raw.get("ids"), list):
                ids.extend(x for x in raw["ids"] if isinstance(x, str))
            mapped = _map_card_ids(ids, id_map, MAX_ACTIVE_CARDS)
            if player_id:
                mapped = [x for x in mapped if x != player_id]
            out = dict(raw)
            if not mapped:
                out["id"] = ""
                out.pop("ids", None)
            elif len(mapped) == 1:
                out["id"] = mapped[0]
                out.pop("ids", None)
            else:
                out["id"] = mapped[0]
                out["ids"] = mapped
            if out != raw:
                store.set(out)
                changed += 1
    if os.path.isfile(os.path.join(d, "scene.json")):
        store = storage.JsonStore("scene", dict(storage.SCENE_DEFAULT), d)
        raw = store.get()
        if isinstance(raw, dict) and isinstance(raw.get("present"), list):
            mapped = _map_card_ids(raw["present"], id_map)
            if player_id:
                mapped = [x for x in mapped if x != player_id]
            if mapped != raw["present"]:
                out = dict(raw)
                out["present"] = mapped
                store.set(out)
                changed += 1
    if os.path.isfile(os.path.join(d, "memory.json")):
        store = storage.JsonStore("memory", dict(storage.MEMORY_DEFAULT), d)
        raw = store.get()
        if isinstance(raw, dict):
            out = dict(raw)
            dirty = False
            chars = raw.get("characters")
            if isinstance(chars, dict):
                new_chars: dict = {}
                chars_changed = False
                for key, state in chars.items():
                    nk = id_map.get(key, key) if isinstance(key, str) else key
                    if nk != key:
                        chars_changed = True
                    if nk in new_chars:
                        new_chars[nk] = _merge_memory_state(new_chars[nk], state)
                        chars_changed = True
                    else:
                        new_chars[nk] = state
                if chars_changed:
                    out["characters"] = new_chars
                    dirty = True
            scenes = raw.get("scenes")
            if isinstance(scenes, list):
                new_scenes = []
                scenes_changed = False
                for item in scenes:
                    out_item = item
                    if isinstance(item, dict) and isinstance(
                        item.get("participants"), list
                    ):
                        mapped = _map_card_ids(item["participants"], id_map)
                        if mapped != item["participants"]:
                            out_item = dict(item)
                            out_item["participants"] = mapped
                            scenes_changed = True
                    new_scenes.append(out_item)
                if scenes_changed:
                    out["scenes"] = new_scenes
                    dirty = True
            last_scene = raw.get("last_scene")
            if isinstance(last_scene, dict) and isinstance(
                last_scene.get("present"), list
            ):
                mapped = _map_card_ids(last_scene["present"], id_map)
                if mapped != last_scene["present"]:
                    last_scene = dict(last_scene)
                    last_scene["present"] = mapped
                    out["last_scene"] = last_scene
                    dirty = True
            if dirty:
                store.set(out)
                changed += 1
    if os.path.isfile(os.path.join(d, "history.json")):
        store = storage.JsonStore("history", [], d)
        raw = store.get()
        if isinstance(raw, list):
            new_messages = []
            history_changed = False
            for message in raw:
                if not isinstance(message, dict):
                    new_messages.append(message)
                    continue
                msg = dict(message)
                msg_changed = False
                cid = msg.get("character_id")
                if isinstance(cid, str) and cid in id_map:
                    msg["character_id"] = id_map[cid]
                    msg_changed = True
                hero = msg.get("hero")
                if (
                    isinstance(hero, dict)
                    and isinstance(hero.get("id"), str)
                    and hero["id"] in id_map
                ):
                    hero = dict(hero)
                    hero["id"] = id_map[hero["id"]]
                    msg["hero"] = hero
                    msg_changed = True
                for key in ("character_ids", "speaker_ids"):
                    if isinstance(msg.get(key), list):
                        mapped = _map_card_ids(msg[key], id_map)
                        if mapped != msg[key]:
                            msg[key] = mapped
                            msg_changed = True
                segments = msg.get("segments")
                if isinstance(segments, list):
                    new_segments = []
                    seg_changed = False
                    for seg in segments:
                        out_seg = seg
                        if (
                            isinstance(seg, dict)
                            and isinstance(seg.get("speaker_id"), str)
                            and seg["speaker_id"] in id_map
                        ):
                            out_seg = dict(seg)
                            out_seg["speaker_id"] = id_map[seg["speaker_id"]]
                            seg_changed = True
                        new_segments.append(out_seg)
                    if seg_changed:
                        msg["segments"] = new_segments
                        msg_changed = True
                if msg_changed:
                    history_changed = True
                new_messages.append(msg)
            if history_changed:
                store.set(new_messages)
                changed += 1
    return changed


def dedupe_library():
    """Merge same-name duplicate cards in the global library (idempotent).

    Older builds cloned a library card for every story it was added to, which
    left several identical same-name entries in the library/picker. Keep the
    most recently updated card per normalized name, remap every profile's
    card references (story roster, active cast, scene, memory, history), copy
    a portrait if the canonical card lacks one, then delete the duplicates.
    """
    groups: dict[str, list[dict]] = {}
    for card in list_cards():
        key = normalize_name(card.get("name"))
        if key:
            groups.setdefault(key, []).append(card)
    id_map = {}
    for group in groups.values():
        if len(group) < 2:
            continue
        canonical = max(
            group,
            key=lambda c: (
                float(c.get("updated") or 0),
                -float(c.get("created") or 0),
            ),
        )
        keep = canonical["id"]
        for card in group:
            old = card["id"]
            if old == keep:
                continue
            id_map[old] = keep
            if not read_avatar(keep):
                avatar = read_avatar(old)
                if avatar:
                    try:
                        save_avatar(keep, avatar)
                    except OSError:
                        pass
    if not id_map:
        return 0
    active_pid = storage.active_profile_id()
    for profile in storage.list_profiles():
        pid = profile.get("id")
        if isinstance(pid, str) and storage._valid_pid(pid):
            _remap_profile_refs(pid, id_map)
    with _lock:
        for cid in id_map:
            _remove_card_files(cid)
    if active_pid and storage._valid_pid(active_pid):
        try:
            storage.activate_profile(active_pid)
        except Exception:
            pass
    storage.log_operation(
        "characters_dedupe",
        f"merged {len(id_map)} duplicate card(s): {sorted(id_map)}",
    )
    return len(id_map)


# --- active character (per profile; the library itself is global) ---


def _stored_active_ids():
    try:
        data = storage.character_store.get() or {}
    except Exception:
        return []
    if not isinstance(data, dict):
        return []
    raw = []
    primary = data.get("id")
    if isinstance(primary, str) and primary.strip():
        raw.append(primary.strip())
    extra = data.get("ids")
    if isinstance(extra, list):
        raw.extend(x.strip() for x in extra if isinstance(x, str) and x.strip())
    out = []
    for cid in raw:
        if not _valid_cid(cid) or cid in out:
            continue
        out.append(cid)
        if len(out) >= MAX_ACTIVE_CARDS:
            break
    return out


def active_ids():
    """Selected card ids in order (primary first, up to MAX_ACTIVE_CARDS)."""
    player_id = player_card_id()
    return [cid for cid in _stored_active_ids() if cid != player_id]


def active_id():
    ids = active_ids()
    return ids[0] if ids else ""


def active_datas():
    out = []
    for cid in active_ids():
        try:
            data = _read(cid)["card"].get("data") or None
        except (ValueError, OSError):
            continue
        if isinstance(data, dict):
            out.append(data)
    return out


def active_data():
    """The V2 `data` of the active (first) card, or None when off/missing."""
    datas = active_datas()
    return datas[0] if datas else None


def set_active_group(ids):
    """Select up to MAX_ACTIVE_CARDS cards, keeping the given order."""
    if not isinstance(ids, (list, tuple)):
        raise ValueError("ids must be a list")
    clean = []
    for raw in ids:
        if not isinstance(raw, str):
            raise ValueError(f"unknown character id: {raw!r}")
        cid = raw.strip()
        if not cid or cid in clean:
            continue
        if not _valid_cid(cid):
            raise ValueError(f"unknown character id: {cid!r}")
        clean.append(cid)
    if len(clean) > MAX_ACTIVE_CARDS:
        raise ValueError(f"too many active characters (max {MAX_ACTIVE_CARDS})")
    player_id = player_card_id()
    for cid in clean:
        if cid == player_id:
            raise ValueError("character is already selected as the player")
        _read(cid)  # validates existence before touching the binding
    if not clean:
        store_data = {"id": ""}
    elif len(clean) == 1:
        store_data = {"id": clean[0]}
    else:
        store_data = {"id": clean[0], "ids": list(clean)}
    storage.character_store.set(store_data)
    storage.log_operation("character_active", ", ".join(clean))
    return list(clean)


def set_active(cid):
    """Point the active profile at one card ("" switches the character off)."""
    cid = str(cid or "").strip()
    ids = set_active_group([cid] if cid else [])
    return ids[0] if ids else ""


def cast_block(datas, history_msgs, lang):
    """Prompt block for one character (unchanged) or an ensemble of several."""
    datas = list(datas or [])
    if not datas:
        return ""
    if len(datas) == 1:
        return character_block(datas[0], history_msgs, lang)
    lang = "ru" if str(lang or "").startswith("ru") else "en"
    header = {
        "en": (
            "Characters in the scene (play all of them, each with their own "
            "voice; make it clear who speaks; never speak for the user's hero):"
        ),
        "ru": (
            "Персонажи в сцене (играй всех, у каждого свой голос; ясно "
            "показывай, кто говорит; никогда не говори за героя пользователя):"
        ),
    }[lang]
    blocks = [character_block(d, history_msgs, lang) for d in datas]
    return header + "\n\n" + "\n\n".join(blocks)


# --- prompt injection ------------------------------------------------------


def _book_active(data, history_msgs):
    """Character-book entries worth injecting: constants + key matches.

    Matching is shared with the world lorebook (`lorebook._entry_score`):
    bounds, Russian endings, secondary_keys/selective and case_sensitive. The
    book's own scan_depth limits the message window, and insertion_order
    keeps the ST ordering rule (limit 20).
    """
    from . import lorebook

    book = data.get("character_book") or {}
    entries = [e for e in (book.get("entries") or []) if e.get("enabled", True)]
    if not entries:
        return []
    try:
        depth = int(book.get("scan_depth", 5))
    except (TypeError, ValueError):
        depth = 5
    if depth <= 0:
        depth = 5
    recent = lorebook._recent_text(history_msgs, depth)
    scored = []
    for i, e in enumerate(entries):
        score = lorebook._entry_score(e, recent)
        if score > 0:
            try:
                order = int(e.get("insertion_order"))
            except (TypeError, ValueError):
                order = 100
            scored.append((order, i, e))
    scored.sort(key=lambda s: (s[0], s[1]))
    return [e for _, _, e in scored[:20]]


def character_block(data, history_msgs, lang="en", heading=""):
    """The system-prompt block of the active character (spec V2 fields).

    Stacks BEFORE the world lorebook: per the V2 spec the character's own
    lore takes precedence over the world's. Only non-empty fields land in
    the block; token_budget of the book is not enforced yet (kept simple).
    """
    lang = "ru" if str(lang or "").startswith("ru") else "en"
    lines = []
    labels = {
        "en": (
            "Character (active):",
            "Character lore (active):",
            "Description",
            "Personality",
            "Scenario",
        ),
        "ru": (
            "Персонаж (активный):",
            "Лор персонажа (активный):",
            "Описание",
            "Характер",
            "Обстановка",
        ),
    }[lang]
    head = f"{(heading or labels[0])} {data.get('name') or ''}".strip()
    lines.append(head)
    for field, label in (
        ("description", labels[2]),
        ("personality", labels[3]),
        ("scenario", labels[4]),
    ):
        v = _text(data.get(field))
        if v:
            lines.append(f"{label}: {v}")
    book = _book_active(data, history_msgs)
    if book:
        lines.append(labels[1])
        for e in book:
            content = _text(e.get("content"))
            if content:
                lines.append(f"- {content}")
    return "\n".join(lines)


def _hero_continuity_text(history_msgs, current_name, lang):
    """Warn the model when active and past user turns belong to different heroes."""
    current_name = _text(current_name)
    others = []
    for msg in history_msgs or []:
        if not isinstance(msg, dict) or msg.get("role") != "user":
            continue
        name = message_hero_name(msg)
        if name and name != current_name and name not in others:
            others.append(name)
    if not others:
        return ""
    names = ", ".join(others)
    if lang == "ru":
        if current_name:
            return (
                "Связность героя игрока:\n"
                "- Сообщения игрока в истории подписаны именем героя, который их написал (`Имя: ...`).\n"
                f"- Текущий герой игрока: {current_name}.\n"
                f"- Более ранние сообщения под именами {names} принадлежат другим "
                f"персонажам, а не {current_name}. Не путай их: NPC знают и "
                f"воспринимают {current_name} согласно его собственной карточке, "
                "внешности, прошлому и отношениям; никогда не переноси слова, "
                f"поступки, репутацию или отношения другого героя на {current_name} "
                f"и не называй {current_name} чужим именем."
            )
        return (
            "Связность героя игрока:\n"
            f"- Сейчас у игрока не выбран герой. Более ранние сообщения под "
            f"именами {names} принадлежат тем отдельным персонажам; не смешивай "
            "их в одного героя."
        )
    if current_name:
        return (
            "Player hero continuity:\n"
            "- Player messages in this history are labelled with the hero who "
            "wrote them (`Name: ...`).\n"
            f"- Current player hero: {current_name}.\n"
            f"- Earlier messages labelled {names} belong to those other "
            f"characters, not to {current_name}. Keep them distinct: NPCs know "
            f"and react to {current_name} according to {current_name}'s own "
            "card, appearance, history and relationships; never transfer "
            "another hero's words, deeds, reputation or relationships onto "
            f"{current_name}, and never address {current_name} by another "
            "hero's name."
        )
    return (
        "Player hero continuity:\n"
        "- The player currently has no selected hero. Earlier messages "
        f"labelled {names} belong to those separate characters; do not merge "
        "them into one hero."
    )


def hero_block(data, history_msgs, lang="en"):
    """System-prompt block for the player's chosen hero card (+ continuity).

    When history contains user turns written by other heroes, a continuity
    note tells the model to keep the current hero distinct from earlier ones.
    """
    key = "ru" if str(lang or "").startswith("ru") else "en"
    heading = "Герой игрока:" if key == "ru" else "Player character (hero):"
    parts = []
    current_name = ""
    if isinstance(data, dict):
        current_name = _text(data.get("name"))
        block = character_block(data, history_msgs, key, heading=heading)
        if block.strip():
            parts.append(block)
    continuity = _hero_continuity_text(history_msgs, current_name, key)
    if continuity:
        parts.append(continuity)
    return "\n\n".join(parts)
