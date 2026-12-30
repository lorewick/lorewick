"""Lorebook filling wizard: free chat + form. Everything persisted to disk.

Two modes share one goal — fill the lorebook with the user's world:
- free chat: the user tells the world in their own words; every message is
  run through the fact extractor (auto upsert) and the assistant asks guiding
  questions;
- questionnaire: fixed steps; on "finish" the whole draft is normalized into
  entries by the model.

The wizard is mode-aware: story profiles fill it as a worldbuilder (world,
characters, places, rules, plot, details), roleplay profiles as a session
preparer (hero, world, NPCs, tone, boundaries, start). The wizard.json store
lives inside a profile, so one wizard always belongs to one mode.
"""

import time

from . import llm, locale_pack, lorebook, prompts, storage
from .errors import ApiError
from .llm import LLMError, extract_entries, normalize_wizard


def _wizard_system(lang, mode="story"):
    """System prompt for the wizard free chat (language- and mode-aware)."""
    p = locale_pack.pack(lang)
    if p:
        key = "wizard_system_rp" if mode == "roleplay" else "wizard_system_story"
        if p.get(key):
            return p[key]
    if mode == "roleplay":
        if lang == "ru":
            return (
                "Ты — ассистент worldbuilding'а, готовящий интерактивную ролевую игру. "
                "Пользователь свободно рассказывает про мир, в котором будет играть, и "
                "про своего персонажа — героя. Твоя задача — помочь заполнить lorebook: "
                "задавай наводящие вопросы, которые вытягивают недостающие детали. "
                "Самое важное: герой игрока (имя, характер, умения, цели), правила "
                "мира, ключевые NPC и стартовая сцена.\n"
                "Правила ответа:\n"
                "-коротко и по-дружески, без анкет и списков из десяти пунктов;\n"
                "-ты умеешь превращать запись лорбука о персонаже в полноценную "
                "карточку и по просьбе пользователя заполнять или изменять любые "
                "карточки персонажей; просьба сделать персонажа NPC или "
                "полноценным персонажем (например «сделай из <Имя> NPC», "
                "«сделай <Имя> персонажем») означает перенос записи в карточку — "
                "никогда не добавляй в лорбук заметку вроде «<Имя> теперь NPC»;\n"
                "-за раз задавай 1-3 вопроса, самых важных прямо сейчас;\n"
                "-твоя главная работа — собрать факты для лорбука: не превращай "
                "диалог в свободную болтовню, каждый ответ заканчивай вопросом о "
                "том, чего ты ещё не знаешь;\n"
                "-подхватывай конкретные детали пользователя и дополняй их своей идущей "
                "логичной деталью, спрашивая, подтверждает ли пользователь;\n"
                "-не решай за пользователя, кем играть, и не пиши его действия;\n"
                "-когда пользователь явно хочет начать игру — подытожь, что уже есть в "
                "lorebook, и скажи, что мир готов."
            )
        return (
            "You are a worldbuilding assistant preparing an interactive roleplay game. "
            "The user freely describes the world they will play in and their character — "
            "the hero. Your job is to help fill the lorebook: ask guiding questions that "
            "draw out the missing details. What matters most: the player's hero (name, "
            "character, skills, goals), the world's rules, key NPCs and the opening scene.\n"
            "Answer rules:\n"
            "-short and friendly; no questionnaires or ten-item lists;\n"
            "-you can turn a lorebook entry about a character into a full character "
            "card and, on the user's request, fill or edit any character card;\n"
            "-ask 1-3 questions at a time, the most important ones right now;\n"
            "-your main job is collecting facts for the lorebook: do not let the "
            "dialogue drift into idle chat — end every reply with a question about "
            "something you do not know yet;\n"
            "-pick up the user's concrete details and extend them with one logical detail "
            "of your own, asking whether the user confirms it;\n"
            "-do not decide for the user who to play and do not write their actions;\n"
            "-when the user clearly wants to start the game — summarize what is already in "
            "the lorebook and say the world is ready."
        )
    if lang == "ru":
        return (
            "Ты — ассистент worldbuilding'а. Пользователь свободно, в свободной форме "
            "рассказывает про свой вымышленный мир (сеттинг, персонажи, места, правила, "
            "сюжет). Твоя задача — помочь заполнить lorebook: задавай наводящие вопросы, "
            "которые вытягивают недостающие детали.\n"
            "Правила ответа:\n"
            "-коротко и по-дружески, без анкет и списков из десяти пунктов;\n"
            "-ты умеешь превращать запись лорбука о персонаже в полноценную "
            "карточку и по просьбе пользователя заполнять или изменять любые "
            "карточки персонажей;\n"
            "-за раз задавай 1-3 вопроса, самых важных прямо сейчас;\n"
            "-твоя главная работа — собрать факты для лорбука: не превращай "
            "диалог в свободную болтовню, каждый ответ заканчивай вопросом о "
            "том, чего ты ещё не знаешь;\n"
            "-подхватывай конкретные детали пользователя и дополняй их своей идущей "
            "логичной деталью, спрашивая, подтверждает ли пользователь;\n"
            "-не пиши сюжет за пользователя и не решай за него;\n"
            "-когда пользователь явно хочет начать историю — подытожь, что уже есть в "
            "lorebook, и скажи, что мир готов."
        )
    return (
        "You are a worldbuilding assistant. The user freely describes their fictional "
        "world (setting, characters, places, rules, plot). Your job is to help fill the "
        "lorebook: ask guiding questions that draw out the missing details.\n"
        "Answer rules:\n"
        "-short and friendly; no questionnaires or ten-item lists;\n"
        "-you can turn a lorebook entry about a character into a full character "
        "card and, on the user's request, fill or edit any character card;\n"
        "-ask 1-3 questions at a time, the most important ones right now;\n"
        "-your main job is collecting facts for the lorebook: do not let the "
        "dialogue drift into idle chat — end every reply with a question about "
        "something you do not know yet;\n"
        "-pick up the user's concrete details and extend them with one logical detail "
        "of your own, asking whether the user confirms it;\n"
        "-do not write the plot for the user and do not decide for them;\n"
        "-when the user clearly wants to start the story — summarize what is already in "
        "the lorebook and say the world is ready."
    )


# Backup guiding questions when the model is unavailable (mock/offline).
_FALLBACK_QUESTIONS = {
    "en": [
        "Describe the world: setting, genre, tone of the story, era and technology/magic level.",
        "Who are the main heroes? Names, roles, personalities, relationships between them.",
        "Which places and factions matter? What comes up often in the plot?",
        "What laws govern this world? What must definitely never happen?",
        "Where is it all heading: the setup, the main conflict, a possible resolution?",
    ],
    "ru": [
        "Опиши мир: сеттинг, жанр, тон истории, эпоху и уровень технологии/магии.",
        "Кто главные герои? Имена, роли, характеры, отношения между ними.",
        "Какие места и фракции важны? Что часто встречается в сюжете?",
        "Какие законы действуют в этом мире? Чего точно не должно происходить?",
        "Куда всё идёт: завязка, главный конфликт, возможная развязка.",
    ],
}

_RP_FALLBACK_QUESTIONS = {
    "en": [
        "Who is the hero? Name, age, appearance, skills, personality, background and goals.",
        "Describe the world: setting, genre, tone, era and technology/magic level.",
        "Who are the key NPCs and factions? Their goals and attitude toward the hero.",
        "What must definitely never happen? Taboos and limits for the game master.",
        "Where does the first scene begin, and what event starts the game?",
    ],
    "ru": [
        "Кто герой? Имя, возраст, внешность, умения, характер, прошлое и цели.",
        "Опиши мир: сеттинг, жанр, тон, эпоха и уровень технологии/магии.",
        "Кто важные NPC и фракции? Их цели и отношение к герою.",
        "Чего точно не должно происходить? Табу и ограничения для мастера игры.",
        "Где начинается первая сцена и какое событие запускает игру?",
    ],
}

# Canonical step content is English; the frontend localizes the display by
# step key (see the wizard.step.<mode>.<key> keys in web/js/i18n.js).
STEPS = [
    {
        "key": "world",
        "title": "World",
        "question": "Describe the world: setting, genre, tone of the story, era and technology/magic level.",
    },
    {
        "key": "characters",
        "title": "Characters",
        "question": "Who are the main heroes and important secondary ones? Names, roles, personalities, relationships.",
    },
    {
        "key": "places",
        "title": "Places & factions",
        "question": "Key locations, organizations, factions, items that come up often.",
    },
    {
        "key": "rules",
        "title": "World rules",
        "question": "What laws govern this world (magic, politics, physiology)? What must definitely never happen?",
    },
    {
        "key": "plot",
        "title": "Plot",
        "question": "The setup and where it all heads: main events, conflicts, resolution (if any).",
    },
    {
        "key": "extra",
        "title": "Details",
        "question": "Narrative style, favorite expressions, taboos, any other details.",
    },
]

# Roleplay questionnaire: prepares a playable session — the hero the player
# controls, the world around them, NPCs to interact with, tone, boundaries
# and the opening scene. Step keys are shared with STEPS only where the
# meaning is identical ("world"); the frontend namespaces i18n by mode.
RP_STEPS = [
    {
        "key": "hero",
        "title": "Hero",
        "question": "Who does the player control? Name, age, appearance, skills, personality, background, goals.",
    },
    {
        "key": "world",
        "title": "World",
        "question": "Describe the world of the game: setting, genre, tone, era, technology/magic level.",
    },
    {
        "key": "npcs",
        "title": "NPCs",
        "question": "Who surrounds the hero: key NPCs, factions, places? Names, roles, goals, attitude toward the hero.",
    },
    {
        "key": "tone",
        "title": "Tone & pace",
        "question": "What is the tone of the game — dark and dangerous, light and adventurous, mysterious? How fast should events move, how detailed the descriptions?",
    },
    {
        "key": "boundaries",
        "title": "Boundaries",
        "question": "What must definitely never happen? Taboos, genre limits, things the game master must never do.",
    },
    {
        "key": "start",
        "title": "Start",
        "question": "Where does the first scene begin? What is the hero doing right now, and what event kicks off the game?",
    },
]


def steps_for(mode="story"):
    """The questionnaire steps for a chat mode."""
    return RP_STEPS if storage.normalize_mode(mode) == "roleplay" else STEPS


def state():
    return storage.wizard_store.get()


def save_answer(step_key, text, mode="story"):
    def _upd(d):
        d["active"] = True
        d["answers"][step_key] = text
        keys = [s["key"] for s in steps_for(mode)]
        try:
            i = keys.index(step_key)
        except ValueError:
            return
        # Advance monotonically: an empty answer means "skip this step", and
        # going back to re-answer an earlier one must not pull the progress
        # marker backwards.
        d["step"] = max(int(d.get("step") or 0), min(i + 1, len(keys)))

    storage.wizard_store.update(_upd)
    storage.log_operation("wizard_step", step_key)


def all_text(mode="story"):
    st = storage.wizard_store.get()
    parts = []
    for s in steps_for(mode):
        a = st["answers"].get(s["key"], "").strip()
        if a:
            parts.append(f"## {s['title']}\n{a}")
    return "\n\n".join(parts)


def finish(cfg=None, mode="story"):
    """Sends all answers to the model for normalization and writes lorebook entries."""
    raw = all_text(mode)
    added = []
    if raw.strip():
        entries = normalize_wizard(raw, cfg)
        cards = _story_cards()
        for e in entries[:20]:
            if not isinstance(e, dict):
                continue
            title = str(e.get("title", "Untitled"))[:200]
            content = str(e.get("content", ""))
            keys = e.get("keys", [])
            if isinstance(keys, str):
                keys = [keys]
            if content.strip():
                rest, _ = _apply_fact_to_cards(
                    [{"title": title, "content": content}], cards
                )
                if rest:
                    added.append(_add(title, keys, content))

    def _fin(d):
        d["finished"] = True
        d["active"] = False
        d["normalized_count"] = len(added)

    storage.wizard_store.update(_fin)
    storage.log_operation("wizard_finish", f"{len(added)} entries")
    return added


def _add(title, keys, content):
    keys = [keys] if isinstance(keys, str) else list(keys or [])
    existing = lorebook.find_duplicate_entry(title, keys)
    if existing:
        merged = list(dict.fromkeys(existing.get("keys", []) + keys))
        return lorebook.update_entry(
            existing["id"], {"content": content, "keys": merged}
        )
    return lorebook.add_entry(title, keys, content, tags=["wizard"])


def _existing_card_names():
    """Normalized names/aliases of every character card in the library."""
    from . import characters

    try:
        return characters.card_names()
    except Exception as e:
        storage.log_operation("wizard_card_names_err", f"{type(e).__name__}: {e}"[:200])
        return set()


def _story_cards():
    """[(summary, data)] for cards attached to the current story."""
    from . import characters

    out = []
    try:
        summaries = characters.list_story_cards()
    except Exception as e:
        storage.log_operation("wizard_cards_list_err", f"{type(e).__name__}: {e}"[:200])
        return []
    for c in summaries:
        try:
            data = characters.get_card(c["id"])["card"].get("data") or {}
        except Exception as e:
            storage.log_operation(
                "wizard_card_read_err", f"{type(e).__name__}: {e}"[:200]
            )
            continue
        out.append((c, data))
    return out


def _find_story_card(title, cards):
    """Match a model-provided title to a story card by name/alias."""
    from . import characters

    nt = lorebook.normalize_title(title)
    if not nt:
        return None
    for c, data in cards:
        names = [data.get("name"), c.get("name")] + characters.card_aliases(data)
        for raw in names:
            cn = lorebook.normalize_title(raw)
            if cn and (cn == nt or characters.name_matches(cn, nt)):
                return c, data
    return None


def _merge_card_description(old, content):
    old = str(old or "").strip()
    content = str(content or "").strip()
    if not content or content in old:
        return old, False
    if not old:
        return content, True
    if old in content:
        return content, True
    return (old + "\n" + content).strip(), True


def _apply_fact_to_cards(facts, cards):
    """Update existing story cards for matching facts; return (rest, updated)."""
    from . import characters

    remaining, updated = [], []
    for fact in facts or []:
        if not isinstance(fact, dict):
            continue
        title = str(fact.get("title") or "").strip()
        content = str(fact.get("content") or "").strip()
        match = _find_story_card(title, cards)
        if not match or not content:
            remaining.append(fact)
            continue
        card, data = match
        merged, changed = _merge_card_description(data.get("description"), content)
        if not changed:
            continue
        try:
            characters.update_card(card["id"], {"description": merged})
            updated.append(str(data.get("name") or card.get("name") or title))
            storage.log_operation(
                "wizard_card_fact", f"{card.get('name')}: {title}"[:200]
            )
        except Exception as e:
            storage.log_operation(
                "wizard_card_fact_err", f"{type(e).__name__}: {e}"[:200]
            )
            remaining.append(fact)
    return remaining, updated


def _wizard_material(mode="story"):
    parts = [all_text(mode)]
    msgs = chat_history()[-60:]
    if msgs:
        parts.append(_transcript(msgs))
    return "\n\n".join(p for p in parts if p.strip())


def _free_character_entries(mode="story"):
    """Lorebook entries that do not belong to an existing character card,
    ordered by prominence in the wizard dialogue/answers (priority list)."""
    from . import characters

    existing = _existing_card_names()
    material = _wizard_material(mode).casefold()
    free = []
    for idx, e in enumerate(lorebook.list_entries()):
        title = str(e.get("title") or "").strip()
        if not title:
            continue
        nt = lorebook.normalize_title(title)
        if not nt or any(characters.name_matches(nt, n) for n in existing):
            continue
        mentions = material.count(nt)
        for word in nt.split():
            if len(word) >= 3:
                mentions += material.count(word)
        keys = len(e.get("keys") or [])
        content_len = len(str(e.get("content") or ""))
        score = mentions * 10 + keys + min(content_len // 120, 5)
        free.append((-score, idx, e))
    free.sort(key=lambda item: (item[0], item[1]))
    return [item[2] for item in free]


def character_candidates(mode="story"):
    """Names the wizard can draft a character card for (world entries without
    an existing card, highest priority first)."""
    out = []
    for e in _free_character_entries(mode):
        title = str(e.get("title") or "").strip()
        if title and title not in out:
            out.append(title)
    return out[:40]


def character_draft(mode="story", name=""):
    """The character skill: drafts a SillyTavern V2 card from everything the
    user told the wizard (questionnaire answers + free-chat dialogue).

    Optional `name` focuses the draft on one mentioned character.
    """
    from . import characters

    parts = [all_text(mode)]
    msgs = chat_history()[-30:]
    if msgs:
        parts.append(_transcript(msgs))
    name = str(name or "").strip()[:120]
    entries = lorebook.list_entries()
    existing_names = _existing_card_names()
    free_entries = _free_character_entries(mode)
    if not name and free_entries:
        # "Automatic": choose the next highest-priority character that does
        # not have a full card yet — never the already-drafted hero again.
        name = str(free_entries[0].get("title") or "").strip()
    if name:
        norm = lorebook.normalize_title(name)
        matching = [
            e for e in entries if lorebook.normalize_title(e.get("title")) == norm
        ]
        source_entries = matching or free_entries or entries
    else:
        source_entries = free_entries or [
            e
            for e in entries
            if not any(
                characters.name_matches(lorebook.normalize_title(e.get("title")), n)
                for n in existing_names
            )
        ]
    entry_lines = [
        f"{e.get('title')}: {e.get('content')}"
        for e in source_entries[:20]
        if str(e.get("title") or "").strip()
    ]
    lang = storage.story_lang(storage.config_store.get())
    p = locale_pack.pack(lang)
    if not any(x.strip() for x in parts) and not entry_lines and not name:
        raise ApiError(
            "wizard has no material for a character yet", key="err.wizard_no_material"
        )
    if existing_names:
        parts.append(
            "Existing character cards (do not draft these characters again, "
            "do not reuse their names; if the notes introduce a new character "
            "with the same name, pick another name from the notes or ask the "
            "user for a distinct name): " + ", ".join(sorted(existing_names))
        )
    if entry_lines:
        label = (
            p.get("wizard_lorebook_entries_label")
            if p and p.get("wizard_lorebook_entries_label")
            else "Lorebook entries:"
        )
        parts.append(label + "\n" + "\n".join(entry_lines))
    if name:
        selected = (
            p.get("wizard_selected_character")
            if p and p.get("wizard_selected_character")
            else "Selected character: {name}"
        )
        parts.append(selected.replace("{name}", name))
    raw = "\n\n".join(p for p in parts if p.strip())
    draft = llm.character_card(raw, name=name)
    if name and isinstance(draft, dict):
        draft = dict(draft)
        draft["name"] = name
    return characters.normalize_card({"data": draft})


def reset():
    storage.wizard_store.set(
        {"active": False, "step": 0, "answers": {}, "finished": False}
    )
    storage.wizard_chat_store.set([])
    storage.log_operation("wizard_reset", "")


# ===== wizard free chat =====


def chat_history():
    return storage.wizard_chat_store.get()


def _transcript(msgs):
    return "\n".join(
        ("User: " if m["role"] == "user" else "Wizard: ") + m["content"] for m in msgs
    )


def _canned_question(lang="en", mode="story"):
    p = locale_pack.pack(lang)
    if p:
        key = "wizard_fallback_rp" if mode == "roleplay" else "wizard_fallback_story"
        if p.get(key):
            questions = p[key]
            n = len(storage.wizard_chat_store.get())
            return questions[(n // 2) % len(questions)]
    table = _RP_FALLBACK_QUESTIONS if mode == "roleplay" else _FALLBACK_QUESTIONS
    questions = table.get(lang, table["en"])
    n = len(storage.wizard_chat_store.get())
    return questions[(n // 2) % len(questions)]


def _append_chat(role, content):
    """Appends a line to the wizard dialogue, trimming history to the limit."""

    def _push(d):
        d.append(
            {
                "id": storage.new_id(),
                "role": role,
                "content": content,
                "ts": round(time.time(), 3),
            }
        )
        limit = int(storage.config_store.get().get("max_history_msgs", 40))
        if limit > 0 and len(d) > limit:
            del d[: len(d) - limit]

    storage.wizard_chat_store.update(_push)


def send_message(text, mode="story"):
    """Free chat: user message -> auto lorebook update + a guiding question.

    Returns {reply, added, updated}. Every user message is additionally run
    through the fact extractor — new facts are merged into the lorebook by
    title (upsert).
    """
    text = text.strip()
    if not text:
        return {"reply": "", "added": [], "updated": []}

    _append_chat("user", text)
    storage.log_operation("wizard_chat", text[:80])
    return _respond(mode)


def _respond(mode):
    """The pipeline after a user message: extract facts + ask a question.

    Shared by send_message and the edit-and-resend / regenerate operations —
    they all re-run from the LAST user message in the dialogue.
    """
    from . import wizard_ops

    msgs = chat_history()
    last_user = ""
    for m in reversed(msgs):
        if m.get("role") == "user":
            last_user = m.get("content") or ""
            break
    cfg = storage.config_store.get()
    lang = storage.story_lang(cfg)

    # 0) explicit CRUD commands (delete/search/copy/edit) are deterministic:
    #    they must not be swallowed by the fact extractor or a model's guess
    command = wizard_ops.handle_command(last_user, lang, mode)
    if command is not None:
        _append_chat("assistant", command["reply"])
        return command

    # 1) auto-update the lorebook with facts from the recent dialogue — a bare
    #    "да, верно" only confirms the wizard's proposal, so the extractor
    #    needs the surrounding turns to know what was actually said/confirmed
    tail = msgs[-8:]
    source = _transcript(tail) if len(tail) >= 2 else last_user
    added, updated = [], []
    try:
        # the extractor sees what the world already knows: details about a
        # known entry update it instead of being skipped as "not new".
        # Character cards are full character records too — include them in
        # the existing list and update them instead of creating lorebook twins.
        from . import characters

        existing = lorebook.list_entries()
        story_cards = _story_cards()
        extract_existing = []
        seen_titles = set()
        for c, data in story_cards:
            cname = str(data.get("name") or c.get("name") or "").strip()
            nt = lorebook.normalize_title(cname)
            if not nt or nt in seen_titles:
                continue
            desc = str(data.get("description") or "").strip()
            aliases = characters.card_aliases(data)
            if aliases:
                desc = (
                    (desc + "\n" if desc else "")
                    + "Also known as: "
                    + ", ".join(aliases)
                )
            extract_existing.append({"title": cname, "content": desc})
            seen_titles.add(nt)
        for e in existing:
            nt = lorebook.normalize_title(e.get("title"))
            if nt and nt not in seen_titles:
                extract_existing.append(e)
                seen_titles.add(nt)
        known = ", ".join(
            str(e.get("title") or "").strip()
            for e in extract_existing
            if str(e.get("title") or "").strip()
        )[:400]
        facts = extract_entries(source, cfg, known=known, existing=extract_existing)
        lore_facts, card_updated = _apply_fact_to_cards(facts or [], story_cards)
        updated.extend(card_updated)
        res = lorebook.upsert_entries(lore_facts, tags=["wizard"])
        for r in res:
            (added if r["action"] == "added" else updated).append(r["title"])
        updated = list(dict.fromkeys(updated))
    except Exception as e:
        storage.log_operation("wizard_chat_extract_err", str(e))

    # 2) a guiding question from the model (fallback if the model is offline)
    existing_names = _existing_card_names()
    names_note = ""
    if existing_names:
        names_note = (
            "\n\nExisting character card names (never create duplicate "
            "entries for them; reuse the exact existing title/name when the "
            "user talks about them; if the user introduces a clearly NEW "
            "character with the same name, ask the user to choose a different "
            "name instead of duplicating it): "
            + ", ".join(sorted(existing_names))[:500]
        )
    sys_msgs = [
        {
            "role": "system",
            "content": _wizard_system(lang, mode)
            + "\n\n"
            + prompts.LANGUAGE_DIRECTIVE[lang]
            + "\n"
            + prompts.LANGUAGE_CONTRACT[lang]
            + names_note,
        }
    ]
    sys_msgs += [
        {"role": m["role"], "content": m["content"]} for m in chat_history()[-20:]
    ]
    try:
        reply = llm.chat(sys_msgs)
    except LLMError:
        p = locale_pack.pack(lang)
        warn = (
            p.get("wizard_unavailable_warning")
            if p and p.get("wizard_unavailable_warning")
            else (
                "⚠ Model unavailable — continuing with backup questions. "
                if lang == "en"
                else "⚠ Модель недоступна — продолжаю запасными вопросами. "
            )
        )
        reply = warn + _canned_question(lang, mode)
    except llm.Cancelled:
        # a global stop hit the wizard mid-generation: answer with the backup
        # question right away — the user's message and any facts already
        # extracted are saved, so the dialogue simply continues
        storage.log_operation("wizard_chat_stopped", "")
        reply = _canned_question(lang, mode)

    _append_chat("assistant", reply)
    return {"reply": reply, "added": added, "updated": updated}


def _msg_index(mid):
    for i, m in enumerate(chat_history()):
        if m.get("id") == mid:
            return i
    raise ValueError("unknown wizard message")


def edit_message(mid, text, mode="story"):
    """Edit a user message and re-run the pipeline from that point.

    Everything after the edited message (the old wizard answers) is dropped —
    the dialogue never forks, it is rewritten.
    """
    text = str(text or "").strip()
    if not text:
        raise ApiError("empty message", key="err.empty_message")
    msgs = chat_history()
    i = _msg_index(mid)
    if msgs[i].get("role") != "user":
        raise ApiError(
            "only a user message can be edited", key="err.only_user_editable"
        )

    def _upd(d):
        del d[i + 1 :]
        d[i]["content"] = text
        d[i]["ts"] = round(time.time(), 3)

    storage.wizard_chat_store.update(_upd)
    storage.log_operation("wizard_chat_edit", mid)
    return _respond(mode)


def delete_message(mid):
    """Delete a message and everything after it (the dialogue is a thread)."""
    _msg_index(mid)

    def _cut(d):
        for i, m in enumerate(d):
            if m.get("id") == mid:
                del d[i:]
                return

    storage.wizard_chat_store.update(_cut)
    storage.log_operation("wizard_chat_delete", mid)
    return chat_history()


def regenerate(mode="story"):
    """Drop the last wizard answer and ask the guiding question again."""
    msgs = chat_history()
    idx = max(
        (i for i, m in enumerate(msgs) if m.get("role") == "assistant"), default=None
    )
    if idx is None:
        raise ApiError("nothing to regenerate", key="err.nothing_to_regen")

    def _upd(d):
        del d[idx:]

    storage.wizard_chat_store.update(_upd)
    storage.log_operation("wizard_chat_regen", "")
    return _respond(mode)
