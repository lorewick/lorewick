"""Actor subagents + narrator notes for roleplay scenes (Part 2).

Each selected character gets its own small model call: its own card, its own
character_book matches, the public scene transcript, and a strict instruction
to write only its own short line/action (or the exact word SILENCE). Other
characters' cards are never put into an actor's prompt. The narrator/GM is
called only when nobody spoke (or no character was selected).
"""

import random
import re

from . import attachments, characters, locale_pack, prompts

MAX_ACTOR_CHARS = 700
MAX_ACTOR_TOKENS = 260
MAX_TRANSCRIPT_CHARS = 7000

SILENCE_RE = re.compile(
    r"^\s*[\[(\"'«]*\s*(?:silence|pass|молчу|молчать)\s*[\])\"'».!…]*\s*$",
    re.IGNORECASE,
)


def is_silence(text):
    return bool(SILENCE_RE.match(str(text or "")))


def clean_actor_text(text, data=None):
    """Strip accidental name prefixes and clip overly long actor replies."""
    out = str(text or "").strip()
    names = []
    if isinstance(data, dict):
        name = str(data.get("name") or "").strip()
        if name:
            names.append(name)
        aliases = data.get("aliases")
        if isinstance(aliases, list):
            names.extend(str(a).strip() for a in aliases if str(a).strip())
    for name in names:
        escaped = re.escape(name)
        patterns = (
            r"^\s*\*\*\s*" + escaped + r"\s*:\s*\*\*\s*",
            r"^\s*(?:\*\*)?" + escaped + r"(?:\*\*)?\s*[:—–-]\s*",
        )
        for pat in patterns:
            new_out = re.sub(pat, "", out, count=1, flags=re.IGNORECASE).strip()
            if new_out != out:
                out = new_out
                break
    if len(out) > MAX_ACTOR_CHARS:
        cut = out[:MAX_ACTOR_CHARS]
        stop = max(cut.rfind("."), cut.rfind("!"), cut.rfind("?"), cut.rfind("…"))
        if stop >= MAX_ACTOR_CHARS // 2:
            out = cut[: stop + 1].rstrip()
        else:
            sp = cut.rfind(" ")
            out = (cut[:sp] if sp >= MAX_ACTOR_CHARS // 2 else cut).rstrip() + "…"
    return out


def format_segment(segment):
    if segment.get("kind") == "director":
        return str(segment.get("text") or "").strip()
    if segment.get("kind") == "speaker":
        name = str(segment.get("name") or "").strip()
        text = str(segment.get("text") or "").strip()
        if not text:
            return ""
        return f"**{name}:** {text}" if name else text
    return str(segment.get("text") or "").strip()


def format_segments(segments):
    parts = [format_segment(seg) for seg in segments or [] if isinstance(seg, dict)]
    return "\n\n".join(part for part in parts if part)


def actor_cfg(cfg):
    out = dict(cfg or {})
    try:
        current = int(out.get("max_tokens", 1024))
    except (TypeError, ValueError):
        current = 1024
    out["max_tokens"] = max(64, min(current, MAX_ACTOR_TOKENS))
    return out


CONTINUATION_HINTS = {
    "en": [
        "a new unexpected detail of the place or an object",
        "a reaction from another present character",
        "a small obstacle or interruption that changes the scene",
        "a question or offer addressed to the hero",
        "a sound or movement just outside the frame",
        "a small win or awkward moment that opens a new lead",
        "a memory or hint from the character's past",
    ],
    "ru": [
        "новая неожиданная деталь места или предмета",
        "реакция другого присутствующего персонажа",
        "небольшая помеха или вмешательство, меняющее сцену",
        "вопрос или предложение в адрес героя",
        "звук или движение за пределами кадра",
        "маленькая удача или неловкий момент, открывающий новую зацепку",
        "воспоминание или намёк из прошлого персонажа",
    ],
}


def continuation_hint(lang="en", rng=None):
    """Random direction for a Continue-scene beat (keeps taps varied)."""
    p = locale_pack.pack(lang)
    hints = p.get("actor_continuation_hints") if p else None
    if not hints:
        key = "ru" if str(lang or "").lower().startswith("ru") else "en"
        hints = CONTINUATION_HINTS[key]
    return (rng or random).choice(hints)


def continuation_cfg(cfg):
    """Slightly warmer/less repetitive sampling for a scene continuation."""
    out = actor_cfg(cfg)
    try:
        temp = float(out.get("temperature", 0.9))
    except (TypeError, ValueError):
        temp = 0.9
    out["temperature"] = min(1.25, max(temp, 0.9) + random.uniform(0.08, 0.18))
    for key, floor in (("presence_penalty", 0.35), ("frequency_penalty", 0.35)):
        try:
            cur = float(out.get(key, 0.0) or 0.0)
        except (TypeError, ValueError):
            cur = 0.0
        out[key] = max(cur, floor)
    return out


DIRECTOR_CHANCES = {
    "off": 0.0,
    "rare": 0.15,
    "sometimes": 0.30,
    "often": 0.45,
}
DIRECTOR_FORCE_AFTER = 4
MAX_DIRECTOR_CHARS = 720

DIRECTOR_HINTS = {
    "en": [
        "the feel of the place: light, air, temperature, smells and textures",
        "a sound or movement just outside the frame",
        "a small change in the background or crowd",
        "a concrete detail of an object or the setting that shifts the mood",
        "a visible reaction or gesture of one of the present characters",
        "a small interruption, obstacle or coincidence that changes the pace",
        "time passing: a candle burning lower, footsteps approaching, weather turning",
        "a tiny piece of the world's larger life happening nearby",
    ],
    "ru": [
        "ощущение места: свет, воздух, температура, запахи и фактура",
        "звук или движение за пределами кадра",
        "небольшая перемена в фоне или толпе",
        "конкретная деталь предмета или обстановки, меняющая настроение",
        "видимая реакция или жест одного из присутствующих персонажей",
        "маленькая помеха, препятствие или случайность, меняющая темп",
        "течение времени: свеча догорает, шаги приближаются, меняется погода",
        "крошечная частица большой жизни мира рядом",
    ],
}

DIRECTOR_ROLE = {
    "en": (
        "You are the scene director in an interactive roleplay. You are not a "
        "character and not the game master: you write short director beats — "
        "atmosphere, setting, visible actions and background events.\n"
        "- 1–3 sentences, one short paragraph; no dialogue or lines spoken by "
        "characters; never speak, think or decide for the player's hero.\n"
        "- Show what the camera sees and hears: place, light, sounds, movement "
        "in the background, small details, mood, small events.\n"
        "- Do not retell what was already said; do not repeat earlier director "
        "descriptions; add a fresh detail or turn.\n"
        "- Do not change established facts, looks or personalities without a "
        "reason; new details should grow naturally from the scene.\n"
        "- Write in the language of the scene; output only the description "
        "text, without a “Director:” label, quotes or markdown wrapping."
    ),
    "ru": (
        "Ты — режиссёр сцены в интерактивном ролевом повествовании. Ты не "
        "персонаж и не мастер игры: ты пишешь короткие режиссёрские вставки — "
        "атмосферу, обстановку, видимые действия и фоновые события.\n"
        "- 1–3 предложения, один короткий абзац; без диалогов и реплик от "
        "лица персонажей; никогда не говори, не думай и не решай за героя "
        "игрока.\n"
        "- Показывай то, что видит и слышит камера: место, свет, звуки, "
        "движение на фоне, мелкие детали, настроение, небольшие события.\n"
        "- Не пересказывай уже сказанное; не повторяй прошлые режиссёрские "
        "описания; добавляй свежую деталь или поворот.\n"
        "- Не меняй установленные факты, внешность и характер персонажей без "
        "основания; новые детали должны естественно продолжаться из сцены.\n"
        "- Пиши на языке сцены; выдай только текст описания, без подписи "
        "«Режиссёр:», кавычек и markdown-обёртки."
    ),
}


def director_hint(lang="en", rng=None):
    p = locale_pack.pack(lang)
    hints = p.get("director_hints") if p else None
    if not hints:
        key = "ru" if str(lang or "").lower().startswith("ru") else "en"
        hints = DIRECTOR_HINTS[key]
    return (rng or random).choice(hints)


def director_cfg(cfg, rng=None):
    """Sampling config for a short director beat (warm, varied)."""
    out = actor_cfg(cfg)
    try:
        current = int(out.get("max_tokens", 1024))
    except (TypeError, ValueError):
        current = 1024
    out["max_tokens"] = max(64, min(current, 260))
    try:
        temp = float(out.get("temperature", 0.9))
    except (TypeError, ValueError):
        temp = 0.9
    jitter = (rng or random).uniform(0.0, 0.12)
    out["temperature"] = min(1.2, max(temp, 0.85) + jitter)
    for key, floor in (("presence_penalty", 0.25), ("frequency_penalty", 0.25)):
        try:
            cur = float(out.get(key, 0.0) or 0.0)
        except (TypeError, ValueError):
            cur = 0.0
        out[key] = max(cur, floor)
    return out


def _director_state(history):
    """(assistant turns since the last director beat, seen_any_director)."""
    gap = 0
    for msg in reversed(history or []):
        if not isinstance(msg, dict) or msg.get("role") != "assistant":
            continue
        segs = msg.get("segments")
        has = isinstance(segs, list) and any(
            isinstance(seg, dict)
            and seg.get("kind") == "director"
            and str(seg.get("text") or "").strip()
            for seg in segs
        )
        if has:
            return gap, True
        gap += 1
    return gap, False


def should_describe(history, cfg, rng=None):
    """Random director trigger with a one-turn cooldown and a forced beat
    after several turns without descriptions. Mock mode stays deterministic."""
    cfg = cfg or {}
    if cfg.get("mock"):
        return False
    freq = str(cfg.get("director_freq") or "sometimes").strip().lower()
    chance = DIRECTOR_CHANCES.get(freq, DIRECTOR_CHANCES["sometimes"])
    if chance <= 0:
        return False
    gap, seen = _director_state(history)
    if seen and gap == 0:
        return False  # no two director beats in a row
    if gap >= DIRECTOR_FORCE_AFTER:
        return True
    return (rng or random).random() < chance


def recent_director_texts(history, limit=3):
    out = []
    for msg in reversed(history or []):
        if not isinstance(msg, dict) or msg.get("role") != "assistant":
            continue
        segs = msg.get("segments")
        if not isinstance(segs, list):
            continue
        for seg in segs:
            if isinstance(seg, dict) and seg.get("kind") == "director":
                text = str(seg.get("text") or "").strip()
                if text:
                    out.append(text)
        if len(out) >= limit:
            break
    return list(reversed(out[-limit:]))


def director_messages(
    history,
    cfg,
    scene_state,
    present_names,
    lang="en",
    hero_name="",
    memory_text="",
    hero_data=None,
    rng=None,
):
    key = "ru" if str(lang or "").lower().startswith("ru") else "en"
    p = locale_pack.pack(lang)
    system = (p.get("director_role") if p else None) or DIRECTOR_ROLE[key]
    hero = characters.hero_block(
        hero_data if isinstance(hero_data, dict) else None, history, lang
    )
    if hero.strip():
        system += "\n\n" + hero
    context = scene_context(lang, scene_state, present_names, hero_name)
    transcript = public_transcript(
        history, lang, hero_name=hero_name, card_names=_card_names()
    )
    hint = director_hint(lang, rng)
    recent = recent_director_texts(history)
    memory = str(memory_text or "").strip()
    if p and p.get("actor_director_user"):
        memory_block = (
            f"\n\n{p.get('actor_director_memory_label', '')}\n{memory}"
            if memory
            else ""
        )
        recent_block = (
            "\n\n"
            + p.get("actor_director_recent_label", "")
            + "\n"
            + "\n".join(f"- {text[:320]}" for text in recent)
            if recent
            else ""
        )
        user = (
            p["actor_director_user"]
            .replace("{context}", context)
            .replace("{memory_block}", memory_block)
            .replace("{transcript}", transcript or "(empty)")
            .replace("{hint}", hint)
            .replace("{recent_block}", recent_block)
        )
        return _with_history_images(
            [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            history,
            lang,
        )
    if key == "ru":
        recent_block = (
            "\n\nНе повторяй эти прошлые режиссёрские описания:\n"
            + "\n".join(f"- {text[:320]}" for text in recent)
            if recent
            else ""
        )
        memory_block = f"\n\nЧто важно помнить:\n{memory}" if memory else ""
        user = (
            "Контекст сцены:\n"
            + context
            + memory_block
            + "\n\nПубличный ход сцены:\n"
            + (transcript or "(пока пусто)")
            + f"\n\nКороткое режиссёрское описание для этого хода. Фокус: {hint}."
            + "\n1–3 предложения от третьего лица/камеры: обстановка, атмосфера, "
            "видимые детали или фоновое событие. Не пиши реплики персонажей и не "
            "действуй за героя; не пересказывай уже сказанное." + recent_block
        )
    else:
        recent_block = (
            "\n\nDo not repeat these earlier director descriptions:\n"
            + "\n".join(f"- {text[:320]}" for text in recent)
            if recent
            else ""
        )
        memory_block = f"\n\nWhat matters to remember:\n{memory}" if memory else ""
        user = (
            "Scene context:\n"
            + context
            + memory_block
            + "\n\nPublic scene transcript:\n"
            + (transcript or "(empty)")
            + f"\n\nA short director beat for this turn. Focus: {hint}."
            + "\n1–3 sentences from a third-person/camera view: setting, atmosphere, "
            "visible details or a background event. Do not write character dialogue "
            "or act for the hero; do not retell what was already said." + recent_block
        )
    return _with_history_images(
        [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        history,
        lang,
    )


def _with_history_images(messages, history, lang):
    """Attach recent scene images to the final user prompt when present."""
    imgs = attachments.history_images(history)
    if not imgs:
        return messages
    last = messages[-1]
    last["content"] = attachments.with_images(
        str(last.get("content") or ""), imgs, prompts.image_list_note(lang), lang
    )
    return messages


def clean_director_text(text):
    """Strip labels/fences and clip a director beat to a short paragraph."""
    out = str(text or "").strip()
    if not out:
        return ""
    m = re.match(r"^```[A-Za-z0-9_-]*\s*\n(.*?)\n```\s*$", out, re.DOTALL)
    if m:
        out = m.group(1).strip()
    out = re.sub(
        r"^\s*(?:\*\*|__)\s*(?:Режиссёр|Режиссер|Director|Сцена|Scene)"
        r"\s*[:—–-]?\s*(?:\*\*|__)\s*[:—–-]?\s*",
        "",
        out,
        count=1,
        flags=re.IGNORECASE,
    )
    out = re.sub(
        r"^\s*(?:Режиссёр|Режиссер|Director|Сцена|Scene)\s*[:—–-]\s*",
        "",
        out,
        count=1,
        flags=re.IGNORECASE,
    )
    out = out.strip().strip('"«»').strip()
    if len(out) > MAX_DIRECTOR_CHARS:
        cut = out[:MAX_DIRECTOR_CHARS]
        stop = max(cut.rfind("."), cut.rfind("!"), cut.rfind("?"), cut.rfind("…"))
        if stop >= MAX_DIRECTOR_CHARS // 2:
            out = cut[: stop + 1].rstrip()
        else:
            sp = cut.rfind(" ")
            out = (cut[:sp] if sp >= MAX_DIRECTOR_CHARS // 2 else cut).rstrip() + "…"
    return out


def _label(lang):
    p = locale_pack.pack(lang)
    if p and p.get("actor_label_hero"):
        return (
            p.get("actor_label_hero", "Hero"),
            p.get("actor_label_narrator", "Narrator"),
        )
    return {
        "en": ("Hero", "Narrator"),
        "ru": ("Герой", "Рассказчик"),
    }["ru" if str(lang or "").lower().startswith("ru") else "en"]


def public_transcript(
    history, lang="en", hero_name="", card_names=None, max_chars=MAX_TRANSCRIPT_CHARS
):
    """Public scene transcript: user + assistant text with speaker labels.

    Never includes private card fields — only what was said/narrated in the
    scene (segments when present, otherwise the stored message text).
    """
    hero, narrator = _label(lang)
    names = dict(card_names or {})
    current_hero = str(hero_name or "").strip() or hero
    lines = []
    for msg in history or []:
        if not isinstance(msg, dict):
            continue
        content = str(msg.get("content") or "").strip()
        if msg.get("role") == "user":
            snapshot = characters.hero_of_message(msg)
            speaker = (
                (snapshot["name"] or hero) if snapshot is not None else current_hero
            )
            imgs = attachments.message_images(msg)
            marker = prompts.image_marker(lang) if imgs else ""
            if marker:
                content = f"{content} {marker}".strip() if content else marker
            if content:
                lines.append(f"{speaker}: {content}")
            continue
        segments = msg.get("segments")
        if isinstance(segments, list) and segments:
            for seg in segments:
                if not isinstance(seg, dict):
                    continue
                text = str(seg.get("text") or "").strip()
                if not text:
                    continue
                if seg.get("kind") == "speaker":
                    cid = str(seg.get("speaker_id") or "")
                    name = names.get(cid) or str(seg.get("name") or "").strip()
                    lines.append(f"{name or 'Character'}: {text}")
                else:
                    lines.append(f"{narrator}: {text}")
        elif content:
            lines.append(f"{narrator}: {content}")
    out = "\n".join(lines)
    if len(out) > max_chars:
        out = out[-max_chars:]
        nl = out.find("\n")
        if nl >= 0:
            out = out[nl + 1 :]
    return out


def actor_role_prompt(lang, name):
    p = locale_pack.pack(lang)
    if p and p.get("actor_role"):
        return p["actor_role"].replace("{name}", str(name))
    if str(lang or "").lower().startswith("ru"):
        return (
            f"Ты играешь персонажа по имени {name} в интерактивном ролевом "
            "повествовании. Пользователь играет за героя; ты — только "
            f"{name}, не мастер игры, не рассказчик и не другие персонажи.\n"
            f"- Ответь от лица {name}: 1–2 короткие реплики и собственное "
            "действие, не больше.\n"
            "- Никогда не говори, не думай и не действуй за героя или за "
            "других персонажей.\n"
            "- Используй только свою карточку и то, что произошло в публичной "
            "сцене; не выдумывай чужие тайны и не пересказывай чужие карточки.\n"
            f"- Если у {name} нет причины говорить в этом ходе, ответь ровно "
            "одним словом: SILENCE\n"
            "- Не начинай ответ со своего имени."
        )
    return (
        f"You are playing the character {name} in an interactive roleplay. "
        "The player plays the hero; you are only "
        f"{name}, not the game master, narrator, or other characters.\n"
        f"- Reply in character as {name}: at most 1–2 short lines and your own "
        "action, no more.\n"
        "- Never speak, think, or act for the hero or for other characters.\n"
        "- Use only your card and what happened in the public scene; never "
        "invent other characters' private facts or retell their cards.\n"
        f"- If {name} has no reason to speak in this beat, answer with exactly "
        "one word: SILENCE\n"
        "- Do not begin your reply with your own name."
    )


def story_scene_context(lang, scene_state):
    """Location/time context for story (narrator) mode.

    Story mode has no player hero and no actor roster in this block: the
    active story characters are already listed by cast_block. Only the
    user-authored scene place and time are added when present.
    """
    place = str((scene_state or {}).get("location") or "").strip()
    scene_time = str((scene_state or {}).get("time") or "").strip()
    if not place and not scene_time:
        return ""
    p = locale_pack.pack(lang)
    if p and p.get("actor_scene_location"):
        lines = []
        if place:
            lines.append(
                p.get("actor_scene_location", "Scene location: {place}.").replace(
                    "{place}", place
                )
            )
        if scene_time:
            lines.append(
                p.get("actor_scene_time", "Scene time: {time}.").replace(
                    "{time}", scene_time
                )
            )
        return "\n".join(lines)
    if str(lang or "").lower().startswith("ru"):
        lines = []
        if place:
            lines.append("Место сцены: " + place + ".")
        if scene_time:
            lines.append("Время сцены: " + scene_time + ".")
        return "\n".join(lines)
    lines = []
    if place:
        lines.append("Scene location: " + place + ".")
    if scene_time:
        lines.append("Scene time: " + scene_time + ".")
    return "\n".join(lines)


def scene_context(lang, scene_state, present_names, hero_name=""):
    place = str((scene_state or {}).get("location") or "").strip()
    scene_time = str((scene_state or {}).get("time") or "").strip()
    names = [str(n).strip() for n in (present_names or []) if str(n).strip()]
    hero_label, _ = _label(lang)
    hero = str(hero_name or "").strip() or hero_label
    p = locale_pack.pack(lang)
    if p and p.get("actor_scene_hero"):
        lines = [p["actor_scene_hero"].replace("{hero}", hero)]
        lines.append(
            p.get("actor_scene_location", "Scene location: {place}.").replace(
                "{place}", place or "-"
            )
        )
        if scene_time:
            lines.append(
                p.get("actor_scene_time", "Scene time: {time}.").replace(
                    "{time}", scene_time
                )
            )
        if names:
            lines.append(
                p.get("actor_scene_present", "Present in the scene: {names}.").replace(
                    "{names}", ", ".join(names)
                )
            )
        return "\n".join(lines)
    if str(lang or "").lower().startswith("ru"):
        lines = [f"Герой игрока: {hero}."]
        lines.append("Место сцены: " + (place or "не указано") + ".")
        if scene_time:
            lines.append("Время сцены: " + scene_time + ".")
        if names:
            lines.append("В сцене сейчас: " + ", ".join(names) + ".")
        return "\n".join(lines)
    lines = [f"Player hero: {hero}."]
    lines.append("Scene location: " + (place or "unspecified") + ".")
    if scene_time:
        lines.append("Scene time: " + scene_time + ".")
    if names:
        lines.append("Present in the scene: " + ", ".join(names) + ".")
    return "\n".join(lines)


def actor_messages(
    data,
    history,
    cfg,
    scene_state,
    present_names,
    lang,
    hero_name="",
    continue_scene=False,
    memory_text="",
    hero_data=None,
):
    name = str((data or {}).get("name") or "").strip() or "Character"
    card_block = characters.character_block(data or {}, history, lang)
    hero_card = characters.hero_block(
        hero_data if isinstance(hero_data, dict) else None, history, lang
    )
    memory_block = str(memory_text or "").strip()
    if memory_block:
        p = locale_pack.pack(lang)
        memory_label = (
            p.get("actor_memory_label")
            if p and p.get("actor_memory_label")
            else (
                "Что ты знаешь и помнишь:"
                if _norm_lang(lang) == "ru"
                else "What you know and remember:"
            )
        )
        memory_block = memory_label + "\n" + memory_block
    parts = [
        actor_role_prompt(lang, name),
        card_block,
        hero_card,
        memory_block,
        scene_context(lang, scene_state, present_names, hero_name),
        prompts.LANGUAGE_DIRECTIVE[_norm_lang(lang)],
        prompts.LANGUAGE_CONTRACT[_norm_lang(lang)],
    ]
    system = "\n\n".join(p for p in parts if p.strip())
    transcript = public_transcript(
        history, lang, hero_name=hero_name, card_names=_card_names()
    )
    code = _norm_lang(lang)
    p = locale_pack.pack(code)
    if p and p.get("actor_user_header"):
        user = (
            p["actor_user_header"]
            .replace("{transcript}", transcript or "(empty)")
            .replace("{name}", name)
        )
        if continue_scene:
            user += (
                p.get("actor_user_continue", "")
                .replace("{name}", name)
                .replace("{hint}", continuation_hint(lang))
            )
        note = prompts.LANGUAGE_NOTE.get(code)
        if note:
            user += "\n\n" + note
    elif str(lang or "").lower().startswith("ru"):
        user = (
            "Публичный ход сцены:\n" + (transcript or "(пока пусто)") + "\n\n"
            f"Напиши только следующий вклад {name}. Если говорить не о чем — "
            "ответь ровно SILENCE."
        )
        if continue_scene:
            hint = continuation_hint(lang)
            user += (
                "\n\nСцена продолжается. Дай один короткий новый вклад "
                f"{name}: {hint}. Не повторяй формулировки, действия и завязку "
                "прошлых ходов — придумай новый поворот или деталь. "
                "Если добавить нечего — ответь ровно SILENCE."
            )
        note = prompts.LANGUAGE_NOTE.get(code)
        if note:
            user += "\n\n" + note
    else:
        user = (
            "Public scene transcript:\n"
            + (transcript or "(empty)")
            + "\n\nWrite only "
            + name
            + "'s next contribution. "
            "If there is nothing to add, answer exactly SILENCE."
        )
        if continue_scene:
            hint = continuation_hint(lang)
            user += (
                "\nThe scene continues. Give one short new contribution as "
                f"{name}: {hint}. Do not repeat wording, actions or the hook of "
                "earlier turns — introduce a new turn or detail. "
                "If there is nothing to add, answer exactly SILENCE."
            )
        note = prompts.LANGUAGE_NOTE.get(code)
        if note:
            user += "\n\n" + note
    return _with_history_images(
        [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        history,
        lang,
    )


def _norm_lang(lang):
    return locale_pack.normalize(lang)


def _card_names():
    out = {}
    try:
        for cid in characters.story_card_ids():
            try:
                data = characters.get_card(cid)["card"].get("data") or {}
            except (ValueError, OSError):
                continue
            name = str(data.get("name") or "").strip()
            if name:
                out[cid] = name
    except Exception:
        pass
    return out


def narrator_note(lang, continue_scene=False):
    code = _norm_lang(lang)
    p = locale_pack.pack(code)
    if p:
        if continue_scene and p.get("narrator_continue"):
            return p["narrator_continue"].replace("{hint}", continuation_hint(lang))
        if not continue_scene and p.get("narrator_silent"):
            return p["narrator_silent"]
    ru = code == "ru"
    if ru:
        if continue_scene:
            hint = continuation_hint(lang)
            return (
                f"[Сцена продолжается. Добавь одно короткое развитие ({hint}); "
                "не говори за героя; не повторяй прошлые ходы; закончи новым крючком.]"
            )
        return (
            "[Выбранные персонажи промолчали. Опиши реакцию мира, последствия "
            "и фоновое действие; не говори за героя; закончи крючком для героя.]"
        )
    if continue_scene:
        hint = continuation_hint(lang)
        return (
            f"[The scene continues. Add one short development ({hint}), detail "
            "or world reaction; do not speak for the hero; do not repeat earlier "
            "turns; end on a new hook.]"
        )
    return (
        "[The selected characters stayed silent. Describe the world's reaction, "
        "consequences and background action; do not speak for the hero; end "
        "with a hook for the hero.]"
    )
