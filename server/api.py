"""API router. JSON endpoints + one SSE streaming endpoint.

One generation pipeline serves every "produce a story reply" operation
(chat / regenerate / regenerate_at / rewrite) in two transports:
- emit=None      → plain JSON request/response (POST /api/chat, …);
- emit=event_fn  → server-sent events (POST /api/generate/stream), where the
  pipeline emits meta/delta/done/error frames.

History mutations are rollback-safe: if a generation fails (or the client
aborts), every truncated/popped/appended message is restored, so a failed
turn never leaves a trace — including streaming responses.

Errors: ApiError carries an HTTP status and an optional i18n key (the web UI
translates keyed errors into localized toasts); llm.LLMError maps to 503;
ValueError to 400. The HTTP layer (main.py) turns them into proper codes.
"""

import base64
import os
import re
import secrets
import socket
import threading
from contextlib import contextmanager

from . import (
    actors,
    attachments,
    backup,
    characters,
    chronicle,
    exporter,
    language_check,
    llm,
    lock,
    lorebook,
    memory,
    prompts,
    qr,
    reasoning,
    scanner,
    scene,
    semantic,
    stchat,
    storage,
    system_theme,
    wizard,
    worldinfo,
)
from .errors import ApiError  # re-exported: main.py and tests use api.ApiError
from .version import APP_VERSION

# Port the HTTP server actually listens on (main.py sets it at boot). Needed
# to build the QR URL shown in Settings → Local network.
SERVER_PORT = 8766


def lan_ip():
    """Best guess at this machine's LAN address — the one it would use to
    reach another host on the local network. No packet is sent: a UDP
    "connect" only selects the outgoing route, so this never touches the
    network. Falls back to loopback when there is no LAN route."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


PUBLIC_URL_ENV = "LOREWICK_PUBLIC_URL"


def public_url():
    """Optional external HTTPS base URL (validated, never raises)."""
    raw = os.environ.get(PUBLIC_URL_ENV, "").strip().rstrip("/")
    if not raw:
        return ""
    if not raw.startswith(("http://", "https://")):
        return ""
    if any(ch.isspace() for ch in raw) or "?" in raw or "#" in raw:
        return ""
    return raw


def lan_access_url(token=""):
    """URL a phone should open: public HTTPS URL when configured, else LAN."""
    base = public_url()
    token = str(token or "")
    if base:
        return f"{base}/?k={token}" if token else f"{base}/"
    url = f"http://{lan_ip()}:{SERVER_PORT}/"
    return f"{url}?k={token}" if token else url


def _ok(**kw):
    kw.setdefault("ok", True)
    return kw


# Sanity ranges for numeric config keys — clamp instead of trusting the
# client (a negative max_tokens or temperature=57 would go straight to the
# model API).
_NUM_RANGES = {
    "temperature": (0.0, 2.0),
    "top_p": (0.0, 1.0),
    "presence_penalty": (-2.0, 2.0),
    "frequency_penalty": (-2.0, 2.0),
    "max_tokens": (1, 32768),
    "max_history_msgs": (2, 500),
    "max_story_chars": (0, 200000),
}


def _truncate_to(n, store=None):
    store = store if store is not None else storage.history_store

    def _upd(d):
        if len(d) > n:
            del d[n:]

    store.update(_upd)


def _msg_ref(body):
    """Message reference from a request body: id wins over index."""
    ref = body.get("id") if body.get("id") else body.get("index")
    return ref


def _hist_index(body, store=None):
    """Valid message index in history, or raise ValueError (→ 400)."""
    history = (store if store is not None else storage.history_store).get()
    return storage.find_message_index(history, _msg_ref(body)), history


# ---------------------------------------------------------------- states


def _state(force_models=False):
    cfg = storage.config_store.get()
    # P2-01: cached by default (every mutation route answers with _state());
    # only an explicit state fetch — initial load, "check connection" —
    # pays for a fresh network round-trip
    models = llm.list_models(cfg, force=force_models)
    mode = storage.active_mode()
    # P1-12: the API key never leaves the server. The UI only needs to know
    # whether one is stored; every route that answers with config goes
    # through here, so this single strip covers all of them.
    cfg = {k: v for k, v in cfg.items() if k != "api_key"}
    cfg["api_key_set"] = bool(storage.config_store.get().get("api_key"))
    return _ok(
        config=cfg,
        app_version=APP_VERSION,
        provider_online=models is not None,
        models=models or [],
        profiles=storage.list_profiles(),
        active_profile=storage.active_profile_id(),
        mode=mode,
        history=storage.history_store.get(),
        recap=storage.get_recap(),
        lorebook=lorebook.list_entries(),
        characters=characters.list_story_cards(),
        player_character=characters.player_card_summary(),
        active_character=characters.active_id(),
        active_characters=characters.active_ids(),
        scene=scene.get_scene(),
        memory=chronicle.get_memory(),
        lock={"configured": lock.configured(), "locked": lock.is_locked()},
        autobackup=backup.autobackup_info(),
        wizard=wizard.state(),
        wizard_chat=wizard.chat_history(),
        steps=[
            {"key": s["key"], "title": s["title"], "question": s["question"]}
            for s in wizard.steps_for(mode)
        ],
    )


def _status():
    """Light payload for polling: connection health + sizes, no transcripts."""
    cfg = storage.config_store.get()
    models = llm.list_models(cfg)
    story_cards = characters.list_story_cards()
    player = (
        characters.player_card_summary()
        if storage.active_mode() == "roleplay"
        else None
    )
    return _ok(
        provider_online=models is not None,
        models=models or [],
        model=cfg.get("model") or None,
        reasoning=reasoning.describe(cfg),
        history_len=len(storage.history_store.get()),
        lorebook_len=len(lorebook.list_entries()),
        # The World view shows this story's NPC cards plus the chosen roleplay
        # player hero — never the whole global library from other stories.
        characters_len=len(story_cards) + (1 if player else 0),
        profiles=len(storage.list_profiles()),
        active_profile=storage.active_profile_id(),
        version=cfg.get("version", 2),
    )


# ---------------------------------------------------------------- config


def _save_config(body):
    # P1-05: build and validate a `patch` against a snapshot of the current
    # config, then apply it in ONE config_store.update() (under the store
    # lock). The old get()->mutate->set() pattern let a concurrent save —
    # two tabs, autosave plus a language switch — lose the other writer's
    # fields, because set() replaces the whole config.
    cur = storage.config_store.get()
    import re as _re

    patch: dict = {}
    for k in ("api_url", "model", "system_prompt", "api_key", "provider"):
        if k in body:
            patch[k] = str(body[k])
    if "tts_voice" in body:
        patch["tts_voice"] = str(body["tts_voice"] or "").strip()[:200]
    merged_url = str(patch.get("api_url", cur.get("api_url") or ""))
    if merged_url.strip() and not _re.match(
        r"^https?://\S+$", merged_url.strip(), _re.IGNORECASE
    ):
        raise ApiError(
            "api_url must start with http:// or https://", key="err.bad_api_url"
        )
    # an empty api_url is allowed: it means "not connected" (the Eject button
    # clears the connection); generation then fails loudly, mock mode covers it
    float_keys = ("temperature", "top_p", "presence_penalty", "frequency_penalty")
    int_keys = ("max_tokens", "max_history_msgs", "max_story_chars")
    for k in float_keys + int_keys:
        if k not in body:
            continue
        try:
            v = float(body[k]) if k in float_keys else int(body[k])
        except (TypeError, ValueError):
            continue  # invalid value — keep the previous one
        lo, hi = _NUM_RANGES.get(k, (float("-inf"), float("inf")))
        patch[k] = max(lo, min(hi, v))  # clamp out-of-range values
    if "mock" in body:
        patch["mock"] = bool(body["mock"])
    if "scene_director" in body:
        patch["scene_director"] = bool(body["scene_director"])
    if "auto_lang_check" in body:
        patch["auto_lang_check"] = bool(body["auto_lang_check"])
    if "director_freq" in body:
        v = str(body["director_freq"] or "").strip().lower()
        if v in ("off", "rare", "sometimes", "often"):
            patch["director_freq"] = v
    if "stream" in body:
        patch["stream"] = bool(body["stream"])
    if "lang" in body:
        patch["lang"] = storage.normalize_lang(body["lang"])
    # story language: "" (follow the interface language) or a supported locale.
    # An invalid value keeps the previous one (like the numbers above).
    if "story_lang" in body:
        patch["story_lang"] = storage.lang_code(body["story_lang"]) or ""
    # reasoning controls: thinking is the boolean switch of hybrid template
    # models, reasoning_effort the level of effort models. ""/null clears;
    # an invalid value keeps the previous one (like the numbers above).
    if "thinking" in body:
        v = body["thinking"]
        if v is None or isinstance(v, bool):
            patch["thinking"] = v
    if "reasoning_effort" in body:
        v = (str(body["reasoning_effort"] or "").strip().lower()) or None
        if v is None or v in reasoning.EFFORT_LEVELS:
            patch["reasoning_effort"] = v
    # local network access: enabling generates the access token (the QR in
    # Settings encodes it); an explicit regen rotates it, invalidating every
    # device that scanned the old QR
    prev_lan = bool(cur.get("lan"))
    if "lan" in body:
        patch["lan"] = bool(body["lan"])
        if patch["lan"] and not str(cur.get("lan_token") or ""):
            patch["lan_token"] = secrets.token_hex(16)
    if body.get("lan_token_regen"):
        patch["lan_token"] = secrets.token_hex(16)

    # atomic apply: merged under the store lock, so two concurrent saves can
    # never overwrite each other's fields
    storage.config_store.update(lambda cfg: cfg.update(patch))
    # a non-empty address is remembered for the local server scan (loopback
    # only — scanner.remember refuses anything else), so an "eject" never
    # loses a server the app has seen before
    _url = str(patch.get("api_url", cur.get("api_url")) or "").strip()
    if _url:
        scanner.remember(_url)
    storage.log_operation("config", str(list(body.keys())))
    res = _state()
    # when the LAN switch actually flipped, tell the browser the server is
    # about to rebind (main.py listens for the hint and rebuilds itself); the
    # client retries /api/state after a short pause
    if "lan" in body and bool(body["lan"]) != prev_lan:
        res["rebind"] = "0.0.0.0" if patch["lan"] else "127.0.0.1"
    return res


# Keys that are infrastructure, not user settings: resetting them would
# silently break LAN access (and its token) or the config schema itself.
# The interface lock password is security, not a setting — it has its own
# Remove button in Settings → Security and survives a reset.
_RESET_KEEP = ("version", "lan", "lan_token")


def _reset_settings():
    """Restore every user-facing setting to its built-in default. Stories,
    lorebooks, characters, remembered connections and the lock password are
    never touched."""
    old = storage.config_store.get()
    cfg = dict(storage.config_store.default)
    for k in _RESET_KEEP:
        cfg[k] = old.get(k, cfg.get(k))
    cfg["version"] = 2
    storage.config_store.set(cfg)
    storage.log_operation("settings_reset", "config restored to defaults")
    # the interface style belongs to the active story too
    storage.set_profile_palette(storage.active_profile_id(), "everyday")
    # NOTE: no _state() here — the route calls it AFTER releasing the
    # generation lock, because _state() makes a network request for the
    # model list and must never run while _GEN_LOCK is held (P1-06).


# ---------------------------------------------------------------- stop control

# every in-flight generation registers a CancelToken; POST /api/stop cancels
# all of them from any thread, so one press in any tab stops the model work
# everywhere (the SSE loops notice within one chunk).
_ACTIVE_TOKENS = []
_ACTIVE_LOCK = threading.Lock()


def _register_token(tok):
    with _ACTIVE_LOCK:
        _ACTIVE_TOKENS.append(tok)


def _unregister_token(tok):
    with _ACTIVE_LOCK:
        if tok in _ACTIVE_TOKENS:
            _ACTIVE_TOKENS.remove(tok)


def stop_generations():
    """Cancel every active generation. Returns how many were stopped."""
    with _ACTIVE_LOCK:
        toks = list(_ACTIVE_TOKENS)
    for t in toks:
        t.cancel()
    return len(toks)


# ---------------------------------------------------------------- generation queue

# One generation at a time, across every view, tab and wizard: a request that
# arrives while the model is working waits here, so rapid-fire messages can no
# longer interleave with — and truncate — the reply in flight. The set below is
# exactly the POST paths that do model work; everything else (config, stop,
# scans, history edits…) stays responsive while the model is busy.
_GEN_LOCK = threading.Lock()
_GEN_PATHS = frozenset(
    (
        "/api/chat",
        "/api/regenerate",
        "/api/regenerate_at",
        "/api/rewrite_message",
        "/api/scene/next",
        "/api/history/continue",
        "/api/history/check",
        "/api/lorebook/update_from_chat",
        "/api/lorebook/update_from_wizard",
        "/api/story/commit",
        "/api/wizard/finish",
        "/api/wizard/chat",
        "/api/wizard/character",
        "/api/wizard/edit",
        "/api/wizard/regenerate",
    )
)


@contextmanager
def _profiles_may_change():
    """Serialize profile mutations with model work.

    `activate_profile()` re-binds the global history/lorebook stores. If it
    ran halfway through a generation, the reply would be appended to the new
    profile's history (and the old one would keep an orphaned user message).
    API generation holds `_GEN_LOCK` for the whole turn, so a non-blocking
    acquire here turns a switch during generation into a clear 409 instead of
    a silent cross-profile write. When no model call is running, the lock is
    held only for the registry/store re-bind.
    """
    if not _GEN_LOCK.acquire(blocking=False):
        raise ApiError(
            "a generation is in progress — stop it before changing profiles",
            code=409,
            key="err.generation_busy",
        )
    try:
        yield
    finally:
        _GEN_LOCK.release()


@contextmanager
def _generation_idle():
    """Refuse data mutations while the model is generating (P1-06).

    History edit/delete/clear rewrite `history_store` in place: run during a
    turn they race the generation's rollback (a stop pressed after a manual
    edit would resurrect — or drop — the edited messages). Lorebook
    add/update/delete and a settings reset mutate the same profile state the
    turn is built from. A non-blocking acquire turns the race into a clear
    409; the routes stay responsive when nothing is generating."""
    if not _GEN_LOCK.acquire(blocking=False):
        raise ApiError(
            "a generation is in progress — stop it before changing the data",
            code=409,
            key="err.generation_busy",
        )
    try:
        yield
    finally:
        _GEN_LOCK.release()


# ---------------------------------------------------------------- generation pipeline

MAX_AUTO_CONTINUE = 2


def _merge_continuation(base, extra):
    base = str(base or "")
    extra = str(extra or "")
    if not base:
        return extra
    if not extra:
        return base
    if base[-1].isspace() or extra[0].isspace() or extra[0] in ".,!?;:)]}…":
        return base + extra
    return base + " " + extra


def _call_reply(msgs, cfg, emit, token):
    if emit:
        return llm.stream_chat(
            msgs,
            cfg,
            on_delta=lambda t: emit("delta", {"text": t}),
            cancel=token,
        )
    return llm.chat(msgs, cfg, cancel=token)


def _continuation_messages(msgs, reply, cfg):
    lang = storage.story_lang(cfg)
    cont = prompts.continue_prompt(lang)
    note = prompts.LANGUAGE_NOTE.get(lang)
    if note:
        cont += "\n\n" + note
    return list(msgs) + [
        {"role": "assistant", "content": str(reply or "")},
        {"role": "user", "content": cont},
    ]


def _language_whitelist():
    """Names/terms that may legitimately appear in a foreign script."""
    terms = []
    try:
        for card in characters.list_story_cards():
            if isinstance(card, dict):
                terms.append(card.get("name") or "")
    except Exception:
        pass
    try:
        for entry in lorebook.list_entries():
            if isinstance(entry, dict):
                terms.append(entry.get("title") or "")
                terms.extend(entry.get("keys") or [])
    except Exception:
        pass
    return language_check.normalize_whitelist(terms)


def _apply_language_hygiene(text, cfg, extra=None):
    """Clean unambiguous foreign-script insertions; keep the raw text for undo."""
    lang = storage.story_lang(cfg)
    res = language_check.clean_model_text(text, lang, _language_whitelist())
    fixed = len(res["removed"])
    if res["changed"]:
        if extra is not None:
            extra["lang_original"] = text
            extra["lang_fixes"] = res["removed"]
        return res["text"], fixed
    return text, 0


def _scene_actor_turn(
    history,
    plan,
    cfg,
    emit,
    token,
    narrator_msgs,
    continue_scene=False,
    memory_text="",
):
    """Part 2: call each selected actor separately, then narrate if silent.

    Returns {reply, finish_reason, segments, speaker_ids}. Actor replies are
    buffered and emitted as formatted segment deltas once a character actually
    speaks; SILENCE/PASS produces no segment. An optional director beat
    (config `director_freq`, random + cooldown) is generated first and added
    as its own `director` segment before or after the actor rows. If nobody
    spoke, the narrator/GM call streams the world's reaction instead (and the
    unused director beat is dropped to avoid duplicating narration).
    """
    lang = storage.story_lang(cfg)
    hero_name = characters.player_card_name()
    hero_data = characters.player_card_data()
    present_names = scene.present_names(plan.get("present") or [])
    query = ""
    for msg in reversed(history or []):
        if isinstance(msg, dict) and msg.get("role") == "user":
            query = str(msg.get("content") or "").strip()
            break
    segments = []
    any_length = False
    director_seg = None
    if actors.should_describe(history, cfg):
        try:
            d_msgs = actors.director_messages(
                history,
                cfg,
                plan.get("scene") or {},
                present_names,
                lang,
                hero_name=hero_name,
                memory_text=memory_text,
                hero_data=hero_data,
            )
            d_text = actors.clean_director_text(
                llm.chat(d_msgs, actors.director_cfg(cfg), cancel=token)
            )
            if d_text:
                director_seg = {"kind": "director", "text": d_text}
                storage.log_operation("scene_director", str(len(d_text)))
        except llm.Cancelled:
            raise
        except Exception as e:
            storage.log_operation(
                "scene_director_error", f"{type(e).__name__}: {e}"[:200]
            )

    def emit_all(segs):
        if not emit:
            return
        pieces = [actors.format_segment(seg) for seg in segs]
        pieces = [piece for piece in pieces if piece]
        for idx, piece in enumerate(pieces):
            emit("delta", {"text": ("\n\n" if idx else "") + piece})

    for cid, data in zip(
        plan.get("speaker_ids") or [], plan.get("cast") or [], strict=False
    ):
        if not isinstance(data, dict):
            continue
        actor_name = str(data.get("name") or "").strip() or "Character"
        if emit:
            emit("stage", {"stage": "speaker", "speaker_id": cid, "name": actor_name})
        actor_msgs = actors.actor_messages(
            data,
            history,
            cfg,
            plan.get("scene") or {},
            present_names,
            lang,
            hero_name=hero_name,
            continue_scene=continue_scene,
            memory_text=chronicle.actor_memory_text(cid, lang, query=query, cfg=cfg),
            hero_data=hero_data,
        )
        call_cfg = (
            actors.continuation_cfg(cfg) if continue_scene else actors.actor_cfg(cfg)
        )
        try:
            if emit:
                chunks = []
                raw = llm.stream_chat(
                    actor_msgs,
                    call_cfg,
                    on_delta=chunks.append,
                    cancel=token,
                )
            else:
                raw = llm.chat(actor_msgs, call_cfg, cancel=token)
        except llm.Cancelled as e:
            raw_part = str(e.partial or "")
            if raw_part.strip() and not actors.is_silence(raw_part):
                cleaned = actors.clean_actor_text(raw_part, data)
                if cleaned:
                    name = str(data.get("name") or "").strip() or "Character"
                    segments.append(
                        {
                            "kind": "speaker",
                            "speaker_id": cid,
                            "name": name,
                            "text": cleaned,
                        }
                    )
            emit_all(segments)
            pieces = [actors.format_segment(seg) for seg in segments]
            raise llm.Cancelled("\n\n".join(p for p in pieces if p)) from None
        finish = llm.last_finish_reason()
        if finish == "length":
            any_length = True
        if actors.is_silence(raw):
            continue
        cleaned = actors.clean_actor_text(raw, data)
        if not cleaned:
            continue
        name = str(data.get("name") or "").strip() or "Character"
        segments.append(
            {
                "kind": "speaker",
                "speaker_id": cid,
                "name": name,
                "text": cleaned,
            }
        )
        storage.log_operation("scene_actor", f"{cid} ({name})")

    if segments:
        final_segments = list(segments)
        if director_seg is not None:
            if actors.random.random() < 0.5:
                final_segments.insert(0, director_seg)
            else:
                final_segments.append(director_seg)
        final_pieces = [actors.format_segment(seg) for seg in final_segments]
        final_pieces = [piece for piece in final_pieces if piece]
        emit_all(final_segments)
        return {
            "reply": "\n\n".join(final_pieces),
            "finish_reason": "length" if any_length else "stop",
            "segments": final_segments,
            "speaker_ids": [
                seg["speaker_id"]
                for seg in final_segments
                if seg.get("kind") == "speaker"
            ],
        }

    # Nobody spoke (or no character was selected): let the narrator/GM run.
    if emit:
        emit("stage", {"stage": "narrator"})
    nmsgs = [dict(m) for m in (narrator_msgs or [])]
    note = actors.narrator_note(lang, continue_scene=continue_scene)
    if not attachments.append_to_last_user(nmsgs, "\n\n" + note):
        nmsgs.append({"role": "user", "content": note})
    narrator_cfg = actors.continuation_cfg(cfg) if continue_scene else cfg
    reply, finish_reason = _generate_reply(nmsgs, narrator_cfg, emit, token)
    text = str(reply or "")
    segments = [{"kind": "narration", "text": text.strip()}] if text.strip() else []
    storage.log_operation("scene_narrator", str(len(text)))
    return {
        "reply": text,
        "finish_reason": finish_reason,
        "segments": segments,
        "speaker_ids": [],
    }


def _generate_reply(msgs, cfg, emit, token):
    """Run the model; when finish_reason=length auto-continue a couple of times."""
    reply = _call_reply(msgs, cfg, emit, token)
    finish = llm.last_finish_reason()
    rounds = 0
    while (
        finish == "length" and str(reply or "").strip() and rounds < MAX_AUTO_CONTINUE
    ):
        rounds += 1
        try:
            more = _call_reply(
                _continuation_messages(msgs, reply, cfg), cfg, emit, token
            )
        except llm.Cancelled as e:
            raise llm.Cancelled(str(reply or "") + str(e.partial or "")) from None
        except Exception as e:
            storage.log_operation(
                "auto_continue_error", f"{type(e).__name__}: {e}"[:200]
            )
            break
        more_finish = llm.last_finish_reason()
        more = str(more or "")
        if not more.strip():
            break
        reply = _merge_continuation(reply, more)
        finish = more_finish
    return str(reply or ""), finish


def _append_continuation(store, target_id, more, finish_reason):
    def _upd(d):
        if not d or str(d[-1].get("id") or "") != str(target_id):
            raise ApiError("message to continue not found", 409)
        msg = d[-1]
        merged = _merge_continuation(msg.get("content", ""), more)
        msg["content"] = merged
        msg.pop("segments", None)
        msg.pop("speaker_ids", None)
        variants = msg.get("variants")
        if isinstance(variants, list) and variants:
            vi = msg.get("variant_index", 0)
            if isinstance(vi, bool) or not isinstance(vi, int):
                vi = 0
            vi = max(0, min(vi, len(variants) - 1))
            variants = list(variants)
            variants[vi] = merged
            msg["variants"] = variants
            msg["variant_index"] = vi
        if finish_reason == "length":
            msg["truncated"] = True
        else:
            msg.pop("truncated", None)

    store.update(_upd)
    hist = store.get()
    for msg in reversed(hist):
        if str(msg.get("id") or "") == str(target_id):
            return msg
    return hist[-1]


def _after_turn(store, cfg):
    """Post-turn best-effort memory updates (recap + chronicler)."""
    memory.maybe_update(store, cfg)
    chronicle.maybe_update(store, cfg)


def _generate(op, body, emit=None):
    """Unified generation. emit=None → JSON result dict; else SSE frames."""
    # Bind the profile context for the whole turn. A profile switch re-binds
    # storage.history_store; the reply must still land in the chat that asked
    # for it. API routes also refuse a switch while the generation queue is
    # busy (409, _profiles_may_change), but this snapshot is the second line
    # of defence — e.g. for direct callers and for a store re-bind that does
    # not go through the API.
    store = storage.history_store
    cfg = storage.config_store.get()
    mode = storage.active_mode()
    hero_id = characters.player_card_id() if mode == "roleplay" else ""
    hero_data = characters.player_card_data() if mode == "roleplay" else None
    director_plan = None
    if mode == "roleplay" and cfg.get("scene_director", True):
        text = str(body.get("message") or "")
        if op == "scene_next":
            try:
                plan_history = store.get()
            except Exception:
                plan_history = []
            # continuation picks a fresh speaker/order at random and avoids
            # whoever just spoke, so repeated taps do not repeat the same beat
            director_plan = scene.director_plan(
                "", history=plan_history, continuation=True
            )
        else:
            if not text:
                try:
                    recent = store.get()
                except Exception:
                    recent = []
                for msg in reversed(recent):
                    if msg.get("role") == "user":
                        text = str(msg.get("content") or "")
                        break
            director_plan = scene.director_plan(text)
        cast_ids = list(director_plan["speaker_ids"])
        cast = list(director_plan["cast"])
    else:
        cast_ids = characters.active_ids()
        cast = characters.active_datas()
    if hero_id:
        pairs = [
            (cid, data)
            for cid, data in zip(cast_ids, cast, strict=False)
            if cid != hero_id
        ]
        cast_ids = [cid for cid, _ in pairs]
        cast = [data for _, data in pairs]
    character = cast[0] if cast else None
    cast_meta = {}
    if cast_ids:
        cast_meta = {
            "character_id": cast_ids[0],
            "character_ids": list(cast_ids[: characters.MAX_ACTIVE_CARDS]),
        }
    rollback = None
    old_variants = None  # set when regenerating/rewriting the last reply
    continue_id = None  # set when appending to the last assistant reply

    if op == "chat":
        text = str(body.get("message", "")).strip()
        try:
            images = attachments.clean_images(body.get("images"))
        except attachments.AttachmentError as e:
            raise ApiError(str(e), 400, key=e.key) from e
        if not text and not images:
            raise ApiError("empty message", key="err.empty_message")
        before = store.get()
        user_extra = {"images": images} if images else {}
        if mode == "roleplay":
            user_extra["hero"] = characters.player_snapshot()
        storage.append_message("user", text, store=store, **user_extra)

        def rollback():
            store.set(list(before))

    elif op == "regenerate":
        history = store.get()
        if not history:
            raise ApiError("nothing to regenerate", key="err.nothing_to_regen")
        popped = history[-1] if history[-1].get("role") == "assistant" else None
        if popped is not None:
            old_variants = list(popped.get("variants") or [popped.get("content", "")])
            store.update(lambda d: d.pop())

            def rollback(d=popped):
                store.update(lambda dd: dd.append(d))

    elif op in ("regenerate_at", "rewrite"):
        idx, history = _hist_index(body, store)
        # validate BEFORE truncating: only a model reply can be regenerated or
        # rewritten, and at least one message must remain before it
        if idx < 1 or history[idx].get("role") != "assistant":
            raise ApiError("only a model reply can be regenerated or rewritten")
        if idx == len(history) - 1:
            target = history[idx]
            old_variants = list(target.get("variants") or [target.get("content", "")])
        deleted = history[idx:]  # kept so a failed generation can restore it

        def rollback(d=deleted):
            store.update(lambda dd: dd.extend(d))

        _truncate_to(idx, store)
        if op == "rewrite":
            instruction = str(body.get("instruction", "")).strip()
            original = history[idx].get("content", "")
            lang = storage.story_lang(cfg)
            rewrite_user = prompts.rewrite_prompt(instruction, original, lang, mode)
            # a few lines before the edit — for tone and coherence
            context = store.get()[-6:]
            body["_context"] = context
            body["_rewrite_user"] = rewrite_user

    elif op == "continue":
        history = store.get()
        if not history or history[-1].get("role") != "assistant":
            raise ApiError("nothing to continue", 400)
        target = history[-1]
        if body.get("id") and str(body.get("id")) != str(target.get("id") or ""):
            raise ApiError("only the last reply can be continued", 400)
        continue_id = str(target.get("id") or "")

    # P1-08: every failure after the turn's first mutation must leave no
    # trace. undo() restores the pre-turn snapshot exactly once — the
    # handlers below call it too, so a failure on a known path (LLMError,
    # stop, empty reply) never rolls back twice.
    rolled: list[bool] = []

    def undo():
        if rollback is not None and not rolled:
            rollback()
            rolled.append(True)

    try:
        history = store.get()
        if not history:
            undo()
            raise ApiError("history is empty")

        recap = storage.get_recap().get("text", "")
        relevant = []
        try:
            win = int(cfg.get("max_history_msgs", 40))
        except (TypeError, ValueError):
            win = 40
        query = ""
        for m in reversed(history):
            if m.get("role") == "user":
                query = str(m.get("content") or "").strip()
                break
        if not query and history:
            query = str(history[-1].get("content") or "").strip()
        if win > 0 and len(history) > win and query:
            try:
                found = semantic.retrieve(history, query, cfg)
                relevant = [
                    r["text"] for r in found if isinstance(r, dict) and r.get("text")
                ]
            except Exception as e:
                storage.log_operation(
                    "semantic_error", f"{type(e).__name__}: {e}"[:200]
                )
                relevant = []
        story_lang = storage.story_lang(cfg)
        try:
            memory_text = chronicle.public_context(story_lang, query=query, cfg=cfg)
        except Exception as e:
            storage.log_operation(
                "memory_context_error", f"{type(e).__name__}: {e}"[:200]
            )
            memory_text = ""
        sys_prompt = lorebook.build_context(
            history,
            cfg,
            mode=mode,
            character=character,
            recap=recap,
            relevant=relevant,
            cast=cast,
            player=hero_data if mode == "roleplay" else None,
            memory_text=memory_text,
            scene_state=scene.get_scene(),
        )
        window = storage.recent_messages(history, cfg.get("max_history_msgs", 40))
        msgs = [{"role": "system", "content": sys_prompt}] + [
            attachments.llm_message(m, story_lang, mode) for m in window
        ]
        if op == "rewrite":
            # the rewrite request replaces the tail: context + a rewrite instruction
            msgs = (
                [{"role": "system", "content": sys_prompt}]
                + [
                    attachments.llm_message(m, story_lang, mode)
                    for m in body["_context"]
                ]
                + [{"role": "user", "content": body["_rewrite_user"]}]
            )
        # the language note rides on the request only (the stored history stays
        # clean): small models anchor to the language of recent replies, so one
        # line at the point of generation keeps the story language firm
        note = prompts.LANGUAGE_NOTE.get(storage.story_lang(cfg))
        if op == "continue":
            cont = prompts.continue_prompt(storage.story_lang(cfg))
            if note:
                cont += "\n\n" + note
            msgs = msgs + [{"role": "user", "content": cont}]
        elif note:
            attachments.append_to_last_user(msgs, "\n\n" + note)

        use_actors = director_plan is not None and op in (
            "chat",
            "regenerate",
            "regenerate_at",
            "scene_next",
        )
        narrator_msgs = msgs
        if use_actors:
            # The narrator fallback must not carry the selected actor cards:
            # if they were silent, the GM describes the world/reacts instead
            # of speaking for them.
            narrator_sys = lorebook.build_context(
                history,
                cfg,
                mode=mode,
                character=None,
                recap=recap,
                relevant=relevant,
                cast=None,
                player=hero_data if mode == "roleplay" else None,
                memory_text=memory_text,
                scene_state=scene.get_scene(),
            )
            narrator_msgs = [{"role": "system", "content": narrator_sys}] + [
                attachments.llm_message(m, story_lang, mode) for m in window
            ]
            if note:
                attachments.append_to_last_user(narrator_msgs, "\n\n" + note)

        if emit:
            meta = {"op": op, "context_chars": len(sys_prompt)}
            if director_plan is not None:
                meta["scene"] = {
                    "speaker_ids": list(director_plan["speaker_ids"]),
                    "present": list(director_plan["present"]),
                }
            emit("meta", meta)
        # one request = one token: reuse the ambient one installed by handle()
        # (JSON paths), create our own only for the SSE path, which runs outside
        # handle() — so POST /api/stop reports the true number of live jobs
        ambient = llm.get_cancel_token()
        token = ambient if ambient is not None else llm.CancelToken()
        if ambient is None:
            _register_token(token)
        try:
            finish_reason = ""
            scene_result = None
            try:
                if use_actors:
                    scene_result = _scene_actor_turn(
                        history,
                        director_plan,
                        cfg,
                        emit,
                        token,
                        narrator_msgs,
                        continue_scene=(op == "scene_next"),
                        memory_text=memory_text,
                    )
                    reply = scene_result["reply"]
                    finish_reason = scene_result["finish_reason"]
                else:
                    reply, finish_reason = _generate_reply(msgs, cfg, emit, token)
            except llm.Cancelled as e:
                # User pressed stop. Keep what the model already said (it
                # belongs to the story). For regenerate/rewrite restore the
                # previous history when no text arrived; for a normal chat the
                # user's message is committed once sent and must stay in the
                # transcript (ChatGPT/OpenCode/SillyTavern behavior) — never
                # undo it, or an immediate edit/resend races the old rollback
                # and the message disappears.
                partial = str(e.partial or "")
                if partial.strip():
                    if op == "continue":
                        target_msg = _append_continuation(
                            store, continue_id, partial, ""
                        )
                        storage.log_operation(
                            "generate_continue_stopped", str(continue_id)
                        )
                        if emit:
                            emit(
                                "stopped",
                                {
                                    "op": op,
                                    "id": target_msg["id"],
                                    "text": partial,
                                },
                            )
                            return None
                        return {
                            "reply": partial,
                            "id": target_msg["id"],
                            "stopped": True,
                        }
                    stopped_extra: dict[str, object] = (
                        {
                            "variants": old_variants + [partial],
                            "variant_index": len(old_variants),
                        }
                        if old_variants is not None
                        else {}
                    )
                    stopped_extra.update(cast_meta)
                    partial, _stopped_fixed = _apply_language_hygiene(
                        partial, cfg, stopped_extra
                    )
                    if old_variants is not None:
                        stopped_extra["variants"] = old_variants + [partial]
                        stopped_extra["variant_index"] = len(old_variants)
                    msg = storage.append_message(
                        "assistant", partial, store=store, **stopped_extra
                    )
                    storage.log_operation(f"generate_{op}_stopped", str(msg["id"]))
                    if emit:
                        emit("stopped", {"op": op, "id": msg["id"], "text": partial})
                        return None
                    return {"reply": partial, "id": msg["id"], "stopped": True}
                if op == "chat":
                    storage.log_operation("generate_chat_stopped_empty", "")
                    if emit:
                        emit(
                            "stopped",
                            {
                                "op": op,
                                "id": None,
                                "text": "",
                                "user_kept": True,
                            },
                        )
                        return None
                    return {
                        "reply": "",
                        "id": None,
                        "stopped": True,
                        "user_kept": True,
                    }
                undo()
                if emit:
                    emit("stopped", {"op": op, "id": None, "text": ""})
                    return None
                return {"reply": "", "id": None, "stopped": True}
        except llm.LLMError as e:
            undo()
            if emit:
                emit(
                    "error",
                    {
                        "error": f"Model unavailable: {e}",
                        "error_key": "err.model_unreachable",
                    },
                )
                return None
            raise
        finally:
            if ambient is None:
                _unregister_token(token)
        if not str(reply or "").strip():
            undo()
            if emit:
                emit(
                    "error",
                    {
                        "error": "the model returned an empty reply",
                        "error_key": "err.empty_reply",
                    },
                )
                return None
            raise ApiError("the model returned an empty reply", key="err.empty_reply")

        if op == "continue":
            target_msg = _append_continuation(store, continue_id, reply, finish_reason)
            storage.log_operation("generate_continue", str(target_msg["id"]))
            full_text = str(target_msg.get("content") or "")
            if emit:
                emit(
                    "done",
                    {
                        "id": target_msg["id"],
                        "text": full_text,
                        "continuation": reply,
                        "op": op,
                        "context_chars": len(sys_prompt),
                        "truncated": bool(target_msg.get("truncated")),
                    },
                )
                _after_turn(store, cfg)
                return None
            result = {
                "reply": reply,
                "content": full_text,
                "id": target_msg["id"],
                "context_chars": len(sys_prompt),
                "truncated": bool(target_msg.get("truncated")),
            }
            _after_turn(store, cfg)
            return result

        if use_actors and scene_result:
            actual_ids = list(scene_result.get("speaker_ids") or [])
            cast_meta = (
                {"character_id": actual_ids[0], "character_ids": actual_ids}
                if actual_ids
                else {}
            )
        extra: dict[str, object] = (
            {"edited": True, "robot": True, **_editor_meta("model")}
            if op == "rewrite"
            else {}
        )
        if use_actors and scene_result:
            extra["segments"] = list(scene_result.get("segments") or [])
            extra["speaker_ids"] = list(scene_result.get("speaker_ids") or [])
        extra.update(cast_meta)
        if finish_reason == "length":
            extra["truncated"] = True
        language_fixed = 0
        if op in ("chat", "regenerate", "regenerate_at", "rewrite", "scene_next"):
            reply, language_fixed = _apply_language_hygiene(reply, cfg, extra)
        if language_fixed and use_actors and scene_result:
            lang = storage.story_lang(cfg)
            whitelist = _language_whitelist()
            cleaned_segments = []
            for seg in scene_result.get("segments") or []:
                if seg.get("kind") == "speaker":
                    res = language_check.clean_model_text(
                        str(seg.get("text") or ""), lang, whitelist
                    )
                    cleaned_segments.append({**seg, "text": res["text"]})
                else:
                    cleaned_segments.append({**seg, "text": reply})
            scene_result["segments"] = cleaned_segments
            if any(s.get("kind") == "speaker" for s in cleaned_segments):
                reply = actors.format_segments(cleaned_segments)
        auto_fixed = False
        if op in ("chat", "regenerate", "regenerate_at", "rewrite", "scene_next"):
            pre_auto = reply
            auto_reply, auto_segments, auto_changed = _auto_language_check(
                reply,
                cfg,
                scene_result.get("segments") if use_actors and scene_result else None,
            )
            if auto_changed:
                auto_fixed = True
                if not extra.get("lang_original"):
                    extra["lang_original"] = pre_auto
                reply = auto_reply
                if use_actors and scene_result is not None:
                    scene_result["segments"] = list(auto_segments or [])
                    extra["segments"] = list(auto_segments or [])
                extra["lang_checked"] = True
        if old_variants is not None:
            extra["variants"] = old_variants + [reply]
            extra["variant_index"] = len(old_variants)
        msg = storage.append_message("assistant", reply, store=store, **extra)
        storage.log_operation(f"generate_{op}", str(msg["id"]))
        done_extra = {"truncated": True} if finish_reason == "length" else {}
        if language_fixed:
            done_extra["language_fixed"] = language_fixed
        if auto_fixed:
            done_extra["language_auto_fixed"] = True
        if use_actors and scene_result:
            done_extra["segments"] = list(scene_result.get("segments") or [])
            done_extra["speaker_ids"] = list(scene_result.get("speaker_ids") or [])
        if emit:
            emit(
                "done",
                {
                    "id": msg["id"],
                    "text": reply,
                    "op": op,
                    "context_chars": len(sys_prompt),
                    **done_extra,
                },
            )
            _after_turn(store, cfg)
            return None
        result = {
            "reply": reply,
            "id": msg["id"],
            "context_chars": len(sys_prompt),
            **done_extra,
        }
        _after_turn(store, cfg)
        return result
    except Exception as e:
        # P1-08 regression guard: an unexpected error (e.g. a KeyError in
        # the lorebook) used to orphan the user message. Restore, log and
        # re-raise — main.py maps it to a 500 as usual.
        undo()
        storage.log_operation("generate_error", f"{op}: {type(e).__name__}: {e}")
        raise


def handle_stream(method, path, body, emit):
    """SSE endpoint dispatcher. Returns True when the path was handled."""
    if method != "POST" or path.rstrip("/") != "/api/generate/stream":
        return False
    # This dispatcher is called straight from main.do_POST and bypasses
    # _route, so the interface-lock gate must be repeated here: while locked,
    # generation is closed exactly like every other /api/* endpoint — without
    # this check a single streaming request would bypass the privacy screen
    # (read history via generation and mutate it).
    if lock.is_locked():
        emit("error", {"error": "interface is locked", "error_key": "err.locked"})
        return True
    op = str(body.get("op", "chat"))
    if op not in (
        "chat",
        "regenerate",
        "regenerate_at",
        "rewrite",
        "continue",
        "scene_next",
    ):
        emit("error", {"error": f"unknown op: {op}"})
        return True
    try:
        # the lock is held for the whole stream (this function runs to
        # completion inside the SSE thread), so a queued JSON generation —
        # another tab's chat, a wizard reply — cannot interleave with it
        with _GEN_LOCK:
            _generate(op, body, emit=emit)
    except ApiError as e:
        err = {"error": str(e)}
        if e.key:
            err["error_key"] = e.key
        emit("error", err)
    except llm.LLMError as e:
        emit(
            "error",
            {"error": f"Model unavailable: {e}", "error_key": "err.model_unreachable"},
        )
    except Exception as e:
        storage.log_operation("stream_err", f"{type(e).__name__}: {e}")
        emit("error", {"error": f"{type(e).__name__}: {e}"})
    return True


# ---------------------------------------------------------------- history


def _outside_window(idx, history):
    """True when message `idx` lies before the model window."""
    window = int(storage.config_store.get().get("max_history_msgs", 40))
    if window <= 0:
        return True
    return idx < len(history) - window


def _editor_meta(kind, msg=None):
    """Who changed a message last: user (with the message's hero name) or model."""
    if kind == "user":
        hero_name = ""
        if isinstance(msg, dict):
            hero = characters.hero_of_message(msg)
            if hero is not None:
                hero_name = hero["name"]
        if not hero_name and storage.active_mode() == "roleplay":
            # legacy user message without a snapshot, or an assistant edit
            hero_name = characters.player_card_name()
        return {"edited_by": "user", "edited_name": hero_name}
    return {"edited_by": "model", "edited_name": ""}


def _history_edit(body):
    """Manual message edit: replace it and drop everything after."""
    idx, history = _hist_index(body)
    text = str(body.get("text", ""))
    forget_recap = _outside_window(idx, history)

    def _upd(d):
        if 0 <= idx < len(d):
            msg = d[idx]
            msg["content"] = text
            variants = msg.get("variants")
            if isinstance(variants, list) and variants:
                vi = msg.get("variant_index", 0)
                if not isinstance(vi, int) or isinstance(vi, bool):
                    vi = 0
                vi = max(0, min(vi, len(variants) - 1))
                variants = list(variants)
                variants[vi] = text
                msg["variants"] = variants
                msg["variant_index"] = vi
            msg["edited"] = True
            msg.update(_editor_meta("user", msg))
            msg.pop("robot", None)
            msg.pop("truncated", None)
            msg.pop("segments", None)
            msg.pop("speaker_ids", None)
            del d[idx + 1 :]

    storage.history_store.update(_upd)
    if forget_recap:
        storage.clear_recap()
    storage.log_operation("history_edit", str(idx))
    return _ok(history=storage.history_store.get(), recap=storage.get_recap())


def _clean_check_output(raw):
    """Model reply -> plain corrected text (strip a surrounding code fence)."""
    text = str(raw or "").strip()
    m = re.match(r"^```[A-Za-z0-9_-]*\s*\n(.*?)\n```\s*$", text, re.DOTALL)
    if m:
        text = m.group(1).strip()
    return text


def _correction_looks_unreliable(original, corrected):
    """Refuse a correction that clearly rewrote/truncated the whole message."""
    o = str(original or "").strip()
    c = str(corrected or "").strip()
    if not c:
        return True
    return bool(len(o) >= 40 and (len(c) < len(o) * 0.4 or len(c) > len(o) * 3 + 400))


def _proofread_text(original, cfg):
    """Run the proofreader model on one piece of text; returns corrected text."""
    lang = storage.story_lang(cfg)
    call_cfg = dict(cfg)
    try:
        call_cfg["temperature"] = min(float(call_cfg.get("temperature", 0.9)), 0.2)
    except (TypeError, ValueError):
        call_cfg["temperature"] = 0.2
    try:
        mt = int(call_cfg.get("max_tokens", 1024))
    except (TypeError, ValueError):
        mt = 1024
    call_cfg["max_tokens"] = max(1024, min(mt, 8192))
    messages = [
        {"role": "system", "content": prompts.check_prompt(lang)},
        {"role": "user", "content": original},
    ]
    raw = llm.chat(messages, call_cfg)
    corrected = _clean_check_output(raw)
    if not corrected:
        raise ApiError("the model returned an empty reply", key="err.empty_reply")
    if _correction_looks_unreliable(original, corrected):
        raise ApiError(
            "the model returned an unusable correction",
            code=502,
            key="err.check_failed",
        )
    return corrected


def _auto_language_check(reply, cfg, segments=None):
    """Auto mode: proofread a fresh reply (or each actor segment) in place.

    Never raises — a failed or slow proofreading call must leave the reply
    untouched and must not break the generation that already succeeded.
    Returns (reply, segments, changed).
    """
    if not cfg.get("auto_lang_check") or cfg.get("mock"):
        return reply, segments, False
    if not str(reply or "").strip():
        return reply, segments, False
    if isinstance(segments, list) and segments:
        changed = False
        new_segments = []
        for seg in segments:
            if not isinstance(seg, dict):
                new_segments.append(seg)
                continue
            text = str(seg.get("text") or "")
            if not text.strip():
                new_segments.append(seg)
                continue
            try:
                corrected = _proofread_text(text, cfg)
            except Exception as e:
                storage.log_operation(
                    "auto_check_error", f"{type(e).__name__}: {e}"[:200]
                )
                new_segments.append(seg)
                continue
            if corrected.strip() != text.strip():
                changed = True
                new_segments.append({**seg, "text": corrected})
            else:
                new_segments.append(seg)
        if not changed:
            return reply, segments, False
        return actors.format_segments(new_segments), new_segments, True
    try:
        corrected = _proofread_text(reply, cfg)
    except Exception as e:
        storage.log_operation("auto_check_error", f"{type(e).__name__}: {e}"[:200])
        return reply, segments, False
    if corrected.strip() == str(reply).strip():
        return reply, segments, False
    return corrected, segments, True


def _history_check(body):
    """Manual spelling/language check of one message via the configured model.

    Waits for the model (the button shows a checking state), changes only the
    target message in place (never truncates the tail), and stores the raw
    text in `lang_original` so the correction can be undone.
    """
    idx, history = _hist_index(body)
    msg = history[idx]
    original = str(msg.get("content") or "")
    if not original.strip():
        raise ApiError("message is empty", key="err.empty_message")
    cfg = storage.config_store.get()
    corrected = _proofread_text(original, cfg)
    changed = corrected.strip() != original.strip()
    if changed:

        def _upd(d):
            if not (0 <= idx < len(d)):
                return
            m = d[idx]
            # Undo restores the text the user saw immediately before this
            # check (if auto-clean had already run, that's the cleaned text).
            m["lang_original"] = original
            m["content"] = corrected
            m.pop("segments", None)
            m.pop("speaker_ids", None)
            variants = m.get("variants")
            if isinstance(variants, list) and variants:
                vi = m.get("variant_index", 0)
                if not isinstance(vi, int) or isinstance(vi, bool):
                    vi = 0
                vi = max(0, min(vi, len(variants) - 1))
                variants = list(variants)
                variants[vi] = corrected
                m["variants"] = variants
                m["variant_index"] = vi
            m["lang_checked"] = True
            if m.get("edited"):
                m.update(_editor_meta("model"))

        storage.history_store.update(_upd)
        storage.log_operation("history_check_language", f"{body.get('id', idx)}: fixed")
    else:
        storage.log_operation("history_check_language", f"{body.get('id', idx)}: clean")
    return _ok(
        changed=changed,
        id=msg.get("id") or "",
        content=corrected,
        history=storage.history_store.get(),
    )


def _history_undo_language(body):
    """Restore the text saved before a spelling/language correction."""
    idx, history = _hist_index(body)
    msg = history[idx]
    original = msg.get("lang_original")
    if not isinstance(original, str):
        raise ApiError("nothing to undo", 400)

    def _upd(d):
        if not (0 <= idx < len(d)):
            return
        m = d[idx]
        m["content"] = original
        m.pop("segments", None)
        m.pop("speaker_ids", None)
        variants = m.get("variants")
        if isinstance(variants, list) and variants:
            vi = m.get("variant_index", 0)
            if not isinstance(vi, int) or isinstance(vi, bool):
                vi = 0
            vi = max(0, min(vi, len(variants) - 1))
            variants = list(variants)
            variants[vi] = original
            m["variants"] = variants
            m["variant_index"] = vi
        for key in ("lang_original", "lang_fixes", "lang_checked"):
            m.pop(key, None)

    storage.history_store.update(_upd)
    storage.log_operation("history_undo_language", str(body.get("id", idx)))
    return _ok(history=storage.history_store.get(), content=original)


def _history_delete(body):
    """Delete one message (only it; later messages are untouched)."""
    idx, history = _hist_index(body)
    forget_recap = _outside_window(idx, history)

    def _upd(d):
        if 0 <= idx < len(d):
            del d[idx]

    storage.history_store.update(_upd)
    if forget_recap:
        storage.clear_recap()
    storage.log_operation("history_delete", str(idx))
    return _ok(history=storage.history_store.get(), recap=storage.get_recap())


def _history_variant(body):
    """Switch the selected answer variant of an assistant message."""
    ref = body.get("id")
    if not isinstance(ref, str) or not ref:
        raise ValueError("message not found")
    store = storage.history_store
    history = store.get()
    idx = storage.find_message_index(history, ref)
    msg = history[idx]
    if msg.get("role") != "assistant":
        raise ApiError("only a model reply can switch variants", 400)
    variants = msg.get("variants")
    if not isinstance(variants, list) or not variants:
        variants = [str(msg.get("content") or "")]
    index = body.get("index")
    if isinstance(index, bool) or not isinstance(index, int):
        raise ApiError("variant index must be an integer", 400)
    if not (0 <= index < len(variants)):
        raise ApiError("variant index out of range", 400)

    def _upd(d):
        if 0 <= idx < len(d):
            d[idx]["variant_index"] = index
            d[idx]["content"] = variants[index]

    store.update(_upd)
    storage.log_operation("history_variant", f"{ref}: {index}/{len(variants)}")
    return _ok(history=store.get())


def _edit_last(body):
    """Replace the last model reply with the user-edited one."""
    text = str(body.get("text", ""))

    def _upd(d):
        if d and d[-1].get("role") == "assistant":
            d[-1]["content"] = text
            d[-1]["edited"] = True
            d[-1].update(_editor_meta("user"))
            d[-1].pop("robot", None)
            d[-1].pop("segments", None)
            d[-1].pop("speaker_ids", None)

    storage.history_store.update(_upd)
    storage.log_operation("edit_last", text[:80])
    return _ok(history=storage.history_store.get())


def _clear_history():
    storage.history_store.set([])
    storage.clear_recap()
    chronicle.clear_memory()
    semantic.clear_index()
    storage.log_operation("history_clear", "")
    # SillyTavern rule: a fresh chat with an active character opens with the
    # card's first message (first_mes), when there is one. In director mode
    # use the first present scene character when the old active cast is empty.
    cfg = storage.config_store.get()
    mode = storage.active_mode()
    if mode == "roleplay" and cfg.get("scene_director", True):
        ids = scene.get_scene()["present"][:1]
        data = None
        if ids:
            try:
                data = characters.get_card(ids[0])["card"].get("data")
            except (ValueError, OSError):
                data = None
    else:
        data = characters.active_data()
        ids = characters.active_ids()
    first = str((data or {}).get("first_mes") or "").strip()
    if first:
        extra = {"character_id": ids[0], "character_ids": list(ids)} if ids else {}
        storage.append_message("assistant", first, **extra)
    return _ok(history=storage.history_store.get())


# ---------------------------------------------------------------- lorebook


def _lorebook_add(body):
    e = lorebook.add_entry(
        str(body.get("title", "")),
        body.get("keys", []) or [],
        str(body.get("content", "")),
        bool(body.get("constant", False)),
        body.get("tags") or [],
    )
    return _ok(entry=e, lorebook=lorebook.list_entries())


def _lorebook_update(body):
    fields = {k: v for k, v in body.items() if k in ("title", "content", "constant")}
    if "keys" in body:
        fields["keys"] = body["keys"] or []
    e = lorebook.update_entry(str(body.get("id", "")), fields)
    if not e:
        raise ApiError("entry not found", 404)
    return _ok(entry=e, lorebook=lorebook.list_entries())


def _lorebook_delete(body):
    lorebook.delete_entry(str(body.get("id", "")))
    return _ok(lorebook=lorebook.list_entries())


def _update_lorebook_from_chat():
    """The "update lorebook" button in chat: the model extracts new facts."""
    history = storage.history_store.get()
    if not history:
        raise ApiError("chat history is empty — nothing to update")
    transcript = "\n".join(
        ("User: " if m["role"] == "user" else "Narrator: ") + m["content"]
        for m in history[-30:]
    )
    known = ", ".join(e.get("title", "") for e in lorebook.list_entries())[:400]
    facts = llm.extract_entries(transcript, known=known)
    res = lorebook.upsert_entries(facts, tags=["chat"])
    storage.log_operation("lorebook_update_from_chat", f"{len(res)} entries")
    added = [r["title"] for r in res if r["action"] == "added"]
    updated = [r["title"] for r in res if r["action"] == "updated"]
    return _ok(added=added, updated=updated, lorebook=lorebook.list_entries())


def _update_lorebook_from_wizard():
    """Manual lorebook update from the whole wizard dialogue."""
    msgs = wizard.chat_history()
    if not msgs:
        raise ApiError("wizard dialogue is empty")
    known = ", ".join(e.get("title", "") for e in lorebook.list_entries())[:400]
    facts = llm.extract_entries(_wizard_transcript(msgs), known=known)
    res = lorebook.upsert_entries(facts, tags=["wizard"])
    added = [r["title"] for r in res if r["action"] == "added"]
    updated = [r["title"] for r in res if r["action"] == "updated"]
    return _ok(added=added, updated=updated, lorebook=lorebook.list_entries())


def _wizard_transcript(msgs):
    return "\n".join(
        ("User: " if m["role"] == "user" else "Wizard: ") + m["content"] for m in msgs
    )


def _commit_story(body):
    """Write the current history into the lorebook as a chapter.
    mode=auto — summarize via the model; mode=manual — take the text as is."""
    history = storage.history_store.get()
    if not history:
        raise ApiError("history is empty — nothing to commit")
    mode = body.get("mode", "auto")
    if mode == "manual":
        content = str(body.get("text", "")).strip()
        if not content:
            raise ApiError("empty text")
    else:
        transcript = "\n".join(
            ("User: " if m["role"] == "user" else "Assistant: ") + m["content"]
            for m in history
        )
        content = llm.summarize(transcript).strip()
        if not content:
            raise ApiError("the model returned no summary (check mock/connection)")
    title = (
        str(body.get("title", "")).strip()
        or f"Chapter {len([e for e in lorebook.list_entries() if 'story' in e.get('tags', [])]) + 1}"
    )
    entry = lorebook.add_story_entry(title, content, body.get("keys") or ["story"])
    clear_after = bool(body.get("clear_after", False))
    if clear_after:
        storage.history_store.set([])
        storage.clear_recap()
        chronicle.clear_memory()
        semantic.clear_index()
    storage.log_operation("commit_story", f"{title} ({len(content)} chars)")
    return _ok(
        entry=entry,
        cleared=clear_after,
        history=storage.history_store.get(),
        lorebook=lorebook.list_entries(),
    )


# ---------------------------------------------------------------- LAN QR


def _lan_qr():
    """QR payload for Settings → Local network: the token-bearing URL a phone
    scans (http://<lan-ip>:<port>/?k=<token>) plus its SVG rendering. The
    encoder is pure stdlib (server/qr.py); the SVG is regenerated per call so
    a rotated token always shows a fresh code."""
    cfg = storage.config_store.get()
    if not cfg.get("lan"):
        raise ApiError("LAN access is disabled", 400)
    token = str(cfg.get("lan_token") or "")
    if not token:
        raise ApiError("LAN token is missing — toggle LAN off and on again", 400)
    url = lan_access_url(token)
    return _ok(url=url, svg=qr.svg(url))


# ---------------------------------------------------------------- routes


def handle(method, path, body):
    """body: dict (for POST). Returns dict — the JSON response payload.
    Raises ApiError / LLMError / ValueError — main.py maps them to status."""
    if method == "POST" and path.rstrip("/") in _GEN_PATHS:
        # serialized: waits for the in-flight generation instead of racing it.
        # A cancel token rides the whole request too: POST /api/stop then
        # interrupts any completion inside — the wizard question, the fact
        # extractor, the story commit — not only the streaming chat, and the
        # lock is released at once instead of after a full timeout + retries.
        with _GEN_LOCK:
            token = llm.CancelToken()
            _register_token(token)
            llm.set_cancel_token(token)
            try:
                return _route(method, path, body)
            except llm.Cancelled:
                # a stop pressed while this request was queued or running:
                # the UI gets a clean "stopped" instead of a 500
                return _ok(stopped=True)
            finally:
                _unregister_token(token)
                llm.clear_cancel_token()
    return _route(method, path, body)


def _route(method, path, body):
    """Dispatch one API call. P2-09: the routes live in per-group handler
    functions below — the URLs are unchanged, each group answers its own
    paths and returns None when the path is none of its business."""
    path = path.rstrip("/") or "/"

    # Interface lock: while locked, everything except the lock screen's own
    # two endpoints is closed — 423 for the UI, for a stray script and for a
    # LAN client alike (the lock screen itself is static and stays reachable).
    if (
        lock.is_locked()
        and path.startswith("/api/")
        and path not in ("/api/lock/status", "/api/lock/unlock")
    ):
        raise ApiError("interface is locked", code=423, key="err.locked")

    for group in (
        _routes_meta,
        _routes_chat,
        _routes_lorebook_wizard,
        _routes_data,
        _routes_profiles,
        _routes_wallpaper,
        _routes_characters,
    ):
        out = group(method, path, body)
        if out is not None:
            return out

    raise ApiError(f"unknown route: {method} {path}", 404)


def _routes_meta(method, path, body):
    """App-level routes: state, status, journal, QR, wallpaper read,
    config/stop/settings/reasoning and the interface lock."""
    if method == "GET":
        if path == "/api/system-theme":
            return _ok(theme=system_theme.current_theme())
        if path == "/api/state":
            return _state(force_models=True)
        if path == "/api/lock/status":
            return _ok(configured=lock.configured(), locked=lock.is_locked())
        if path == "/api/status":
            return _status()
        if path == "/api/journal":
            return _ok(journal=storage.load_journal())
        if path == "/api/lan_qr":
            return _lan_qr()
        if path == "/api/wallpaper":
            # the active profile's wallpaper as base64 + its pan offset.
            # "ver" changes with the file (size + mtime) so clients can cache
            # the bytes; the payload is fetched on profile switch / boot only.
            pid = storage.active_profile_id()
            data = storage.read_wallpaper(pid)
            pan = storage.profile_pan(pid)
            out = _ok(
                has=bool(data),
                x=pan["x"],
                y=pan["y"],
                scale=storage.profile_scale(pid),
                mime=None,
                size=0,
                ver="",
            )
            if data:
                st = os.stat(storage.wallpaper_path(pid))
                out.update(
                    mime=storage.image_mime(data) or "application/octet-stream",
                    size=len(data),
                    ver=f"{st.st_size:x}-{st.st_mtime_ns:x}",
                    data=base64.b64encode(data).decode("ascii"),
                )
            return out
    if method == "POST":
        if path == "/api/config":
            return _save_config(body)
        if path == "/api/stop":
            return _ok(stopped=stop_generations())
        if path == "/api/settings/reset":
            with _generation_idle():
                _reset_settings()
            # _state() queries the model list over the network — call it
            # outside the generation lock (audit P1-06 note)
            return _state()
        if path == "/api/reasoning":
            # descriptor for the settings form — reacts to a not-yet-saved
            # model selection: {"model": …} overrides the configured one.
            # The stored config is passed too, so the control shows the
            # current setting (thinking/effort) for the previewed model —
            # without it the form always rendered "off" and a Save would
            # silently clobber the stored value.
            return _ok(
                reasoning=reasoning.describe(
                    storage.config_store.get(), body.get("model")
                )
            )
        # ------------------------------------------------- interface lock
        # set/clear need the interface already unlocked (the gate above
        # answers 423 otherwise); status/unlock are the lock screen's own.

        if path == "/api/lock/set":
            password = str(body.get("password") or "")
            if len(password) < lock._MIN_LEN:
                raise ApiError(
                    f"password too short (minimum {lock._MIN_LEN} characters)",
                    key="err.lock_short",
                )
            lock.set_password(password)
            storage.log_operation("lock_set", "interface password set")
            return _ok(configured=True, locked=False)
        if path == "/api/lock/unlock":
            if not lock.configured():
                raise ApiError("no password is set", key="err.lock_none")
            try:
                ok = lock.unlock(body.get("password"))
            except lock.RateLimited as e:
                # P1-11: cooldown after repeated failures — a clear 429,
                # never a permanent lockout (waiting allows another try)
                raise ApiError(str(e), code=429, key="err.lock_rate_limited") from e
            if not ok:
                raise ApiError("wrong password", code=401, key="err.lock_wrong")
            storage.log_operation("lock_unlock", "interface unlocked")
            return _ok(configured=True, locked=False)
        if path == "/api/lock/lock":
            if not lock.configured():
                raise ApiError("no password is set", key="err.lock_none")
            lock.lock()
            storage.log_operation("lock_lock", "interface locked")
            return _ok(configured=True, locked=True)
        if path == "/api/lock/clear":
            lock.clear()
            storage.log_operation("lock_clear", "interface password removed")
            return _ok(configured=False, locked=False)
    return None


def _routes_chat(method, path, body):
    """The conversation itself: generation ops, history CRUD, story commit."""
    if method != "POST":
        return None
    if path == "/api/chat":
        return _generate("chat", body)
    if path == "/api/scene/next":
        return _generate("scene_next", body)
    if path == "/api/regenerate":
        return _generate("regenerate", body)
    if path == "/api/regenerate_at":
        return _generate("regenerate_at", body)
    if path == "/api/rewrite_message":
        return _generate("rewrite", body)
    if path == "/api/history/edit":
        with _generation_idle():
            return _history_edit(body)
    if path == "/api/history/check":
        return _history_check(body)
    if path == "/api/history/undo_language":
        with _generation_idle():
            return _history_undo_language(body)
    if path == "/api/history/delete":
        with _generation_idle():
            return _history_delete(body)
    if path == "/api/history/edit_last":
        with _generation_idle():
            return _edit_last(body)
    if path == "/api/history/variant":
        with _generation_idle():
            return _history_variant(body)
    if path == "/api/history/continue":
        return _generate("continue", body)
    if path == "/api/history/clear":
        with _generation_idle():
            return _clear_history()
    if path == "/api/story/commit":
        return _commit_story(body)
    return None


def _wizard_reply_payload(r):
    payload = _ok(
        reply=r.get("reply", ""),
        added=r.get("added", []),
        updated=r.get("updated", []),
        wizard_chat=wizard.chat_history(),
        lorebook=lorebook.list_entries(),
        characters=characters.list_story_cards(),
        active_character=characters.active_id(),
        active_characters=characters.active_ids(),
    )
    for key in ("removed", "copied", "edited", "created_cards", "edited_cards"):
        if key in r:
            payload[key] = r[key]
    return payload


def _routes_lorebook_wizard(method, path, body):
    """Lorebook maintenance and the onboarding wizard."""
    if method == "GET":
        if path == "/api/wizard/characters":
            return _ok(candidates=wizard.character_candidates(storage.active_mode()))
        return None
    if method != "POST":
        return None
    if path == "/api/lorebook/add":
        with _generation_idle():
            return _lorebook_add(body)
    if path == "/api/lorebook/update":
        with _generation_idle():
            return _lorebook_update(body)
    if path == "/api/lorebook/delete":
        with _generation_idle():
            return _lorebook_delete(body)
    if path == "/api/lorebook/update_from_chat":
        return _update_lorebook_from_chat()
    if path == "/api/lorebook/update_from_wizard":
        return _update_lorebook_from_wizard()
    if path == "/api/wizard/answer":
        mode = storage.active_mode()
        wizard.save_answer(str(body.get("key", "")), str(body.get("text", "")), mode)
        return _ok(
            wizard=wizard.state(),
            steps=[
                {"key": s["key"], "title": s["title"], "question": s["question"]}
                for s in wizard.steps_for(mode)
            ],
        )
    if path == "/api/wizard/finish":
        added = wizard.finish(mode=storage.active_mode())
        return _ok(wizard=wizard.state(), added=added, lorebook=lorebook.list_entries())
    if path == "/api/wizard/reset":
        wizard.reset()
        return _ok(wizard=wizard.state(), wizard_chat=[])
    if path == "/api/wizard/chat":
        text = str(body.get("message", "")).strip()
        if not text:
            raise ApiError("empty message")
        r = wizard.send_message(text, storage.active_mode())
        return _wizard_reply_payload(r)
    if path == "/api/wizard/characters":
        return _ok(candidates=wizard.character_candidates(storage.active_mode()))
    if path == "/api/wizard/character":
        # the character skill: draft V2 card fields, user confirms in UI
        return _ok(
            card=wizard.character_draft(
                storage.active_mode(), str(body.get("name", "") or "")
            )
        )
    if path == "/api/wizard/edit":
        r = wizard.edit_message(
            str(body.get("id", "")),
            str(body.get("text", "")),
            storage.active_mode(),
        )
        return _wizard_reply_payload(r)
    if path == "/api/wizard/delete":
        wizard.delete_message(str(body.get("id", "")))
        return _ok(wizard_chat=wizard.chat_history())
    if path == "/api/wizard/regenerate":
        r = wizard.regenerate(storage.active_mode())
        return _wizard_reply_payload(r)
    return None


def _routes_data(method, path, body):
    """Getting data out and in: export, backup, local server scan."""
    if method != "POST":
        return None
    if path == "/api/scan_local":
        return _ok(found=scanner.scan_local())
    if path == "/api/chats/import_st":
        raw = body.get("data") if isinstance(body, dict) else None
        if not isinstance(raw, str) or not raw.strip():
            raise ApiError("no SillyTavern chat data provided", 400)
        try:
            parsed = stchat.parse_jsonl(raw)
        except ValueError as e:
            raise ApiError(str(e), 400) from e
        msgs = parsed.get("messages") or []
        if not msgs:
            raise ApiError("no messages found in JSONL", 400)
        filename = str(body.get("filename") or "").strip()
        base = os.path.splitext(os.path.basename(filename))[0].strip()
        name = (parsed.get("character_name") or base or "SillyTavern chat")[:120]
        with _profiles_may_change():
            pid = storage.create_profile(name, "story")
            storage.activate_profile(pid)
            for m in msgs:
                extra = {}
                if m.get("variants"):
                    extra["variants"] = m["variants"]
                    extra["variant_index"] = m.get("variant_index", 0)
                storage.append_message(m["role"], m["content"], **extra)
        storage.log_operation("st_chat_import", f"{name}: {len(msgs)} messages")
        payload = _state()
        payload["st_import"] = {"messages": len(msgs), "profile": name}
        return payload
    if path == "/api/export":
        # BE-6: a snapshot taken mid-turn is inconsistent (user message
        # saved, reply not yet) — wait for the generation to settle
        with _generation_idle():
            try:
                result = exporter.build_export(
                    storage.history_store.get(),
                    lorebook.list_entries() if body.get("include_lorebook") else [],
                    storage.profile_name(storage.active_profile_id()),
                    scope=str(body.get("scope", "full")),
                    fmt=str(body.get("format", "txt")),
                    cfg=storage.config_store.get(),
                )
            except ValueError as e:
                raise ApiError(str(e)) from e
            storage.log_operation(
                "export", f"{result['filename']} ({result['count']} msgs)"
            )
            return _ok(**result)
    if path == "/api/backup/export":
        # one file with every chat and lorebook; a password encrypts it
        password = str(body.get("password") or "") or None
        with _generation_idle():
            try:
                data, manifest = backup.build_backup(password)
            except backup.BackupError as e:
                raise ApiError(str(e)) from e
            storage.log_operation(
                "backup_export",
                f"api: {len(manifest['profiles'])} profiles, {len(data)} bytes",
            )
        return _ok(
            filename=backup.backup_filename(bool(password)),
            archive=base64.b64encode(data).decode("ascii"),
            encrypted=bool(password),
            profiles=len(manifest["profiles"]),
        )
    if path == "/api/backup/import":
        raw = body.get("data")
        if not isinstance(raw, str) or not raw:
            raise ApiError("no backup data provided")
        password = str(body.get("password") or "") or None
        with _profiles_may_change():
            try:
                data = base64.b64decode(raw, validate=True)
            except ValueError:
                raise ApiError("backup data is not valid base64") from None
            try:
                summary = backup.import_backup(data, password)
            except backup.BackupError as e:
                raise ApiError(str(e)) from e
        # full state so the UI re-renders the profile list right away
        payload = _state()
        payload["backup"] = summary
        return payload
    return None


def _avatar_png_from_body(body, max_bytes):
    """Decode + validate a PNG avatar sent as base64-in-JSON."""
    raw = body.get("data")
    if not isinstance(raw, str) or not raw:
        raise ApiError("no avatar data provided", key="err.avatar_no_data")
    try:
        data = base64.b64decode(raw, validate=True)
    except ValueError:
        raise ApiError(
            "avatar data is not valid base64", key="err.avatar_bad_format"
        ) from None
    if not data or not data.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ApiError("avatar must be a PNG image", key="err.avatar_bad_format")
    if len(data) > max_bytes:
        raise ApiError("avatar is too large", key="err.avatar_too_large")
    return data


def _routes_profiles(method, path, body):
    """Profile lifecycle: create/rename/delete/switch, lorebook copy, theme."""
    if method != "POST":
        return None
    if path == "/api/profile/create":
        # mode is required to be valid ("story" | "roleplay"); an unknown
        # mode raises ValueError → 400 (see main.py).
        mode = storage.normalize_mode(body.get("mode"))
        if not mode:
            raise ApiError(f"mode must be one of: {', '.join(storage.MODES)}")
        with _profiles_may_change():
            pid = storage.create_profile(str(body.get("name") or ""), mode)
            storage.activate_profile(pid)
        return _state()
    if path == "/api/profile/rename":
        storage.rename_profile(str(body.get("id", "")), str(body.get("name", "")))
        return _state()
    if path == "/api/profile/delete":
        with _profiles_may_change():
            storage.delete_profile(str(body.get("id", "")))
            storage.activate_profile(storage.active_profile_id())
        return _state()
    if path == "/api/profile/switch":
        with _profiles_may_change():
            storage.activate_profile(str(body.get("id", "")))
        return _state()
    if path == "/api/profile/copy_lorebook":
        with _generation_idle():
            try:
                n = storage.copy_lorebook(
                    str(body.get("source_id", "")),
                    str(body.get("target_id", "")),
                    bool(body.get("include_stories", True)),
                )
            except ValueError as e:
                raise ApiError(str(e)) from e
            return _ok(copied=n)
    if path == "/api/profile/appearance":
        # the palette style belongs to the story (not the browser): full
        # state goes back so every open view re-themes at once
        if "palette" in body:
            pal = str(body.get("palette") or "")
            if pal not in storage.PALETTES:
                raise ApiError(f"unknown palette: {pal}", key="err.bad_palette")
            storage.set_profile_palette(storage.active_profile_id(), pal)
        return _state()
    return None


def _routes_wallpaper(method, path, body):
    """Wallpaper upload/clear/pan/scale (the GET read lives in _routes_meta).

    The picture itself is a binary file next to the profile's JSON files
    (storage.save_wallpaper); the browser sends it base64-in-JSON because
    POST /api/* is JSON-only (anti-CSRF). Uploads are re-encoded client-side
    (resized, JPEG) — main.py gives this route the generous body limit.
    """
    if method != "POST":
        return None
    if path == "/api/wallpaper/set":
        pid = storage.active_profile_id()
        raw = body.get("data")
        if not isinstance(raw, str) or not raw:
            raise ApiError("no image data provided", key="err.wp_no_data")
        try:
            data = base64.b64decode(raw, validate=True)
        except ValueError:
            raise ApiError("image data is not valid base64") from None
        if not data:
            raise ApiError("empty image data", key="err.wp_no_data")
        if len(data) > storage.WALLPAPER_MAX_BYTES:
            raise ApiError("wallpaper too large", key="err.wp_too_large")
        mime = storage.image_mime(data)
        if mime is None:
            raise ApiError("unsupported image format", key="err.wp_bad_format")
        storage.save_wallpaper(pid, data)
        storage.set_profile_pan(pid, 0, 0)  # a fresh picture starts centred
        storage.set_profile_scale(pid, 1)  # …and at its natural scale
        return _state()
    if path == "/api/wallpaper/clear":
        storage.clear_wallpaper(storage.active_profile_id())
        storage.set_profile_pan(storage.active_profile_id(), 0, 0)
        storage.set_profile_scale(storage.active_profile_id(), 1)
        return _state()
    if path == "/api/wallpaper/pan":
        # lightweight on purpose: every arrow press lands here, so the answer
        # is just the clamped offset (no full state round-trip)
        pan = storage.set_profile_pan(
            storage.active_profile_id(), body.get("x", 0), body.get("y", 0)
        )
        return _ok(x=pan["x"], y=pan["y"])
    if path == "/api/wallpaper/scale":
        scale = storage.set_profile_scale(
            storage.active_profile_id(), body.get("scale", 1)
        )
        return _ok(scale=scale)
    return None


def _routes_characters(method, path, body):
    """Character cards (SillyTavern V2 spec) and the World Info bridge. The
    card keeps the character's own lore (character_book); the profile lorebook
    is the world book — the two never store the same lore twice."""
    if method == "GET":
        if path == "/api/characters":
            return _ok(
                characters=characters.list_story_cards(),
                player_character=characters.player_card_summary(),
            )
        if path == "/api/characters/library":
            return _ok(characters=characters.list_library_cards())
        if path == "/api/scene":
            return _ok(scene=scene.get_scene())
        if path == "/api/memory":
            return _ok(memory=chronicle.get_memory())
        if path.startswith("/api/characters/avatar/"):
            cid = path[len("/api/characters/avatar/") :]
            characters.avatar_path(cid)  # validates the id (ValueError → 400)
            data = characters.read_avatar(cid)
            if not data:
                return _ok(has=False, mime="", data="", ver="")
            return _ok(
                has=True,
                mime="image/png",
                data=base64.b64encode(data).decode("ascii"),
                ver=characters.avatar_version(cid),
            )
        if path.startswith("/api/characters/export/"):
            cid = path[len("/api/characters/export/") :]
            return _ok(card=characters.export_card(cid))
        return None
    if method != "POST":
        return None
    if path == "/api/characters/player":
        cid = str(body.get("id") or "").strip()
        with _generation_idle():
            try:
                characters.set_player_character(cid)
            except ValueError as e:
                raise ApiError(str(e), 400) from e
        return _state()
    if path == "/api/characters/parse":
        # Preview/import into the editor: parse a JSON or PNG character card
        # into canonical V2 shape without saving it, so the user can edit the
        # fields in place before Create/Import.
        try:
            if "png" in body:
                try:
                    png_data = base64.b64decode(
                        str(body.get("png", "")), validate=False
                    )
                except ValueError as e:
                    raise characters.CharacterError("not a PNG file") from e
                raw = characters.extract_card_from_png(png_data)
            else:
                raw = body.get("card")
                if not isinstance(raw, dict):
                    raise characters.CharacterError("card must be a JSON object")
            card = characters.normalize_card(raw)
            characters.validate_card(card)
        except ValueError as e:
            raise ApiError(str(e), 400, key="err.import_bad_file") from e
        return _ok(card=card)
    if path == "/api/characters/import":
        raw = body.get("card") if isinstance(body.get("card"), dict) else body
        if body.get("replace_existing"):
            normalized = characters.normalize_card(raw)
            characters.validate_card(normalized)
            existing = characters.find_card_by_name(normalized["data"].get("name"))
            if existing:
                fields = {}
                for key, value in normalized["data"].items():
                    if key in ("name", "character_book"):
                        continue
                    if isinstance(value, str):
                        if value.strip():
                            fields[key] = value
                    elif isinstance(value, (list, dict)) and value:
                        fields[key] = value
                if fields:
                    characters.update_card(existing["id"], fields)
                if existing["id"] != characters.player_card_id():
                    characters.add_to_story(existing["id"])
                return _ok(
                    id=existing["id"],
                    updated=True,
                    card=characters.export_card(existing["id"]),
                    characters=characters.list_story_cards(),
                    player_character=characters.player_card_summary(),
                    active_character=characters.active_id(),
                    active_characters=characters.active_ids(),
                )
        cid = characters.create_card(raw)
        characters.add_to_story(cid)
        return _ok(
            id=cid,
            card=characters.export_card(cid),
            characters=characters.list_story_cards(),
            player_character=characters.player_card_summary(),
        )
    if path == "/api/characters/import_png":
        # cards from the wild are PNGs with the JSON in a tEXt "chara" chunk
        data = base64.b64decode(str(body.get("png", "")), validate=False)
        raw = characters.extract_card_from_png(data)
        cid = characters.create_card(raw)
        characters.add_to_story(cid)
        try:
            characters.save_avatar(cid, data)
        except OSError as e:
            storage.log_operation("character_avatar_error", f"{cid}: {e}"[:200])
        return _ok(
            id=cid,
            card=characters.export_card(cid),
            characters=characters.list_story_cards(),
            player_character=characters.player_card_summary(),
        )
    if path == "/api/characters/avatar/set":
        cid = str(body.get("id", "")).strip()
        try:
            characters.get_card(cid)
        except ValueError as e:
            raise ApiError(str(e), 400) from e
        data = _avatar_png_from_body(body, characters.AVATAR_MAX_BYTES)
        try:
            characters.save_avatar(cid, data)
        except OSError as e:
            raise ApiError("could not save avatar", 500) from e
        return _ok(
            characters=characters.list_story_cards(),
            player_character=characters.player_card_summary(),
        )
    if path == "/api/characters/avatar/clear":
        cid = str(body.get("id", "")).strip()
        try:
            characters.clear_avatar(cid)
        except ValueError as e:
            raise ApiError(str(e), 400) from e
        return _ok(
            characters=characters.list_story_cards(),
            player_character=characters.player_card_summary(),
        )
    if path == "/api/characters/add_to_story":
        if "ids" in body:
            raw_ids = body.get("ids")
            if not isinstance(raw_ids, list):
                raise ApiError("ids must be a list", 400)
            try:
                new_ids = characters.add_many_to_story(raw_ids)
            except ValueError as e:
                raise ApiError(str(e), 400) from e
            return _ok(
                ids=new_ids,
                id=new_ids[0] if new_ids else "",
                characters=characters.list_story_cards(),
                player_character=characters.player_card_summary(),
                active_character=characters.active_id(),
                active_characters=characters.active_ids(),
            )
        src = str(body.get("id", "")).strip()
        if not src:
            raise ApiError("character id is required", 400)
        try:
            characters.add_to_story(src)
        except ValueError as e:
            raise ApiError(str(e), 400) from e
        return _ok(
            id=src,
            ids=[src],
            characters=characters.list_story_cards(),
            player_character=characters.player_card_summary(),
            active_character=characters.active_id(),
            active_characters=characters.active_ids(),
        )
    if path == "/api/characters/update":
        fields = (
            body.get("card")
            if isinstance(body.get("card"), dict)
            else body.get("fields")
        )
        # BE-6: card mutations rebind the active profile's cast mid-turn
        # otherwise — same 409 contract as history/lorebook edits
        with _generation_idle():
            payload = characters.update_card(
                str(body.get("id", "")), fields if isinstance(fields, dict) else {}
            )
            return _ok(
                card=payload["card"],
                characters=characters.list_story_cards(),
                player_character=characters.player_card_summary(),
            )
    if path == "/api/characters/duplicate":
        cid = str(body.get("id", "")).strip()
        name = str(body.get("name") or "").strip()
        with _generation_idle():
            try:
                new_cid = characters.duplicate_card(cid, name)
            except ValueError as e:
                raise ApiError(str(e), 400) from e
            return _ok(
                id=new_cid,
                card=characters.export_card(new_cid),
                library=characters.list_library_cards(),
            )
    if path == "/api/characters/library/delete":
        cid = str(body.get("id", "")).strip()
        with _generation_idle():
            try:
                characters.delete_card_everywhere(cid)
            except ValueError as e:
                raise ApiError(str(e), 400) from e
            return _ok(
                library=characters.list_library_cards(),
                characters=characters.list_story_cards(),
                player_character=characters.player_card_summary(),
                active_character=characters.active_id(),
                active_characters=characters.active_ids(),
                scene=scene.get_scene(),
            )
    if path == "/api/scene":
        if "present" in body:
            if not isinstance(body.get("present"), list):
                raise ApiError("present must be a list", 400)
            present = [str(x) for x in body["present"]]
        else:
            present = scene.get_scene()["present"]
        with _generation_idle():
            try:
                scene.set_scene(
                    present,
                    location=body.get("location"),
                    time=body.get("time"),
                )
            except ValueError as e:
                raise ApiError(str(e), 400) from e
            return _state()
    if path == "/api/memory":
        raw = body.get("memory")
        if not isinstance(raw, dict):
            raise ApiError("memory must be an object", 400)
        with _generation_idle():
            try:
                saved = chronicle.set_memory(chronicle.normalize_memory(raw))
            except (TypeError, ValueError) as e:
                raise ApiError(str(e), 400) from e
            storage.log_operation(
                "memory_edit",
                f"scenes={len(saved['scenes'])} chapters={len(saved['chapters'])} "
                f"chars={len(saved['characters'])}",
            )
            return _ok(memory=saved)
    if path == "/api/memory/clear":
        with _generation_idle():
            chronicle.clear_memory()
            return _ok(memory=chronicle.get_memory())
    if path == "/api/characters/delete":
        with _generation_idle():
            characters.remove_from_story(str(body.get("id", "")))
            return _ok(
                characters=characters.list_story_cards(),
                player_character=characters.player_card_summary(),
                active_character=characters.active_id(),
                active_characters=characters.active_ids(),
                scene=scene.get_scene(),
            )
    if path == "/api/characters/active":
        if "ids" in body:
            if not isinstance(body.get("ids"), list):
                raise ApiError("ids must be a list", 400)
        with _generation_idle():
            if "ids" in body:
                characters.set_active_group([str(x) for x in body["ids"]])
            else:
                characters.set_active(str(body.get("id", "")))
            return _ok(
                active_character=characters.active_id(),
                active_characters=characters.active_ids(),
                characters=characters.list_story_cards(),
                player_character=characters.player_card_summary(),
            )
    if path == "/api/worldinfo/export":
        entries = lorebook.list_entries()
        book = worldinfo.to_worldinfo(
            entries, name=storage.profile_name(storage.active_profile_id())
        )
        return _ok(book=book, count=len(entries))
    if path == "/api/worldinfo/import":
        book = body.get("book") if isinstance(body.get("book"), dict) else body
        entries = worldinfo.from_worldinfo(book)
        for e in entries:
            lorebook.add_entry(
                e["title"], e["keys"], e["content"], constant=e["constant"]
            )
        storage.log_operation("worldinfo_import", f"{len(entries)} entries")
        return _ok(added=len(entries), lorebook=lorebook.list_entries())
    return None
