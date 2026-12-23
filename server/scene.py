"""Roleplay scene state + deterministic director (Part 1).

A scene is a small per-profile object (scene.json):
    {version, initialized, present: [card ids], location, time, updated}

`time` is a free-form in-story label ("evening", "an hour later", "day 2"),
never a parsed clock: it is shown to the model as canonical scene context and
the user updates it when the scene's time changes.

`present` is the on-screen roster: characters physically in the current
scene. On first use it is seeded from the old active cast (or from all story
cards when no active cast exists), so old stories keep working. The roster of
all characters in the story is always `characters.story_card_ids()`.

The director is deterministic and cheap: it adds story characters named in
the user's message to the scene, then selects up to MAX_SPEAKERS present
characters (mentioned characters first, then filling from the present order).
No extra model call is made here; Part 1 feeds the selected cards to the
existing single-call generation with scene rules + a reply budget.
"""

import os
import random
import re
import time as time_mod

from . import characters, storage

MAX_SCENE_CHARACTERS = 8
MAX_SPEAKERS = 2
MAX_LOCATION_CHARS = 200
MAX_TIME_CHARS = 200


def _valid_cid(value):
    return isinstance(value, str) and bool(characters._CID_RE.match(value))


def _clean_present(raw):
    out = []
    for value in raw or []:
        if not _valid_cid(value):
            continue
        if value not in out:
            out.append(value)
        if len(out) >= MAX_SCENE_CHARACTERS:
            break
    return out


def normalize_scene(raw):
    """Defensive read of scene.json (old/corrupt data → usable defaults)."""
    if not isinstance(raw, dict):
        raw = {}
    updated = raw.get("updated")
    try:
        updated = float(updated or 0.0)
    except (TypeError, ValueError):
        updated = 0.0
    return {
        "version": 1,
        "initialized": bool(raw.get("initialized", False)),
        "present": _clean_present(raw.get("present")),
        "location": str(raw.get("location") or "").strip()[:MAX_LOCATION_CHARS],
        "time": str(raw.get("time") or "").strip()[:MAX_TIME_CHARS],
        "updated": updated,
    }


def _story_ids():
    ids = characters.story_card_ids()
    return [cid for cid in ids if _valid_cid(cid)]


def get_scene():
    """Current scene; initializes `present` on first read and prunes stale ids."""
    raw = normalize_scene(
        storage.scene_store.get() if storage.scene_store is not None else {}
    )
    story_ids = _story_ids()
    story_set = set(story_ids)
    present = [cid for cid in raw["present"] if cid in story_set]
    changed = present != raw["present"]
    initialized = raw["initialized"]
    if not initialized and story_ids:
        active = [cid for cid in characters.active_ids() if cid in story_set]
        source = active if active else story_ids
        present = list(source[:MAX_SCENE_CHARACTERS])
        initialized = True
        changed = True
    scene = {
        "version": 1,
        "initialized": initialized,
        "present": present,
        "location": raw["location"],
        "time": raw["time"],
        "updated": raw["updated"],
    }
    if changed and storage.scene_store is not None:
        scene["updated"] = round(time_mod.time(), 3)
        storage.scene_store.set(scene)
    return scene


def set_scene(present, location=None, time=None):
    """Persist an explicit scene roster (validated against the story cards).

    `location=None` / `time=None` keep the current value; an empty string
    clears that field. `time` is a free-form in-story label, not a clock.
    """
    if not isinstance(present, (list, tuple)):
        raise ValueError("present must be a list")
    story_set = set(_story_ids())
    clean = []
    for raw in present:
        cid = str(raw or "").strip()
        if not _valid_cid(cid):
            raise ValueError(f"unknown character id: {cid!r}")
        if cid not in story_set:
            raise ValueError(f"character is not in this story: {cid!r}")
        if cid not in clean:
            clean.append(cid)
    if len(clean) > MAX_SCENE_CHARACTERS:
        raise ValueError(
            f"too many characters in the scene (max {MAX_SCENE_CHARACTERS})"
        )
    current = normalize_scene(
        storage.scene_store.get() if storage.scene_store is not None else {}
    )
    loc = current["location"] if location is None else str(location).strip()
    tm = current["time"] if time is None else str(time).strip()
    scene = {
        "version": 1,
        "initialized": True,
        "present": clean,
        "location": loc[:MAX_LOCATION_CHARS],
        "time": tm[:MAX_TIME_CHARS],
        "updated": round(time_mod.time(), 3),
    }
    if storage.scene_store is not None:
        storage.scene_store.set(scene)
    storage.log_operation("scene_set", ", ".join(clean) or "(empty)")
    return scene


def remove_from_active_scene(cid):
    """Drop a card id from the active profile's scene roster."""
    cid = str(cid or "").strip()
    if not _valid_cid(cid) or storage.scene_store is None:
        return
    raw = storage.scene_store.get()
    if not isinstance(raw, dict) or not isinstance(raw.get("present"), list):
        return
    if cid not in raw["present"]:
        return
    updated = dict(raw)
    updated["present"] = [x for x in raw["present"] if x != cid]
    updated["updated"] = round(time_mod.time(), 3)
    storage.scene_store.set(updated)


def remove_card_from_profiles(cid):
    """Drop a deleted card id from every profile's scene roster."""
    cid = str(cid or "").strip()
    if not _valid_cid(cid):
        return
    active_pid = storage.active_profile_id()
    for profile in storage.list_profiles():
        pid = profile.get("id")
        if not isinstance(pid, str) or not storage._valid_pid(pid):
            continue
        if pid == active_pid:
            if storage.scene_store is None:
                continue
            store = storage.scene_store
        else:
            d = os.path.join(storage.PROFILES_DIR, pid)
            if not os.path.isdir(d):
                continue
            store = storage.JsonStore("scene", dict(storage.SCENE_DEFAULT), d)
        raw = store.get()
        if not isinstance(raw, dict) or not isinstance(raw.get("present"), list):
            continue
        if cid not in raw["present"]:
            continue
        updated = dict(raw)
        updated["present"] = [x for x in raw["present"] if x != cid]
        updated["updated"] = round(time_mod.time(), 3)
        store.set(updated)


def add_present(ids):
    """Add story characters to the scene roster (used for mentions/entrances)."""
    scene = get_scene()
    story_set = set(_story_ids())
    changed = False
    present = list(scene["present"])
    for raw in ids or []:
        cid = str(raw or "").strip()
        if (
            not _valid_cid(cid)
            or cid not in story_set
            or cid in present
            or len(present) >= MAX_SCENE_CHARACTERS
        ):
            continue
        present.append(cid)
        changed = True
    if changed and storage.scene_store is not None:
        scene["present"] = present
        scene["updated"] = round(time_mod.time(), 3)
        storage.scene_store.set(scene)
    return scene


# ---------------------------------------------------------------- director


def _story_roster():
    roster = []
    for cid in _story_ids():
        try:
            data = characters.get_card(cid)["card"].get("data") or {}
        except (ValueError, OSError):
            continue
        if isinstance(data, dict):
            roster.append(
                {"id": cid, "name": str(data.get("name") or "").strip(), "data": data}
            )
    return roster


def _card_names(data):
    names = []
    name = str((data or {}).get("name") or "").strip()
    if name:
        names.append(name)
    aliases = (data or {}).get("aliases")
    if isinstance(aliases, list):
        for alias in aliases:
            text = str(alias or "").strip()
            if text and text not in names:
                names.append(text)
    return names


def _name_patterns(name):
    """Word-boundary patterns for a name, tolerating common Russian endings
    (Вика → Вике/Вику, Коля → Коле/Колю, Иван → Ивана/Ивану)."""
    name = str(name or "").strip()
    if len(name) < 2:
        return []
    words = name.split()
    variants = [name]
    if len(words) > 1 and len(words[0]) >= 3:
        variants.append(words[0])
    patterns = []
    for variant in variants:
        lower = variant.lower()
        if lower[-1] in "ая":
            base = variant[:-1]
            tail = r"(?:а|я|е|ё|и|у|ю|ой|ей|ою|ею|ы)?"
        elif lower[-1] in "ьй":
            base = variant[:-1]
            tail = r"(?:ь|й|я|ю|е|и|ей|ем|ём|ом)?"
        else:
            base = variant
            tail = r"(?:а|я|у|ю|ы|и|е|ом|ем|ой|ей)?"
        patterns.append(r"(?<!\w)" + re.escape(base) + tail + r"(?!\w)")
    return patterns


def _mention_pos(text, name):
    """Earliest word-boundary match of a card name/alias in `text`."""
    if len(str(name or "").strip()) < 2 or not text:
        return None
    positions = []
    for pattern in _name_patterns(name):
        try:
            m = re.search(pattern, text, re.IGNORECASE)
        except re.error:
            continue
        if m:
            positions.append(m.start())
    return min(positions) if positions else None


def mentioned_ids(text, roster):
    """Story card ids mentioned in text, ordered by first mention position."""
    found = []
    for card in roster:
        positions = [
            pos
            for pos in (_mention_pos(text, n) for n in _card_names(card["data"]))
            if pos is not None
        ]
        if positions:
            found.append((min(positions), card["id"]))
    found.sort(key=lambda item: (item[0], item[1]))
    out = []
    for _, cid in found:
        if cid not in out:
            out.append(cid)
    return out


def story_roster():
    """Public roster [{id, name, data}] for story characters (director use)."""
    return _story_roster()


def present_names(ids):
    by_id = {card["id"]: card["name"] for card in _story_roster()}
    return [by_id[cid] for cid in (ids or []) if by_id.get(cid)]


def _recent_speaker_ids(history, turns=2):
    """Speaker ids from the last `turns` assistant messages."""
    out = []
    seen_turns = 0
    for msg in reversed(history or []):
        if not isinstance(msg, dict) or msg.get("role") != "assistant":
            continue
        seen_turns += 1
        for cid in msg.get("speaker_ids") or []:
            if isinstance(cid, str) and cid not in out:
                out.append(cid)
        for seg in msg.get("segments") or []:
            if isinstance(seg, dict) and seg.get("kind") == "speaker":
                cid = str(seg.get("speaker_id") or "")
                if cid and cid not in out:
                    out.append(cid)
        if seen_turns >= turns:
            break
    return out


def _continuation_speakers(present, recent):
    """Random fresh speaker(s) for a Continue-scene beat, avoiding recent ones."""
    if not present:
        return []
    recent_set = set(recent or [])
    fresh = [cid for cid in present if cid not in recent_set]
    pool = fresh or list(present)
    if not pool:
        return []
    if len(pool) >= 2 and random.random() < 0.25:
        return random.sample(pool, 2)
    return [random.choice(pool)]


def director_plan(text="", history=None, continuation=False):
    """Pick the speakers/cards for one roleplay turn.

    Mentions drive the selection deterministically. For `continuation=True`
    (the Continue scene button) the speaker(s) are chosen at random from the
    present cast, preferring characters who did not speak in the last turns,
    so repeated taps do not repeat the same hero/beat.
    """
    text = str(text or "")
    roster = _story_roster()
    by_id = {card["id"]: card for card in roster}
    mentions = mentioned_ids(text, roster)
    if mentions:
        scene = add_present(mentions)
    else:
        scene = get_scene()
    present = [cid for cid in scene.get("present", []) if cid in by_id]
    present_set = set(present)
    speakers = []
    if continuation and not mentions:
        speakers = _continuation_speakers(present, _recent_speaker_ids(history))
    else:
        for cid in mentions:
            if cid in present_set and cid not in speakers:
                speakers.append(cid)
            if len(speakers) >= MAX_SPEAKERS:
                break
        if len(speakers) < MAX_SPEAKERS:
            for cid in present:
                if cid not in speakers:
                    speakers.append(cid)
                if len(speakers) >= MAX_SPEAKERS:
                    break
    cast = [by_id[cid]["data"] for cid in speakers if cid in by_id]
    return {
        "scene": scene,
        "present": present,
        "speaker_ids": speakers,
        "cast": cast,
        "mentions": mentions,
    }
