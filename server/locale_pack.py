"""Model-facing prompt packs for non en/ru locales.

English/Russian prompts live in their respective modules; additional locales
are JSON translation packs (locales/<code>.json) injected at import time by
prompts.py and consulted by the actors/wizard/LLM helpers. Missing keys safely
fall back to English.
"""

import json
import os

_DIR = os.path.join(os.path.dirname(__file__), "locales")
LANGS = (
    "en",
    "ru",
    "es",
    "pt-BR",
    "de",
    "fr",
    "it",
    "pl",
    "uk",
    "tr",
    "zh-Hans",
    "ja",
    "ko",
    "id",
)
_LOWER = {code.lower(): code for code in LANGS}
_ALIASES = {
    "pt": "pt-BR",
    "pt-br": "pt-BR",
    "pt_br": "pt-BR",
    "en-us": "en",
    "en-gb": "en",
    "es-es": "es",
    "es-mx": "es",
    "de-de": "de",
    "fr-fr": "fr",
    "it-it": "it",
    "pl-pl": "pl",
    "uk-ua": "uk",
    "tr-tr": "tr",
    "zh": "zh-Hans",
    "zh-cn": "zh-Hans",
    "zh-hans": "zh-Hans",
    "zh-sg": "zh-Hans",
    "ja-jp": "ja",
    "ko-kr": "ko",
    "id-id": "id",
}
_CACHE = {}


def lang_code(value):
    raw = str(value or "").strip().replace("_", "-").lower()
    if not raw:
        return None
    if raw in _ALIASES:
        return _ALIASES[raw]
    if raw in _LOWER:
        return _LOWER[raw]
    base = raw.split("-")[0]
    if base in _ALIASES:
        return _ALIASES[base]
    return _LOWER.get(base)


def normalize(value):
    return lang_code(value) or "en"


def pack(lang):
    code = normalize(lang)
    if code in ("en", "ru"):
        return {}
    if code in _CACHE:
        return _CACHE[code]
    path = os.path.join(_DIR, code + ".json")
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            data = {}
    except (OSError, json.JSONDecodeError):
        data = {}
    _CACHE[code] = data
    return data


def tr(lang, key, default=None):
    value = pack(lang).get(key)
    return default if value is None else value
