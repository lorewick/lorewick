"""Derived semantic memory index: chunking, embeddings sync, hybrid search.

The index is a rebuildable cache (memory_index.json per profile): the history
is the source of truth. Any embeddings failure degrades silently to BM25.
"""

import base64
import hashlib
import math
import re
import struct
import time
from collections import Counter

from . import llm, storage

CHUNK_CHARS = 900
MAX_INDEX_CHUNKS = 4000
MAX_EMBED_PER_SYNC = 32
EMBED_FAIL_TTL = 600
EMBED_TIMEOUT = 5
EMBED_BATCH = 32

MAX_RELEVANT_CHUNKS = 4
MAX_RELEVANT_CHARS = 2000
MIN_COSINE = 0.2
BM25_K1 = 1.2
BM25_B = 0.75
QUERY_CHARS = 2000


def chunk_message(msg):
    """Split one user/assistant message into bounded text chunks."""
    if not isinstance(msg, dict):
        return []
    role = msg.get("role")
    if role not in ("user", "assistant"):
        return []
    content = msg.get("content")
    if not isinstance(content, str) or not content.strip():
        return []
    mid = str(msg.get("id") or "")
    pieces = []
    rest = content
    while len(rest) > CHUNK_CHARS:
        window = rest[:CHUNK_CHARS]
        cut = window.rfind("\n")
        if cut < CHUNK_CHARS // 2:
            cut = window.rfind(" ")
        if cut <= 0:
            cut = CHUNK_CHARS
        else:
            cut += 1
        pieces.append(rest[:cut])
        rest = rest[cut:]
    if rest:
        pieces.append(rest)
    out = []
    for i, piece in enumerate(pieces):
        out.append(
            {
                "id": f"{mid}:{i}",
                "msg_id": mid,
                "role": role,
                "hash": hashlib.sha256(piece.encode("utf-8")).hexdigest(),
                "text": piece,
                "vec": "",
            }
        )
    return out


def memory_chunks(memory=None):
    """Rebuildable chunks for structured story memory (scenes + chapters).

    They share the semantic index with raw messages so scene summaries get
    embeddings too and stay searchable after compaction. `msg_id` starts with
    "memory:" so they never collide with transcript chunks.
    """
    if memory is None:
        store = getattr(storage, "memory_store", None)
        memory = store.get() if store is not None else {}
    if not isinstance(memory, dict):
        return []
    out = []
    for kind, key in (("scene", "scenes"), ("chapter", "chapters")):
        items = memory.get(key)
        if not isinstance(items, list):
            continue
        for item in items:
            if not isinstance(item, dict):
                continue
            summary = str(item.get("summary") or "").strip()
            if not summary:
                continue
            sid = (
                str(item.get("id") or "")
                or hashlib.sha256(summary.encode("utf-8")).hexdigest()[:10]
            )
            text = summary[:CHUNK_CHARS]
            out.append(
                {
                    "id": f"memory:{kind}:{sid}",
                    "msg_id": f"memory:{kind}:{sid}",
                    "role": "memory",
                    "kind": kind,
                    "hash": hashlib.sha256(text.encode("utf-8")).hexdigest(),
                    "text": text,
                    "vec": "",
                }
            )
    return out


def encode_vector(vec):
    vals = [float(v) for v in (vec or [])]
    if not vals:
        return ""
    raw = struct.pack(f"<{len(vals)}f", *vals)
    return base64.b64encode(raw).decode("ascii")


def decode_vector(text):
    if not text or not isinstance(text, str):
        return []
    try:
        raw = base64.b64decode(text, validate=True)
        if len(raw) % 4:
            return []
        count = len(raw) // 4
        return list(struct.unpack(f"<{count}f", raw))
    except Exception:
        return []


def embed_signature(cfg):
    cfg = cfg or storage.config_store.get()
    if cfg.get("mock"):
        return ""
    model = llm.embedding_model(cfg)
    if not model:
        return ""
    api_url = str(cfg.get("api_url") or "").strip()
    risky = str(cfg.get("api_key") or "")
    key_hash = hashlib.sha256(risky.encode("utf-8")).hexdigest()[:16]
    raw = f"{api_url}|{model}|{key_hash}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def clear_index():
    store = storage.memory_index_store
    if store is None:
        return
    data = {
        "version": 1,
        "embed_sig": "",
        "embed_model": "",
        "dim": 0,
        "failed_at": 0.0,
        "chunks": [],
    }
    store.set(data)


def sync_index(history, cfg=None, now=None, embed_fn=None):
    """Incrementally reconcile memory_index.json with the current history."""
    cfg = cfg or storage.config_store.get()
    now = time.time() if now is None else float(now)
    store = storage.memory_index_store
    if store is None:
        return dict(storage.MEMORY_INDEX_DEFAULT)
    current = store.get()
    old_chunks = current.get("chunks") if isinstance(current, dict) else []
    if not isinstance(old_chunks, list):
        old_chunks = []
    old_by_id = {
        c.get("id"): c for c in old_chunks if isinstance(c, dict) and c.get("id")
    }

    sig = embed_signature(cfg)
    try:
        model = llm.embedding_model(cfg) if not cfg.get("mock") else ""
    except Exception:
        model = ""
    old_sig = str(current.get("embed_sig") or "")
    sig_changed = old_sig != sig
    failed_at = 0.0 if sig_changed else float(current.get("failed_at") or 0.0)
    dim = 0 if sig_changed else int(current.get("dim") or 0)

    desired = []
    for msg in history or []:
        desired.extend(chunk_message(msg))
    memory_desired = memory_chunks()
    if memory_desired:
        keep = max(0, MAX_INDEX_CHUNKS - len(memory_desired))
        desired = desired[-keep:] if keep else []
        desired.extend(memory_desired)
    else:
        desired = desired[-MAX_INDEX_CHUNKS:]

    new_chunks = []
    for c in desired:
        old = old_by_id.get(c["id"])
        if old and old.get("hash") == c["hash"] and not sig_changed and old.get("vec"):
            kept = {
                "id": c["id"],
                "msg_id": c["msg_id"],
                "role": c["role"],
                "hash": c["hash"],
                "text": c["text"],
                "vec": old["vec"],
            }
            if c.get("kind"):
                kept["kind"] = c["kind"]
            new_chunks.append(kept)
        else:
            new_chunks.append(c)

    if not cfg.get("mock") and not (failed_at > 0 and now - failed_at < EMBED_FAIL_TTL):
        fn = embed_fn if embed_fn is not None else llm.embed_texts
        dirty = [c for c in new_chunks if not c.get("vec")]
        if dirty and fn:
            todo = dirty[:MAX_EMBED_PER_SYNC]
            try:
                for start in range(0, len(todo), EMBED_BATCH):
                    batch = todo[start : start + EMBED_BATCH]
                    vectors = fn([c["text"] for c in batch], cfg)
                    if not isinstance(vectors, list) or len(vectors) != len(batch):
                        raise ValueError("embedding count mismatch")
                    lengths = {len(v) for v in vectors if isinstance(v, list)}
                    if len(lengths) != 1 or 0 in lengths:
                        raise ValueError("embedding dimensions invalid")
                    new_dim = lengths.pop()
                    if dim and new_dim != dim:
                        raise ValueError("embedding dimension changed")
                    dim = new_dim
                    for c, vec in zip(batch, vectors, strict=False):
                        c["vec"] = encode_vector(vec)
            except Exception as e:
                failed_at = now
                try:
                    storage.log_operation("memory_embed_error", str(e)[:200])
                except Exception:
                    pass

    index = {
        "version": 1,
        "embed_sig": sig,
        "embed_model": model,
        "dim": dim,
        "failed_at": failed_at,
        "chunks": new_chunks,
    }
    if index != current:
        store.set(index)
    return index


_TOKEN_RE = re.compile(r"[0-9a-zA-Zа-яёА-ЯЁ]+")
_STOP = {
    "the",
    "and",
    "that",
    "with",
    "this",
    "for",
    "you",
    "are",
    "was",
    "were",
    "have",
    "has",
    "had",
    "not",
    "but",
    "from",
    "they",
    "them",
    "there",
    "here",
    "what",
    "when",
    "where",
    "which",
    "who",
    "how",
    "all",
    "any",
    "can",
    "could",
    "would",
    "should",
    "will",
    "just",
    "into",
    "over",
    "under",
    "about",
    "after",
    "before",
    "more",
    "most",
    "some",
    "such",
    "only",
    "also",
    "his",
    "her",
    "its",
    "our",
    "your",
    "their",
    "then",
    "than",
    "no",
    "yes",
    "him",
    "she",
    "he",
    "it",
    "we",
    "us",
    "и",
    "в",
    "во",
    "не",
    "на",
    "я",
    "ты",
    "он",
    "она",
    "оно",
    "мы",
    "вы",
    "они",
    "что",
    "это",
    "как",
    "там",
    "тут",
    "так",
    "но",
    "а",
    "же",
    "бы",
    "ли",
    "по",
    "за",
    "из",
    "от",
    "до",
    "для",
    "его",
    "её",
    "уже",
    "был",
    "была",
    "были",
    "быть",
    "есть",
    "при",
    "над",
    "под",
    "без",
    "или",
    "чем",
    "кто",
    "где",
    "когда",
    "если",
    "то",
    "все",
    "всё",
    "ещё",
    "еще",
    "меня",
    "тебя",
    "нас",
    "вас",
    "их",
    "мне",
    "тебе",
    "нам",
    "вам",
    "этот",
    "эта",
    "эти",
    "того",
    "тоже",
    "себя",
    "свой",
    "своя",
    "своё",
    "свое",
}


def tokenize(text):
    """Lowercase word tokens; drop short/stop words; 5+ letters → 4-char stem."""
    words = _TOKEN_RE.findall(str(text or "").lower())
    out = []
    for w in words:
        if len(w) < 3 or w in _STOP:
            continue
        out.append(w[:4] if len(w) > 4 else w)
    return out


def bm25_scores(chunks, query_terms):
    """Classic BM25 scores for each chunk's text against query terms."""
    chunks = list(chunks or [])
    if not chunks:
        return []
    if isinstance(query_terms, str):
        query_terms = tokenize(query_terms)
    terms = list(query_terms or [])
    docs = [tokenize(c.get("text", "") if isinstance(c, dict) else "") for c in chunks]
    n = len(docs)
    avgdl = sum(len(d) for d in docs) / n if n else 1.0
    avgdl = avgdl or 1.0
    # Document frequency per term, computed ONCE. The old inner
    # `sum(1 for d in docs if term in d)` rescanned every document for every
    # term of every document — O(docs² × terms) — and froze generation on
    # long histories (seconds per retrieve at 1500 chunks).
    df = {term: sum(1 for d in docs if term in d) for term in set(terms)}
    scores = []
    for doc in docs:
        dl = len(doc)
        counts = Counter(doc)
        score = 0.0
        for term in terms:
            tf = counts.get(term, 0)
            if not tf:
                continue
            df_t = df[term]
            idf = math.log(1.0 + (n - df_t + 0.5) / (df_t + 0.5))
            denom = tf + BM25_K1 * (1.0 - BM25_B + BM25_B * dl / avgdl)
            score += idf * tf * (BM25_K1 + 1.0) / denom
        scores.append(float(score))
    return scores


def cosine(a, b):
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(float(x) * float(y) for x, y in zip(a, b, strict=True))
    na = math.sqrt(sum(float(x) * float(x) for x in a))
    nb = math.sqrt(sum(float(y) * float(y) for y in b))
    if na == 0.0 or nb == 0.0:
        return 0.0
    return dot / (na * nb)


def retrieve(history, query, cfg=None, window=None, now=None, embed_fn=None):
    """Hybrid BM25 + cosine search over old messages outside the model window."""
    cfg = cfg or storage.config_store.get()
    query = str(query or "").strip()[:QUERY_CHARS]
    if not query:
        return []
    history = list(history or [])
    now = time.time() if now is None else float(now)
    try:
        window = int(window if window is not None else cfg.get("max_history_msgs", 40))
    except (TypeError, ValueError):
        window = 40
    old_msgs = history[:-window] if window > 0 else []
    if not old_msgs:
        return []
    index = sync_index(history, cfg, now=now, embed_fn=embed_fn)
    recent_ids = {
        str(m.get("id") or "") for m in (history[-window:] if window > 0 else history)
    }
    candidates = [
        c
        for c in (index.get("chunks") or [])
        if isinstance(c, dict)
        and c.get("role") in ("user", "assistant")
        and str(c.get("msg_id") or "") not in recent_ids
    ]
    if not candidates:
        return []
    query_terms = tokenize(query)
    bm = bm25_scores(candidates, query_terms)
    max_bm25 = max(bm) if bm else 0.0

    qvec = None
    vecs = [decode_vector(c.get("vec", "")) for c in candidates]
    has_vectors = any(v for v in vecs)
    failed_at = float(index.get("failed_at") or 0.0)
    in_cooldown = failed_at > 0 and now - failed_at < EMBED_FAIL_TTL
    fn = embed_fn if embed_fn is not None else llm.embed_texts
    if (
        has_vectors
        and not cfg.get("mock")
        and not in_cooldown
        and fn
        and int(index.get("dim") or 0) > 0
    ):
        try:
            got = fn([query], cfg)
            if (
                isinstance(got, list)
                and got
                and isinstance(got[0], list)
                and len(got[0]) == int(index.get("dim") or 0)
            ):
                qvec = [float(v) for v in got[0]]
            else:
                qvec = None
        except Exception as e:
            qvec = None
            failed_at = now
            index["failed_at"] = failed_at
            try:
                store = storage.memory_index_store
                if store is not None:
                    store.set(index)
                storage.log_operation("memory_embed_error", str(e)[:200])
            except Exception:
                pass

    scored = []
    for i, c in enumerate(candidates):
        b = bm[i] if i < len(bm) else 0.0
        cos = 0.0
        if qvec is not None and vecs[i] and len(vecs[i]) == len(qvec):
            cos = max(0.0, cosine(qvec, vecs[i]))
        if qvec is not None:
            bm_part = (b / max_bm25) if max_bm25 > 0 else 0.0
            score = 0.65 * cos + 0.35 * bm_part
            if b <= 0.0 and cos < MIN_COSINE:
                continue
        else:
            if b <= 0.0 or max_bm25 <= 0:
                continue
            score = b / max_bm25
        scored.append((score, i, c))
    scored.sort(key=lambda s: (-s[0], -s[1]))

    out: list[dict[str, object]] = []
    used_chars = 0
    seen_msgs = set()
    for score, _, c in scored:
        if len(out) >= MAX_RELEVANT_CHUNKS:
            break
        msg_id = str(c.get("msg_id") or "")
        if msg_id in seen_msgs:
            continue
        text = str(c.get("text") or "")
        if not text:
            continue
        if used_chars + len(text) > MAX_RELEVANT_CHARS:
            continue
        out.append(
            {
                "text": text,
                "msg_id": msg_id,
                "role": c.get("role") or "",
                "score": float(score),
            }
        )
        used_chars += len(text)
        seen_msgs.add(msg_id)
    return out


def retrieve_scene_chunks(
    query, memory=None, cfg=None, limit=2, now=None, embed_fn=None
):
    """Hybrid search over structured memory scenes/chapters (BM25 fallback).

    Uses the same memory_index.json as raw messages; if embeddings are
    configured the scene chunks are embedded incrementally by sync_index.
    """
    cfg = cfg or storage.config_store.get()
    query = str(query or "").strip()[:QUERY_CHARS]
    if not query or limit <= 0:
        return []
    now = time.time() if now is None else float(now)
    local = memory_chunks(memory)
    if not local:
        return []
    index_chunks: list[dict[str, object]] = []
    try:
        history = storage.history_store.get() if storage.history_store else []
        index = sync_index(history, cfg, now=now, embed_fn=embed_fn)
        index_chunks = index.get("chunks") or []
    except Exception:
        index_chunks = []
    by_id = {
        c.get("id"): c
        for c in index_chunks
        if isinstance(c, dict) and c.get("role") == "memory"
    }
    candidates = []
    for c in local:
        hit = by_id.get(c["id"])
        merged = dict(c)
        if hit and hit.get("hash") == c["hash"] and hit.get("vec"):
            merged["vec"] = hit["vec"]
        candidates.append(merged)
    terms = tokenize(query)
    docs = [{"text": c.get("text", "")} for c in candidates]
    bm = bm25_scores(docs, terms)
    max_bm = max(bm) if bm else 0.0
    qvec = None
    vecs = [decode_vector(c.get("vec", "")) for c in candidates]
    try:
        model = llm.embedding_model(cfg) if not cfg.get("mock") else ""
    except Exception:
        model = ""
    fn = embed_fn if embed_fn is not None else llm.embed_texts
    if any(vecs) and not cfg.get("mock") and model and fn:
        try:
            got = fn([query], cfg)
            if (
                isinstance(got, list)
                and got
                and isinstance(got[0], list)
                and len(got[0]) == len(next(v for v in vecs if v))
            ):
                qvec = [float(v) for v in got[0]]
        except Exception:
            qvec = None
    scored = []
    for i, c in enumerate(candidates):
        b = bm[i] if i < len(bm) else 0.0
        cos = 0.0
        if qvec is not None and vecs[i] and len(vecs[i]) == len(qvec):
            cos = max(0.0, cosine(qvec, vecs[i]))
        if qvec is not None:
            bm_part = (b / max_bm) if max_bm > 0 else 0.0
            score = 0.65 * cos + 0.35 * bm_part
            if b <= 0.0 and cos < MIN_COSINE:
                continue
        else:
            if b <= 0.0 or max_bm <= 0:
                continue
            score = b / max_bm
        scored.append((score, i, c))
    scored.sort(key=lambda s: (-s[0], -s[1]))
    out: list[dict[str, object]] = []
    seen = set()
    for score, _, c in scored:
        if len(out) >= limit:
            break
        text = str(c.get("text") or "").strip()
        if not text or text in seen:
            continue
        out.append(
            {
                "text": text,
                "id": c.get("id") or "",
                "kind": c.get("kind") or "scene",
                "score": float(score),
            }
        )
        seen.add(text)
    return out
