"""Long-term structured story memory (Part 4).

Per profile `memory.json` holds a compact, readable layer next to the raw
history:

    {version, last_msg_id, scenes, chapters, characters, threads,
     source_msg_ids, last_scene, updated}

- scenes: chronological short summaries of the latest batches, with
  source message ids and participants;
- chapters: older scene summaries folded into compact chapters (compaction);
- characters: per-character location/mood/goals/relationships/knows state,
  updated only for witnesses of the summarised messages;
- threads: current open plot threads;
- source_msg_ids: durable facts extracted into the lorebook (tag "auto") mapped
  to their source message ids. User/manual lorebook entries are never
  overwritten by the chronicler.

A single cheap chronicler model call runs every CHRONICLE_EVERY new messages
(skipped in mock mode). If its JSON is broken, the raw text is kept as a
plain scene summary; chat itself never fails because of memory errors.
"""

import json
import re
import time
import uuid

from . import actors, characters, llm, locale_pack, lorebook, scene, semantic, storage

CHRONICLE_EVERY = 8
SCENE_BOUNDARY_MIN = 4
SCENE_SUMMARY_MAX = 1200
CHAPTER_SUMMARY_MAX = 3000
MAX_SCENES = 30
CHAPTER_MERGE = 10
MAX_CHAPTERS = 12
MAX_SCENE_PARTICIPANTS = 8
MAX_FACTS_PER_UPDATE = 4
MAX_THREADS = 8
MAX_CHARACTERS = 12
MAX_TRANSCRIPT_CHARS = 10000
CONTEXT_MAX_CHARS = 2200
ACTOR_MEMORY_MAX_CHARS = 2400
MAX_CHAR_LIST = 12


def _clean_str_list(value, limit=MAX_CHAR_LIST, maxlen=240):
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, list):
        return []
    out = []
    for item in value:
        text = str(item or "").strip()
        if not text or text in out:
            continue
        out.append(text[:maxlen])
        if len(out) >= limit:
            break
    return out


def _clean_state(raw):
    if not isinstance(raw, dict):
        raw = {}
    try:
        updated = float(raw.get("updated") or 0.0)
    except (TypeError, ValueError):
        updated = 0.0
    return {
        "location": str(raw.get("location") or "").strip()[:200],
        "mood": str(raw.get("mood") or "").strip()[:200],
        "goals": _clean_str_list(raw.get("goals")),
        "relationships": _clean_str_list(raw.get("relationships")),
        "knows": _clean_str_list(raw.get("knows")),
        "updated": updated,
    }


def normalize_memory(raw, cid_map=None):
    """Defensive read/import normalization; remaps character ids on backup."""
    if not isinstance(raw, dict):
        raw = {}
    cid_map = cid_map or {}

    def map_cid(value):
        text = str(value or "").strip()
        return str(cid_map.get(text, text))

    scenes = []
    for item in raw.get("scenes") or [] if isinstance(raw.get("scenes"), list) else []:
        if not isinstance(item, dict):
            continue
        summary = str(item.get("summary") or "").strip()[:SCENE_SUMMARY_MAX]
        if not summary:
            continue
        participants = []
        for value in item.get("participants") or []:
            if not isinstance(value, str):
                continue
            cid = map_cid(value)
            if cid and cid not in participants:
                participants.append(cid)
            if len(participants) >= MAX_SCENE_PARTICIPANTS:
                break
        scenes.append(
            {
                "id": str(item.get("id") or ""),
                "ts": item.get("ts")
                if isinstance(item.get("ts"), (int, float))
                else 0.0,
                "msg_ids": _clean_str_list(item.get("msg_ids"), limit=64, maxlen=80),
                "participants": participants,
                "summary": summary,
            }
        )
    chapters = []
    for item in (
        raw.get("chapters") or [] if isinstance(raw.get("chapters"), list) else []
    ):
        if not isinstance(item, dict):
            continue
        summary = str(item.get("summary") or "").strip()[:CHAPTER_SUMMARY_MAX]
        if not summary:
            continue
        chapters.append(
            {
                "id": str(item.get("id") or ""),
                "ts": item.get("ts")
                if isinstance(item.get("ts"), (int, float))
                else 0.0,
                "scene_ids": _clean_str_list(
                    item.get("scene_ids"), limit=64, maxlen=80
                ),
                "msg_ids": _clean_str_list(item.get("msg_ids"), limit=128, maxlen=80),
                "summary": summary,
            }
        )
    chars_out = {}
    raw_chars = raw.get("characters") if isinstance(raw.get("characters"), dict) else {}
    for channel_id, state in raw_chars.items():
        if not isinstance(channel_id, str) or not isinstance(state, dict):
            continue
        cid = map_cid(channel_id)
        if cid and cid not in chars_out:
            chars_out[cid] = _clean_state(state)
    threads = _clean_str_list(raw.get("threads"), limit=MAX_THREADS, maxlen=300)
    source_ids = {}
    raw_sources = raw.get("source_msg_ids")
    if not isinstance(raw_sources, dict):
        raw_sources = raw.get("fact_sources")
    if not isinstance(raw_sources, dict):
        raw_sources = {}
    for title, ids in raw_sources.items():
        key = str(title or "").strip().lower()[:200]
        if not key:
            continue
        source_ids[key] = _clean_str_list(ids, limit=32, maxlen=80)
    raw_scene = raw.get("last_scene") if isinstance(raw.get("last_scene"), dict) else {}
    last_scene = {
        "present": _clean_str_list(
            raw_scene.get("present"), limit=MAX_SCENE_PARTICIPANTS, maxlen=80
        ),
        "location": str(raw_scene.get("location") or "").strip()[:200],
        "time": str(raw_scene.get("time") or "").strip()[:200],
    }
    try:
        updated = float(raw.get("updated") or 0.0)
    except (TypeError, ValueError):
        updated = 0.0
    return {
        "version": 1,
        "last_msg_id": str(raw.get("last_msg_id") or ""),
        "scenes": scenes,
        "chapters": chapters,
        "characters": chars_out,
        "threads": threads,
        "source_msg_ids": source_ids,
        "last_scene": last_scene,
        "updated": updated,
    }


def get_memory():
    raw = storage.memory_store.get() if storage.memory_store is not None else {}
    return normalize_memory(raw)


def set_memory(memory):
    clean = normalize_memory(memory)
    clean["updated"] = round(time.time(), 3)
    if storage.memory_store is not None:
        storage.memory_store.set(clean)
    return clean


def clear_memory():
    if storage.memory_store is not None:
        storage.memory_store.set(
            {**storage.MEMORY_DEFAULT, "updated": round(time.time(), 3)}
        )
    storage.log_operation("memory_clear", "")


def compact_memory(memory):
    """Fold old scenes into chapters so memory grows slowly and stays bounded."""
    mem = normalize_memory(memory) if memory is not None else get_memory()
    scenes = list(mem.get("scenes") or [])
    chapters = list(mem.get("chapters") or [])
    changed = False
    while len(scenes) > MAX_SCENES:
        chunk = scenes[:CHAPTER_MERGE]
        del scenes[:CHAPTER_MERGE]
        summary = " ".join(str(s.get("summary") or "") for s in chunk)
        chapters.append(
            {
                "id": uuid.uuid4().hex[:10],
                "ts": chunk[0].get("ts") or 0.0,
                "scene_ids": [str(s.get("id") or "") for s in chunk],
                "msg_ids": [mid for s in chunk for mid in (s.get("msg_ids") or [])][
                    :128
                ],
                "summary": summary[:CHAPTER_SUMMARY_MAX],
            }
        )
        changed = True
    while len(chapters) > MAX_CHAPTERS:
        first = chapters.pop(0)
        second = chapters.pop(0)
        merged = {
            "id": uuid.uuid4().hex[:10],
            "ts": first.get("ts") or 0.0,
            "scene_ids": (first.get("scene_ids") or [])
            + (second.get("scene_ids") or []),
            "msg_ids": (first.get("msg_ids") or []) + (second.get("msg_ids") or []),
            "summary": (
                str(first.get("summary") or "") + " " + str(second.get("summary") or "")
            )[:CHAPTER_SUMMARY_MAX],
        }
        chapters.insert(0, merged)
        changed = True
    mem["scenes"] = scenes
    mem["chapters"] = chapters
    if changed:
        mem["updated"] = round(time.time(), 3)
    return mem


# ---------------------------------------------------------------- prompts


def _story_cards():
    out = {}
    for cid in characters.story_card_ids():
        try:
            data = characters.get_card(cid)["card"].get("data") or {}
        except (ValueError, OSError):
            continue
        if isinstance(data, dict):
            out[cid] = str(data.get("name") or "").strip() or cid
    return out


def _participants(messages, card_names):
    ids = []
    for msg in messages or []:
        if not isinstance(msg, dict):
            continue
        for seg in msg.get("segments") or []:
            if isinstance(seg, dict) and seg.get("kind") == "speaker":
                cid = str(seg.get("speaker_id") or "").strip()
                if cid and cid not in ids:
                    ids.append(cid)
        for key in ("character_ids",):
            value = msg.get(key)
            if isinstance(value, list):
                for raw_cid in value:
                    cid = str(raw_cid or "").strip()
                    if cid and cid not in ids:
                        ids.append(cid)
        cid = str(msg.get("character_id") or "").strip()
        if cid and cid not in ids:
            ids.append(cid)
    if not ids:
        try:
            roster = [
                {"id": cid, "name": name, "data": {"name": name}}
                for cid, name in (card_names or {}).items()
            ]
            transcript = actors.public_transcript(messages, "en", card_names=card_names)
            ids = scene.mentioned_ids(transcript, roster)
        except Exception:
            ids = []
    return ids[:MAX_SCENE_PARTICIPANTS]


def chronicle_prompt(
    transcript,
    memory,
    card_names,
    known_titles,
    lang="en",
    hero_name="",
    scene_note="",
):
    requested = locale_pack.normalize(lang)
    lang = "ru" if requested == "ru" else "en"
    cards_text = (
        "\n".join(f"- {cid}: {name}" for cid, name in sorted(card_names.items()))
        or "(none)"
    )
    known_text = ", ".join(known_titles[:80]) or "(none)"
    threads_text = "\n".join(f"- {t}" for t in memory.get("threads") or []) or "(none)"
    recent_scenes = (
        "\n".join(f"- {s.get('summary')}" for s in (memory.get("scenes") or [])[-3:])
        or "(none)"
    )
    hero_line_ru = f"Текущий герой игрока: {hero_name}.\n" if hero_name else ""
    hero_line_en = f"Current player hero: {hero_name}.\n" if hero_name else ""
    scene_line_ru = f"{scene_note}\n" if scene_note else ""
    scene_line_en = f"{scene_note}\n" if scene_note else ""
    if lang == "ru":
        system = (
            "Ты — хронист интерактивной истории. Сжимай новые события в краткую "
            "память, не пересказывая всё заново. Отвечай строго JSON-объектом, "
            "без markdown и пояснений."
        )
        user = (
            "Обнови структурированную память истории по новому фрагменту.\n"
            "Верни JSON-объект ровно такой формы:\n"
            '{"scene_summary": "1-3 предложения о том, что произошло", '
            '"facts": [{"title": "краткий заголовок", "keys": ["ключ1", "ключ2"], '
            '"content": "устойчивый факт мира или отношения (1-3 предложения)", '
            '"visibility": "public"}], '
            '"character_updates": [{"id": "cxxxxxxxx", "location": "...", '
            '"mood": "...", "goals": ["..."], "relationships": ["..."], '
            '"knows": ["что персонаж узнал/видел"]}], '
            '"open_threads": ["текущая незакрытая линия"]}\n'
            "Правила:\n"
            "- facts — только устойчивые факты (места, вещи, правила, отношения, "
            "секреты), не пересказ каждого действия; не больше 4 фактов; если "
            "новых устойчивых фактов нет — пустой массив;\n"
            "- character_updates — только для персонажей, которые были "
            "свидетелями этих событий; указывай их id из списка ниже; "
            "не приписывай персонажу знания, которых он не мог получить;\n"
            "- open_threads — полный актуальный список обещаний, долгов, загадок "
            "и угроз (не больше 8), можно очистить закрытые;\n"
            "- игрок может переключать героев: строки «Имя: ...» во фрагменте "
            "принадлежат разным персонажам под этими именами; не смешивай их "
            "слова, поступки, знания, репутацию и отношения — в facts и "
            "relationships явно указывай, о каком герое идёт речь;\n"
            "- НЕ выдумывай факты, которых нет во фрагменте; если нечего "
            "обновлять — оставь поля пустыми.\n\n"
            f"{hero_line_ru}"
            f"{scene_line_ru}"
            f"Персонажи (id: имя):\n{cards_text}\n\n"
            f"Уже известно в мире (не дублируй): {known_text}\n\n"
            f"Открытые линии сейчас:\n{threads_text}\n\n"
            f"Недавние сцены:\n{recent_scenes}\n\n"
            f"Новый фрагмент:\n{transcript[:MAX_TRANSCRIPT_CHARS]}"
        )
    else:
        system = (
            "You are the chronicler of an interactive story. Compress new events "
            "into compact long-term memory rather than retelling everything. "
            "Answer with a strict JSON object, no markdown or commentary."
        )
        user = (
            "Update the structured story memory from this new fragment.\n"
            "Return a JSON object of exactly this shape:\n"
            '{"scene_summary": "1-3 sentences about what happened", '
            '"facts": [{"title": "short heading", "keys": ["key1", "key2"], '
            '"content": "durable world or relationship fact (1-3 sentences)", '
            '"visibility": "public"}], '
            '"character_updates": [{"id": "cxxxxxxxx", "location": "...", '
            '"mood": "...", "goals": ["..."], "relationships": ["..."], '
            '"knows": ["what this character learned/saw"]}], '
            '"open_threads": ["current unresolved thread"]}\n'
            "Rules:\n"
            "- facts: durable facts only (places, items, rules, relationships, "
            "secrets), not a replay of every action; at most 4; empty array if none;\n"
            "- character_updates: only witnesses of these events; use the ids from "
            "the list below; never give a character knowledge they could not have;\n"
            "- open_threads: the full current list of promises, debts, mysteries "
            "and threats (at most 8); closed ones may be removed;\n"
            '- the player may switch heroes: lines like "Name: ..." in the '
            "fragment belong to different characters with those names; never "
            "merge their words, deeds, knowledge, reputation or relationships — "
            "in facts and relationships name the specific hero being discussed;\n"
            "- do NOT invent facts absent from the fragment; leave fields empty "
            "when there is nothing to update.\n\n"
            f"{hero_line_en}"
            f"{scene_line_en}"
            f"Characters (id: name):\n{cards_text}\n\n"
            f"Already known in the world (do not duplicate): {known_text}\n\n"
            f"Current open threads:\n{threads_text}\n\n"
            f"Recent scenes:\n{recent_scenes}\n\n"
            f"New fragment:\n{transcript[:MAX_TRANSCRIPT_CHARS]}"
        )
    p = locale_pack.pack(requested)
    if p and p.get("extract_language_line"):
        autonyms = {
            "en": "English",
            "ru": "русский",
            "es": "español",
            "pt-BR": "português do Brasil",
            "de": "Deutsch",
            "fr": "français",
            "it": "italiano",
            "pl": "polski",
            "uk": "українська",
            "tr": "Türkçe",
            "zh-Hans": "简体中文",
            "ja": "日本語",
            "ko": "한국어",
            "id": "Bahasa Indonesia",
        }
        user += "\n\n" + p["extract_language_line"].replace(
            "{language}", autonyms.get(requested, "English")
        )
    return [
        {"role": "system", "content": system},
        {"role": "user", "content": user},
    ]


def parse_chronicle_response(raw):
    text = str(raw or "").strip()
    if not text:
        return None
    m = re.match(r"^```(?:json)?\s*(.*?)```\s*$", text, re.DOTALL | re.IGNORECASE)
    if m:
        text = m.group(1).strip()
    start = text.find("{")
    end = text.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        obj = json.loads(text[start : end + 1])
    except (json.JSONDecodeError, ValueError):
        return None
    return obj if isinstance(obj, dict) else None


def apply_chronicle(memory, data, messages, cfg=None):
    """Merge parsed chronicler output into memory (lorebook facts included)."""
    mem = normalize_memory(memory)
    data = data if isinstance(data, dict) else {}
    now = round(time.time(), 3)
    card_names = _story_cards()
    msg_ids = [
        str(m.get("id") or "")
        for m in (messages or [])
        if isinstance(m, dict) and m.get("id")
    ]
    participants = _participants(messages, card_names)
    lang = storage.story_lang(cfg) if cfg else "en"

    summary = str(data.get("scene_summary") or "").strip()[:SCENE_SUMMARY_MAX]
    if summary:
        mem["scenes"].append(
            {
                "id": uuid.uuid4().hex[:10],
                "ts": now,
                "msg_ids": msg_ids,
                "participants": participants,
                "summary": summary,
            }
        )

    # Durable facts → lorebook, but never overwrite manual entries.
    for fact in (data.get("facts") or [])[:MAX_FACTS_PER_UPDATE]:
        if not isinstance(fact, dict):
            continue
        title = str(fact.get("title") or "").strip()[:200]
        content = str(fact.get("content") or "").strip()[:2000]
        if not title or not content:
            continue
        keys = [
            str(k).strip().lower()[:80]
            for k in (fact.get("keys") or [])
            if str(k).strip()
        ][:8]
        existing = None
        for entry in lorebook.list_entries():
            if str(entry.get("title") or "").strip().lower() == title.lower():
                existing = entry
                break
        if existing:
            tags = [str(t) for t in (existing.get("tags") or [])]
            if "auto" not in tags:
                continue  # manual/user lore is authoritative
            merged_keys = list(dict.fromkeys(list(existing.get("keys") or []) + keys))
            lorebook.update_entry(
                existing["id"], {"content": content, "keys": merged_keys}
            )
        else:
            lorebook.add_entry(title, keys or [title.lower()], content, tags=["auto"])
        mem["source_msg_ids"][title.lower()] = msg_ids[:32]

    for update in (data.get("character_updates") or [])[:MAX_CHARACTERS]:
        if not isinstance(update, dict):
            continue
        cid = str(update.get("id") or update.get("character_id") or "").strip()
        if cid not in card_names:
            name = str(update.get("name") or "").strip().lower()
            cid = next(
                (k for k, v in card_names.items() if name and v.lower() == name),
                "",
            )
        if not cid or cid not in card_names:
            continue
        if participants and cid not in participants:
            continue  # only witnesses get state changes
        state = _clean_state(mem["characters"].get(cid))
        if "location" in update:
            state["location"] = str(update.get("location") or "").strip()[:200]
        if "mood" in update:
            state["mood"] = str(update.get("mood") or "").strip()[:200]
        if "goals" in update:
            state["goals"] = _clean_str_list(update.get("goals"))
        if "goal" in update and "goals" not in update:
            state["goals"] = _clean_str_list([update.get("goal")])
        if "relationships" in update:
            state["relationships"] = _clean_str_list(update.get("relationships"))
        if "knows" in update:
            state["knows"] = _clean_str_list(update.get("knows"))
        state["updated"] = now
        mem["characters"][cid] = state

    if "open_threads" in data:
        mem["threads"] = _clean_str_list(
            data.get("open_threads"), limit=MAX_THREADS, maxlen=300
        )

    if messages:
        last = messages[-1]
        if isinstance(last, dict) and last.get("id"):
            mem["last_msg_id"] = str(last["id"])
    try:
        current_scene = scene.get_scene()
    except Exception:
        current_scene = {}
    mem["last_scene"] = {
        "present": list(current_scene.get("present") or []),
        "location": str(current_scene.get("location") or ""),
        "time": str(current_scene.get("time") or ""),
    }
    mem["updated"] = now
    mem = compact_memory(mem)
    storage.log_operation(
        "chronicle_update",
        f"scenes={len(mem['scenes'])} chapters={len(mem['chapters'])} "
        f"facts={len(data.get('facts') or [])} lang={lang}",
    )
    return mem


def maybe_update(store, cfg=None):
    """Best-effort chronicler: runs every CHRONICLE_EVERY new messages."""
    try:
        cfg = cfg if cfg is not None else storage.config_store.get()
        if cfg.get("mock"):
            return False
        if store is None:
            store = storage.history_store
        if store is None:
            return False
        history = store.get()
        if not history:
            return False
        mem = get_memory()
        last_id = str(mem.get("last_msg_id") or "")
        ids = [str(m.get("id") or "") for m in history]
        if last_id and last_id in ids:
            start = ids.index(last_id) + 1
        elif last_id:
            start = max(0, len(history) - CHRONICLE_EVERY)
        else:
            start = 0
        new_messages = history[start:]
        last_scene = mem.get("last_scene") or {}
        try:
            current_scene = scene.get_scene()
        except Exception:
            current_scene = {}
        prev_sig = (
            list(last_scene.get("present") or []),
            str(last_scene.get("location") or ""),
            str(last_scene.get("time") or ""),
        )
        cur_sig = (
            list(current_scene.get("present") or []),
            str(current_scene.get("location") or ""),
            str(current_scene.get("time") or ""),
        )
        scene_changed = bool(prev_sig[0] or prev_sig[1]) and prev_sig != cur_sig
        if len(new_messages) < CHRONICLE_EVERY and not (
            scene_changed and len(new_messages) >= SCENE_BOUNDARY_MIN
        ):
            return False
        batch = new_messages[: CHRONICLE_EVERY * 2]
        lang = storage.story_lang(cfg)
        card_names = _story_cards()
        transcript = actors.public_transcript(batch, lang, card_names=card_names)
        known = [
            str(e.get("title") or "")
            for e in lorebook.list_entries()
            if isinstance(e, dict) and e.get("title")
        ]
        current_hero = ""
        for msg in reversed(batch):
            if isinstance(msg, dict) and msg.get("role") == "user":
                current_hero = characters.message_hero_name(msg)
                if current_hero:
                    break
        if not current_hero:
            current_hero = characters.player_card_name()
        scene_parts = []
        loc = str(current_scene.get("location") or "").strip()
        tm = str(current_scene.get("time") or "").strip()
        if loc:
            scene_parts.append(f"Location: {loc}" if lang != "ru" else f"Место: {loc}")
        if tm:
            scene_parts.append(f"Time: {tm}" if lang != "ru" else f"Время: {tm}")
        scene_note = (
            ("Current scene: " if lang != "ru" else "Текущая сцена: ")
            + "; ".join(scene_parts)
            + "."
            if scene_parts
            else ""
        )
        prompt = chronicle_prompt(
            transcript,
            mem,
            card_names,
            known,
            lang,
            hero_name=current_hero,
            scene_note=scene_note,
        )
        call_cfg = dict(cfg)
        try:
            mt = int(call_cfg.get("max_tokens", 1024))
        except (TypeError, ValueError):
            mt = 1024
        call_cfg["max_tokens"] = max(256, min(mt, 700))
        try:
            call_cfg["temperature"] = min(float(call_cfg.get("temperature", 0.9)), 0.2)
        except (TypeError, ValueError):
            call_cfg["temperature"] = 0.2
        try:
            raw = llm.chat(prompt, call_cfg)
        except Exception as e:
            storage.log_operation("chronicle_error", f"{type(e).__name__}: {e}"[:200])
            return False
        parsed = parse_chronicle_response(raw)
        if parsed is None:
            fallback = str(raw or "").strip()[:SCENE_SUMMARY_MAX]
            if fallback:
                parsed = {"scene_summary": fallback}
                storage.log_operation("chronicle_parse_fallback", fallback[:120])
            else:
                parsed = {}
        # BE-6: a manual memory edit may have landed while the model was
        # thinking — never clobber it with this stale snapshot; the next
        # turn chronicles again from the fresh state. (The API route is
        # generation-gated too; this is defence in depth.)
        if get_memory() != mem:
            storage.log_operation(
                "chronicle_skip_concurrent_edit", "memory changed mid-call"
            )
            return False
        mem = apply_chronicle(mem, parsed, batch, cfg)
        set_memory(mem)
        return True
    except Exception as e:
        try:
            storage.log_operation("chronicle_error", f"{type(e).__name__}: {e}"[:200])
        except Exception:
            pass
        return False


# ---------------------------------------------------------------- context


def retrieve_scenes(query, scenes, limit=2):
    """BM25 selection of scene summaries for the current turn."""
    query = str(query or "").strip()
    scenes = [s for s in (scenes or []) if isinstance(s, dict) and s.get("summary")]
    if not query or not scenes:
        return []
    terms = semantic.tokenize(query)
    if not terms:
        return []
    docs = [{"text": str(s.get("summary") or "")} for s in scenes]
    scores = semantic.bm25_scores(docs, terms)
    ranked = sorted(
        ((score, i) for i, score in enumerate(scores) if score > 0),
        key=lambda item: (-item[0], -item[1]),
    )
    out = []
    for score, idx in ranked[:limit]:
        out.append({"summary": scenes[idx]["summary"], "score": float(score)})
    return out


def retrieve_relevant(query, memory=None, cfg=None, limit=2):
    """Search older scenes and compacted chapters for relevant memories."""
    query = str(query or "").strip()
    if not query:
        return []
    mem = normalize_memory(memory) if memory is not None else get_memory()
    docs = []
    for kind, key in (("scene", "scenes"), ("chapter", "chapters")):
        for item in mem.get(key) or []:
            summary = str((item or {}).get("summary") or "").strip()
            if summary:
                docs.append({"summary": summary, "kind": kind})
    if not docs:
        return []
    # Semantic index (BM25 + optional embeddings) first; local BM25 fallback.
    try:
        found = semantic.retrieve_scene_chunks(query, memory=mem, cfg=cfg, limit=limit)
    except Exception:
        found = []
    if found:
        return [
            {
                "summary": str(f.get("text") or ""),
                "kind": str(f.get("kind") or "scene"),
                "score": float(f.get("score") or 0.0),
            }
            for f in found
            if f.get("text")
        ]
    scenes = [{"summary": d["summary"]} for d in docs]
    ranked = retrieve_scenes(query, scenes, limit=limit)
    kinds = {d["summary"]: d["kind"] for d in docs}
    return [
        {
            "summary": r["summary"],
            "kind": kinds.get(r["summary"], "scene"),
            "score": r["score"],
        }
        for r in ranked
    ]


def _context_labels(lang):
    if str(lang or "").lower().startswith("ru"):
        return {
            "scenes": "Память сцены (недавние события):",
            "relevant": "Из более ранней истории:",
            "chars": "Состояние персонажей:",
            "threads": "Открытые линии:",
            "owns": "Что персонаж знает:",
        }
    return {
        "scenes": "Scene memory (recent events):",
        "relevant": "From earlier in the story:",
        "chars": "Character state:",
        "threads": "Open threads:",
        "owns": "What the character knows:",
    }


def _state_line(name, state, include_knows):
    parts = []
    if state.get("location"):
        parts.append(state["location"])
    if state.get("mood"):
        parts.append(state["mood"])
    if state.get("goals"):
        parts.append("goals: " + "; ".join(state["goals"]))
    if state.get("relationships"):
        parts.append("relations: " + "; ".join(state["relationships"]))
    if include_knows and state.get("knows"):
        parts.append("knows: " + "; ".join(state["knows"]))
    return f"- {name}: " + " · ".join(parts) if name else ""


def public_context(lang="en", query="", exclude_character="", cfg=None):
    """Bounded public memory block for narrator/single-call prompts."""
    mem = get_memory()
    labels = _context_labels(lang)
    card_names = _story_cards()
    parts = []
    threads = mem.get("threads") or []
    if threads:
        parts.append(labels["threads"] + "\n" + "\n".join(f"- {t}" for t in threads))
    scene_state = scene.get_scene()
    present = scene_state.get("present") or []
    char_lines = []
    for cid in present:
        if cid == exclude_character:
            continue
        state = mem["characters"].get(cid)
        name = card_names.get(cid)
        if state and name:
            line = _state_line(name, state, include_knows=False)
            if line:
                char_lines.append(line)
    if char_lines:
        parts.append(labels["chars"] + "\n" + "\n".join(char_lines))
    recent = mem.get("scenes") or []
    older = recent[:-3] if len(recent) > 3 else []
    blocks = []
    recent_summaries = []
    if recent:
        recent_summaries = [str(s["summary"]) for s in recent[-3:]]
        blocks.append(
            labels["scenes"] + "\n" + "\n".join(f"- {s}" for s in recent_summaries)
        )
    older_mem = dict(mem)
    older_mem["scenes"] = older
    relevant = [
        r
        for r in retrieve_relevant(query, older_mem, cfg=cfg, limit=2)
        if r["summary"] not in recent_summaries
    ]
    if relevant:
        blocks.append(
            labels["relevant"] + "\n" + "\n".join(f"- {s['summary']}" for s in relevant)
        )
    if not blocks:
        chapters = mem.get("chapters") or []
        if chapters:
            blocks.append(
                labels["scenes"] + "\n- " + str(chapters[-1].get("summary") or "")
            )
    parts.extend(blocks)
    text = "\n\n".join(p for p in parts if p.strip())
    if len(text) > CONTEXT_MAX_CHARS:
        text = text[: CONTEXT_MAX_CHARS - 1].rstrip() + "…"
    return text


def actor_memory_text(cid, lang="en", query="", cfg=None):
    """Public memory + this character's own state (including what they know)."""
    mem = get_memory()
    labels = _context_labels(lang)
    card_names = _story_cards()
    parts = []
    pub = public_context(lang, query=query, exclude_character=cid, cfg=cfg)
    if pub:
        parts.append(pub)
    state = mem["characters"].get(cid)
    name = card_names.get(cid) or cid
    if state:
        line = _state_line(name, state, include_knows=True)
        if line:
            parts.append(labels["owns"] + "\n" + line)
    text = "\n\n".join(parts)
    if len(text) > ACTOR_MEMORY_MAX_CHARS:
        text = text[: ACTOR_MEMORY_MAX_CHARS - 1].rstrip() + "…"
    return text
