"""User image attachments: validation, storage shape and LLM content parts.

A user message may carry a small list of compressed images (`images` on the
stored message: [{mime, data}] with base64 data, no data: prefix). The stored
text stays clean; when a request is sent to the model, the message becomes an
OpenAI-compatible multimodal content array with a scene cue so the picture is
treated as something the hero shows or hands over, not as a technical upload.
"""

import base64
import binascii
import re

from . import characters, prompts

# The browser resizes to 1280px JPEG before sending; these caps leave room
# for the JSON envelope inside the 2 MiB request-body limit.
MAX_IMAGES = 4
MAX_IMAGE_DATA_CHARS = 420_000
MAX_TOTAL_DATA_CHARS = 1_600_000
MAX_MODEL_IMAGES = 4
ALLOWED_MIMES = ("image/jpeg", "image/png", "image/webp")
_DATA_RE = re.compile(r"^[A-Za-z0-9+/]+={0,2}$")


class AttachmentError(ValueError):
    """Invalid attachment payload; `key` is an i18n error id for the UI."""

    def __init__(self, message, key="err.avatar_bad_file"):
        super().__init__(message)
        self.key = key


def _magic_ok(mime, raw):
    if mime == "image/png":
        return raw.startswith(b"\x89PNG\r\n\x1a\n")
    if mime == "image/jpeg":
        return raw.startswith(b"\xff\xd8\xff")
    if mime == "image/webp":
        return len(raw) >= 12 and raw[:4] == b"RIFF" and raw[8:12] == b"WEBP"
    return False


def clean_images(raw):
    """Validate a request's `images` field and return the stored shape."""
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise AttachmentError("images must be a list")
    if len(raw) > MAX_IMAGES:
        raise AttachmentError(
            f"too many images (max {MAX_IMAGES})", key="err.image_too_many"
        )
    out = []
    total = 0
    for item in raw:
        if not isinstance(item, dict):
            raise AttachmentError("invalid attachment")
        mime = str(item.get("mime") or "").strip().lower()
        data = str(item.get("data") or "").strip()
        if mime not in ALLOWED_MIMES:
            raise AttachmentError("unsupported image format")
        if not data or len(data) > MAX_IMAGE_DATA_CHARS or not _DATA_RE.match(data):
            raise AttachmentError(
                "image is too large or malformed", key="err.image_too_large"
            )
        try:
            decoded = base64.b64decode(data, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise AttachmentError("invalid image data") from exc
        if not decoded or not _magic_ok(mime, decoded):
            raise AttachmentError("invalid image data")
        total += len(data)
        if total > MAX_TOTAL_DATA_CHARS:
            raise AttachmentError("images are too large", key="err.image_too_large")
        out.append({"mime": mime, "data": data})
    return out


def message_images(msg):
    """Valid stored images of one message (defensive against old/bad data)."""
    if not isinstance(msg, dict):
        return []
    raw = msg.get("images")
    if not isinstance(raw, list):
        return []
    out = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        mime = str(item.get("mime") or "").strip().lower()
        data = str(item.get("data") or "").strip()
        if mime in ALLOWED_MIMES and data and len(data) <= MAX_IMAGE_DATA_CHARS:
            out.append({"mime": mime, "data": data})
    return out


def has_images(msg):
    return bool(message_images(msg))


def image_url(image):
    return f"data:{image['mime']};base64,{image['data']}"


def image_parts(images):
    return [
        {"type": "image_url", "image_url": {"url": image_url(img)}}
        for img in images or []
        if isinstance(img, dict) and img.get("mime") and img.get("data")
    ]


def with_images(text, images, note="", lang="en"):
    """Build an OpenAI multimodal user content array: text + cue + pictures."""
    body = str(text or "").strip()
    cue = str(note or "").strip()
    if cue:
        body = f"{body}\n\n{cue}".strip() if body else cue
    if not body:
        body = prompts.image_cue(lang)
    return [{"type": "text", "text": body}] + image_parts(images)


def _message_hero_label(msg, lang="en"):
    """Hero name stored on a roleplay user message, or "" for legacy rows.

    Explicit empty snapshots (messages written before any hero was chosen)
    still get a neutral label so the model never assigns them to the current
    hero; legacy rows without the `hero` key keep their raw content.
    """
    if not isinstance(msg, dict) or msg.get("role") != "user":
        return ""
    hero = characters.hero_of_message(msg)
    if hero is None:
        return ""
    if hero["name"]:
        return hero["name"]
    return "Герой" if str(lang or "").lower().startswith("ru") else "Hero"


def llm_message(msg, lang="en", mode="story"):
    """Stored history message -> request message.

    Messages without images keep the plain string content (backwards
    compatible with text-only prompts and tests). In roleplay every user
    message carrying a hero snapshot is prefixed with that hero's name, so
    switching the active card never rewrites who said what. A user message
    with images becomes a multimodal content array with the in-story scene
    cue appended.
    """
    role = str((msg or {}).get("role") or "user")
    text = str((msg or {}).get("content") or "")
    imgs = message_images(msg) if role == "user" else []
    hero_label = _message_hero_label(msg, lang) if mode == "roleplay" else ""
    if hero_label and (text.strip() or imgs):
        text = f"{hero_label}: {text}" if text.strip() else f"{hero_label}:"
    if not imgs:
        return {"role": role, "content": text}
    return {
        "role": "user",
        "content": with_images(text, imgs, prompts.image_cue(lang, mode), lang),
    }


def history_images(history, limit=MAX_MODEL_IMAGES):
    """Recent images from the user's messages, oldest -> newest."""
    out = []
    for msg in history or []:
        if not isinstance(msg, dict) or msg.get("role") != "user":
            continue
        out.extend(message_images(msg))
    if limit and limit > 0:
        out = out[-limit:]
    return out


def append_to_last_user(msgs, suffix):
    """Append a request-only note to the text of the last user message,
    preserving image parts when its content is a multimodal array."""
    suffix = str(suffix or "")
    if not suffix:
        return bool(msgs)
    for msg in reversed(msgs or []):
        if not isinstance(msg, dict) or msg.get("role") != "user":
            continue
        content = msg.get("content")
        if isinstance(content, list):
            for part in content:
                if isinstance(part, dict) and part.get("type") == "text":
                    part["text"] = str(part.get("text") or "") + suffix
                    return True
            content.insert(0, {"type": "text", "text": suffix.strip()})
        else:
            msg["content"] = str(content or "") + suffix
        return True
    return False
