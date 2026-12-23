"""Semantic memory: chunks, derived index sync, hybrid retrieval, lifecycle."""

import json
import math
import os
import unittest
from unittest import mock

from server import api, llm, lorebook, prompts, semantic, storage


def _msgs(*items):
    out = []
    for i, (role, text) in enumerate(items):
        out.append({"id": f"m{i}", "role": role, "content": text})
    return out


class SemanticBase(unittest.TestCase):
    def setUp(self):
        storage.activate_profile(storage.active_profile_id())
        self._cfg = storage.config_store.get()
        storage.config_store.update(
            lambda d: d.update(
                mock=False,
                api_url="http://127.0.0.1:1/v1",
                api_key="test-key",
                model="chat-model",
            )
        )
        self.cfg = {
            "mock": False,
            "api_url": "http://127.0.0.1:1/v1",
            "api_key": "test-key",
            "model": "chat-model",
        }
        self.patch = mock.patch.object(llm, "embedding_model", return_value="emb-model")
        self.patch.start()
        semantic.clear_index()

    def tearDown(self):
        self.patch.stop()
        storage.clear_recap()
        storage.config_store.set(self._cfg)
        semantic.clear_index()


class ChunkTests(SemanticBase):
    def test_empty_or_system_skipped(self):
        self.assertEqual(
            semantic.chunk_message({"id": "a", "role": "user", "content": ""}), []
        )
        self.assertEqual(
            semantic.chunk_message({"id": "a", "role": "system", "content": "x"}), []
        )
        self.assertEqual(
            semantic.chunk_message({"id": "a", "role": "assistant", "content": "   "}),
            [],
        )

    def test_chunks_bounded_and_lossless(self):
        text = ("Слово " * 300) + "\n" + ("abc" * 500)
        chunks = semantic.chunk_message({"id": "m1", "role": "user", "content": text})
        self.assertGreater(len(chunks), 1)
        self.assertTrue(
            all(c["text"] and len(c["text"]) <= semantic.CHUNK_CHARS for c in chunks)
        )
        self.assertEqual("".join(c["text"] for c in chunks), text)
        self.assertEqual(
            [c["id"] for c in chunks], [f"m1:{i}" for i in range(len(chunks))]
        )

    def test_hard_cut_without_spaces(self):
        text = "я" * (semantic.CHUNK_CHARS * 2 + 10)
        chunks = semantic.chunk_message(
            {"id": "m1", "role": "assistant", "content": text}
        )
        self.assertEqual("".join(c["text"] for c in chunks), text)
        self.assertTrue(all(len(c["text"]) <= semantic.CHUNK_CHARS for c in chunks))

    def test_vector_roundtrip_and_garbage(self):
        vec = [0.5, -1.25, 3.0]
        enc = semantic.encode_vector(vec)
        dec = semantic.decode_vector(enc)
        self.assertEqual(len(dec), 3)
        for a, b in zip(vec, dec, strict=True):
            self.assertAlmostEqual(a, b, places=5)
        self.assertEqual(semantic.decode_vector(""), [])
        self.assertEqual(semantic.decode_vector("!!!not-base64!!!"), [])
        self.assertEqual(
            semantic.decode_vector("AAAA"), []
        )  # not a multiple of 4 bytes? 3 bytes
        self.assertEqual(semantic.encode_vector([]), "")


class SyncIndexTests(SemanticBase):
    def fake(self, calls, dim=2):
        def fn(texts, cfg):
            calls.append(list(texts))
            return [[1.0] * dim for _ in texts]

        return fn

    def test_first_sync_fills_vectors(self):
        calls = []
        idx = semantic.sync_index(
            _msgs(("user", "hello world"), ("assistant", "reply one")),
            self.cfg,
            now=100,
            embed_fn=self.fake(calls),
        )
        self.assertEqual(len(idx["chunks"]), 2)
        self.assertTrue(all(c["vec"] for c in idx["chunks"]))
        self.assertEqual(idx["dim"], 2)
        self.assertEqual(idx["embed_model"], "emb-model")
        self.assertEqual(calls, [["hello world", "reply one"]])

    def test_incremental_sync_skips_old_chunks(self):
        base = _msgs(("user", "hello world"), ("assistant", "reply one"))
        c1 = []
        semantic.sync_index(base, self.cfg, now=100, embed_fn=self.fake(c1))
        c2 = []
        idx = semantic.sync_index(
            base + [{"id": "m2", "role": "user", "content": "new message"}],
            self.cfg,
            now=200,
            embed_fn=self.fake(c2),
        )
        self.assertEqual(c2, [["new message"]])
        self.assertTrue(all(c["vec"] for c in idx["chunks"]))

    def test_edit_reembeds_only_changed_message(self):
        base = _msgs(("user", "hello world"), ("assistant", "reply one"))
        semantic.sync_index(base, self.cfg, now=100, embed_fn=self.fake([]))
        edited = [dict(base[0]), dict(base[1])]
        edited[0]["content"] = "hello changed"
        old_hash = storage.memory_index_store.get()["chunks"][0]["hash"]
        c = []
        idx = semantic.sync_index(edited, self.cfg, now=200, embed_fn=self.fake(c))
        self.assertEqual(c, [["hello changed"]])
        self.assertNotEqual(idx["chunks"][0]["hash"], old_hash)

    def test_delete_removes_chunks(self):
        base = _msgs(("user", "hello world"), ("assistant", "reply one"))
        semantic.sync_index(base, self.cfg, now=100, embed_fn=self.fake([]))
        idx = semantic.sync_index(base[:1], self.cfg, now=200, embed_fn=self.fake([]))
        self.assertEqual(len(idx["chunks"]), 1)
        self.assertEqual(idx["chunks"][0]["msg_id"], "m0")

    def test_at_most_32_embeddings_per_sync(self):
        msgs = [
            {"id": f"m{i}", "role": "user", "content": f"message {i}"}
            for i in range(40)
        ]
        calls = []
        idx = semantic.sync_index(msgs, self.cfg, now=100, embed_fn=self.fake(calls))
        self.assertEqual(sum(len(c) for c in calls), semantic.MAX_EMBED_PER_SYNC)
        self.assertEqual(sum(1 for c in idx["chunks"] if not c["vec"]), 8)
        calls2 = []
        idx2 = semantic.sync_index(msgs, self.cfg, now=200, embed_fn=self.fake(calls2))
        self.assertEqual(sum(len(c) for c in calls2), 8)
        self.assertTrue(all(c["vec"] for c in idx2["chunks"]))

    def test_failure_sets_failed_at_and_honours_ttl(self):
        msgs = _msgs(("user", "hello world"))

        def boom(texts, cfg):
            raise RuntimeError("down")

        idx = semantic.sync_index(msgs, self.cfg, now=1000, embed_fn=boom)
        self.assertEqual(idx["failed_at"], 1000)
        self.assertEqual(idx["chunks"][0]["vec"], "")
        calls = []
        idx2 = semantic.sync_index(msgs, self.cfg, now=1100, embed_fn=self.fake(calls))
        self.assertEqual(calls, [])  # within TTL
        self.assertEqual(idx2["failed_at"], 1000)
        idx3 = semantic.sync_index(msgs, self.cfg, now=1700, embed_fn=self.fake(calls))
        self.assertEqual(sum(len(c) for c in calls), 1)
        self.assertTrue(idx3["chunks"][0]["vec"])

    def test_signature_change_resets_vectors_and_failed_at(self):
        msgs = _msgs(("user", "hello world"))
        with mock.patch.object(llm, "embedding_model", return_value="emb1"):
            semantic.sync_index(msgs, self.cfg, now=100, embed_fn=self.fake([]))
        self.assertTrue(storage.memory_index_store.get()["chunks"][0]["vec"])
        with mock.patch.object(llm, "embedding_model", return_value="emb2"):

            def boom(texts, cfg):
                raise RuntimeError("down")

            idx = semantic.sync_index(msgs, self.cfg, now=200, embed_fn=boom)
            self.assertEqual(idx["failed_at"], 200)
            self.assertEqual(idx["chunks"][0]["vec"], "")
            self.assertEqual(idx["dim"], 0)
        calls = []
        with mock.patch.object(llm, "embedding_model", return_value="emb3"):
            idx = semantic.sync_index(
                msgs, self.cfg, now=210, embed_fn=self.fake(calls)
            )
        self.assertEqual(sum(len(c) for c in calls), 1)  # cooldown reset
        self.assertTrue(idx["chunks"][0]["vec"])

    def test_index_json_never_contains_api_key(self):
        cfg = dict(self.cfg, api_key="TOPSECRET-KEY")
        semantic.sync_index(
            _msgs(("user", "hello")), cfg, now=100, embed_fn=self.fake([])
        )
        raw = json.dumps(storage.memory_index_store.get())
        self.assertNotIn("TOPSECRET-KEY", raw)
        self.assertTrue(storage.memory_index_store.get()["embed_sig"])


class Bm25ScoreTests(unittest.TestCase):
    """Pure-function scoring: the optimized path (precomputed document
    frequency + Counter) must stay bit-identical to the naive reference."""

    def test_scores_match_naive_reference(self):
        chunks = [
            {"text": "the castle on the hill"},
            {"text": "a tale about a castle and a tower"},
            {"text": "tower tower tower"},
            {"text": ""},
            {"text": "completely different words here"},
            "not-a-dict",
        ]
        # duplicate query terms included: their contribution counts twice
        terms = semantic.tokenize("castle castle tower hill")
        got = semantic.bm25_scores(chunks, terms)
        docs = [
            semantic.tokenize(c.get("text", "") if isinstance(c, dict) else "")
            for c in chunks
        ]
        n = len(docs)
        avgdl = sum(len(d) for d in docs) / n if n else 1.0
        avgdl = avgdl or 1.0
        want = []
        for doc in docs:
            dl = len(doc)
            score = 0.0
            for term in terms:
                tf = doc.count(term)
                if not tf:
                    continue
                df = sum(1 for d in docs if term in d)
                idf = math.log(1.0 + (n - df + 0.5) / (df + 0.5))
                denom = tf + semantic.BM25_K1 * (
                    1.0 - semantic.BM25_B + semantic.BM25_B * dl / avgdl
                )
                score += idf * tf * (semantic.BM25_K1 + 1.0) / denom
            want.append(float(score))
        self.assertEqual(got, want)

    def test_empty_inputs(self):
        self.assertEqual(semantic.bm25_scores([], "castle"), [])
        self.assertEqual(semantic.bm25_scores([{"text": "castle"}], []), [0.0])
        self.assertEqual(semantic.bm25_scores(None, None), [])


class RetrieveTests(SemanticBase):
    def test_bm25_finds_word_and_russian_form(self):
        cfg = {"mock": True}
        history = [
            {"id": "old1", "role": "assistant", "content": "Они говорили о башне."},
            {"id": "recent", "role": "user", "content": "свежий вопрос"},
        ]
        res = semantic.retrieve(history, "башня", cfg=cfg, window=1, now=100)
        self.assertEqual(len(res), 1)
        self.assertEqual(res[0]["msg_id"], "old1")
        self.assertIn("башне", res[0]["text"])

    def test_stopwords_and_short_words_do_not_match(self):
        cfg = {"mock": True}
        history = [
            {"id": "old", "role": "assistant", "content": "это там и он"},
            {"id": "recent", "role": "user", "content": "recent"},
        ]
        self.assertEqual(
            semantic.retrieve(history, "это там", cfg=cfg, window=1, now=100), []
        )
        self.assertEqual(
            semantic.retrieve(history, "он", cfg=cfg, window=1, now=100), []
        )

    def test_cosine_finds_chunk_without_common_words(self):
        history = [
            {"id": "old", "role": "assistant", "content": "старый замок"},
            {"id": "recent", "role": "user", "content": "свежий"},
        ]

        def fake(texts, cfg):
            out = []
            for text in texts:
                if "замок" in text or "крепость" in text:
                    out.append([1.0, 0.0])
                else:
                    out.append([0.0, 1.0])
            return out

        res = semantic.retrieve(
            history, "крепость", cfg=self.cfg, window=1, now=100, embed_fn=fake
        )
        self.assertEqual(len(res), 1)
        self.assertEqual(res[0]["msg_id"], "old")
        self.assertGreaterEqual(res[0]["score"], semantic.MIN_COSINE)

    def test_embedding_error_falls_back_to_bm25(self):
        history = [
            {"id": "old", "role": "assistant", "content": "castle tale"},
            {"id": "recent", "role": "user", "content": "fresh question"},
        ]
        calls = []

        def boom(texts, cfg):
            calls.append(list(texts))
            raise RuntimeError("down")

        res = semantic.retrieve(
            history, "castle", cfg=self.cfg, window=1, now=100, embed_fn=boom
        )
        self.assertEqual(len(res), 1)
        self.assertEqual(res[0]["msg_id"], "old")
        self.assertEqual(len(calls), 1)  # only the sync attempt, no query call

    def test_cooldown_skips_embeddings_after_failure(self):
        history = [
            {"id": "old", "role": "assistant", "content": "castle tale"},
            {"id": "recent", "role": "user", "content": "fresh question"},
        ]

        def boom(texts, cfg):
            raise RuntimeError("down")

        semantic.retrieve(
            history, "castle", cfg=self.cfg, window=1, now=100, embed_fn=boom
        )
        calls = []

        def fake(texts, cfg):
            calls.append(list(texts))
            return [[1.0, 0.0] for _ in texts]

        res = semantic.retrieve(
            history, "castle", cfg=self.cfg, window=1, now=200, embed_fn=fake
        )
        self.assertEqual(calls, [])
        self.assertEqual(len(res), 1)

    def test_recent_window_excluded(self):
        cfg = {"mock": True}
        history = [
            {"id": "old", "role": "assistant", "content": "old treasure map"},
            {"id": "recent1", "role": "user", "content": "treasure"},
            {"id": "recent2", "role": "assistant", "content": "treasure"},
        ]
        res = semantic.retrieve(history, "treasure", cfg=cfg, window=2, now=100)
        self.assertEqual([r["msg_id"] for r in res], ["old"])

    def test_empty_or_only_fresh_makes_no_embedding_calls(self):
        cfg = {**self.cfg}

        def fail(texts, cfg):
            raise AssertionError("embed should not be called")

        self.assertEqual(semantic.retrieve([], "x", cfg=cfg, embed_fn=fail), [])
        self.assertEqual(semantic.retrieve([], "", cfg=cfg, embed_fn=fail), [])
        fresh = [
            {"id": "m1", "role": "user", "content": "fresh text"},
            {"id": "m2", "role": "assistant", "content": "fresh reply"},
        ]
        self.assertEqual(
            semantic.retrieve(fresh, "fresh", cfg=cfg, window=5, embed_fn=fail), []
        )

    def test_limits_and_one_chunk_per_message(self):
        cfg = {"mock": True}
        many = [
            {"id": f"m{i}", "role": "assistant", "content": f"castle text {i}"}
            for i in range(10)
        ] + [{"id": "recent", "role": "user", "content": "recent"}]
        res = semantic.retrieve(many, "castle", cfg=cfg, window=1, now=100)
        self.assertLessEqual(len(res), semantic.MAX_RELEVANT_CHUNKS)
        self.assertEqual(len(res), 4)

        big = [
            {"id": "big", "role": "assistant", "content": "castle " + "x" * 1500},
            {"id": "recent", "role": "user", "content": "recent"},
        ]
        res2 = semantic.retrieve(big, "castle", cfg=cfg, window=1, now=100)
        self.assertEqual(len(res2), 1)

        chars = [
            {"id": f"c{i}", "role": "assistant", "content": "castle " + "y" * 600}
            for i in range(5)
        ] + [{"id": "recent", "role": "user", "content": "recent"}]
        res3 = semantic.retrieve(chars, "castle", cfg=cfg, window=1, now=100)
        self.assertLessEqual(
            sum(len(r["text"]) for r in res3), semantic.MAX_RELEVANT_CHARS
        )
        self.assertLessEqual(len(res3), 4)


class PromptRelevantTests(SemanticBase):
    def setUp(self):
        super().setUp()
        storage.history_store.set([])
        storage.lorebook_store.set([])
        storage.clear_recap()

    def _api_chat(self, seed_pairs, message="next", window=2, patch_retrieve=None):
        storage.config_store.update(
            lambda d: d.update(
                max_history_msgs=window, mock=True, lang="en", story_lang=""
            )
        )
        storage.history_store.set([])
        for role, content in seed_pairs:
            storage.append_message(role, content)
        captured = []

        def fake_chat(msgs, cfg=None, **kw):
            captured.append(msgs)
            return "ok"

        with mock.patch.object(llm, "chat", side_effect=fake_chat):
            if patch_retrieve is not None:
                with patch_retrieve:
                    res = api.handle("POST", "/api/chat", {"message": message})
            else:
                res = api.handle("POST", "/api/chat", {"message": message})
        return res, captured

    def test_build_context_relevant_section(self):
        cfg = {"lang": "en", "system_prompt": "Role."}
        ctx = lorebook.build_context(
            [{"role": "user", "content": "hi"}],
            cfg,
            entries=[],
            relevant=["  Old\n  event  ", "", "Second   one"],
        )
        self.assertEqual(ctx.count("Relevant moments from earlier in the story:"), 1)
        self.assertIn("- Old event", ctx)
        self.assertIn("- Second one", ctx)
        self.assertLess(
            ctx.index("Relevant moments"),
            ctx.index(
                prompts.style_block([{"role": "user", "content": "hi"}], "en", "story")
            ),
        )
        ctx_ru = lorebook.build_context(
            [{"role": "user", "content": "hi"}],
            {"lang": "ru", "system_prompt": "Роль."},
            entries=[],
            relevant=["Старое событие"],
        )
        self.assertIn("Подходящие моменты из прошлой истории:", ctx_ru)
        self.assertIn("- Старое событие", ctx_ru)

    def test_build_context_without_relevant(self):
        ctx = lorebook.build_context(
            [{"role": "user", "content": "hi"}],
            {"lang": "en", "system_prompt": "Role."},
            entries=[],
        )
        self.assertNotIn("Relevant moments", ctx)

    def test_api_injects_relevant_and_handles_error(self):
        seed = [("user", "old castle story"), ("assistant", "old reply")] * 2
        ret = mock.patch.object(
            semantic, "retrieve", return_value=[{"text": "Old moment text"}]
        )
        res, captured = self._api_chat(seed, patch_retrieve=ret)
        self.assertEqual(res["reply"], "ok")
        sysp = captured[0][0]["content"]
        self.assertIn("Relevant moments from earlier in the story:", sysp)
        self.assertIn("- Old moment text", sysp)

        ret_err = mock.patch.object(
            semantic, "retrieve", side_effect=RuntimeError("boom")
        )
        res2, captured2 = self._api_chat(seed, patch_retrieve=ret_err)
        self.assertEqual(res2["reply"], "ok")
        self.assertNotIn("Relevant moments", captured2[0][0]["content"])
        self.assertEqual(len(storage.history_store.get()), len(seed) + 2)

    def test_short_history_does_not_call_retrieve(self):
        boom = mock.patch.object(
            semantic, "retrieve", side_effect=AssertionError("should not call")
        )
        res, _ = self._api_chat([("user", "hi")], window=40, patch_retrieve=boom)
        self.assertEqual(res["reply"], "ok")

    def test_injected_relevant_budget_via_retrieve(self):
        cfg = {"mock": True}
        seed = []
        for i in range(6):
            seed.append(
                (
                    "assistant",
                    f"castle {'x' * 600} {i}",
                )
            )
        history = [
            {"id": f"o{i}", "role": role, "content": content}
            for i, (role, content) in enumerate(seed)
        ]
        found = semantic.retrieve(history, "castle", cfg=cfg, window=1, now=100)
        self.assertLessEqual(sum(len(r["text"]) for r in found), 2000)


class LifecycleTests(SemanticBase):
    def test_profile_indexes_are_independent(self):
        prev = storage.active_profile_id()
        pa = storage.create_profile("Sem-A")
        pb = storage.create_profile("Sem-B")
        try:
            cfg = {"mock": True}
            storage.activate_profile(pa)
            semantic.clear_index()
            history_a = [
                {"id": "a1", "role": "assistant", "content": "castle secret"},
                {"id": "a2", "role": "user", "content": "fresh"},
            ]
            res = semantic.retrieve(history_a, "castle", cfg=cfg, window=1, now=100)
            self.assertEqual([r["msg_id"] for r in res], ["a1"])
            storage.activate_profile(pb)
            self.assertEqual(storage.memory_index_store.get()["chunks"], [])
            history_b = [
                {"id": "b1", "role": "assistant", "content": "garden path"},
                {"id": "b2", "role": "user", "content": "fresh"},
            ]
            self.assertEqual(
                semantic.retrieve(history_b, "castle", cfg=cfg, window=1, now=100),
                [],
            )
            self.assertTrue(
                semantic.retrieve(history_b, "garden", cfg=cfg, window=1, now=100)
            )
            storage.activate_profile(pa)
            res_a = semantic.retrieve(history_a, "castle", cfg=cfg, window=1, now=100)
            self.assertEqual([r["msg_id"] for r in res_a], ["a1"])
            self.assertFalse(
                semantic.retrieve(history_a, "garden", cfg=cfg, window=1, now=100)
            )
        finally:
            storage.activate_profile(prev)
            for pid in (pa, pb):
                try:
                    storage.delete_profile(pid)
                except ValueError:
                    pass

    def test_clear_history_clears_index(self):
        semantic.sync_index(
            [{"id": "m1", "role": "user", "content": "hello"}],
            {"mock": True},
            embed_fn=self.noop,
        )
        self.assertTrue(storage.memory_index_store.get()["chunks"])
        api.handle("POST", "/api/history/clear", {})
        self.assertEqual(storage.memory_index_store.get()["chunks"], [])

    def noop(self, texts, cfg):
        return [[1.0, 0.0] for _ in texts]

    def test_commit_clear_after_clears_index(self):
        semantic.sync_index(
            [{"id": "m1", "role": "user", "content": "hello"}],
            {"mock": True},
            embed_fn=self.noop,
        )
        storage.history_store.set([{"id": "m1", "role": "user", "content": "hello"}])
        api.handle(
            "POST",
            "/api/story/commit",
            {"mode": "manual", "text": "Chapter", "clear_after": True},
        )
        self.assertEqual(storage.memory_index_store.get()["chunks"], [])
        storage.history_store.set([])
        storage.lorebook_store.set([])

    def test_delete_old_message_removes_old_text(self):
        cfg = {"mock": True}
        history = [
            {"id": "old1", "role": "assistant", "content": "castle secret"},
            {"id": "old2", "role": "assistant", "content": "garden path"},
            {"id": "recent", "role": "user", "content": "fresh"},
        ]
        for msg in history:
            storage.append_message(msg["role"], msg["content"])
        stored = storage.history_store.get()
        # force ids for deterministic retrieve
        for orig, new in zip(history, stored, strict=True):
            orig["id"] = new["id"]
        semantic.retrieve(history, "castle", cfg=cfg, window=1, now=100)
        api.handle("POST", "/api/history/delete", {"id": stored[0]["id"]})
        after = storage.history_store.get()
        res = semantic.retrieve(after, "castle", cfg=cfg, window=1, now=200)
        self.assertEqual(res, [])
        res2 = semantic.retrieve(after, "garden", cfg=cfg, window=1, now=200)
        self.assertEqual(len(res2), 1)

    def test_corrupt_or_missing_index_rebuilds(self):
        cfg = {"mock": True}
        history = [
            {"id": "old", "role": "assistant", "content": "castle secret"},
            {"id": "recent", "role": "user", "content": "fresh"},
        ]
        semantic.retrieve(history, "castle", cfg=cfg, window=1, now=100)
        path = storage.memory_index_store.path
        for p in (path, path + ".bak"):
            if os.path.exists(p):
                os.unlink(p)
        storage.activate_profile(storage.active_profile_id())
        res = semantic.retrieve(history, "castle", cfg=cfg, window=1, now=200)
        self.assertEqual([r["msg_id"] for r in res], ["old"])
        # corrupt the live file and reopen the stores as after a restart
        with open(path, "w", encoding="utf-8") as f:
            f.write("{corrupt")
        storage.activate_profile(storage.active_profile_id())
        res2 = semantic.retrieve(history, "castle", cfg=cfg, window=1, now=300)
        self.assertEqual([r["msg_id"] for r in res2], ["old"])


if __name__ == "__main__":
    unittest.main()
