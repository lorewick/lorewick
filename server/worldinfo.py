"""Bridge: Lorewick lorebook ↔ SillyTavern World Info (standalone format).

ST's world book is one JSON file:

    {"name": str, "description": str,
     "entries": {"0": {"uid": 0, "key": [...], "keysecondary": [...],
                       "comment": str, "content": str, "constant": bool,
                       "selective": bool, "order": int, "position": int,
                       "disable": bool, …}, …}}

`entries` is an object keyed by stringified uid; entries with missing fields
receive defaults on import (ST behaviour, mirrored here).

Our entry (lorebook.py): {id, title, keys, content, constant, tags, …}.
Mapping both ways: keys → key, title → comment, content → content,
constant → constant. Our tags and ids have no slot in the ST format and are
therefore dropped on export (documented, one-way loss); on import the entry
gets fresh ids and no tags.

This is the "world book" half of the lore split: character lore lives in the
card's character_book (characters.py), world lore here — the two never
duplicate each other.
"""

import time
import uuid

# ST injection positions (native numeric enum); we always import at depth 0.
_POSITION_DEFAULT = 0
_ORDER_DEFAULT = 100


class WorldInfoError(ValueError):
    """Invalid world book payload (maps to HTTP 400)."""


def to_worldinfo(entries, name="", description=""):
    """Our lorebook entries → ST World Info dict (entries keyed by string)."""
    out = {
        "name": str(name or ""),
        "description": str(description or ""),
        "entries": {},
    }
    for i, e in enumerate(entries or []):
        try:
            order = int(e.get("insertion_order", _ORDER_DEFAULT))
        except (TypeError, ValueError):
            order = _ORDER_DEFAULT
        out["entries"][str(i)] = {
            "uid": i,
            "key": [str(k) for k in (e.get("keys") or [])],
            "keysecondary": [str(k) for k in (e.get("secondary_keys") or [])],
            "comment": str(e.get("title") or ""),
            "content": str(e.get("content") or ""),
            "constant": bool(e.get("constant")),
            "selective": bool(e.get("selective", False)),
            "order": order,
            "position": _POSITION_DEFAULT,
            "disable": False,
        }
    return out


def from_worldinfo(book):
    """ST World Info dict → our lorebook entry dicts (new ids, no tags).

    Accepts the native object shape and, tolerantly, an entries array.
    Raises WorldInfoError on anything else.
    """
    if not isinstance(book, dict):
        raise WorldInfoError("world book must be a JSON object")
    raw = book.get("entries")
    if isinstance(raw, dict):
        items = list(raw.values())
    elif isinstance(raw, list):
        items = raw
    else:
        raise WorldInfoError("world book has no entries object")
    out = []
    for item in items:
        if not isinstance(item, dict):
            raise WorldInfoError("world book entry must be an object")
        if item.get("disable") is True:
            continue  # disabled ST entries must not silently activate
        keys = item.get("key") or item.get("keys") or []
        if isinstance(keys, str):
            keys = [keys]
        if not isinstance(keys, list):
            raise WorldInfoError("world book entry keys must be an array")
        secondary = item.get("keysecondary") or item.get("secondary_keys") or []
        if isinstance(secondary, str):
            secondary = [secondary]
        if not isinstance(secondary, list):
            secondary = []
        content = item.get("content")
        content = content.strip() if isinstance(content, str) else ""
        title = item.get("comment") or item.get("name") or ""
        title = title.strip() if isinstance(title, str) else ""
        if not content and not title and not keys:
            continue  # empty stub — skip instead of storing noise
        try:
            order = item.get("order", item.get("insertion_order", _ORDER_DEFAULT))
            if isinstance(order, bool):
                order = _ORDER_DEFAULT
            order = int(order)
        except (TypeError, ValueError):
            order = _ORDER_DEFAULT
        now = round(time.time(), 3)
        out.append(
            {
                "id": uuid.uuid4().hex[:10],
                "title": title or (keys[0] if keys else "entry"),
                "keys": [str(k).strip().lower() for k in keys if str(k).strip()],
                "secondary_keys": [
                    str(k).strip().lower() for k in secondary if str(k).strip()
                ],
                "content": content,
                "constant": bool(item.get("constant")),
                "tags": [],
                "selective": bool(item.get("selective", False)),
                "insertion_order": order,
                "created": now,
                "updated": now,
            }
        )
    return out
