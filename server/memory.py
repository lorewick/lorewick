"""Automatic story memory: decides when the recap is due and updates it.

The module never swallows model errors inside update_recap: the API/memory
entry point catches them so a failed summary can never break the chat.
"""

from . import llm, storage

RECAP_MIN_NEW = 6
RECAP_MAX_CHARS = 4000


def _window(cfg):
    try:
        return int((cfg or {}).get("max_history_msgs", 40))
    except (TypeError, ValueError, AttributeError):
        return 40


def _old_messages(history, window):
    history = list(history or [])
    if window and window > 0:
        return history[:-window]
    return history


def due(history, covered_id, window):
    """Whether the recap needs an update after the latest turn."""
    history = list(history or [])
    old = _old_messages(history, window)
    if len(old) < RECAP_MIN_NEW:
        return False
    covered_id = str(covered_id or "")
    if not covered_id:
        return True
    ids = [m.get("id") for m in history]
    if covered_id not in ids:
        return True  # edited/deleted message — rebuild from scratch
    idx = ids.index(covered_id)
    old_end = len(history) - (window if window and window > 0 else 0)
    return old_end - (idx + 1) >= RECAP_MIN_NEW


def build_transcript(messages):
    lines = []
    for m in messages or []:
        who = "User" if m.get("role") == "user" else "Assistant"
        if m.get("role") == "user":
            hero = m.get("hero") if isinstance(m.get("hero"), dict) else None
            name = str((hero or {}).get("name") or "").strip()
            if name:
                who = name
        lines.append(f"{who}: {m.get('content') or ''}")
    return "\n".join(lines)


def update_recap(history, recap, cfg=None):
    """Summarizes new old-window messages into the recap and persists it."""
    history = list(history or [])
    window = _window(cfg)
    old = _old_messages(history, window)
    if not old:
        return dict(recap or storage.RECAP_DEFAULT)
    recap = recap or storage.RECAP_DEFAULT
    covered_id = str(recap.get("covered_id") or "")
    ids = [m.get("id") for m in old]
    if covered_id and covered_id in [m.get("id") for m in history]:
        idx = ids.index(covered_id) if covered_id in ids else len(ids)
        new_messages = old[idx + 1 :]
        existing = str(recap.get("text") or "")
    else:
        new_messages = old
        existing = ""
    if not new_messages:
        return dict(recap)
    transcript = build_transcript(new_messages)
    text = llm.summarize_recap(existing, transcript, cfg)
    text = str(text or "").strip()
    if not text:
        return dict(recap)
    last_old_id = str(old[-1].get("id") or "")
    return storage.set_recap(text[:RECAP_MAX_CHARS], last_old_id)


def maybe_update(store, cfg=None):
    """Best-effort recap update after a successful turn; never raises."""
    try:
        cfg = cfg if cfg is not None else storage.config_store.get()
        window = _window(cfg)
        if window <= 0:
            return
        if store is None:
            store = storage.history_store
        if store is None:
            return
        history = store.get()
        if not history:
            return
        recap = storage.get_recap()
        if due(history, recap.get("covered_id", ""), window):
            update_recap(history, recap, cfg)
    except Exception as e:
        try:
            storage.log_operation("recap_error", f"{type(e).__name__}: {e}")
        except Exception:
            pass
