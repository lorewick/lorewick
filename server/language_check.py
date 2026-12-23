"""Lightweight deterministic language hygiene for model replies.

Small local models sometimes inject fragments from another script (CJK,
Hangul, Arabic, …) or drop English filler words into Russian prose. This
module keeps the automatic layer cheap and safe:

- code spans/blocks and URLs are never touched;
- known names/terms from the story (characters, lorebook titles/keys) are
  whitelisted;
- foreign-script letters that do not belong to the story language are
  unambiguous glitches and can be removed automatically;
- words in the other common script (Latin inside Russian, Cyrillic inside
  English) are only *reported* as suspicious for highlight/confirmation,
  never removed silently.

No external dependencies — stdlib ``unicodedata`` + ``re`` only.
"""

import re
import unicodedata

# Fenced code, inline code, URLs and www addresses are left verbatim.
_PROTECTED_RE = re.compile(
    r"```.*?```|`[^`\n]+`|https?://[^\s<>()]+|www\.[^\s<>()]+", re.DOTALL
)


def normalize_lang(lang):
    from . import storage

    return storage.normalize_lang(lang)


def normalize_whitelist(terms):
    """Case-folded terms plus their individual words (length >= 2)."""
    if terms is None:
        return set()
    if isinstance(terms, str):
        terms = [terms]
    out = set()
    for raw in terms:
        term = str(raw or "").strip().casefold()
        if not term:
            continue
        out.add(term)
        for word in re.findall(r"[^\W\d_]+", term, re.UNICODE):
            if len(word) >= 2:
                out.add(word)
    return out


def _script(ch):
    if not ch.isalpha():
        return None
    try:
        name = unicodedata.name(ch)
    except ValueError:
        return "other"
    if "CYRILLIC" in name:
        return "cyrillic"
    if "LATIN" in name:
        return "latin"
    if "HANGUL" in name:
        return "hangul"
    if "HIRAGANA" in name or "KATAKANA" in name:
        return "kana"
    if "CJK UNIFIED IDEOGRAPH" in name or "CJK COMPATIBILITY IDEOGRAPH" in name:
        return "cjk"
    return "other"


def _is_mark(ch):
    return bool(unicodedata.category(ch).startswith("M"))


def _iter_runs(segment):
    """Yield (start, end, token, script) for letter runs in a segment."""
    i = 0
    n = len(segment)
    while i < n:
        ch = segment[i]
        if not ch.isalpha():
            i += 1
            continue
        script = _script(ch)
        start = i
        i += 1
        while i < n:
            cur = segment[i]
            if cur.isalpha():
                if _script(cur) != script:
                    break
                i += 1
            elif _is_mark(cur):
                i += 1
            else:
                break
        yield start, i, segment[start:i], script


def _unique(items):
    seen = set()
    out = []
    for item in items:
        if item not in seen:
            seen.add(item)
            out.append(item)
    return out


# Native/suspicious scripts per locale. Unambiguous foreign-script glyphs
# (anything outside native + suspicious) are removed automatically; words in
# the "suspicious" script are only reported for manual/automatic proofreading.
_CYRILLIC_PROFILE = {
    "native": frozenset({"cyrillic"}),
    "suspicious": frozenset({"latin"}),
}
_LATIN_PROFILE = {
    "native": frozenset({"latin"}),
    "suspicious": frozenset({"cyrillic"}),
}
_SCRIPT_PROFILES = {
    "ru": _CYRILLIC_PROFILE,
    "uk": _CYRILLIC_PROFILE,
    "zh-Hans": {
        "native": frozenset({"cjk"}),
        "suspicious": frozenset({"cyrillic", "latin"}),
    },
    "ja": {
        "native": frozenset({"cjk", "kana"}),
        "suspicious": frozenset({"cyrillic", "latin"}),
    },
    "ko": {
        "native": frozenset({"cjk", "hangul"}),
        "suspicious": frozenset({"cyrillic", "latin"}),
    },
}


def _process_segment(segment, lang, whitelist, remove):
    spans = []
    suspicious = []
    profile = _SCRIPT_PROFILES.get(lang, _LATIN_PROFILE)
    native = profile["native"]
    flagged = profile["suspicious"]
    for start, end, token, script in _iter_runs(segment):
        if token.casefold() in whitelist:
            continue
        if script in native:
            continue
        if script in flagged:
            if len(token) >= 2:
                suspicious.append(token)
        elif remove:
            spans.append((start, end, token))
    if not spans:
        return segment, [], suspicious
    parts = []
    last = 0
    for start, end, _token in spans:
        parts.append(segment[last:start])
        last = end
    parts.append(segment[last:])
    cleaned = "".join(parts)
    # tidy spaces/punctuation left behind by a removed insertion
    cleaned = re.sub(r"[ \t]{2,}", " ", cleaned)
    cleaned = re.sub(r"[ \t]+([.,!?;:…])", r"\1", cleaned)
    return cleaned, [token for _, _, token in spans], suspicious


def _scan(text, lang, whitelist, remove):
    text = str(text or "")
    lang = normalize_lang(lang)
    wl = normalize_whitelist(whitelist) if not isinstance(whitelist, set) else whitelist
    out = []
    removed = []
    suspicious = []
    pos = 0
    for match in _PROTECTED_RE.finditer(text):
        if match.start() > pos:
            seg, rem, susp = _process_segment(
                text[pos : match.start()], lang, wl, remove
            )
            out.append(seg)
            removed.extend(rem)
            suspicious.extend(susp)
        out.append(match.group(0))
        pos = match.end()
    if pos < len(text):
        seg, rem, susp = _process_segment(text[pos:], lang, wl, remove)
        out.append(seg)
        removed.extend(rem)
        suspicious.extend(susp)
    return "".join(out), _unique(removed), _unique(suspicious)


def clean_model_text(text, lang, whitelist=None):
    """Remove unambiguous foreign-script insertions and list suspicious words.

    Returns {"text", "changed", "removed", "suspicious"}.
    """
    lang = normalize_lang(lang)
    source = str(text or "")
    cleaned, removed, suspicious = _scan(source, lang, whitelist, remove=True)
    return {
        "text": cleaned,
        "changed": cleaned != source,
        "removed": removed,
        "suspicious": suspicious,
    }


def find_suspicious(text, lang, whitelist=None):
    """Words in the other common script that may be foreign insertions."""
    _out, _removed, suspicious = _scan(text, lang, whitelist, remove=False)
    return suspicious
