"""Answer variants: regeneration/rewrite keeps old replies, switching API."""

import unittest
from unittest import mock

from server import api, llm, storage


class VariantsTestBase(unittest.TestCase):
    def setUp(self):
        storage.config_store.update(
            lambda d: d.update(
                mock=True,
                lang="en",
                story_lang="",
                api_url="http://127.0.0.1:1/v1",
                temperature=0.9,
                max_tokens=1024,
                max_history_msgs=40,
            )
        )
        storage.activate_profile(storage.active_profile_id())
        storage.history_store.set([])
        storage.lorebook_store.set([])
        storage.clear_recap()

    def tearDown(self):
        storage.history_store.set([])
        storage.clear_recap()

    def seed(self, *pairs):
        out = []
        for role, content in pairs:
            out.append(storage.append_message(role, content))
        return out


class VariantGenerationTests(VariantsTestBase):
    def test_regenerate_adds_variant(self):
        self.seed(("user", "hi"), ("assistant", "old reply"))
        with mock.patch.object(llm, "chat", return_value="new reply"):
            r = api.handle("POST", "/api/regenerate", {})
        self.assertEqual(r["reply"], "new reply")
        hist = storage.history_store.get()
        self.assertEqual(len(hist), 2)
        last = hist[-1]
        self.assertEqual(last["content"], "new reply")
        self.assertEqual(last["variants"], ["old reply", "new reply"])
        self.assertEqual(last["variant_index"], 1)

    def test_repeated_regenerate_gives_three_variants(self):
        self.seed(("user", "hi"), ("assistant", "v1"))
        with mock.patch.object(llm, "chat", return_value="v2"):
            api.handle("POST", "/api/regenerate", {})
        with mock.patch.object(llm, "chat", return_value="v3"):
            api.handle("POST", "/api/regenerate", {})
        last = storage.history_store.get()[-1]
        self.assertEqual(last["variants"], ["v1", "v2", "v3"])
        self.assertEqual(last["variant_index"], 2)
        self.assertEqual(last["content"], "v3")

    def test_rewrite_last_adds_variant(self):
        msgs = self.seed(("user", "u1"), ("assistant", "draft"))
        with mock.patch.object(llm, "chat", return_value="rewritten"):
            api.handle(
                "POST",
                "/api/rewrite_message",
                {"id": msgs[1]["id"], "instruction": "shorter"},
            )
        last = storage.history_store.get()[-1]
        self.assertEqual(last["content"], "rewritten")
        self.assertEqual(last["variants"], ["draft", "rewritten"])
        self.assertEqual(last["variant_index"], 1)
        self.assertTrue(last.get("edited"))
        self.assertTrue(last.get("robot"))

    def test_regenerate_error_keeps_old_history(self):
        self.seed(("user", "hi"), ("assistant", "old reply"))
        before = storage.history_store.get()
        with mock.patch.object(llm, "chat", side_effect=llm.LLMError("down")):
            with self.assertRaises(llm.LLMError):
                api.handle("POST", "/api/regenerate", {})
        self.assertEqual(storage.history_store.get(), before)

    def test_regenerate_at_middle_works_as_before(self):
        msgs = self.seed(
            ("user", "u1"), ("assistant", "a1"), ("user", "u2"), ("assistant", "a2")
        )
        with mock.patch.object(llm, "chat", return_value="a1-again"):
            api.handle("POST", "/api/regenerate_at", {"id": msgs[1]["id"]})
        hist = storage.history_store.get()
        self.assertEqual([m["content"] for m in hist], ["u1", "a1-again"])
        self.assertNotIn("variants", hist[-1])

    def test_old_message_without_variants_regenerates(self):
        self.seed(("user", "hi"), ("assistant", "legacy"))
        with mock.patch.object(llm, "chat", return_value="fresh"):
            api.handle("POST", "/api/regenerate", {})
        last = storage.history_store.get()[-1]
        self.assertEqual(last["variants"], ["legacy", "fresh"])


class VariantSwitchTests(VariantsTestBase):
    def _two_variants(self):
        self.seed(("user", "hi"), ("assistant", "v1"))
        with mock.patch.object(llm, "chat", return_value="v2"):
            api.handle("POST", "/api/regenerate", {})
        return storage.history_store.get()[-1]

    def test_switch_changes_content_and_index(self):
        last = self._two_variants()
        r = api.handle("POST", "/api/history/variant", {"id": last["id"], "index": 0})
        hist = r["history"]
        self.assertEqual(len(hist), 2)
        self.assertEqual(hist[-1]["content"], "v1")
        self.assertEqual(hist[-1]["variant_index"], 0)
        self.assertEqual(hist[-1]["variants"], ["v1", "v2"])

    def test_bad_index_and_unknown_id(self):
        last = self._two_variants()
        for bad in (-1, 2, "x", None, True):
            with self.assertRaises(api.ApiError) as cm:
                api.handle(
                    "POST", "/api/history/variant", {"id": last["id"], "index": bad}
                )
            self.assertEqual(cm.exception.code, 400)
        with self.assertRaises(ValueError):
            api.handle("POST", "/api/history/variant", {"id": "nope", "index": 0})

    def test_cannot_switch_user_message(self):
        msgs = self.seed(("user", "hi"), ("assistant", "v1"))
        with self.assertRaises(api.ApiError) as cm:
            api.handle(
                "POST", "/api/history/variant", {"id": msgs[0]["id"], "index": 0}
            )
        self.assertEqual(cm.exception.code, 400)

    def test_switch_refused_while_generating(self):
        import threading

        last = self._two_variants()
        started, release = threading.Event(), threading.Event()

        def slow(msgs, cfg, cancel=None):
            started.set()
            release.wait(10)
            return "reply"

        result = {}

        def run():
            try:
                result["r"] = api.handle("POST", "/api/chat", {"message": "next"})
            finally:
                release.set()

        with mock.patch.object(llm, "chat", side_effect=slow):
            th = threading.Thread(target=run)
            th.start()
            try:
                self.assertTrue(started.wait(5))
                with self.assertRaises(api.ApiError) as cm:
                    api.handle(
                        "POST",
                        "/api/history/variant",
                        {"id": last["id"], "index": 0},
                    )
                self.assertEqual(cm.exception.code, 409)
            finally:
                release.set()
                th.join(10)

    def test_edit_selected_variant_keeps_others(self):
        last = self._two_variants()
        api.handle("POST", "/api/history/variant", {"id": last["id"], "index": 0})
        r = api.handle(
            "POST", "/api/history/edit", {"id": last["id"], "text": "edited v1"}
        )
        m = r["history"][-1]
        self.assertEqual(m["content"], "edited v1")
        self.assertEqual(m["variants"], ["edited v1", "v2"])
        self.assertEqual(m["variant_index"], 0)

    def test_delete_removes_variants(self):
        last = self._two_variants()
        r = api.handle("POST", "/api/history/delete", {"id": last["id"]})
        self.assertEqual(len(r["history"]), 1)
        self.assertNotIn("variants", r["history"][0])

    def test_state_exposes_variants(self):
        self._two_variants()
        r = api.handle("GET", "/api/state", None)
        last = r["history"][-1]
        self.assertEqual(last["variants"], ["v1", "v2"])
        self.assertEqual(last["variant_index"], 1)

    def test_export_uses_selected_content(self):
        last = self._two_variants()
        api.handle("POST", "/api/history/variant", {"id": last["id"], "index": 0})
        r = api.handle("POST", "/api/export", {"scope": "full", "format": "txt"})
        self.assertIn("v1", r["content"])
        self.assertNotIn("v2", r["content"])


if __name__ == "__main__":
    unittest.main()
