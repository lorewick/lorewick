"""Offline memory eval stand (Part 4).

Runs a deterministic long story scenario (default 280 messages, allowed
200–500) through the real chronicler, compaction, lorebook dedupe, memory
retrieval and actor prompt builders with a scripted model. It checks recall,
contradiction handling, secret isolation, witness-only state updates, context
budgets, latency and model-call counts, then returns a JSON-friendly report.

The real LLM is never called: `llm.chat` returns scripted chronicler JSON and
`llm.embedding_model` is disabled so semantic retrieval exercises BM25.
"""

import json
import time
from unittest import mock

from . import (
    actors,
    characters,
    chronicle,
    llm,
    lorebook,
    scene,
    semantic,
    storage,
)

DEFAULT_MESSAGES = 280
MIN_MESSAGES = 200
MAX_MESSAGES = 500


def _card(name, secret):
    return {
        "spec": "char_card_v2",
        "spec_version": "1.0",
        "data": {
            "name": name,
            "description": f"{name}: {secret}",
            "personality": f"{name} quietly watches the room.",
        },
    }


def _segments_message(msg_id, segments, index):
    pieces = []
    for seg in segments:
        pieces.append(
            actors.format_segment(
                {"kind": "speaker", "name": seg["name"], "text": seg["text"]}
            )
        )
    return {
        "id": msg_id,
        "role": "assistant",
        "content": "\n\n".join(pieces),
        "ts": 1700000000.0 + index,
        "segments": segments,
    }


def _build_history(messages, vika, kolya, vika_secret, kolya_secret):
    history = []
    for i in range(messages):
        msg_id = f"eval{i:04d}"
        if i % 2 == 0:
            content = f"Герой осматривает зал и делает шаг {i}."
            if i == 57:
                content = (
                    "В таверне действует ручное правило: не шуметь после полуночи."
                )
            history.append(
                {
                    "id": msg_id,
                    "role": "user",
                    "content": content,
                    "ts": 1700000000.0 + i,
                }
            )
            continue
        vid, kid = vika, kolya
        vname, kname = "Вика", "Коля"
        if i == 25:
            segs = [
                {
                    "kind": "speaker",
                    "speaker_id": vid,
                    "name": vname,
                    "text": "Я спрятала серебряный ключ под половицей в таверне.",
                },
                {
                    "kind": "speaker",
                    "speaker_id": kid,
                    "name": kname,
                    "text": "Я видел, куда ты его положила.",
                },
            ]
        elif i == 97:
            segs = [
                {
                    "kind": "speaker",
                    "speaker_id": vid,
                    "name": vname,
                    "text": "Я перенесла серебряный ключ в сундук в подвале.",
                },
                {
                    "kind": "speaker",
                    "speaker_id": kid,
                    "name": kname,
                    "text": "Я помог закрыть крышку.",
                },
            ]
        elif i == 145:
            segs = [
                {
                    "kind": "speaker",
                    "speaker_id": kid,
                    "name": kname,
                    "text": "Я до сих пор боюсь огня после пожара в порту.",
                },
                {
                    "kind": "speaker",
                    "speaker_id": vid,
                    "name": vname,
                    "text": "Я помню тот пожар.",
                },
            ]
        elif i == 201:
            segs = [
                {
                    "kind": "speaker",
                    "speaker_id": vid,
                    "name": vname,
                    "text": f"Я шепнула герою пароль от чёрного хода: {vika_secret}.",
                }
            ]
        else:
            speaker_id = vid if (i // 2) % 2 == 0 else kid
            speaker_name = vname if speaker_id == vid else kname
            segs = [
                {
                    "kind": "speaker",
                    "speaker_id": speaker_id,
                    "name": speaker_name,
                    "text": f"Реплика {i} о таверне, тенях и тишине.",
                }
            ]
        history.append(_segments_message(msg_id, segs, i))
    return history


class _ScriptedChronicler:
    def __init__(self, vika_id, kolya_id, lena_id, vika_secret, kolya_secret):
        self.vika_id = vika_id
        self.kolya_id = kolya_id
        self.lena_id = lena_id
        self.vika_secret = vika_secret
        self.kolya_secret = kolya_secret
        self.calls = 0
        self.other_calls = 0
        self.max_prompt_chars = 0
        self.durations_ms = []

    def __call__(self, msgs, cfg=None, **kw):
        started = time.perf_counter()
        text = "\n".join(str(m.get("content") or "") for m in msgs)
        lowered = text.lower()
        if "хронист" not in lowered and "chronicler" not in lowered:
            self.other_calls += 1
            return "ok"
        self.calls += 1
        prompt_chars = sum(len(str(m.get("content") or "")) for m in msgs)
        self.max_prompt_chars = max(self.max_prompt_chars, prompt_chars)
        fragment = str(msgs[-1].get("content") or "")
        facts: list[dict[str, object]] = []
        updates: list[dict[str, object]] = [
            # Never a witness in this scenario — must be filtered out.
            {"id": self.lena_id, "mood": "не должна попасть в память"}
        ]
        data: dict[str, object] = {
            "scene_summary": "",
            "facts": facts,
            "character_updates": updates,
            "open_threads": [],
        }
        if "сундук" in fragment:
            data["scene_summary"] = "Вика перенесла серебряный ключ в сундук в подвале."
            facts.append(
                {
                    "title": "Серебряный ключ",
                    "keys": ["ключ", "сундук"],
                    "content": "Вика перенесла серебряный ключ в сундук в подвале.",
                    "visibility": "public",
                }
            )
            updates.extend(
                [
                    {
                        "id": self.vika_id,
                        "location": "подвал",
                        "mood": "напряжена",
                        "goals": ["уберечь ключ"],
                    },
                    {"id": self.kolya_id, "location": "подвал"},
                ]
            )
        elif "серебряный ключ" in fragment:
            data["scene_summary"] = (
                "Вика спрятала серебряный ключ под половицей в таверне."
            )
            facts.append(
                {
                    "title": "Серебряный ключ",
                    "keys": ["ключ", "серебро"],
                    "content": (
                        "Вика спрятала серебряный ключ под половицей в таверне."
                    ),
                    "visibility": "public",
                }
            )
        if "пожар" in fragment:
            data["scene_summary"] = (
                "Коля признался, что боится огня после пожара в порту."
            )
            facts.append(
                {
                    "title": "Страх Коли",
                    "keys": ["огонь", "пожар"],
                    "content": "Коля боится огня после пожара в порту.",
                    "visibility": "public",
                }
            )
        if self.vika_secret in fragment:
            data["scene_summary"] = "Вика поделилась с героем тайной."
            updates.extend(
                [
                    {
                        "id": self.vika_id,
                        "mood": "доверяет",
                        "knows": [f"пароль чёрного хода — {self.vika_secret}"],
                    },
                    {
                        "id": self.kolya_id,
                        "knows": [f"тайна-коли-7: {self.kolya_secret}"],
                    },
                ]
            )
        if "ручное правило" in lowered:
            facts.append(
                {
                    "title": "Правила таверны",
                    "keys": ["правила"],
                    "content": "Автоправило не должно затереть ручное.",
                    "visibility": "public",
                }
            )
        if not data["scene_summary"]:
            data["scene_summary"] = (
                f"Сцена {self.calls}: герой и обитатели таверны обсуждают события."
            )
        if self.calls % 5 == 0:
            data["open_threads"] = [
                f"Незакрытая линия {self.calls}: найти ответ в таверне."
            ]
        self.durations_ms.append((time.perf_counter() - started) * 1000.0)
        return json.dumps(data, ensure_ascii=False)


def run_eval(messages=DEFAULT_MESSAGES, lang="ru"):
    """Run the long memory scenario; returns report dict (never raises on check fail)."""
    messages = int(messages)
    if not (MIN_MESSAGES <= messages <= MAX_MESSAGES):
        raise ValueError(f"messages must be between {MIN_MESSAGES} and {MAX_MESSAGES}")
    lang = "ru" if str(lang or "").lower().startswith("ru") else "en"
    prev_pid = storage.active_profile_id()
    prev_cfg = storage.config_store.get()
    created_cards = []
    pid = ""
    started = time.perf_counter()
    try:
        if storage.config_store.get().get("mock") is not None:
            storage.config_store.update(
                lambda d: d.update(
                    mock=False,
                    lang=lang,
                    story_lang=lang,
                    scene_director=True,
                    max_history_msgs=40,
                )
            )
        pid = storage.create_profile("Memory Eval", "roleplay")
        storage.activate_profile(pid)
        semantic.clear_index()
        vika_secret = "сова-полночь"
        kolya_secret = "боится темноты"
        vika = characters.create_card(_card("Вика", f"VIKA_CARD_SECRET {vika_secret}"))
        kolya = characters.create_card(
            _card("Коля", f"KOLYA_CARD_SECRET {kolya_secret}")
        )
        lena = characters.create_card(_card("Лена", "LENA_CARD_SECRET"))
        created_cards.extend([vika, kolya, lena])
        for cid in (vika, kolya, lena):
            characters.add_to_story(cid)
        scene.set_scene([vika, kolya], location="Таверна")
        lorebook.add_entry(
            "Правила таверны",
            ["правила", "таверна"],
            "Ручное правило: не шуметь после полуночи.",
            tags=[],
        )
        cfg = storage.config_store.get()
        scripted = _ScriptedChronicler(vika, kolya, lena, vika_secret, kolya_secret)
        history = _build_history(messages, vika, kolya, vika_secret, kolya_secret)
        with (
            mock.patch.object(llm, "chat", side_effect=scripted),
            mock.patch.object(llm, "embedding_model", return_value=""),
        ):
            store = storage.history_store
            if store is None:
                raise RuntimeError("no active history store")
            for end in range(
                chronicle.CHRONICLE_EVERY, messages + 1, chronicle.CHRONICLE_EVERY
            ):
                store.set(history[:end])
                chronicle.maybe_update(store, cfg)
            store.set(history)
        total_ms = (time.perf_counter() - started) * 1000.0
        mem = chronicle.get_memory()
        ctx = chronicle.public_context(lang, query="серебряный ключ", cfg=cfg)
        fire_ctx = chronicle.public_context(lang, query="пожар в порту", cfg=cfg)
        vika_mem = chronicle.actor_memory_text(vika, lang, query="тайна", cfg=cfg)
        kolya_mem = chronicle.actor_memory_text(kolya, lang, query="тайна", cfg=cfg)
        vika_prompt = actors.actor_messages(
            characters.get_card(vika)["card"]["data"],
            history[-10:],
            cfg,
            scene.get_scene(),
            scene.present_names([vika, kolya]),
            lang,
            hero_name="Герой",
            memory_text=vika_mem,
        )
        vika_prompt_text = "\n".join(str(m.get("content") or "") for m in vika_prompt)
        lore = lorebook.list_entries()
        key_entries = [
            e for e in lore if str(e.get("title") or "").lower() == "серебряный ключ"
        ]
        manual_entry = next(
            (e for e in lore if e.get("title") == "Правила таверны"), None
        )
        auto_entries = [e for e in lore if "auto" in (e.get("tags") or [])]
        expected_calls = messages // chronicle.CHRONICLE_EVERY
        checks = []

        def check(name, ok, detail=""):
            checks.append({"name": name, "ok": bool(ok), "detail": str(detail)[:300]})

        check(
            "call_count",
            scripted.calls == expected_calls
            and scripted.other_calls == 0
            and scripted.calls > 0,
            f"chronicler={scripted.calls} expected={expected_calls} "
            f"other={scripted.other_calls}",
        )
        check(
            "recall_key",
            "серебряный ключ" in ctx.lower(),
            f"public_context_chars={len(ctx)}",
        )
        check(
            "recall_fire",
            "пожар" in fire_ctx.lower() and "огн" in fire_ctx.lower(),
            f"fire_context_chars={len(fire_ctx)}",
        )
        check(
            "hierarchy_compacted",
            len(mem["scenes"]) <= chronicle.MAX_SCENES
            and len(mem["chapters"]) <= chronicle.MAX_CHAPTERS
            and len(mem["scenes"]) + len(mem["chapters"]) > 0,
            f"scenes={len(mem['scenes'])} chapters={len(mem['chapters'])}",
        )
        check(
            "contradiction_single_auto_fact",
            len(key_entries) == 1
            and "сундук" in str(key_entries[0].get("content") or "")
            and "auto" in (key_entries[0].get("tags") or []),
            f"entries={len(key_entries)}",
        )
        check(
            "manual_lore_preserved",
            manual_entry is not None
            and "Ручное правило" in str(manual_entry.get("content") or "")
            and "auto" not in (manual_entry.get("tags") or []),
            (manual_entry or {}).get("content", ""),
        )
        missing_sources = [
            str(e.get("title") or "").lower()
            for e in auto_entries
            if not mem.get("source_msg_ids", {}).get(str(e.get("title") or "").lower())
        ]
        check(
            "fact_sources",
            bool(auto_entries) and not missing_sources,
            f"auto={len(auto_entries)} missing={missing_sources}",
        )
        check(
            "witness_only_updates",
            lena not in mem["characters"] and vika in mem["characters"],
            f"characters={sorted(mem['characters'])}",
        )
        check(
            "secret_isolation",
            vika_secret not in ctx
            and kolya_secret not in ctx
            and "тайна-коли-7" not in ctx
            and "LENA_CARD_SECRET" not in ctx,
            "public context must not contain private knows/card secrets",
        )
        check(
            "actor_secret_isolation",
            vika_secret in vika_mem
            and "KOLYA_CARD_SECRET" not in vika_prompt_text
            and "тайна-коли-7" not in vika_mem
            and "тайна-коли-7" in kolya_mem
            and vika_secret not in kolya_mem,
            "vika sees own state only; kolya sees own state only",
        )
        max_prompt_limit = chronicle.MAX_TRANSCRIPT_CHARS + 3500
        check(
            "context_budgets",
            len(ctx) <= chronicle.CONTEXT_MAX_CHARS
            and len(vika_mem) <= chronicle.ACTOR_MEMORY_MAX_CHARS
            and scripted.max_prompt_chars <= max_prompt_limit,
            f"public={len(ctx)}/{chronicle.CONTEXT_MAX_CHARS} "
            f"actor={len(vika_mem)}/{chronicle.ACTOR_MEMORY_MAX_CHARS} "
            f"prompt={scripted.max_prompt_chars}/{max_prompt_limit}",
        )
        avg_ms = sum(scripted.durations_ms) / max(1, len(scripted.durations_ms))
        check(
            "latency",
            total_ms < 30000.0 and avg_ms < 1000.0,
            f"total={total_ms:.1f}ms avg_chronicler={avg_ms:.2f}ms",
        )
        return {
            "ok": all(c["ok"] for c in checks),
            "messages": messages,
            "lang": lang,
            "checks": checks,
            "metrics": {
                "chronicler_calls": scripted.calls,
                "expected_calls": expected_calls,
                "other_llm_calls": scripted.other_calls,
                "total_ms": round(total_ms, 2),
                "chronicler_avg_ms": round(avg_ms, 3),
                "max_prompt_chars": scripted.max_prompt_chars,
                "public_context_chars": len(ctx),
                "actor_context_chars": len(vika_mem),
                "scenes": len(mem["scenes"]),
                "chapters": len(mem["chapters"]),
                "auto_facts": len(auto_entries),
                "characters_tracked": len(mem["characters"]),
            },
        }
    finally:
        semantic.clear_index()
        storage.activate_profile(prev_pid) if prev_pid else None
        for cid in created_cards:
            try:
                characters.delete_card(cid)
            except (ValueError, OSError):
                pass
        if pid:
            try:
                storage.delete_profile(pid)
            except ValueError:
                pass
        storage.config_store.set(prev_cfg)
