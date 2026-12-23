"""Deterministic wizard CRUD commands for lorebook entries and story cards.

The free-chat wizard already creates/updates entries from facts. This module
handles explicit user commands: delete, search, copy and edit by name.
"""

import re

from . import characters, llm, lorebook, storage

_DELETE = (
    "удали",
    "удалить",
    "убери",
    "убрать",
    "сотри",
    "стереть",
    "delete",
    "remove",
    "erase",
    "drop",
)
_SEARCH = (
    "найди",
    "найти",
    "поищи",
    "поиск",
    "покажи",
    "что известно",
    "расскажи о",
    "расскажи про",
    "search",
    "find",
    "lookup",
    "show me",
)
_COPY = (
    "скопируй",
    "скопировать",
    "дублируй",
    "дублировать",
    "копию",
    "copy",
    "duplicate",
    "clone",
)
_EDIT = (
    "переименуй",
    "переименовать",
    "измени",
    "изменить",
    "исправь",
    "исправить",
    "замени",
    "заменить",
    "поменяй",
    "поменять",
    "отредактируй",
    "редактируй",
    "rename",
    "edit",
    "change",
    "replace",
)

_CARD_CREATE = (
    "добавь",
    "добавить",
    "добавляй",
    "заведи",
    "завести",
    "сделай",
    "сделать",
    "сделайте",
    "создай",
    "создать",
    "создайте",
    "перенеси",
    "перенести",
    "преврати",
    "превратить",
    "превратите",
    "оформи",
    "оформить",
    "оформите",
    "переведи",
    "перевести",
    "переведите",
    "переделай",
    "переделать",
    "переделайте",
    "преобразуй",
    "преобразовать",
    "назначь",
    "назначить",
    "заполни",
    "заполнить",
    "собери",
    "собрать",
    "сгенерируй",
    "сгенерировать",
    "сформируй",
    "сформировать",
    "add",
    "make",
    "create",
    "move",
    "convert",
    "transfer",
    "transform",
    "turn",
    "promote",
    "draft",
    "fill",
    "build",
    "generate",
)
_CARD_EDIT = (
    "заполни",
    "заполнить",
    "дополни",
    "дополнить",
    "обнови",
    "обновить",
    "измени",
    "изменить",
    "исправь",
    "исправить",
    "отредактируй",
    "редактировать",
    "редактируй",
    "поменяй",
    "поменять",
    "замени",
    "заменить",
    "fill",
    "update",
    "edit",
    "modify",
    "change",
    "replace",
)
_CARD_MOVE = (
    "перенеси",
    "перенести",
    "преврати",
    "превратить",
    "превратите",
    "оформи",
    "оформить",
    "оформите",
    "переведи",
    "перевести",
    "переведите",
    "переделай",
    "переделать",
    "переделайте",
    "преобразуй",
    "преобразовать",
    "сделай",
    "сделать",
    "сделайте",
    "move",
    "convert",
    "transfer",
    "transform",
    "turn",
    "promote",
)

_STOP = {
    "удали",
    "удалить",
    "убери",
    "убрать",
    "сотри",
    "стереть",
    "найди",
    "найти",
    "поищи",
    "поиск",
    "покажи",
    "расскажи",
    "известно",
    "скопируй",
    "скопировать",
    "дублируй",
    "копию",
    "переименуй",
    "измени",
    "исправь",
    "замени",
    "поменяй",
    "отредактируй",
    "редактируй",
    "delete",
    "remove",
    "erase",
    "search",
    "find",
    "lookup",
    "show",
    "copy",
    "duplicate",
    "clone",
    "rename",
    "edit",
    "change",
    "replace",
    "всех",
    "все",
    "весь",
    "запись",
    "записи",
    "записей",
    "статью",
    "статьи",
    "лорбук",
    "лорбуке",
    "лорбука",
    "персонаж",
    "персонажа",
    "персонажей",
    "персонажи",
    "карточку",
    "карточки",
    "карточка",
    "карточке",
    "карточках",
    "карточкой",
    "персонажу",
    "персонажем",
    "персонаже",
    "персонажами",
    "новый",
    "новая",
    "новую",
    "нового",
    "новой",
    "новым",
    "добавь",
    "добавить",
    "добавляй",
    "заведи",
    "завести",
    "сделай",
    "сделать",
    "создай",
    "создать",
    "сформируй",
    "сформировать",
    "сгенерируй",
    "сгенерировать",
    "new",
    "add",
    "make",
    "create",
    "please",
    "пожалуйста",
    "имени",
    "имя",
    "по",
    "про",
    "обо",
    "для",
    "мне",
    "что",
    "как",
    "это",
    "этот",
    "эту",
    "там",
    "в",
    "во",
    "на",
    "и",
    "или",
    "с",
    "со",
    "из",
    "о",
    "the",
    "and",
    "all",
    "entry",
    "entries",
    "character",
    "characters",
    "card",
    "cards",
    "name",
    "named",
    "about",
    "with",
    "to",
    "in",
    "of",
}


# Strong verbs that mean "turn this entry into a full character" even when
# the user does not say the word "card" (e.g. "сделай из Анны NPC").
_CARD_STRONG_CREATE = (
    "сделай",
    "сделать",
    "сделайте",
    "преврати",
    "превратить",
    "превратите",
    "оформи",
    "оформить",
    "оформите",
    "переведи",
    "перевести",
    "переведите",
    "переделай",
    "переделать",
    "переделайте",
    "преобразуй",
    "преобразовать",
    "создай",
    "создать",
    "создайте",
    "собери",
    "собрать",
    "сформируй",
    "сформировать",
    "назначь",
    "назначить",
    "make",
    "turn",
    "convert",
    "promote",
    "transform",
    "transfer",
    "move",
    "create",
    "draft",
    "build",
)
_CARD_NPC_RE = re.compile(
    r"(?<!\w)(?:npc|nps|нпс|непис\w*|non[- ]?player character)(?!\w)"
)
_CARD_FULL_RE = re.compile(
    r"(?:полноценн\w*|игров\w*|playable|full(?:[- ]fledged)?|proper|real)"
    r"\s+(?:персонаж\w*|character\w*|карточк\w*|card\w*)"
)
_CARD_CHARACTER_RE = re.compile(r"(?<!\w)(?:персонаж\w*|character\w*)(?!\w)")

# Extra words skipped when extracting a character name from a card command.
_STOP.update(
    {
        "npc",
        "nps",
        "нпс",
        "непись",
        "непися",
        "неписью",
        "неписи",
        "неписей",
        "неписем",
        "неписем",
        "полноценный",
        "полноценного",
        "полноценному",
        "полноценным",
        "полноценная",
        "полноценную",
        "полноценной",
        "полноценные",
        "полноценных",
        "игровой",
        "игрового",
        "игровому",
        "игровым",
        "игровая",
        "игровую",
        "игровые",
        "игровых",
        "full",
        "fledged",
        "playable",
        "proper",
        "real",
        "non-player",
        "nonplayer",
        "переведи",
        "перевести",
        "переведите",
        "переделай",
        "переделать",
        "переделайте",
        "преобразуй",
        "преобразовать",
        "назначь",
        "назначить",
        "сделайте",
        "создайте",
        "превратите",
        "оформите",
        "turn",
        "convert",
        "promote",
        "transform",
        "transfer",
        "move",
        "into",
    }
)


def _wants_character_card(low):
    """True for explicit requests to make a full character/NPC, not for
    ordinary worldbuilding statements like "Anna is an NPC at the tavern"."""
    if _card_word(low):
        return True
    has_action = _has(low, _CARD_CREATE) or _has(low, _CARD_MOVE)
    if not has_action:
        return False
    if _CARD_NPC_RE.search(low):
        return True
    if _CARD_FULL_RE.search(low):
        return True
    if _CARD_CHARACTER_RE.search(low) and _has(low, _CARD_STRONG_CREATE):
        return True
    return False


def _norm(text):
    return str(text or "").strip().lower()


def _has(text, words):
    return any(re.search(r"(?<!\w)" + re.escape(w) + r"(?!\w)", text) for w in words)


def _name_stem(name):
    n = _norm(name)
    for suffix in (
        "ами",
        "ями",
        "ами",
        "ого",
        "его",
        "ому",
        "ему",
        "ая",
        "яя",
        "ое",
        "ее",
        "ые",
        "ие",
        "ой",
        "ей",
        "ом",
        "ем",
        "ам",
        "ям",
        "ах",
        "ях",
        "а",
        "я",
        "о",
        "е",
        "у",
        "ю",
        "ы",
        "и",
        "ь",
    ):
        if n.endswith(suffix) and len(n) - len(suffix) >= 3:
            return n[: -len(suffix)]
    return n


def _match_name(name, text):
    n = _norm(name)
    t = _norm(text)
    if len(n) < 2 or not t:
        return False
    # whole-name match first (word boundaries avoid "Талия" matching "Наталия")
    if re.search(r"(?<!\w)" + re.escape(n) + r"(?!\w)", t):
        return True
    # Russian case endings: a stem at a word start finds "Анна" in "Анны"/"Анне"
    stem = _name_stem(name)
    return len(stem) >= 3 and bool(re.search(r"(?<!\w)" + re.escape(stem), t))


def _query_words(text):
    words = re.findall(r"[0-9a-zA-Zа-яёА-ЯЁ]+", _norm(text))
    return [w for w in words if len(w) >= 3 and w not in _STOP]


def _match_entities(text):
    entries = lorebook.list_entries()
    cards = characters.list_story_cards()
    hit_entries = [e for e in entries if _match_name(e.get("title"), text)]
    hit_cards = [c for c in cards if _match_name(c.get("name"), text)]
    return hit_entries, hit_cards


def _snippet(text, limit=140):
    s = " ".join(str(text or "").split())
    return s if len(s) <= limit else s[: limit - 1].rstrip() + "…"


def _reply_removed(lang, entries, cards):
    parts = []
    if lang == "ru":
        if entries:
            parts.append(
                "Удалены записи лорбука: "
                + ", ".join(str(e.get("title") or e["id"]) for e in entries)
            )
        if cards:
            parts.append(
                "Убраны персонажи из истории: "
                + ", ".join(str(c.get("name") or c["id"]) for c in cards)
            )
        return "; ".join(parts) + "." if parts else "Ничего не найдено для удаления."
    if entries:
        parts.append(
            "Deleted lorebook entries: "
            + ", ".join(str(e.get("title") or e["id"]) for e in entries)
        )
    if cards:
        parts.append(
            "Removed characters from the story: "
            + ", ".join(str(c.get("name") or c["id"]) for c in cards)
        )
    return "; ".join(parts) + "." if parts else "Nothing found to delete."


def _do_delete(text, lang):
    entries, cards = _match_entities(text)
    if not entries and not cards:
        # allow quoted / "по имени X" names not matching an existing title
        return None
    for e in entries:
        lorebook.delete_entry(e.get("id"))
    for c in cards:
        characters.remove_from_story(c.get("id"))
    storage.log_operation(
        "wizard_ops_delete",
        f"entries={[e.get('title') for e in entries]} cards={[c.get('name') for c in cards]}",
    )
    return {
        "reply": _reply_removed(lang, entries, cards),
        "added": [],
        "updated": [],
        "removed": [e.get("title") for e in entries] + [c.get("name") for c in cards],
        "lorebook": lorebook.list_entries(),
        "characters": characters.list_story_cards(),
        "active_character": characters.active_id(),
        "active_characters": characters.active_ids(),
    }


def _do_search(text, lang):
    entries, cards = _match_entities(text)
    terms = _query_words(text)
    if not entries and not cards and terms:
        seen = {e.get("id") for e in entries}
        for e in lorebook.list_entries():
            hay = " ".join(
                [
                    str(e.get("title") or ""),
                    str(e.get("content") or ""),
                    " ".join(str(k) for k in (e.get("keys") or [])),
                ]
            ).lower()
            if (
                any((t[:4] if len(t) > 4 else t) in hay for t in terms)
                and e.get("id") not in seen
            ):
                entries.append(e)
                seen.add(e.get("id"))
        seen_c = {c.get("id") for c in cards}
        for c in characters.list_story_cards():
            hay = " ".join(
                [
                    str(c.get("name") or ""),
                    str(c.get("description") or ""),
                    " ".join(str(t) for t in (c.get("tags") or [])),
                ]
            ).lower()
            if (
                any((t[:4] if len(t) > 4 else t) in hay for t in terms)
                and c.get("id") not in seen_c
            ):
                cards.append(c)
                seen_c.add(c.get("id"))
    if not entries and not cards:
        return {
            "reply": (
                "Ничего не найдено по запросу."
                if lang == "ru"
                else "Nothing found for this query."
            ),
            "added": [],
            "updated": [],
        }
    lines = ["Найдено:" if lang == "ru" else "Found:"]
    for e in entries[:12]:
        lines.append(
            f"- [лорбук] {e.get('title') or e.get('id')}: {_snippet(e.get('content'))}"
        )
    for c in cards[:12]:
        lines.append(
            f"- [персонаж] {c.get('name') or c.get('id')}: "
            f"{_snippet(c.get('description'))}"
        )
    return {"reply": "\n".join(lines), "added": [], "updated": []}


def _do_copy(text, lang):
    entries, cards = _match_entities(text)
    if not entries and not cards:
        return None
    made_entries = []
    made_cards = []
    suffix = " (копия)" if lang == "ru" else " (copy)"
    for e in entries:
        title = (str(e.get("title") or "entry") + suffix)[:200]
        new = lorebook.copy_entry(e["id"], title=title)
        if new:
            made_entries.append(new)
    for c in cards:
        name = (str(c.get("name") or "character") + suffix)[:200]
        try:
            new_cid = characters.copy_card(c["id"], new_name=name)
            made_cards.append({"id": new_cid, "name": name})
        except (ValueError, OSError):
            continue
    if lang == "ru":
        parts = []
        if made_entries:
            parts.append(
                "Созданы копии записей: " + ", ".join(e["title"] for e in made_entries)
            )
        if made_cards:
            parts.append(
                "Созданы копии персонажей: " + ", ".join(c["name"] for c in made_cards)
            )
        reply = "; ".join(parts) + "." if parts else "Нечего копировать."
    else:
        parts = []
        if made_entries:
            parts.append(
                "Copied lorebook entries: "
                + ", ".join(e["title"] for e in made_entries)
            )
        if made_cards:
            parts.append(
                "Copied characters: " + ", ".join(c["name"] for c in made_cards)
            )
        reply = "; ".join(parts) + "." if parts else "Nothing to copy."
    storage.log_operation(
        "wizard_ops_copy",
        f"entries={len(made_entries)} cards={len(made_cards)}",
    )
    return {
        "reply": reply,
        "added": [e["title"] for e in made_entries] + [c["name"] for c in made_cards],
        "updated": [],
        "copied": [e["title"] for e in made_entries] + [c["name"] for c in made_cards],
        "lorebook": lorebook.list_entries(),
        "characters": characters.list_story_cards(),
        "active_character": characters.active_id(),
        "active_characters": characters.active_ids(),
    }


def _clean_target(value):
    return re.sub(r"[\"'«»“”]", "", str(value or "")).strip(" .,:;!?").strip()


def _do_edit(text, lang):
    entries, cards = _match_entities(text)
    if not entries and not cards:
        return None
    targets = entries + cards
    changed = []

    def _set_title(entity, new_name):
        new_name = _clean_target(new_name)
        if not new_name:
            return
        if "role" in entity:
            characters.update_card(entity["id"], {"name": new_name})
        else:
            lorebook.update_entry(entity["id"], {"title": new_name})
        changed.append(new_name)

    # rename: "переименуй X в Y" / "rename X to Y"
    m = re.search(
        r"(?:переименуй|переименовать|rename)\s+(.+?)\s+(?:в|to)\s+(.+)",
        text,
        re.IGNORECASE,
    )
    if m:
        for target in targets[:1]:
            _set_title(target, m.group(2))
        if changed:
            return _edit_result(lang, changed, entries, cards, "renamed")

    # replace inside content/description: "замени A на B" / "replace A with B"
    m = re.search(
        r"(?:замени|заменить|поменяй|поменять|исправь|исправить|replace|change)\s+(.+?)\s+(?:на|with)\s+(.+)",
        text,
        re.IGNORECASE,
    )
    if m:
        old = _clean_target(m.group(1))
        new = _clean_target(m.group(2))
        if old:
            for target in targets[:1]:
                if "role" in target:
                    card = characters.get_card(target["id"])["card"]
                    data = card.setdefault("data", {})
                    fields = {}
                    for key in (
                        "description",
                        "personality",
                        "scenario",
                        "first_mes",
                        "mes_example",
                    ):
                        value = str(data.get(key) or "")
                        if old in value:
                            fields[key] = value.replace(old, new)
                    if fields:
                        characters.update_card(target["id"], fields)
                        changed.append(target.get("name"))
                else:
                    content = str(target.get("content") or "")
                    if old in content:
                        lorebook.update_entry(
                            target["id"], {"content": content.replace(old, new)}
                        )
                        changed.append(target.get("title"))
        if changed:
            return _edit_result(lang, changed, entries, cards, "changed")

    # append detail after colon: "измени Анна: она теперь ..."
    if ":" in text:
        detail = text.split(":", 1)[1].strip()
        if detail:
            for target in targets[:1]:
                if "role" in target:
                    card = characters.get_card(target["id"])["card"]
                    data = card.setdefault("data", {})
                    old = str(data.get("description") or "")
                    characters.update_card(
                        target["id"],
                        {"description": (old + "\n" + detail).strip()},
                    )
                    changed.append(target.get("name"))
                else:
                    old = str(target.get("content") or "")
                    lorebook.update_entry(
                        target["id"],
                        {"content": (old + "\n" + detail).strip()},
                    )
                    changed.append(target.get("title"))
            if changed:
                return _edit_result(lang, changed, entries, cards, "updated")

    # generic edit without a recognized pattern: still tell the user we found it
    names = [str(t.get("title") or t.get("name") or t.get("id")) for t in targets]
    reply = (
        "Нашёл: "
        + ", ".join(names)
        + ". Уточни, что именно изменить (например: «переименуй X в Y» или «замени A на B»)."
        if lang == "ru"
        else "Found: "
        + ", ".join(names)
        + ". Please specify what to change (e.g. “rename X to Y” or “replace A with B”)."
    )
    return {"reply": reply, "added": [], "updated": []}


def _edit_result(lang, changed, entries, cards, kind):
    if lang == "ru":
        words = {
            "renamed": "Переименовано",
            "changed": "Изменено",
            "updated": "Обновлено",
        }[kind]
        reply = f"{words}: {', '.join(str(x) for x in changed if x)}."
    else:
        words = {
            "renamed": "Renamed",
            "changed": "Changed",
            "updated": "Updated",
        }[kind]
        reply = f"{words}: {', '.join(str(x) for x in changed if x)}."
    return {
        "reply": reply,
        "added": [],
        "updated": changed,
        "edited": changed,
        "lorebook": lorebook.list_entries(),
        "characters": characters.list_story_cards(),
        "active_character": characters.active_id(),
        "active_characters": characters.active_ids(),
    }


def _card_word(text):
    low = _norm(text)
    return "карточк" in low or bool(re.search(r"(?<!\w)cards?(?!\w)", low))


def _match_library_cards(text):
    """Match a user message against card names/aliases in the global library."""
    hits = []
    try:
        cards = characters.list_cards()
    except Exception:
        return hits
    for c in cards:
        try:
            data = characters.get_card(c["id"])["card"].get("data") or {}
        except (ValueError, KeyError):
            continue
        names = [data.get("name"), c.get("name")] + characters.card_aliases(data)
        if any(nm and _match_name(nm, text) for nm in names):
            hits.append(c)
    return hits


def _extract_card_name(text, entries=None, cards=None):
    """Extract a requested character name from a free-form card command.

    Quoted names and explicit "по имени X" / "named X" win; otherwise leftover
    tokens that are not CRUD/card keywords are treated as the name.
    """
    raw = str(text or "").strip()
    if not raw:
        return ""
    # 1) quoted name: «Анна», "Anna", 'Mira'
    m = re.search(r"[«\"“”']([^»\"“”']{2,120})[»\"“”']", raw)
    if m:
        val = _clean_target(m.group(1) or "")
        if val:
            return val[:120]
    # 2) explicit marker: "по имени Анна" / "named Anna" / "called Anna"
    m = re.search(
        r"(?:по\s+имени|с\s+именем|named|called)\s+([^\n,.;:!?]{2,80})",
        raw,
        re.IGNORECASE,
    )
    if m:
        val = _clean_target(m.group(1))
        if val:
            return val[:120]
    # 3) leftover words after removing command/card vocabulary
    skip = set(_STOP) | set(_CARD_CREATE) | set(_CARD_EDIT) | set(_CARD_MOVE)
    words = re.findall(r"[^\W\d_][\w'-]*", raw, flags=re.UNICODE)
    leftover = [w for w in words if w.casefold() not in skip]
    # drop prepositions/conjunctions and common request filler
    filler = {
        "из",
        "от",
        "для",
        "про",
        "об",
        "о",
        "в",
        "во",
        "на",
        "с",
        "со",
        "и",
        "или",
        "это",
        "этот",
        "эта",
        "эту",
        "этого",
        "мне",
        "меня",
        "the",
        "a",
        "an",
        "of",
        "for",
        "to",
        "from",
        "with",
        "about",
        "this",
        "please",
        "hero",
        "heroine",
        "герой",
        "героя",
        "героиню",
        "героиня",
        "героини",
        "персонаж",
        "персонажа",
        "персонажу",
        "человек",
        "человека",
        "character",
        "characters",
        "card",
        "cards",
    }
    leftover = [w for w in leftover if w.casefold() not in filler and len(w) >= 2]
    if not leftover or len(leftover) > 4:
        return ""
    return _clean_target(" ".join(leftover))[:120]


def _wizard_material(mode):
    """Wizard answers + recent free-chat dialogue, for card drafting/editing."""
    parts = []
    try:
        ans = storage.wizard_store.get().get("answers") or {}
        for value in ans.values():
            text = str(value or "").strip()
            if text:
                parts.append(text)
    except Exception:
        pass
    try:
        msgs = storage.wizard_chat_store.get()[-16:]
    except Exception:
        msgs = []
    lines = []
    for m in msgs:
        if not isinstance(m, dict):
            continue
        content = str(m.get("content") or "").strip()
        if not content:
            continue
        role = "User" if m.get("role") == "user" else "Wizard"
        lines.append(f"{role}: {content}")
    if lines:
        parts.append("\n".join(lines))
    return "\n\n".join(parts)


def _card_material(entries, cards, mode, focus=""):
    parts = []
    if focus:
        parts.append(str(focus))
    for e in entries[:40]:
        title = str(e.get("title") or "").strip()
        content = str(e.get("content") or "").strip()
        if title:
            parts.append(f"{title}: {content}")
    for c in cards[:20]:
        name = str(c.get("name") or "").strip()
        desc = str(c.get("description") or "").strip()
        if name:
            parts.append(f"Card {name}: {desc}")
    wizard_text = _wizard_material(mode)
    if wizard_text:
        parts.append("Wizard notes and dialogue:\n" + wizard_text)
    return "\n\n".join(parts)[:14000]


def _card_result(lang, reply, created=None, edited=None):
    return {
        "reply": reply,
        "added": [],
        "updated": [],
        "created_cards": list(created or []),
        "edited_cards": list(edited or []),
        "lorebook": lorebook.list_entries(),
        "characters": characters.list_story_cards(),
        "active_character": characters.active_id(),
        "active_characters": characters.active_ids(),
    }


def _create_card_from_material(material, name, lang, entry=None):
    cfg = storage.config_store.get()
    try:
        draft = llm.character_card(material, cfg, name=name)
    except Exception as e:
        storage.log_operation("wizard_card_draft_err", f"{type(e).__name__}: {e}"[:200])
        draft = {}
    if not isinstance(draft, dict):
        draft = {}
    data = dict(draft)
    target = str(name or data.get("name") or "").strip()
    if target:
        data["name"] = target
    if not str(data.get("description") or "").strip():
        data["description"] = (
            str((entry or {}).get("content") or "").strip() or material[:4000]
        )
    card_name = str(data.get("name") or "").strip()
    if not card_name:
        return None, None, False
    existed = False
    try:
        card = characters.normalize_card({"data": data})
        characters.validate_card(card)
        # A card with this name already exists in the library: never create a
        # duplicate — update the existing card and attach it to the story.
        existing = characters.find_card_by_name(card_name)
        if existing:
            fields = {}
            for key in (
                "description",
                "personality",
                "scenario",
                "first_mes",
                "mes_example",
                "creator_notes",
                "tags",
            ):
                if key not in data:
                    continue
                val = data.get(key)
                if isinstance(val, str):
                    if val.strip():
                        fields[key] = val.strip()
                elif isinstance(val, list) and val:
                    fields[key] = val
            if fields:
                characters.update_card(existing["id"], fields)
            characters.add_to_story(existing["id"])
            cid = existing["id"]
            card_name = str(existing.get("name") or card_name)
            existed = True
        else:
            cid = characters.create_card(card)
            characters.add_to_story(cid)
    except Exception as e:
        storage.log_operation(
            "wizard_card_create_err", f"{type(e).__name__}: {e}"[:200]
        )
        return None, None, False
    if entry and entry.get("id"):
        lorebook.delete_entry(entry["id"])
    return cid, card_name, existed


def _convert_entry_to_card(entry, entries, cards, text, lang, mode):
    title = str(entry.get("title") or "").strip()
    cfg = storage.config_store.get()
    material = _card_material(
        entries,
        cards,
        mode,
        focus=(
            f"Selected character: {title}. "
            f"Source lorebook entry: {entry.get('content') or ''}. "
            f"User request: {text}"
        ),
    )
    # mock mode still gets a sensible description from the source entry
    if cfg.get("mock"):
        material = str(entry.get("content") or "") + "\n\n" + material
    cid, name, existed = _create_card_from_material(material, title, lang, entry=entry)
    if not cid:
        return _card_result(
            lang,
            "Не удалось создать карточку персонажа."
            if lang == "ru"
            else "Could not create the character card.",
        )
    if existed:
        reply = (
            f"Карточка персонажа «{name}» уже существовала — обновил её из записи «{title}»."
            if lang == "ru"
            else f"Character card “{name}” already existed — updated it from entry “{title}”."
        )
        storage.log_operation("wizard_card_from_entry_update", f"{title} -> {name}")
        return _card_result(lang, reply, edited=[name])
    reply = (
        f"Запись лорбука «{title}» перенесена в полноценную карточку персонажа «{name}»."
        if lang == "ru"
        else f"Lorebook entry “{title}” was moved into a full character card “{name}”."
    )
    storage.log_operation("wizard_card_from_entry", f"{title} -> {name}")
    return _card_result(lang, reply, created=[name])


def _edit_existing_card(card, text, entries, cards, lang, mode, drop_entry=None):
    cid = str(card.get("id") or "")
    try:
        full = characters.get_card(cid)["card"]
    except Exception:
        return None
    data = dict(full.get("data") or {})
    cfg = storage.config_store.get()
    material = _card_material(entries, cards, mode)
    try:
        patch = llm.edit_character_card(data, text, material, cfg)
    except Exception as e:
        storage.log_operation("wizard_card_edit_err", f"{type(e).__name__}: {e}"[:200])
        patch = {}
    if not isinstance(patch, dict):
        patch = {}
    allowed = {
        "name",
        "description",
        "personality",
        "scenario",
        "first_mes",
        "mes_example",
        "creator_notes",
        "tags",
    }
    fields = {k: v for k, v in patch.items() if k in allowed}
    if "name" in fields and not str(fields.get("name") or "").strip():
        fields.pop("name", None)
    try:
        updated = characters.update_card(cid, fields) if fields else full
    except Exception as e:
        storage.log_operation(
            "wizard_card_update_err", f"{type(e).__name__}: {e}"[:200]
        )
        updated = full
    new_name = str((updated.get("data") or {}).get("name") or card.get("name") or "")
    reply = (
        f"Карточка персонажа «{new_name}» обновлена."
        if lang == "ru"
        else f"Character card “{new_name}” updated."
    )
    if drop_entry and drop_entry.get("id"):
        lorebook.delete_entry(drop_entry["id"])
        reply = (
            f"Запись лорбука «{drop_entry.get('title') or new_name}» перенесена в карточку «{new_name}» и карточка обновлена."
            if lang == "ru"
            else f"Lorebook entry “{drop_entry.get('title') or new_name}” was moved into card “{new_name}” and the card was updated."
        )
    storage.log_operation("wizard_card_edit", new_name)
    return _card_result(lang, reply, edited=[new_name])


def _card_duplicate_hint(reply, lang):
    if lang == "ru":
        return reply + " Если это другой персонаж, дайте ему другое имя."
    return reply + " If this is a different character, give them another name."


def _card_already_exists_reply(name, lang):
    if lang == "ru":
        return _card_duplicate_hint(
            f"Карточка персонажа «{name}» уже существовала — обновил её.", lang
        )
    return _card_duplicate_hint(
        f"Character card “{name}” already existed — updated it.", lang
    )


def _card_create_has_details(text):
    """True when a create-card request carries extra facts after `:`, `—` or `,`."""
    parts = re.split(r"[:—–,]|\s-\s", str(text or ""), maxsplit=1)
    return len(parts) > 1 and bool(parts[1].strip())


def _do_card(text, lang, mode):
    low = _norm(text)
    entries, cards = _match_entities(text)
    is_card_word = _card_word(low)
    wants_card = _wants_character_card(low)
    has_create = _has(low, _CARD_CREATE)
    has_edit = _has(low, _CARD_EDIT) or _has(low, _EDIT)
    is_move = _has(low, _CARD_MOVE)
    if not is_card_word and not wants_card and not cards:
        return None
    if not (is_card_word or wants_card or has_create or has_edit):
        return None
    if cards:
        card = cards[0]
        entry = entries[0] if entries else None
        if has_create and not has_edit and not _card_create_has_details(text):
            name = str(card.get("name") or "").strip()
            if entry and entry.get("id") and is_move:
                lorebook.delete_entry(entry["id"])
            return _card_result(
                lang, _card_already_exists_reply(name, lang), edited=[name]
            )
        res = _edit_existing_card(
            card,
            text,
            entries,
            cards,
            lang,
            mode,
            drop_entry=entry if is_move else None,
        )
        return res
    # A library card may exist while not yet attached to this story. Do not
    # create a duplicate copy — attach it and update the existing card.
    if not entries:
        library_cards = _match_library_cards(text)
        if library_cards:
            card = library_cards[0]
            characters.add_to_story(card["id"])
            if has_create and not has_edit and not _card_create_has_details(text):
                name = str(card.get("name") or "").strip()
                return _card_result(
                    lang, _card_already_exists_reply(name, lang), edited=[name]
                )
            return _edit_existing_card(card, text, [], library_cards, lang, mode)
    if entries and (has_create or has_edit or wants_card):
        return _convert_entry_to_card(entries[0], entries, cards, text, lang, mode)
    name_hint = _extract_card_name(text, entries, cards)
    if (is_card_word or wants_card) and (has_create or (not has_edit and name_hint)):
        all_entries = lorebook.list_entries()
        all_cards = characters.list_story_cards()
        if (
            not all_entries
            and not all_cards
            and not _wizard_material(mode)
            and not name_hint
        ):
            return None
        focus = f"Selected character: {name_hint}. " if name_hint else ""
        material = _card_material(all_entries, all_cards, mode, focus=focus)
        cid, name, existed = _create_card_from_material(material, name_hint, lang)
        if not cid:
            return None
        if existed:
            reply = (
                f"Карточка персонажа «{name}» уже существовала — обновил её."
                if lang == "ru"
                else f"Character card “{name}” already existed — updated it."
            )
            if not has_edit:
                reply = _card_duplicate_hint(reply, lang)
            storage.log_operation("wizard_card_auto_update", name)
            return _card_result(lang, reply, edited=[name])
        reply = (
            f"Создана карточка персонажа «{name}»."
            if lang == "ru"
            else f"Created character card “{name}”."
        )
        storage.log_operation("wizard_card_auto", name)
        return _card_result(lang, reply, created=[name])
    return None


def handle_command(text, lang="en", mode="story"):
    """If `text` is an explicit CRUD command, execute it and return a result.

    Returns None for ordinary story/world messages so the normal extraction
    and question pipeline runs unchanged."""
    text = str(text or "").strip()
    if not text:
        return None
    low = _norm(text)
    not_found = {
        "reply": (
            "Не нашёл подходящих записей или персонажей."
            if lang == "ru"
            else "No matching entries or characters found."
        ),
        "added": [],
        "updated": [],
    }
    if _has(low, _DELETE):
        return _do_delete(text, lang) or not_found
    if _has(low, _COPY):
        return _do_copy(text, lang) or not_found
    if _has(low, _SEARCH):
        return _do_search(text, lang)
    card_cmd = _do_card(text, lang, mode)
    if card_cmd is not None:
        return card_cmd
    if _has(low, _EDIT):
        return _do_edit(text, lang) or not_found
    return None
