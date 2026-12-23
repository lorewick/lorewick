"""Reasoning ("thinking") support: what the active model can do, and how to
ask for it on the wire.

OpenAI-compatible servers are not uniform. Two shapes cover most reasoning
models in the wild:

- **effort models** (OpenAI o-series, gpt-oss, GPT-5+): a ``reasoning_effort``
  level — "low"/"medium"/"high" (GPT-5+ also "minimal"). "Off" simply sends
  no parameter, so the server or model default applies;
- **hybrid thinking models** served through chat templates (Qwen3/Qwen4,
  QwQ, Gemma 4, DeepSeek R1/V3+, GLM): a boolean switch passed as
  ``chat_template_kwargs: {"enable_thinking": true|false}`` (or
  ``{"thinking": …}`` for the DeepSeek/GLM templates).

Detection is by model id only, and a parameter is only ever sent for a
family we recognize — the same "never send parameters the server may not
support" rule ``llm.build_payload`` applies to sampling parameters. Unknown
model → no UI control, no wire parameter, everything stays at the server's
default. The table below is data, not code: adding a model family is one row.
"""

import re

EFFORT_LEVELS = ("minimal", "low", "medium", "high")

# (pattern on the lowercased model id, kind, payload) — first match wins.
# Patterns tolerate provider prefixes ("openai/o3", "unsloth/qwen4-…"),
# underscore-joined fine-tune names ("Gryphe_Qwen4-…") and quantization
# suffixes ("-GGUF", "-Q4_K_M", …) because they anchor on the id start or a
# _ / - space : delimiter before the family name.
_PATTERNS = (
    # OpenAI o-series: reasoning_effort low/medium/high
    (
        re.compile(r"(^|[_/\-\s:])o[1345]($|[_/\-\s:])"),
        "effort",
        ("low", "medium", "high"),
    ),
    # OpenAI gpt-oss open models: same levels
    (
        re.compile(r"(^|[_/\-\s:])gpt-oss($|[_/\-\s:])"),
        "effort",
        ("low", "medium", "high"),
    ),
    # GPT-5 and later: adds "minimal"
    (
        re.compile(r"(^|[_/\-\s:])gpt-[5-9]"),
        "effort",
        ("minimal", "low", "medium", "high"),
    ),
    # Qwen3/Qwen4 hybrid thinking and QwQ: chat-template switch
    (
        re.compile(r"(^|[_/\-\s:])qwen[34]|(^|[_/\-\s:])qwq"),
        "toggle",
        "enable_thinking",
    ),
    # Gemma 4 hybrid thinking (Unsloth/llama.cpp): chat-template switch
    (
        re.compile(r"(^|[_/\-\s:])gemma-?4"),
        "toggle",
        "enable_thinking",
    ),
    # DeepSeek reasoner/V3+ and GLM thinking templates
    (
        re.compile(r"(^|[_/\-\s:])(deepseek-(r1|v[34])|glm-(z1|4\.[5-9]))"),
        "toggle",
        "thinking",
    ),
)


def detect(model_id):
    """Capability descriptor for a model id, or None when unknown.

    Returns {"kind": "effort", "levels": (…)} or
    {"kind": "toggle", "key": "enable_thinking"|"thinking"} — the key is the
    chat_template_kwargs entry that carries the boolean switch."""
    mid = str(model_id or "").strip().lower()
    if not mid:
        return None
    for pattern, kind, payload in _PATTERNS:
        if pattern.search(mid):
            if kind == "effort":
                return {"kind": "effort", "levels": list(payload)}
            return {"kind": "toggle", "key": payload}
    return None


def apply_params(payload, cfg):
    """Adds the reasoning parameter to an outgoing request, if any.

    Mutates payload in place. Only recognized families get a parameter and
    only when the setting is meaningful (a valid level / a boolean); anything
    else stays silent and the server default applies."""
    cap = detect((cfg or {}).get("model"))
    if not cap:
        return
    if cap["kind"] == "effort":
        level = (cfg or {}).get("reasoning_effort")
        if level in cap["levels"]:
            payload["reasoning_effort"] = level
    else:
        thinking = (cfg or {}).get("thinking")
        if isinstance(thinking, bool):
            payload["chat_template_kwargs"] = {cap["key"]: thinking}


def describe(cfg=None, model=None):
    """UI-facing descriptor for a model (defaults to the configured one).

    None → the model has no known reasoning support (hide the control);
    otherwise {"kind", "levels"?, "value"} where value is the currently
    stored setting (None = not set → server/model default)."""
    cfg = cfg or {}
    mid = model if model is not None else cfg.get("model")
    cap = detect(mid)
    if not cap:
        return None
    if cap["kind"] == "effort":
        value = cfg.get("reasoning_effort")
        value = value if value in cap["levels"] else None
        return {"kind": "effort", "levels": list(cap["levels"]), "value": value}
    thinking = cfg.get("thinking")
    value = thinking if isinstance(thinking, bool) else None
    return {"kind": "toggle", "value": value}
