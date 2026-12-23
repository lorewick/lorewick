"""Lorebook: entries with trigger keys + context assembly for the model.

An entry is world knowledge: a character, a place, an item, a world rule.
Entries carry trigger keys — when the user's recent messages mention them,
the entry becomes "active" and is injected into the system prompt. Constant
entries are always active. Entries tagged "story" are chapters of the tale
(the chronicle): the latest ones are always in context within a character
budget.
"""

import re
import time
import uuid

from . import characters, locale_pack, prompts, storage


def _clean_title(value):
    """Title is always a non-empty-trimmed string (never an int/None)."""
    return str(value or "").strip()


def _clean_content(value):
    return str(value or "").strip()


def _clean_keys(value):
    """Coerce to a list of trimmed lowercase key strings. A bare string becomes
    one key (not iterated char-by-char); non-string items are dropped — the same
    rule characters._str_list applies, so one bad field cannot 500 later."""
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, list):
        return []
    out = []
    for k in value:
        s = str(k).strip().lower()
        if s:
            out.append(s)
    return out


def _clean_order(value, default=100):
    try:
        if isinstance(value, bool):
            return default
        return int(value)
    except (TypeError, ValueError):
        return default


def _clean_depth(value):
    try:
        if isinstance(value, bool):
            return 0
        return max(0, int(value))
    except (TypeError, ValueError):
        return 0


def new_entry(title, keys, content, constant=False, tags=None):
    return {
        "id": uuid.uuid4().hex[:10],
        "title": _clean_title(title),
        "keys": _clean_keys(keys),
        "content": _clean_content(content),
        "constant": bool(constant),
        "tags": tags if isinstance(tags, list) else [],
        "secondary_keys": [],
        "selective": False,
        "insertion_order": 100,
        "created": round(time.time(), 3),
        "updated": round(time.time(), 3),
    }


def normalize_entries(entries):
    """Coerce a list of lorebook entries (backup import or any external
    source) into the shape the app expects — P1-19. A damaged or old-format
    entry must never reach generation: non-dicts are dropped, every field is
    type-coerced, missing ids and timestamps are filled in. Export format
    is unchanged; normalization happens on input only."""
    out = []
    for e in entries or []:
        if not isinstance(e, dict):
            continue
        eid = str(e.get("id") or "").strip() or uuid.uuid4().hex[:10]
        updated = e.get("updated")
        if isinstance(updated, bool) or not isinstance(updated, (int, float)):
            updated = time.time()
        created = e.get("created")
        if isinstance(created, bool) or not isinstance(created, (int, float)):
            created = updated
        tags = e.get("tags")
        out.append(
            {
                "id": eid,
                "title": _clean_title(e.get("title")),
                "keys": _clean_keys(e.get("keys")),
                "content": _clean_content(e.get("content")),
                "constant": bool(e.get("constant", False)),
                "tags": (
                    # keep only real strings: stringifying None would invent
                    # a garbage tag called "None" (keys follow _clean_keys,
                    # where str-coercion is the established convention)
                    [t for t in tags if isinstance(t, str) and t.strip()]
                    if isinstance(tags, list)
                    else []
                ),
                "secondary_keys": _clean_keys(e.get("secondary_keys")),
                "selective": bool(e.get("selective", False)),
                "insertion_order": _clean_order(e.get("insertion_order", 100)),
                "scan_depth": _clean_depth(e.get("scan_depth", 0)),
                "case_sensitive": bool(e.get("case_sensitive", False)),
                "created": round(float(created), 3),
                "updated": round(float(updated), 3),
            }
        )
    return out


def normalize_title(value):
    """Normalized lookup key for duplicate detection: casefold, ё=е, punctuation
    and repeated whitespace collapsed."""
    s = str(value or "").casefold().replace("ё", "е")
    s = re.sub(r"[^\w\s]", " ", s, flags=re.UNICODE).replace("_", " ")
    return " ".join(s.split())


def _contains_phrase(haystack, needle):
    """Whole-phrase containment; CJK/Hangul scripts have no spaces, so a
    two-character substring also counts for them."""
    if not haystack or not needle or haystack == needle:
        return False
    if f" {needle} " in f" {haystack} " or f" {haystack} " in f" {needle} ":
        return True
    if len(needle) >= 2 and len(haystack) >= 2:
        if re.search(r"[\u2e80-\u9fff\uac00-\ud7af]", haystack + needle):
            return needle in haystack or haystack in needle
    return False


def find_duplicate_entry(title, keys=None, entries=None):
    """Best matching existing entry for a proposed title/keys, or None.

    Matching is deliberately conservative: exact normalized title, alias/key
    equality, whole-phrase containment, or reordered/contained word sets.
    Shared generic keys alone never merge two different entities ("Анна" and
    "Борис" both tagged "героиня" stay separate). This keeps the wizard from
    creating "Анна", "анна" and "Анна (королева)" as three unrelated entries.
    """
    nt = normalize_title(title)
    if not nt:
        return None
    pool = list(entries) if entries is not None else storage.lorebook_store.get()
    nkeys = {normalize_title(k) for k in (keys or []) if normalize_title(k)}
    nt_words = {w for w in nt.split() if len(w) >= 2}
    best = None
    best_score = 0
    for ent in pool:
        if not isinstance(ent, dict):
            continue
        et = normalize_title(ent.get("title"))
        if not et:
            continue
        ekeys = {
            normalize_title(k) for k in (ent.get("keys") or []) if normalize_title(k)
        }
        et_words = {w for w in et.split() if len(w) >= 2}
        score = 0
        if nt == et:
            score = 100
        elif nt in ekeys or et in nkeys:
            score = 92
        elif _contains_phrase(et, nt):
            score = 82
        elif nt_words and et_words and nt_words == et_words:
            score = 75
        elif (
            nt_words
            and et_words
            and (
                (len(nt_words) >= 2 and nt_words <= et_words)
                or (len(et_words) >= 2 and et_words <= nt_words)
            )
        ):
            score = 68
        if score > best_score:
            best_score = score
            best = ent
    return best if best_score >= 65 else None


def add_entry(title, keys, content, constant=False, tags=None):
    entry = new_entry(title, keys, content, constant, tags)
    storage.lorebook_store.update(lambda d: d.append(entry))
    storage.log_operation("lorebook_add", entry["title"])
    return entry


def update_entry(entry_id, fields):
    found = None

    def _upd(d):
        nonlocal found
        for e in d:
            if e["id"] == entry_id:
                # coerce the known fields instead of a raw update(): a single
                # wrong-typed value (title=5, keys="a,b") stored raw would crash
                # every later chat / lorebook update with a 500
                if "title" in fields:
                    e["title"] = _clean_title(fields["title"])
                if "content" in fields:
                    e["content"] = _clean_content(fields["content"])
                if "keys" in fields:
                    e["keys"] = _clean_keys(fields["keys"])
                if "constant" in fields:
                    e["constant"] = bool(fields["constant"])
                if "tags" in fields:
                    e["tags"] = (
                        fields["tags"] if isinstance(fields["tags"], list) else []
                    )
                if "secondary_keys" in fields:
                    e["secondary_keys"] = _clean_keys(fields["secondary_keys"])
                if "selective" in fields:
                    e["selective"] = bool(fields["selective"])
                if "insertion_order" in fields:
                    e["insertion_order"] = _clean_order(fields["insertion_order"])
                if "scan_depth" in fields:
                    e["scan_depth"] = _clean_depth(fields["scan_depth"])
                if "case_sensitive" in fields:
                    e["case_sensitive"] = bool(fields["case_sensitive"])
                e["updated"] = round(time.time(), 3)
                found = e
                break

    storage.lorebook_store.update(_upd)
    storage.log_operation("lorebook_upd", entry_id)
    return found


def upsert_entries(entries, tags=None):
    """Merges model-provided entries into the lorebook by title.

    If an entry with the same title exists — updates its content and extends
    its keys; otherwise creates a new one. Returns [{action: added|updated, title}].
    """
    result = []
    for e in entries or []:
        if not isinstance(e, dict):
            continue
        title = str(e.get("title", "")).strip()[:200]
        content = str(e.get("content", "")).strip()
        if not title or not content:
            continue
        keys = e.get("keys", [])
        if isinstance(keys, str):
            keys = [keys]
        keys = [str(k).strip().lower() for k in keys if str(k).strip()]
        existing = find_duplicate_entry(title, keys)
        if existing:
            merged_keys = list(dict.fromkeys(existing.get("keys", []) + keys))
            update_entry(existing["id"], {"content": content, "keys": merged_keys})
            storage.log_operation(
                "lorebook_upsert_merged",
                f"{title!r} -> {existing.get('title')!r}",
            )
            result.append({"action": "updated", "title": title})
        else:
            add_entry(title, keys or [title.lower()], content, tags=list(tags or []))
            result.append({"action": "added", "title": title})
    if result:
        storage.log_operation("lorebook_upsert", f"{len(result)} entries")
    return result


def copy_entry(entry_id, title=None):
    """Duplicate an entry (keeps hidden fields) and return the new entry."""
    source = None
    for e in storage.lorebook_store.get():
        if e.get("id") == entry_id:
            source = e
            break
    if source is None:
        return None
    new = new_entry(
        title or (str(source.get("title") or "") + " (copy)"),
        list(source.get("keys") or []),
        source.get("content") or "",
        bool(source.get("constant", False)),
        list(source.get("tags") or []),
    )
    for field in (
        "secondary_keys",
        "selective",
        "insertion_order",
        "scan_depth",
        "case_sensitive",
    ):
        if field in source:
            new[field] = source[field]
    storage.lorebook_store.update(lambda d: d.append(new))
    storage.log_operation("lorebook_copy", f"{entry_id} -> {new['id']}")
    return new


def delete_entry(entry_id):
    def _del(d):
        for i, e in enumerate(d):
            if e["id"] == entry_id:
                del d[i]
                return True
        return False

    storage.lorebook_store.update(_del)
    storage.log_operation("lorebook_del", entry_id)


def list_entries():
    return storage.lorebook_store.get()


def add_story_entry(title, content, keys=None):
    """A "story" entry — a chapter of the tale. The latest ones are always in context."""
    return add_entry(title, keys or ["story"], content, constant=False, tags=["story"])


def _match_key(key, text, case_sensitive=False):
    """Safe key matching with word boundaries and Russian endings.

    - short single keys (<5 chars) match only as exact whole words;
    - longer single keys match by a 4-char stem plus up to 3 ending letters;
    - phrases / punctuation keys match as a bounded phrase;
    - keys shorter than 3 chars are ignored; no user regexes are ever run.
    """
    if not isinstance(key, str):
        return False
    k = key.strip()
    t = str(text or "")
    if len(k) < 3 or not t:
        return False
    if not case_sensitive:
        k = k.lower()
        t = t.lower()
    flags = 0 if case_sensitive else re.IGNORECASE
    has_phrase = any(not ch.isalnum() for ch in k)
    if has_phrase or len(k) < 4:
        pattern = r"(?<!\w)" + re.escape(k) + r"(?!\w)"
    else:
        tail = max(3, len(k) - 4 + 3)
        pattern = r"(?<!\w)" + re.escape(k[:4]) + r"\w{0," + str(tail) + r"}(?!\w)"
    try:
        return re.search(pattern, t, flags) is not None
    except re.error:
        return False


def _entry_score(entry, text):
    """How many of the entry's keys were found in the text.

    Defensive reads (P1-19): an already-corrupted on-disk entry (missing
    `constant`, non-string keys) must not crash generation with a KeyError."""
    if entry.get("constant", False):
        return 999  # constants are always active
    cs = bool(entry.get("case_sensitive", False))
    keys = entry.get("keys") or []
    score = 0
    for k in keys:
        if _match_key(k, text, cs):
            score += 1
    if score and entry.get("selective"):
        secondary = entry.get("secondary_keys") or []
        if secondary:
            if not any(_match_key(k, text, cs) for k in secondary):
                return 0
    return score


DEFAULT_SCAN_DEPTH = 8
MATCH_TEXT_LIMIT = 6000
MAX_ACTIVE_ENTRIES = 16
MAX_ACTIVE_CHARS = 6000


def _entry_order(entry):
    return _clean_order(entry.get("insertion_order", 100))


def _entry_created(entry):
    value = entry.get("created")
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return 0.0
    return float(value)


def _recent_text(history_msgs, depth):
    msgs = list(history_msgs or [])[-depth:] if depth > 0 else []
    return "\n".join(str(m.get("content") or "") for m in msgs)[-MATCH_TEXT_LIMIT:]


def active_entries(entries, history_msgs, limit=16):
    """Entries whose keys appear in recent user and model messages (+ constants).

    Exposed separately for testability and for a future "why was this entry
    shown" debug view.
    """
    history_msgs = list(history_msgs or [])
    text_cache = {}

    def text_for(depth):
        if depth not in text_cache:
            text_cache[depth] = _recent_text(history_msgs, depth)
        return text_cache[depth]

    cap = MAX_ACTIVE_ENTRIES if limit is None else min(int(limit), MAX_ACTIVE_ENTRIES)
    constants = []
    scored = []
    for i, e in enumerate(entries or []):
        if not isinstance(e, dict):
            continue
        if e.get("constant", False):
            constants.append((999, i, e))
            continue
        depth = _clean_depth(e.get("scan_depth", 0)) or DEFAULT_SCAN_DEPTH
        score = _entry_score(e, text_for(depth))
        if score > 0:
            scored.append((score, i, e))

    def _sort_key(item):
        score, idx, entry = item
        return (
            -score,
            _entry_order(entry),
            _entry_created(entry),
            idx,
        )

    constants.sort(key=_sort_key)
    scored.sort(key=_sort_key)
    out = []
    used_chars = 0
    for _, _, entry in constants:
        out.append(entry)
        used_chars += len(str(entry.get("content") or ""))
    for _, _, entry in scored:
        if len(out) >= cap:
            break
        size = len(str(entry.get("content") or ""))
        if used_chars + size > MAX_ACTIVE_CHARS:
            continue  # an oversized entry is skipped; later ones may still fit
        out.append(entry)
        used_chars += size
    return out


def chronicle_text(entries, cfg):
    """Recent story chapters within the configured character budget."""
    stories = [e for e in entries if "story" in (e.get("tags") or [])]
    stories.sort(key=lambda e: e.get("created") or 0)
    story_text = ""
    budget = int(cfg.get("max_story_chars", 4000))
    for e in reversed(stories):
        # defensive reads (P1-19): a corrupted entry without title/content
        # degrades to an empty block instead of crashing generation
        block = f"--- {e.get('title') or ''} ---\n{e.get('content') or ''}"
        if len(story_text) + len(block) > budget:
            # skip an oversized chapter, keep trying older (smaller) ones —
            # one huge chapter must not wipe the whole chronicle
            continue
        story_text = block + "\n" + story_text
    return story_text.strip()


def build_context(
    history_msgs,
    cfg=None,
    entries=None,
    mode=None,
    character=None,
    recap="",
    relevant=None,
    cast=None,
    player=None,
    memory_text="",
    scene_state=None,
):
    """Assembles the system prompt: role + character + lorebook + chronicle + structured memory + recap + relevant + style at the end.

    Order matters: the style block and the turn hint go AFTER the lore — models
    hear the end of the system prompt most strongly (recency effect). The
    active character (SillyTavern V2 card data, when set) stacks before the
    world lorebook: per the spec the character's own lore takes precedence.

    mode: the chat mode of the profile ("story" | "roleplay"). Story mode
    keeps the user's cfg.system_prompt (the narrator role is user-tweakable);
    roleplay always uses the built-in game-master role — a narrator role would
    break the GM contract. None → the active profile's mode.
    """
    cfg = cfg or storage.config_store.get()
    if entries is None:
        entries = storage.lorebook_store.get()
    if mode is None:
        mode = storage.active_mode()
    mode = storage.normalize_mode(mode) or "story"

    active = active_entries(entries, history_msgs)
    story_text = chronicle_text(entries, cfg)

    lang = storage.story_lang(cfg)
    en_labels = (
        "Lorebook (active entries):",
        "Story (recent chapters, chronicle):",
        "Story so far (earlier events):",
        "Relevant moments from earlier in the story:",
        "Memory (scene, characters, open threads):",
    )
    labels = {
        "en": en_labels,
        "ru": (
            "Lorebook (актуальные записи):",
            "История (последние главы, хроника):",
            "Ранее в истории:",
            "Подходящие моменты из прошлой истории:",
            "Память истории (сцена, персонажи, открытые линии):",
        ),
    }.get(lang)
    if labels is None:
        # Other locales take translated labels from the prompt pack; a missing
        # key falls back to English. A new/partial locale must never crash
        # generation (this used to be a bare dict[lang] lookup — KeyError for
        # 12 of the 14 supported languages).
        label_keys = (
            "lorebook_label_entries",
            "lorebook_label_chapters",
            "lorebook_label_recap",
            "lorebook_label_relevant",
            "lorebook_label_memory",
        )
        labels = tuple(
            locale_pack.tr(lang, key, default)
            for key, default in zip(label_keys, en_labels, strict=True)
        )
    if not character and cast:
        character = cast[0]
    if mode == "roleplay":
        role = prompts.role_prompt("roleplay", lang)
    else:
        # a character card's own system prompt overrides the narrator role
        role = _text_or_none(character.get("system_prompt")) if character else ""
        user_role = cfg.get("system_prompt", "").strip()
        if not role:
            # the stored config default IS the English built-in role, frozen
            # at config creation — when the story language is Russian it is
            # a stale-language default, not a user choice: swap in the
            # localized built-in. Any customized prompt wins as-is.
            if user_role and user_role == prompts.role_prompt("story", "en"):
                role = prompts.role_prompt("story", lang)
            else:
                role = user_role or prompts.role_prompt("story", lang)
    parts = [role]
    if mode == "roleplay":
        hero = characters.hero_block(
            player if isinstance(player, dict) else None, history_msgs, lang
        )
        if hero.strip():
            parts.append(hero)
        if isinstance(scene_state, dict):
            try:
                from . import actors as actors_mod
                from . import scene as scene_mod

                present_names = scene_mod.present_names(
                    scene_state.get("present") or []
                )
                hero_name = (
                    str(player.get("name") or "").strip()
                    if isinstance(player, dict)
                    else ""
                )
                scene_text = actors_mod.scene_context(
                    lang, scene_state, present_names, hero_name
                )
                if scene_text.strip():
                    parts.append(scene_text)
            except Exception:
                pass  # scene metadata must never break prompt assembly
    elif isinstance(scene_state, dict):
        # Story mode: the narrator also receives the free-form scene place and
        # time; no player-hero line is invented because story mode has no
        # player card.
        try:
            from . import actors as actors_mod

            scene_text = actors_mod.story_scene_context(lang, scene_state)
            if scene_text.strip():
                parts.append(scene_text)
        except Exception:
            pass  # scene metadata must never break prompt assembly
    if cast:
        block = characters.cast_block(cast, history_msgs, lang)
        if block.strip():
            parts.append(block)
        if len(cast) > 1:
            parts.append(prompts.scene_rules(lang))
    elif character:
        block = characters.character_block(character, history_msgs, lang)
        if block.strip():
            parts.append(block)
    if active:
        parts.append(
            labels[0]
            + "\n"
            + "\n".join(  # defensive reads, P1-19: see chronicle_text
                f"[{e.get('title') or ''}] {e.get('content') or ''}" for e in active
            )
        )
    if story_text:
        parts.append(labels[1] + "\n" + story_text)
    memory_text = str(memory_text or "").strip()
    if memory_text:
        parts.append(labels[4] + "\n" + memory_text)
    recap = str(recap or "").strip()
    if recap:
        parts.append(labels[2] + "\n" + recap)
    rel_lines = []
    for raw_item in relevant or []:
        item = raw_item.get("text", "") if isinstance(raw_item, dict) else raw_item
        text = re.sub(r"\s+", " ", str(item or "")).strip()
        if text:
            rel_lines.append("- " + text)
    if rel_lines:
        parts.append(labels[3] + "\n" + "\n".join(rel_lines))
    # style goes at the very end of the prompt, together with the turn hint
    parts.append(prompts.style_block(history_msgs, lang, mode))
    return "\n\n".join(p for p in parts if p.strip())


def _text_or_none(value):
    v = str(value or "").strip()
    return v or None
