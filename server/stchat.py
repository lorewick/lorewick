"""SillyTavern chat JSONL import/export (pure functions, no I/O)."""

import datetime
import json

MAX_IMPORT_CHARS = 10 * 1024 * 1024


def _iso_now():
    return datetime.datetime.now(datetime.UTC).isoformat(timespec="seconds")


def _send_date(value):
    try:
        if value is None or isinstance(value, bool):
            return _iso_now()
        return datetime.datetime.fromtimestamp(float(value), tz=datetime.UTC).isoformat(
            timespec="seconds"
        )
    except (TypeError, ValueError, OSError, OverflowError):
        return _iso_now()


def parse_jsonl(text):
    """Parse SillyTavern chat JSONL into {character_name, messages}."""
    if not isinstance(text, str):
        raise ValueError("JSONL data must be a string")
    if len(text) > MAX_IMPORT_CHARS:
        raise ValueError("JSONL data is too large")
    character_name = ""
    messages = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except (json.JSONDecodeError, ValueError):
            continue
        if not isinstance(obj, dict):
            continue
        if "mes" not in obj:
            name = obj.get("character_name")
            if isinstance(name, str) and name.strip():
                character_name = name.strip()
            continue
        if obj.get("is_system") is True:
            continue
        mes = obj.get("mes")
        if not isinstance(mes, str) or not mes.strip():
            continue
        role = "user" if obj.get("is_user") is True else "assistant"
        swipes = obj.get("swipes")
        if (
            isinstance(swipes, list)
            and swipes
            and all(isinstance(s, str) for s in swipes)
        ):
            variants = list(swipes)
            try:
                idx = int(obj.get("swipe_id", 0))
            except (TypeError, ValueError):
                idx = 0
            if not (0 <= idx < len(variants)):
                idx = 0
        else:
            variants = []
            idx = 0
        messages.append(
            {
                "role": role,
                "content": mes,
                "variants": variants,
                "variant_index": idx,
            }
        )
    return {"character_name": character_name, "messages": messages}


def export_jsonl(history, profile_name=""):
    """Render history as SillyTavern-compatible JSONL text."""
    character_name = str(profile_name or "Assistant")
    lines = [
        json.dumps(
            {
                "user_name": "User",
                "character_name": character_name,
                "create_date": _iso_now(),
                "chat_metadata": {},
            },
            ensure_ascii=False,
            separators=(",", ":"),
        )
    ]
    for m in history or []:
        if not isinstance(m, dict):
            continue
        role = m.get("role")
        if role not in ("user", "assistant"):
            continue
        is_user = role == "user"
        mes = str(m.get("content") or "")
        variants = m.get("variants")
        if isinstance(variants, list) and len(variants) > 1:
            swipes = [str(v) for v in variants]
        else:
            swipes = [mes]
        vi = m.get("variant_index", 0)
        if (
            isinstance(vi, bool)
            or not isinstance(vi, int)
            or not (0 <= vi < len(swipes))
        ):
            vi = 0
        lines.append(
            json.dumps(
                {
                    "name": "User" if is_user else character_name,
                    "is_user": is_user,
                    "send_date": _send_date(m.get("ts")),
                    "mes": mes,
                    "swipes": swipes,
                    "swipe_id": vi,
                    "extra": {},
                },
                ensure_ascii=False,
                separators=(",", ":"),
            )
        )
    return "\n".join(lines) + "\n"
