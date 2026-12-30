"""Model connection client (OpenAI-compatible API: LM Studio, Ollama, vLLM,
external services…) + mock mode + token streaming.

Two transports for one pipeline:
- chat()        — one JSON request/response (retries with backoff);
- stream_chat() — server-sent events: every token is handed to on_delta as
  it arrives, the full text is returned at the end. Servers that reject
  streaming (400/404/415/422) automatically fall back to a plain completion,
  so the app works everywhere.

Retries are only safe before the first token: once a delta was emitted, a
retry would duplicate text, so the stream fails fast after that point.
"""

import hashlib
import json
import queue
import re
import socket
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Mapping, Sequence

from . import locale_pack, reasoning, storage

# --- redirect policy (BE-5) ---------------------------------------------------
# urllib follows 3xx by default and carries the original headers — including
# Authorization — to the new address. A compromised local server (or a MITM on
# a plain-http connection) could bounce the request to an external host and
# collect the user's API key. Same promise as the scanner's _LoopbackRedirects:
# a loopback connection never leaves loopback, and any host/scheme change
# drops the Authorization header.
_LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}


def _is_loopback_url(url):
    try:
        parts = urllib.parse.urlsplit(str(url))
    except ValueError:
        return False
    if parts.scheme not in ("http", "https"):
        return False
    return (parts.hostname or "").lower() in _LOOPBACK_HOSTS


class _GuardedRedirects(urllib.request.HTTPRedirectHandler):
    """Refusing = returning None: the 3xx surfaces as an HTTPError and the
    call fails cleanly instead of following the redirect."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        try:
            new = urllib.parse.urlsplit(newurl)
        except ValueError:
            return None
        if new.scheme not in ("http", "https"):
            return None
        old = urllib.parse.urlsplit(req.full_url)
        old_host = (old.hostname or "").lower()
        new_host = (new.hostname or "").lower()
        if old_host in _LOOPBACK_HOSTS and new_host not in _LOOPBACK_HOSTS:
            storage.log_operation("llm_redirect_blocked", str(newurl)[:200])
            return None
        nxt = super().redirect_request(req, fp, code, msg, headers, newurl)
        if nxt is not None and (new_host != old_host or new.scheme != old.scheme):
            # never forward the key to a different origin
            for holder in (nxt.headers, nxt.unredirected_hdrs):
                for key in list(holder):
                    if key.lower() == "authorization":
                        del holder[key]
        return nxt


# the explicitly passed handler REPLACES the default HTTPRedirectHandler
# (otherwise the default would pick up whatever this one refused)
_OPENER = urllib.request.build_opener(_GuardedRedirects)


def _backoff(attempt, cancel):
    """Retry delay that a stop press interrupts (BE-8): the old time.sleep()
    held the generation lock for up to 8 extra seconds after stop."""
    delay = min(2**attempt, 8)
    if cancel is not None:
        if cancel.stopped.wait(delay):
            raise Cancelled("")
    else:
        time.sleep(delay)


# --- model list cache (P2-01) -------------------------------------------------
# Keyed by (URL, digest of the API key) so switching servers or keys never
# serves another connection's list; the raw key never sits in a dict key.
_MODELS_TTL = 20.0  # seconds; /api/status polls every 15s
_models_cache: dict = {}  # cache key -> (monotonic time, result)


def _models_cache_key(url, cfg):
    key = str((cfg or {}).get("api_key") or "")
    if key:
        return url + "\x00" + hashlib.sha256(key.encode()).hexdigest()[:16]
    return url


class LLMError(Exception):
    pass


class EmbeddingError(Exception):
    """Embeddings request/shape failed; callers silently fall back to BM25."""


class CancelToken:
    """Stop handle for one in-flight generation (see POST /api/stop).

    `cancel()` sets the flag and closes the open HTTP response so a blocking
    read raises instead of waiting for the model to finish. Safe to call any
    time, from any thread."""

    def __init__(self):
        self.stopped: threading.Event = threading.Event()
        self.resp = None

    def cancel(self):
        self.stopped.set()
        r, self.resp = self.resp, None
        if r is None:
            return
        # Shut the socket down first (non-blocking, wakes a reader blocked in
        # recv) and close the response on a daemon thread: HTTPResponse.close()
        # can block on the file-object lock while another thread is reading a
        # silent SSE stream, and a stop press must return immediately.
        try:
            fp = getattr(r, "fp", None)
            sock = getattr(getattr(fp, "raw", None), "_sock", None)
            if sock is not None:
                sock.shutdown(socket.SHUT_RDWR)
        except Exception:
            pass

        def _close():
            try:
                r.close()
            except Exception:
                pass

        threading.Thread(target=_close, daemon=True, name="llm-cancel-close").start()


class Cancelled(Exception):
    """Generation was stopped; carries the partial text received so far."""

    def __init__(self, partial=""):
        super().__init__("generation cancelled")
        self.partial = partial or ""


# Ambient cancel token: the generation dispatcher (api.handle) installs one
# for the duration of a locked request, so nested completions — the wizard
# question, the fact extractor, the story commit — honour POST /api/stop
# without threading a parameter through every call site. Thread-local: each
# HTTP worker runs one request at a time, so it never leaks between requests.
_ambient = threading.local()


def set_cancel_token(token):
    _ambient.token = token


def get_cancel_token():
    """The ambient token of the current thread, or None."""
    return getattr(_ambient, "token", None)


def clear_cancel_token():
    _ambient.token = None


_URL_RE = re.compile(r"^https?://\S+$", re.IGNORECASE)

# Upper bound for the empty-reply max_tokens growth (see _grow_max_tokens).
_MAX_TOKENS_CAP = 8192

# Thread-local metadata of the most recent completion (finish_reason). Kept
# separate from the returned text so every existing caller keeps its signature.
_meta = threading.local()


def set_last_finish_reason(reason):
    _meta.finish_reason = str(reason or "")


def last_finish_reason():
    return getattr(_meta, "finish_reason", "")


def _extract_finish_reason(data):
    try:
        choice = (data.get("choices") or [{}])[0]
        return str(choice.get("finish_reason") or "")
    except (AttributeError, IndexError, TypeError):
        return ""


def _grow_max_tokens(payload):
    """Doubles payload["max_tokens"] in place (capped); True when grown.

    Reasoning models (Qwen4/DeepSeek-R1/…) count their thinking tokens
    against max_tokens; when the thinking eats the whole budget the reply
    content comes back empty. Doubling the budget and retrying fixes that
    without touching the user's setting.
    """
    mt = int(payload.get("max_tokens") or 0)
    if mt <= 0 or mt >= _MAX_TOKENS_CAP:
        return False
    payload["max_tokens"] = min(mt * 2, _MAX_TOKENS_CAP)
    return True


def _require_url(cfg):
    """Base URL of the OpenAI-compatible API, validated (http/https only)."""
    url = str((cfg or {}).get("api_url") or "").strip()
    if not url:
        raise LLMError("model server URL is not set (Settings → Model connection)")
    if not _URL_RE.match(url):
        raise LLMError("model server URL must start with http:// or https://")
    return url.rstrip("/")


def _headers(cfg=None):
    """Request headers; Bearer key when set (OpenRouter, OpenAI etc.)."""
    h = {"Content-Type": "application/json"}
    key = str((cfg or {}).get("api_key") or "").strip()
    if key:
        h["Authorization"] = "Bearer " + key
    return h


def _post_json(url, payload, timeout=300, cfg=None, cancel=None):
    """One non-streaming completion request; returns the parsed JSON body.

    With `cancel` (a CancelToken) the whole request — connect, header wait,
    body read — runs on a worker thread while this one polls the stop flag.
    That matters because a non-streaming model server sends nothing until
    generation finishes, so the block sits inside urlopen() itself, before
    any response object (and its close()) exists to be interrupted."""
    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=body, headers=_headers(cfg))
    if cancel is None:
        with _OPENER.open(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))

    out = {}

    def _run():
        try:
            with _OPENER.open(req, timeout=timeout) as resp:
                # BE-8: stop landed during connect/header wait — nobody
                # needs the body; close and let the caller raise Cancelled.
                # Double-check mirrors _open_stream_response (the race
                # between the check and publishing resp on the token).
                if cancel.stopped.is_set():
                    return
                cancel.resp = resp  # stop also closes it, freeing the read
                if cancel.stopped.is_set():
                    cancel.resp = None
                    return
                try:
                    out["data"] = resp.read()
                finally:
                    cancel.resp = None
        except Exception as e:  # re-raised on the calling thread below
            out["err"] = e

    t = threading.Thread(target=_run, daemon=True, name="llm-post")
    t.start()
    while t.is_alive():
        if cancel.stopped.is_set():
            raise Cancelled("")
        t.join(0.2)
    if cancel.stopped.is_set():
        raise Cancelled("")
    if "err" in out:
        raise out["err"]
    return json.loads(out["data"].decode("utf-8"))


def list_models(cfg=None, force=False):
    """Server model list, or None when the server is unreachable.

    P2-01: the result — including a failure — is cached per (URL, API-key)
    for _MODELS_TTL seconds. /api/status polls every 15s, and without the
    cache a dead model server made every poll (and every state response)
    wait out the 5s timeout. force=True bypasses the cache: the settings
    "check connection" must always ask the server right now."""
    cfg = cfg or storage.config_store.get()
    try:
        url = _require_url(cfg) + "/models"
    except LLMError:
        return None
    ck = _models_cache_key(url, cfg)
    now = time.monotonic()
    if not force:
        hit = _models_cache.get(ck)
        if hit is not None and now - hit[0] < _MODELS_TTL:
            return hit[1]
    try:
        req = urllib.request.Request(url, headers=_headers(cfg))
        with _OPENER.open(req, timeout=5) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        result = [m.get("id", "?") for m in data.get("data", [])]
    except Exception:
        result = None
    # a single tuple assignment is atomic under the GIL — concurrent polls
    # may duplicate one fetch at worst, which the TTL also bounds
    _models_cache[ck] = (now, result)
    return result


# --- mock mode: the whole flow stays testable without a model ---


_EMBED_HINTS = ("embed", "bge", "e5", "gte", "nomic")


def embedding_model(cfg=None):
    """Pick an embedding model automatically from /models, else cfg.model."""
    cfg = cfg or storage.config_store.get()
    if cfg.get("mock"):
        return ""
    models = list_models(cfg) or []
    for mid in models:
        name = str(mid or "").lower()
        if any(hint in name for hint in _EMBED_HINTS):
            return str(mid)
    return str(cfg.get("model") or "").strip()


def embed_texts(texts, cfg=None, timeout=5, model=None):
    """POST /embeddings through the configured OpenAI-compatible server."""
    texts = list(texts or [])
    if not texts:
        return []
    cfg = cfg or storage.config_store.get()
    if cfg.get("mock"):
        raise EmbeddingError("mock mode")
    key = str(cfg.get("api_key") or "")
    try:
        url = _require_url(cfg) + "/embeddings"
    except LLMError as e:
        msg = str(e)
        if key:
            msg = msg.replace(key, "***")
        raise EmbeddingError(msg[:200]) from None
    model = model or embedding_model(cfg)
    payload = {"model": model, "input": texts}

    def _short(e):
        msg = str(e)
        if key:
            msg = msg.replace(key, "***")
        return msg[:200]

    try:
        data = _post_json(url, payload, timeout=timeout, cfg=cfg)
    except Exception as e:
        raise EmbeddingError(_short(e) or "embeddings request failed") from None
    if not isinstance(data, dict):
        raise EmbeddingError("invalid embeddings response")
    items = data.get("data")
    if not isinstance(items, list) or len(items) != len(texts):
        raise EmbeddingError("embeddings count mismatch")
    indexed = [
        isinstance(it, dict)
        and isinstance(it.get("index"), int)
        and not isinstance(it.get("index"), bool)
        for it in items
    ]
    if all(indexed):
        items = sorted(items, key=lambda it: it["index"])
    vectors = []
    dim = None
    for it in items:
        vec = it.get("embedding") if isinstance(it, dict) else None
        if not isinstance(vec, list) or not vec:
            raise EmbeddingError("invalid embedding vector")
        clean = []
        for v in vec:
            if isinstance(v, bool) or not isinstance(v, (int, float)):
                raise EmbeddingError("invalid embedding value")
            clean.append(float(v))
        if dim is None:
            dim = len(clean)
        elif len(clean) != dim:
            raise EmbeddingError("embedding dimensions differ")
        vectors.append(clean)
    return vectors


_LANG_AUTONYMS = {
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


def _output_language_line(lang):
    p = locale_pack.pack(lang)
    if not p or not p.get("extract_language_line"):
        return ""
    return "\n\n" + p["extract_language_line"].replace(
        "{language}", _LANG_AUTONYMS.get(locale_pack.normalize(lang), "English")
    )


def _content_text(content):
    """Plain text of an OpenAI message content (string or content parts)."""
    if isinstance(content, list):
        return " ".join(
            str(p.get("text") or "")
            for p in content
            if isinstance(p, dict) and p.get("type") == "text"
        )
    return str(content or "")


def _mock_reply(messages, cfg):
    """Deterministic reply without a model.

    Localized by the same "lang" setting as the rest of the app. Both variants
    carry the language-neutral "[mock]" marker, which is what the tests match
    on — so a test never depends on the interface language.
    """
    last_user = next(
        (
            _content_text(m.get("content"))
            for m in reversed(messages)
            if m["role"] == "user"
        ),
        "",
    )
    sys_len = sum(
        len(_content_text(m.get("content"))) for m in messages if m["role"] == "system"
    )
    lang = storage.story_lang(cfg)
    p = locale_pack.pack(lang)
    if p and p.get("mock_reply"):
        return (
            p["mock_reply"]
            .replace("{u}", str(len(last_user)))
            .replace("{s}", str(sys_len))
        )
    if lang == "ru":
        return (
            f"[mock] Я получил ваше сообщение ({len(last_user)} симв.) с учётом "
            f"системного контекста ({sys_len} симв., lorebook включён). "
            "Настоящий ответ появится, когда сервер модели запущен, а mock "
            "выключен в настройках."
        )
    return (
        f"[mock] I received your message ({len(last_user)} chars) with the "
        f"system context taken into account ({sys_len} chars, lorebook included). "
        "A real reply appears once the model server is running and mock is off "
        "in Settings."
    )


def _mock_chunks(text, size=32):
    """Splits a mock reply into word-aligned pieces — the UI streams mocks too."""
    chunks, cur = [], ""
    for word in text.split(" "):
        if len(cur) + len(word) + 1 > size and cur:
            chunks.append(cur + " ")
            cur = word
        else:
            cur = (cur + " " + word).strip()
    if cur:
        chunks.append(cur)
    return chunks or [text]


# Sampling parameters that are sent only when set and meaningful: older
# servers may not know some fields, and 0.0 defaults just add request noise.
_OPTIONAL_SAMPLING = ("top_p", "presence_penalty", "frequency_penalty")


def build_payload(messages, cfg, stream=False):
    """Builds the request body for the OpenAI-compatible API.

    A separate function for testability; it also owns the logic of
    "never send parameters the server may not support"."""
    payload = {
        "model": cfg.get("model") or "local-model",
        "messages": messages,
        "temperature": float(cfg.get("temperature", 0.9)),
        "max_tokens": int(cfg.get("max_tokens", 1024)),
        "stream": bool(stream),
    }
    for key in _OPTIONAL_SAMPLING:
        value = cfg.get(key)
        if value is not None and float(value) > 0:
            payload[key] = float(value)
    # reasoning ("thinking") parameter — only for model families that
    # recognize it, only when the setting is meaningful (see reasoning.py)
    reasoning.apply_params(payload, cfg)
    return payload


def _http_error_detail(e):
    """The model server reports the cause itself (no VRAM, model not loaded…)."""
    try:
        detail = json.loads(e.read().decode("utf-8"))
        return detail.get("error", {}).get("message", str(e))
    except Exception:
        return str(e)


def _extract_completion(data):
    """Text of a non-streaming completion."""
    return data["choices"][0]["message"]["content"]


def _extract_delta(chunk):
    """Text piece of a streaming chunk (delta first, message as fallback)."""
    try:
        choice = (chunk.get("choices") or [{}])[0]
        piece = (choice.get("delta") or {}).get("content")
        if piece is None:
            piece = (choice.get("message") or {}).get("content")
        return piece or ""
    except (AttributeError, IndexError, TypeError):
        return ""


def _open_stream_response(req, timeout, cancel):
    """Open a stream response, staying cancellable while waiting for headers.

    A reasoning model can sit silent for a long time before the first token,
    so the connect + header wait itself must honour stop. With `cancel`, the
    blocking urlopen() runs on a worker thread while this thread polls the
    stop flag; the late-arriving response is closed by the worker."""
    if cancel is None:
        return _OPENER.open(req, timeout=timeout)
    out = {}
    ready = threading.Event()

    def _open():
        try:
            resp = _OPENER.open(req, timeout=timeout)
        except Exception as e:  # re-raised on the calling thread
            out["err"] = e
            ready.set()
            return
        if cancel.stopped.is_set():
            try:
                resp.close()
            except Exception:
                pass
            ready.set()
            return
        cancel.resp = resp
        # close the tiny race where stop landed between the check above and
        # publishing the response on the token
        if cancel.stopped.is_set():
            try:
                resp.close()
            except Exception:
                pass
            if cancel.resp is resp:
                cancel.resp = None
            ready.set()
            return
        out["resp"] = resp
        ready.set()

    t = threading.Thread(target=_open, daemon=True, name="llm-stream-open")
    t.start()
    while not ready.is_set():
        if cancel.stopped.is_set():
            raise Cancelled("")
        ready.wait(0.1)
    if cancel.stopped.is_set():
        resp = out.get("resp")
        if resp is not None:
            try:
                resp.close()
            except Exception:
                pass
        raise Cancelled("")
    if "err" in out:
        raise out["err"]
    return out["resp"]


def _read_body_cancellable(resp, cancel):
    """resp.read() that notices a stop even while the server is silent."""
    if cancel is None:
        return resp.read()
    out = queue.Queue()

    def _reader():
        try:
            out.put((True, resp.read()))
        except Exception as e:
            out.put((False, e))

    threading.Thread(target=_reader, daemon=True, name="llm-stream-body").start()
    while True:
        if cancel.stopped.is_set():
            try:
                resp.close()
            except Exception:
                pass
            raise Cancelled("")
        try:
            ok, value = out.get(timeout=0.1)
        except queue.Empty:
            continue
        if ok:
            return value
        if cancel.stopped.is_set():
            raise Cancelled("")
        raise value


def _iter_lines_cancellable(resp, cancel):
    """Iterate response lines without blocking stop on a silent model."""
    if cancel is None:
        yield from resp
        return
    out = queue.Queue()

    def _reader():
        try:
            for raw in resp:
                if cancel.stopped.is_set():
                    break
                out.put((True, raw))
        except Exception as e:
            if not cancel.stopped.is_set():
                out.put((False, e))
        finally:
            out.put(None)

    threading.Thread(target=_reader, daemon=True, name="llm-stream-read").start()
    while True:
        if cancel.stopped.is_set():
            try:
                resp.close()
            except Exception:
                pass
            raise Cancelled("")
        try:
            item = out.get(timeout=0.1)
        except queue.Empty:
            continue
        if item is None:
            return
        ok, value = item
        if not ok:
            if cancel.stopped.is_set():
                raise Cancelled("")
            raise value
        yield value


def _stream_request(url, payload, timeout, cfg, on_delta, cancel=None):
    """One streaming request. Returns the full accumulated text.

    `cancel` (a CancelToken) lets POST /api/stop interrupt the whole call —
    connect/header wait, body read and mid-stream tokens — closing the
    response and raising Cancelled with whatever text was already received."""
    req = urllib.request.Request(
        url, data=json.dumps(payload).encode("utf-8"), headers=_headers(cfg)
    )
    resp = _open_stream_response(req, timeout, cancel)
    with resp:
        try:
            ctype = (resp.headers.get("Content-Type") or "").lower()
            if "text/event-stream" not in ctype:
                # Server ignored "stream" and answered with plain JSON — accept it.
                try:
                    body = _read_body_cancellable(resp, cancel)
                except Exception:
                    if cancel is not None and cancel.stopped.is_set():
                        raise Cancelled("") from None
                    raise
                if cancel is not None and cancel.stopped.is_set():
                    raise Cancelled("")
                parsed = json.loads(body.decode("utf-8"))
                set_last_finish_reason(_extract_finish_reason(parsed))
                text = _extract_completion(parsed)
                if text:
                    on_delta(text)
                return text
            parts = []
            set_last_finish_reason("")
            try:
                for raw in _iter_lines_cancellable(resp, cancel):
                    if cancel is not None and cancel.stopped.is_set():
                        break
                    line = raw.decode("utf-8", "replace").strip()
                    if not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    if data == "[DONE]":
                        break
                    try:
                        chunk = json.loads(data)
                    except json.JSONDecodeError:
                        continue  # tolerate keep-alive comments and partial frames
                    finish = _extract_finish_reason(chunk)
                    if finish:
                        set_last_finish_reason(finish)
                    piece = _extract_delta(chunk)
                    if piece:
                        parts.append(piece)
                        on_delta(piece)
            except Exception:
                # a closed response (cancel) surfaces as a read error — treat
                # it as cancellation, not as a model failure
                if not (cancel is not None and cancel.stopped.is_set()):
                    raise
            if cancel is not None and cancel.stopped.is_set():
                raise Cancelled("".join(parts))
            return "".join(parts)
        finally:
            if cancel is not None and cancel.resp is resp:
                cancel.resp = None


def chat(
    messages: Sequence[Mapping[str, object]],
    cfg: Mapping[str, object] | None = None,
    retries: int = 3,
    timeout: float = 300,
    cancel: "CancelToken | None" = None,
) -> str:
    """messages: [{role, content}]. Returns the reply text. Retries with backoff.

    `cancel` (a CancelToken) lets POST /api/stop interrupt a blocked request:
    without it a slow non-streaming completion would sit on the generation
    lock (retries + backoff included) long after the user pressed stop. When
    no token is passed, the ambient one installed by api.handle is used."""
    if cancel is None:
        cancel = getattr(_ambient, "token", None)
    cfg = cfg or storage.config_store.get()
    if cancel is not None and cancel.stopped.is_set():
        raise Cancelled("")
    if cfg.get("mock"):
        storage.log_operation("llm_mock", f"{len(messages)} msgs")
        set_last_finish_reason("stop")
        return _mock_reply(messages, cfg)

    url = _require_url(cfg) + "/chat/completions"
    payload = build_payload(messages, cfg, stream=False)
    last_err = None
    set_last_finish_reason("")
    for attempt in range(retries):
        try:
            data = _post_json(url, payload, timeout=timeout, cfg=cfg, cancel=cancel)
            set_last_finish_reason(_extract_finish_reason(data))
            text = _extract_completion(data)
            if not str(text or "").strip():
                # thinking models can spend the whole budget on reasoning and
                # leave content empty — give them a bigger budget and retry
                grown = _grow_max_tokens(payload)
                if grown:
                    storage.log_operation(
                        "llm_empty_retry",
                        f"attempt={attempt} max_tokens={payload['max_tokens']}",
                    )
                    continue
            storage.log_operation("llm_ok", f"attempt={attempt}")
            return text
        except urllib.error.HTTPError as e:
            last_err = _http_error_detail(e)
            storage.log_operation("llm_err", f"HTTP {e.code}: {last_err}")
            if e.code in (400, 401, 403, 404):  # retries are pointless for these
                break
            _backoff(attempt, cancel)
        except Cancelled:
            raise  # a user stop is not a retryable failure
        except Exception as e:  # network/timeout/malformed response
            last_err = f"{type(e).__name__}: {e}"
            storage.log_operation("llm_err", last_err)
            _backoff(attempt, cancel)
        # stop pressed while we slept or between retries: do not burn another
        # full timeout on an attempt nobody wants anymore
        if cancel is not None and cancel.stopped.is_set():
            raise Cancelled("")
    raise LLMError(f"Model server unreachable after {retries} attempts: {last_err}")


def stream_chat(
    messages: Sequence[Mapping[str, object]],
    cfg: Mapping[str, object] | None = None,
    on_delta: Callable[[str], None] | None = None,
    timeout: float = 300,
    retries: int = 3,
    cancel: "CancelToken | None" = None,
) -> str:
    """Streams a completion: on_delta(text_piece) per token, returns full text.

    Mock mode streams in small chunks so the UI behaves identically. On a
    "streaming unsupported" HTTP error before the first token, falls back to a
    plain completion and emits it as a single delta. `cancel` (a CancelToken)
    interrupts the stream — Cancelled carries the partial text."""
    cfg = cfg or storage.config_store.get()
    on_delta = on_delta or (lambda _t: None)
    if cfg.get("mock"):
        text = _mock_reply(messages, cfg)
        storage.log_operation("llm_mock_stream", f"{len(messages)} msgs")
        set_last_finish_reason("stop")
        parts: list[str] = []
        for piece in _mock_chunks(text):
            if cancel is not None and cancel.stopped.is_set():
                raise Cancelled("".join(parts))
            parts.append(piece)
            on_delta(piece)
        return text

    url = _require_url(cfg) + "/chat/completions"
    payload = build_payload(messages, cfg, stream=True)
    emitted = {"flag": False}
    set_last_finish_reason("")

    def _emit(piece):
        emitted["flag"] = True
        on_delta(piece)

    last_err = None
    for attempt in range(retries):
        try:
            text = _stream_request(url, payload, timeout, cfg, _emit, cancel)
            if not str(text or "").strip() and not emitted["flag"]:
                # empty content (thinking ate the budget) — no token was shown
                # to the user, so a bigger-budget retry is safe and invisible
                if _grow_max_tokens(payload):
                    storage.log_operation(
                        "llm_stream_empty_retry",
                        f"attempt={attempt} max_tokens={payload['max_tokens']}",
                    )
                    continue
            storage.log_operation("llm_stream_ok", f"attempt={attempt}")
            return text
        except urllib.error.HTTPError as e:
            last_err = _http_error_detail(e)
            storage.log_operation("llm_stream_err", f"HTTP {e.code}: {last_err}")
            if not emitted["flag"] and e.code in (400, 404, 415, 422):
                # The server rejects streaming (or the payload) — one plain
                # completion fallback so the app works with any server.
                text = chat(messages, cfg, retries=2, timeout=timeout, cancel=cancel)
                _emit(text)
                return text
            if e.code in (400, 401, 403, 404):
                break
        except Cancelled:
            raise  # a user stop is not a retryable failure
        except Exception as e:
            last_err = f"{type(e).__name__}: {e}"
            storage.log_operation("llm_stream_err", last_err)
        if emitted["flag"]:
            break  # partial text already shown — a retry would duplicate it
        _backoff(attempt, cancel)
    raise LLMError(f"Model server unreachable: {last_err}")


# --- model-powered text transformations ---


# Input budget of ONE summarization call. Longer transcripts are compressed
# piece by piece (map-reduce) instead of being silently cut: commit_story
# with clear_after=True deletes the whole history right after summarizing,
# so a dropped tail would be unrecoverable data loss.
SUMMARIZE_INPUT_CHARS = 12000


def _split_transcript(text, budget):
    """Greedily pack whole transcript lines into <=budget pieces, order kept.
    A single over-long line is hard-split (never dropped)."""
    pieces = []
    cur = ""
    for raw_line in text.splitlines(keepends=True):
        line = raw_line
        while len(line) > budget:
            if cur:
                pieces.append(cur)
                cur = ""
            pieces.append(line[:budget])
            line = line[budget:]
        if cur and len(cur) + len(line) > budget:
            pieces.append(cur)
            cur = ""
        cur += line
    if cur:
        pieces.append(cur)
    return pieces


def summarize(text, cfg=None):
    """Compresses a conversation transcript into a story chapter.

    The chapter enters the context as a chronicle — its color decides how
    vividly the model continues. Hence we ask it to keep not just the facts
    but the atmosphere, key lines of dialogue and emotional turning points.

    Transcripts over SUMMARIZE_INPUT_CHARS are summarized in ordered pieces
    and the partial chapters are then compressed again (map-reduce), so the
    tail of a long history is never silently lost before clear_after.
    """
    text = str(text or "")
    rounds = 0
    while len(text) > SUMMARIZE_INPUT_CHARS:
        rounds += 1
        if rounds > 4:
            # A model whose "summaries" never shrink would loop forever;
            # refuse loudly instead of spinning or dropping the tail.
            raise LLMError("summarize: transcript does not compress")
        partials = []
        for piece in _split_transcript(text, SUMMARIZE_INPUT_CHARS):
            part = _summarize_once(piece, cfg).strip()
            if part:
                partials.append(part)
        if not partials:
            return ""
        text = "\n\n".join(partials)
    return _summarize_once(text, cfg)


def _summarize_once(text, cfg=None):
    """One summarization call; the input must already fit the budget."""
    lang = storage.story_lang(cfg)
    p = locale_pack.pack(lang)
    if p and p.get("summarize_prompt"):
        prompt = p["summarize_prompt"].replace("{text}", text)
    elif lang == "ru":
        prompt = (
            "Сожми следующий фрагмент истории в главу из 5-9 предложений. Пиши в "
            "прошедшем времени от третьего лица, без вступлений и заголовков.\n\n"
            "Сохрани:\n"
            "- все события и факты в точном порядке;\n"
            "- имена, предметы и места — называй их же словами;\n"
            "- 1-2 самые яркие реплики героев (в кавычках);\n"
            "- атмосферу сцены: одну сенсорную деталь (звук, свет, запах, фактуру) "
            "на каждую важную локацию;\n"
            "- эмоциональный перелом: чем закончилась глава и что повисло в воздухе.\n\n"
            "Не превращай в сухой пересказ: глава должна читаться как маленькая "
            "история, а не как протокол.\n\n" + text
        )
    else:
        prompt = (
            "Compress the following story fragment into a chapter of 5-9 "
            "sentences. Write in the past tense, third person, without "
            "prefaces or headings.\n\n"
            "Keep:\n"
            "- all events and facts in exact order;\n"
            "- names, items and places — use their very words;\n"
            "- the 1-2 most vivid hero lines (in quotes);\n"
            "- the atmosphere of the scene: one sensory detail (sound, light, "
            "smell, texture) per important location;\n"
            "- the emotional turn: how the chapter ended and what hung in the air.\n\n"
            "Do not turn it into a dry recap: the chapter must read like a small "
            "story, not a protocol.\n\n" + text
        )
    msgs = [{"role": "user", "content": prompt}]
    return chat(msgs, cfg)


def summarize_recap(existing, new_text, cfg=None):
    """Updates the automatic story recap: old recap + new events → 5–12
    sentences. The input is capped at 12000 characters alongside summarize();
    callers handle empty answers and errors."""
    lang = storage.story_lang(cfg)
    existing = str(existing or "").strip()
    new_text = str(new_text or "").strip()
    p = locale_pack.pack(lang)
    if p and p.get("summarize_recap_head"):
        head = p["summarize_recap_head"]
        old_label = p.get("summarize_recap_old_label", "Old recap:")
        new_label = p.get("summarize_recap_new_label", "New events:")
    elif lang == "ru":
        head = (
            "Обнови пересказ истории: сохрани важные факты, имена, места, "
            "эмоциональные повороты из старого пересказа и добавь новые события. "
            "Верни 5–12 предложений, без заголовков и пояснений."
        )
        old_label, new_label = "Старый пересказ:", "Новые события:"
    else:
        head = (
            "Update the story recap: keep the important facts, names, places and "
            "emotional turns from the old recap and add the new events. Return "
            "5–12 sentences, without headings or explanations."
        )
        old_label, new_label = "Old recap:", "New events:"
    body = ""
    if existing:
        body += f"{old_label}\n{existing}\n\n"
    body += f"{new_label}\n{new_text}"
    prompt = head + "\n\n" + body[:SUMMARIZE_INPUT_CHARS]
    msgs = [{"role": "user", "content": prompt}]
    reply = chat(msgs, cfg)
    return str(reply or "").strip()


def _repair_json_array(text):
    """Extracts as many complete JSON objects {"title": ...} as possible from
    truncated/garbled model output. Tolerant of mid-sentence cutoffs."""
    entries = []
    i = 0
    n = len(text)
    while i < n:
        start = text.find("{", i)
        if start == -1:
            break
        depth = 0
        in_str = False
        esc = False
        closed = False
        for j in range(start, n):
            c = text[j]
            if esc:
                esc = False
                continue
            if c == "\\" and in_str:
                esc = True
                continue
            if c == '"':
                in_str = not in_str
                continue
            if in_str:
                continue
            if c == "{":
                depth += 1
            elif c == "}":
                depth -= 1
                if depth == 0:
                    try:
                        obj = json.loads(text[start : j + 1])
                        if isinstance(obj, dict) and _entry_title(obj):
                            entries.append(obj)
                    except json.JSONDecodeError:
                        pass
                    i = j + 1
                    closed = True
                    break
        if not closed:
            break  # the array was cut off — the rest is unrecoverable
    return entries


def _entry_title(obj):
    """Title of a parsed entry; small models sometimes answer {"name": ...} —
    accept that as the heading and normalise it in place. "" when neither."""
    t = str(obj.get("title") or "").strip()
    if not t:
        t = str(obj.get("name") or "").strip()
        if t:
            obj["title"] = t
    return t


def _parse_entries_json(text):
    """Extracts the JSON array of entries from model output; [] on failure."""
    start, end = text.find("["), text.rfind("]")
    if start != -1 and end > start:
        try:
            arr = json.loads(text[start : end + 1])
            if isinstance(arr, list) and arr:
                return [e for e in arr if isinstance(e, dict) and _entry_title(e)]
        except json.JSONDecodeError:
            pass
    return _repair_json_array(text)


def extract_entries(source_text, cfg=None, max_entries=8, known="", existing=None):
    """Extracts new facts and updates to existing world entries as JSON.

    Used in two places: the wizard free chat and the "update lorebook" button
    in the chat view. Returns a list of dicts {title, keys, content}.
    In mock mode or on unparseable output it returns [] (never raises).
    `known` briefly lists existing lorebook titles; `existing` is the full
    entry list — the wizard may autonomously revise existing characters and
    world entries when the plot or facts change.
    """
    cfg = cfg or storage.config_store.get()
    if cfg.get("mock"):
        return []
    lang = storage.story_lang(cfg)
    existing_block = ""
    if existing:
        lines = []
        for e in list(existing)[:30]:
            if not isinstance(e, dict):
                continue
            title = str(e.get("title") or "").strip()
            content = " ".join(str(e.get("content") or "").split())
            if title:
                lines.append(f"- {title}: {content[:280]}")
        if lines:
            existing_block = "\n".join(lines)
    if lang == "ru":
        known_line = ""
        if known:
            known_line = (
                "Уже есть в мире: " + known + ".\n"
                "Новые детали про эти записи нельзя игнорировать — верни запись "
                "с тем же title и обновлённым content, она заменит существующую.\n"
            )
        existing_line = ""
        if existing_block:
            existing_line = (
                "Текущие записи лорбука (их можно и нужно обновлять самому, "
                "если диалог меняет факты, характер персонажа, отношения, "
                "состояние мира или сюжет):\n" + existing_block + "\n"
                "Правила обновления:\n"
                "- если новые факты дополняют, меняют или опровергают существующую "
                "запись — верни её с тем же title и ПОЛНЫМ обновлённым content "
                "(перепиши связно, не дублируй и не просто приклеивай текст);\n"
                "- если событие сюжета меняет персонажа или мир — обнови затронутые "
                "записи по своему усмотрению, даже если пользователь не просил явно;\n"
                "- если появился новый персонаж, место, правило или событие — добавь "
                "новую запись;\n"
            )
        prompt = (
            "Ниже — фрагмент диалога (User: — пользователь, Wizard:/Narrator: — "
            "ассистент) о его вымышленном мире: сеттинг, персонажи, места, правила, "
            "сюжет. Извлеки ВСЕ новые факты, которые пользователь сообщил ИЛИ "
            'подтвердил слова ассистента ("да, верно" — это подтверждение последнего '
            "предложения ассистента).\n"
            "Ответ — строго JSON-массив объектов с полями title, keys, content:\n"
            '[{"title": "<заголовок>", "keys": ["<ключ>", "<синоним>"], '
            '"content": "<факт из диалога>"}]\n'
            "Это только схема формата, а не пример содержания: не переноси слова "
            "из угловых скобок в ответ.\n" + known_line + existing_line + "Правила:\n"
            f"- не больше {max_entries} записей, каждая — один аспект (персонаж, место, "
            "предмет, правило мира, событие);\n"
            "- title — короткий заголовок; keys — 2-5 триггерных слов в нижнем регистре;\n"
            "- content — сжатое, но точное описание факта (2-5 предложений), дополненное "
            "логичными деталями мира, если они явно следуют из сказанного;\n"
            "- НЕ придумывай факты, персонажей, места, предметы или события, которых "
            "нет в диалоге; если пользователь ещё не назвал персонажа — не создавай "
            "запись о персонаже; схема ответа выше — не источник фактов;\n"
            "- не дублируй общий смысл в разных записях;\n"
            "- НЕ создавай дубль: если факт относится к уже существующей записи или карточке персонажа, верни её точный title из списка и обновлённый content;\n"
            "- если пользователь явно описывает НОВОГО персонажа с тем же именем, что уже существует, не перезаписывай существующую запись и не создавай дубль с тем же title — пропусти этот факт, чтобы ассистент попросил пользователя выбрать другое имя;\n"
            "- если новых фактов действительно нет — верни [].\n"
            "Ответ начинай сразу с символа [ и заканчивай ]. Никакого текста вокруг JSON-массива.\n\n"
            "Текст диалога:\n" + source_text[:10000]
        )
        sys_msg = (
            "Ты — внимательный хранитель библии вымышленного мира: извлекай "
            "новые факты и сам обновляй существующие записи, когда сюжет или "
            "характеры меняются. Отвечай строго JSON-массивом, без пояснений и "
            "без markdown."
        )
    else:
        known_line = ""
        if known:
            known_line = (
                "Already in the world: " + known + ".\n"
                "Do not ignore new details about these — return the entry with "
                "the same title and the revised content; it replaces the existing entry.\n"
            )
        existing_line = ""
        if existing_block:
            existing_line = (
                "Current lorebook entries (you may and should update them yourself "
                "when the dialogue changes facts, a character, relationships, the "
                "world state or the plot):\n" + existing_block + "\n"
                "Update rules:\n"
                "- if new facts add to, change or contradict an existing entry, return "
                "it with the same title and the FULL revised content (rewrite it "
                "coherently; do not duplicate or merely append);\n"
                "- if a plot event changes a character or the world, update the affected "
                "entries at your own discretion even if the user did not ask explicitly;\n"
                "- if a new character, place, rule or event appears, add a new entry;\n"
            )
        prompt = (
            "Below is a dialogue fragment (User: — the user, Wizard:/Narrator: — the "
            "assistant) about the user's fictional world: setting, characters, places, "
            "rules, plot. Extract ALL new facts the user stated OR confirmed with the "
            "assistant's words (\"yes, right\" confirms the assistant's last proposal).\n"
            "Answer with a strict JSON array of objects with fields title, keys, content:\n"
            '[{"title": "<heading>", "keys": ["<keyword>", "<synonym>"], '
            '"content": "<fact from the dialogue>"}]\n'
            "This is only the response schema, not an example of content: do not copy "
            "the bracketed placeholders into the answer.\n"
            + known_line
            + existing_line
            + "Rules:\n"
            f"- at most {max_entries} entries, each covering one aspect (character, place, "
            "item, world rule, event);\n"
            "- title — a short heading; keys — 2-5 trigger words in lowercase;\n"
            "- content — a compressed but accurate description of the fact (2-5 sentences), "
            "supplemented with logical world details only if they clearly follow from it;\n"
            "- do NOT invent facts, characters, places, items or events absent from the "
            "dialogue; if the user has not named a character yet, do not create a "
            "character entry; the response schema above is not a source of facts;\n"
            "- do not duplicate the same meaning across entries;\n"
            "- NEVER create a duplicate: if a fact belongs to an existing entry or character "
            "card, return its exact title from the list with the revised content;\n"
            "- if the user clearly describes a NEW character whose name already exists, do "
            "not overwrite the existing record and do not create a twin with the same title "
            "— skip that fact so the assistant asks the user for a different name;\n"
            "- if there are truly no new facts — return [].\n"
            "Start the answer with the [ character and end with ]. No text around the JSON array.\n\n"
            "Dialogue:\n" + source_text[:10000]
        )
        sys_msg = (
            "You are a careful keeper of a fictional-world bible: extract new facts "
            "and update existing entries yourself when the plot or characters change. "
            "Answer with a strict JSON array only — no explanations, no markdown."
        )
    p = locale_pack.pack(lang)
    lang_name = _LANG_AUTONYMS.get(lang, "English")
    if p and p.get("extract_language_line"):
        prompt += "\n\n" + p["extract_language_line"].replace("{language}", lang_name)
    ncfg = dict(cfg)
    ncfg["max_tokens"] = max(int(ncfg.get("max_tokens", 1024)), 2048)
    ncfg["temperature"] = 0.3
    # repetition penalties fight structured output: every entry repeats the
    # same JSON keys, and the penalty pushes the model away from that format
    ncfg["frequency_penalty"] = 0
    ncfg["presence_penalty"] = 0
    msgs = [{"role": "system", "content": sys_msg}, {"role": "user", "content": prompt}]
    try:
        text = chat(msgs, ncfg)
    except LLMError:
        return []
    entries = _parse_entries_json(text)
    if entries:
        return entries[:max_entries]
    # the model answered but nothing parseable came of it — leave a trace of
    # what it actually said, then nudge it once more (a substantial text
    # rarely holds zero facts; a short one is not worth a second call)
    storage.log_operation("extract_empty", (text or "")[:400].replace("\n", " "))
    if len(source_text.strip()) <= 120:
        return []
    try:
        text = chat(
            msgs[:1]
            + [
                {
                    "role": "user",
                    "content": prompt
                    + (
                        "\n\nНапоминание: ответь СТРОГО JSON-массивом, который начинается "
                        "с [ и заканчивается ]. Есть ли в тексте утверждения о мире? "
                        "Верни их."
                        if lang == "ru"
                        else "\n\nReminder: answer with a STRICT JSON array starting with [ "
                        "and ending with ]. Does the text contain statements about the "
                        "world? Return them."
                    ),
                }
            ],
            ncfg,
        )
    except LLMError:
        return []
    entries = _parse_entries_json(text)
    if not entries:
        storage.log_operation("extract_empty2", (text or "")[:400].replace("\n", " "))
    return entries[:max_entries]


def normalize_wizard(raw_text, cfg=None):
    """Asks the model to turn draft wizard notes into JSON lorebook entries."""
    cfg = cfg or storage.config_store.get()
    lang = storage.story_lang(cfg)
    if lang == "ru":
        prompt = (
            "Ниже черновые заметки пользователя о вымышленном мире для lorebook. "
            "Преврати их в JSON-массив записей вида:\n"
            '[{"title": "...", "keys": ["ключевые слова", ...], "content": "..."}]\n'
            "Правила: 5-15 записей; каждая — один аспект (персонаж, место, предмет, правило мира); "
            "keys — короткие триггерные слова для активации записи; content — сжатое описание; "
            "ничего лишнего, только JSON-массив, без markdown и пояснений.\n\nЧерновик:\n"
            + raw_text[:12000]
        )
    else:
        prompt = (
            "Below are the user's draft notes about a fictional world for the lorebook. "
            "Turn them into a JSON array of entries shaped like:\n"
            '[{"title": "...", "keys": ["keywords", ...], "content": "..."}]\n'
            "Rules: 5-15 entries; each covers one aspect (character, place, item, world rule); "
            "keys — short trigger words that activate the entry; content — a compressed "
            "description; nothing else, JSON array only, no markdown or explanations.\n\nDraft:\n"
            + raw_text[:12000]
        )
    # normalization needs more tokens than a regular chat reply
    prompt += _output_language_line(lang)
    ncfg = dict(cfg)
    ncfg["max_tokens"] = max(int(ncfg.get("max_tokens", 1024)), 4096)
    ncfg["temperature"] = min(float(ncfg.get("temperature", 0.7)), 0.5)
    # repetition penalties fight structured output (same as extract_entries)
    ncfg["frequency_penalty"] = 0
    ncfg["presence_penalty"] = 0
    text = chat([{"role": "user", "content": prompt}], ncfg)
    # 1) as-is, 2) repair a truncated array, 3) fallback — lose nothing
    entries = _parse_entries_json(text)
    if entries:
        return entries
    p = locale_pack.pack(lang)
    if p and p.get("wizard_draft_title"):
        fallback_title = p["wizard_draft_title"]
    else:
        fallback_title = "Wizard (draft)" if lang == "en" else "Мастер (черновик)"
    return [{"title": fallback_title, "keys": [], "content": raw_text}]


# The character-card skill fills the SillyTavern V2 spec fields (the persona
# layer); the model only ever proposes them, the user confirms in the editor.
_CARD_FIELDS = (
    "name",
    "description",
    "personality",
    "scenario",
    "first_mes",
    "mes_example",
    "creator_notes",
)


def character_card(raw_text, cfg=None, name=""):
    """Drafts SillyTavern V2 card fields from wizard notes/dialogue.

    Optional `name` focuses the draft on one mentioned character.
    Returns a plain dict of known spec fields (tags included). Mock mode and
    unparseable output degrade to a description-only draft — never raises.
    """
    cfg = cfg or storage.config_store.get()
    name = str(name or "").strip()[:120]
    if cfg.get("mock"):
        draft = {"description": raw_text[:4000]}
        if name:
            draft["name"] = name
        return draft
    lang = storage.story_lang(cfg)
    target_ru = (
        f" Выбери именно персонажа «{name}»."
        if name
        else " Одного самого выраженного персонажа из материалов."
    )
    target_en = (
        f" Focus specifically on the character named “{name}”."
        if name
        else " For the most prominent character in the notes."
    )
    if lang == "ru":
        prompt = (
            "Ниже — материалы пользователя о вымышленном мире и его жителях. "
            "Составь карточку персонажа (SillyTavern V2)." + target_ru + " "
            "Ответ — строго JSON-объект:\n"
            '{"name": "...", "description": "...", "personality": "...", '
            '"scenario": "...", "first_mes": "...", "mes_example": "...", '
            '"tags": ["..."]}\n'
            "Правила: description — внешность и факты (3-6 предложений); "
            "personality — черт характера и манера речи; scenario — обстановка, "
            "в которой герой появляется в истории; first_mes — первое сообщение "
            "от лица персонажа; mes_example — 1-2 примера диалога; всё на языке "
            "материалов; если поля нет в материалах — оставь пустой строкой; "
            "ничего лишнего, только JSON, без markdown и пояснений.\n\nМатериалы:\n"
            + raw_text[:12000]
        )
    else:
        prompt = (
            "Below are the user's notes about a fictional world and its people. "
            "Draft one character card (SillyTavern V2)." + target_en + " "
            "Answer with a strict JSON object:\n"
            '{"name": "...", "description": "...", "personality": "...", '
            '"scenario": "...", "first_mes": "...", "mes_example": "...", '
            '"tags": ["..."]}\n'
            "Rules: description — looks and facts (3-6 sentences); "
            "personality — traits and manner of speech; scenario — the situation "
            "the hero appears in; first_mes — the opening message in the "
            "character's voice; mes_example — 1-2 sample dialogue turns; write "
            "in the language of the notes; if a field has no source material, "
            "leave it an empty string; nothing else, JSON only, no markdown.\n\nNotes:\n"
            + raw_text[:12000]
        )
    prompt += _output_language_line(lang)
    ncfg = dict(cfg)
    ncfg["max_tokens"] = max(int(ncfg.get("max_tokens", 1024)), 4096)
    ncfg["temperature"] = min(float(ncfg.get("temperature", 0.7)), 0.5)
    # repetition penalties fight structured output (same as extract_entries)
    ncfg["frequency_penalty"] = 0
    ncfg["presence_penalty"] = 0
    text = chat([{"role": "user", "content": prompt}], ncfg)
    draft = _parse_card_json(text)
    if draft:
        return draft
    return {"description": raw_text[:4000]}


def edit_character_card(current, instruction, raw_text="", cfg=None):
    """Updates an existing character card from a user's request.

    `current` is the card's data object. Returns a dict of updated allowed
    card fields (merged over the current card by the caller). Mock mode and
    unparseable output degrade to a deterministic edit — never destroys the
    existing card.
    """
    cfg = cfg or storage.config_store.get()
    data = {}
    if isinstance(current, dict):
        for k in _CARD_FIELDS:
            if k in current:
                data[k] = current[k]
        if isinstance(current.get("tags"), list):
            data["tags"] = list(current["tags"])
    instruction = str(instruction or "").strip()[:4000]
    if cfg.get("mock"):
        out = dict(data)
        m = re.search(
            r"(?:замени|заменить|поменяй|поменять|change|replace)\s+(.+?)\s+"
            r"(?:на|with)\s+(.+)",
            instruction,
            re.IGNORECASE,
        )
        if m:
            old = m.group(1).strip(" \"'«»")
            new = m.group(2).strip(" \"'«»")
            for key in (
                "description",
                "personality",
                "scenario",
                "first_mes",
                "mes_example",
                "creator_notes",
            ):
                val = str(out.get(key) or "")
                if old and old in val:
                    out[key] = val.replace(old, new)
            return out
        detail = (
            instruction.split(":", 1)[1].strip() if ":" in instruction else instruction
        )
        if detail:
            old = str(out.get("description") or "").strip()
            out["description"] = (old + ("\n" if old else "") + detail).strip()
        return out
    lang = storage.story_lang(cfg)
    context = str(raw_text or "").strip()[:6000]
    current_json = json.dumps(data, ensure_ascii=False, indent=1)
    if lang == "ru":
        prompt = (
            "Ниже — существующая карточка персонажа (SillyTavern V2) и запрос "
            "пользователя на её изменение. Обнови карточку по запросу.\n"
            "Верни строго JSON-объект с полями карточки: name, description, "
            "personality, scenario, first_mes, mes_example, creator_notes, tags. "
            "Сохраняй поля и факты, которых запрос не касается; заполняй пустые "
            "поля, если для них есть материал в контексте; пиши на языке "
            "материалов; без markdown и пояснений.\n\n"
            "Текущая карточка:\n" + current_json + "\n\n"
            "Запрос пользователя:\n" + instruction + "\n\n"
            "Контекст мира и предыдущего диалога:\n" + context
        )
    else:
        prompt = (
            "Below is an existing character card (SillyTavern V2) and the user's "
            "request to change it. Update the card according to the request.\n"
            "Answer with a strict JSON object with card fields: name, description, "
            "personality, scenario, first_mes, mes_example, creator_notes, tags. "
            "Preserve fields and facts the request does not touch; fill empty "
            "fields if the context has material for them; write in the language "
            "of the material; no markdown, no explanations.\n\n"
            "Current card:\n" + current_json + "\n\n"
            "User request:\n" + instruction + "\n\n"
            "World and dialogue context:\n" + context
        )
    prompt += _output_language_line(lang)
    ncfg = dict(cfg)
    ncfg["max_tokens"] = max(int(ncfg.get("max_tokens", 1024)), 4096)
    ncfg["temperature"] = min(float(ncfg.get("temperature", 0.7)), 0.5)
    ncfg["frequency_penalty"] = 0
    ncfg["presence_penalty"] = 0
    text = chat([{"role": "user", "content": prompt}], ncfg)
    patch = _parse_card_json(text)
    if patch.get("name") is not None and not str(patch.get("name")).strip():
        patch.pop("name", None)
    return patch


def _parse_card_json(text):
    """Extracts the JSON object of card fields from model output; {} on fail."""
    start, end = text.find("{"), text.rfind("}")
    if start != -1 and end > start:
        try:
            obj = json.loads(text[start : end + 1])
        except json.JSONDecodeError:
            return {}
        if isinstance(obj, dict):
            out = {k: obj[k] for k in _CARD_FIELDS if k in obj}
            if isinstance(obj.get("tags"), list):
                out["tags"] = obj["tags"]
            return out
    return {}
