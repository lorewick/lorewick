"""Embeddings client: automatic model choice, mock server, error safety."""

import unittest
from unittest import mock

from server import llm, storage
from tests.helpers import MockModelServer


class EmbeddingsTests(unittest.TestCase):
    def setUp(self):
        self.server = None
        self._cfg = storage.config_store.get()

    def tearDown(self):
        if self.server is not None:
            self.server.stop()
        storage.config_store.set(self._cfg)

    def _start(self, **kw):
        self.server = MockModelServer(**kw).start()
        cfg = dict(
            storage.config_store.get(),
            mock=False,
            api_url=self.server.url,
            api_key="secret-key",
            model="chat-model",
        )
        return cfg

    def _embedding_posts(self):
        return [
            payload
            for method, path, payload, _ in (
                self.server.requests if self.server else []
            )
            if method == "POST" and path.rstrip("/").endswith("/embeddings")
        ]

    def test_success_vectors_follow_input_order(self):
        cfg = self._start(models=["chat-model", "nomic-embed-text"], embedding_dim=5)
        vecs = llm.embed_texts(["first", "second"], cfg)
        self.assertEqual(len(vecs), 2)
        self.assertTrue(all(len(v) == 5 for v in vecs))
        self.assertEqual(self._embedding_posts()[0]["model"], "nomic-embed-text")
        self.assertEqual(self._embedding_posts()[0]["input"], ["first", "second"])

    def test_falls_back_to_chat_model_when_no_embedding_name(self):
        cfg = self._start(models=["chat-model", "other-model"])
        llm.embed_texts(["x"], cfg)
        self.assertEqual(self._embedding_posts()[0]["model"], "chat-model")

    def test_empty_input_makes_no_requests(self):
        cfg = self._start()
        self.assertEqual(llm.embed_texts([], cfg), [])
        self.assertEqual(self.server.requests, [])

    def test_http_error_raises_embedding_error(self):
        cfg = self._start(embedding_error=500)
        with self.assertRaises(llm.EmbeddingError):
            llm.embed_texts(["x"], cfg)

    def test_mock_mode_raises_without_network(self):
        cfg = dict(storage.config_store.get(), mock=True)
        with self.assertRaises(llm.EmbeddingError):
            llm.embed_texts(["x"], cfg)

    def test_count_and_shape_mismatch(self):
        cfg = self._start()
        with mock.patch.object(
            llm, "_post_json", return_value={"data": [{"embedding": [1.0]}]}
        ):
            with self.assertRaises(llm.EmbeddingError):
                llm.embed_texts(["a", "b"], cfg)
        with mock.patch.object(
            llm,
            "_post_json",
            return_value={
                "data": [
                    {"index": 0, "embedding": [1.0, 2.0]},
                    {"index": 1, "embedding": [1.0]},
                ]
            },
        ):
            with self.assertRaises(llm.EmbeddingError):
                llm.embed_texts(["a", "b"], cfg)
        with mock.patch.object(
            llm, "_post_json", return_value={"data": [{"embedding": ["x"]}]}
        ):
            with self.assertRaises(llm.EmbeddingError):
                llm.embed_texts(["a"], cfg)
        with mock.patch.object(llm, "_post_json", return_value={"data": [{}]}):
            with self.assertRaises(llm.EmbeddingError):
                llm.embed_texts(["a"], cfg)

    def test_broken_json_raises_embedding_error(self):
        cfg = self._start()
        with mock.patch.object(llm, "_post_json", side_effect=ValueError("bad json")):
            with self.assertRaises(llm.EmbeddingError):
                llm.embed_texts(["a"], cfg)

    def test_index_order_is_respected(self):
        cfg = self._start()
        with mock.patch.object(
            llm,
            "_post_json",
            return_value={
                "data": [
                    {"index": 1, "embedding": [2.0, 2.0]},
                    {"index": 0, "embedding": [1.0, 1.0]},
                ]
            },
        ):
            vecs = llm.embed_texts(["zero", "one"], cfg)
        self.assertEqual(vecs, [[1.0, 1.0], [2.0, 2.0]])

    def test_api_key_never_leaks_in_error(self):
        cfg = dict(
            storage.config_store.get(),
            mock=False,
            api_url="http://127.0.0.1:1/v1",
            api_key="super-secret-key",
            model="m",
        )
        with mock.patch.object(llm, "embedding_model", return_value="m"):
            with self.assertRaises(llm.EmbeddingError) as cm:
                llm.embed_texts(["x"], cfg)
        self.assertNotIn("super-secret-key", str(cm.exception))
        with mock.patch.object(
            llm, "_post_json", side_effect=RuntimeError("oops super-secret-key")
        ):
            with self.assertRaises(llm.EmbeddingError) as cm:
                llm.embed_texts(["x"], cfg)
        self.assertNotIn("super-secret-key", str(cm.exception))

    def test_embedding_model_mock_returns_empty(self):
        self.assertEqual(llm.embedding_model({"mock": True}), "")


if __name__ == "__main__":
    unittest.main()
