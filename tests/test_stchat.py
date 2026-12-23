"""SillyTavern JSONL pure parse/export tests."""

import json
import threading
import unittest
from unittest import mock

from server import api, exporter, llm, stchat, storage


class ParseTests(unittest.TestCase):
    def test_parses_standard_jsonl_with_broken_lines(self):
        text = "\n".join(
            [
                json.dumps({"user_name": "U", "character_name": "Ария"}),
                "{broken json",
                "[]",
                json.dumps({"mes": "Привет", "is_user": True, "name": "U"}),
                "",
                json.dumps({"mes": "Ответ", "is_user": False, "name": "Ария"}),
            ]
        )
        out = stchat.parse_jsonl(text)
        self.assertEqual(out["character_name"], "Ария")
        self.assertEqual(len(out["messages"]), 2)
        self.assertEqual(out["messages"][0]["role"], "user")
        self.assertEqual(out["messages"][1]["role"], "assistant")
        self.assertEqual(out["messages"][1]["content"], "Ответ")

    def test_system_and_empty_messages_skipped(self):
        text = "\n".join(
            [
                json.dumps({"mes": "sys", "is_system": True}),
                json.dumps({"mes": "", "is_user": True}),
                json.dumps({"mes": "   ", "is_user": True}),
                json.dumps({"mes": "ok", "is_user": True}),
            ]
        )
        out = stchat.parse_jsonl(text)
        self.assertEqual([m["content"] for m in out["messages"]], ["ok"])

    def test_swipes_variants_and_clamped_index(self):
        text = json.dumps(
            {
                "mes": "v2",
                "is_user": False,
                "swipes": ["v1", "v2", "v3"],
                "swipe_id": 2,
            }
        )
        m = stchat.parse_jsonl(text)["messages"][0]
        self.assertEqual(m["variants"], ["v1", "v2", "v3"])
        self.assertEqual(m["variant_index"], 2)
        m2 = stchat.parse_jsonl(
            json.dumps({"mes": "x", "swipes": ["a", "b"], "swipe_id": 9})
        )["messages"][0]
        self.assertEqual(m2["variant_index"], 0)
        m3 = stchat.parse_jsonl(json.dumps({"mes": "x"}))["messages"][0]
        self.assertEqual(m3["variants"], [])
        self.assertEqual(m3["variant_index"], 0)

    def test_bad_input_and_size_limit(self):
        with self.assertRaises(ValueError):
            stchat.parse_jsonl(None)
        with self.assertRaises(ValueError):
            stchat.parse_jsonl("x" * (stchat.MAX_IMPORT_CHARS + 1))


class ExportTests(unittest.TestCase):
    def test_export_header_and_messages(self):
        history = [
            {"role": "user", "content": "Привет", "ts": 1700000000.0},
            {
                "role": "assistant",
                "content": "v2",
                "ts": 1700000060.0,
                "variants": ["v1", "v2"],
                "variant_index": 1,
            },
        ]
        text = stchat.export_jsonl(history, "Ария")
        lines = text.strip().splitlines()
        header = json.loads(lines[0])
        self.assertEqual(header["character_name"], "Ария")
        self.assertEqual(header["user_name"], "User")
        self.assertIn("create_date", header)
        self.assertEqual(header["chat_metadata"], {})
        u = json.loads(lines[1])
        self.assertTrue(u["is_user"])
        self.assertEqual(u["name"], "User")
        self.assertEqual(u["mes"], "Привет")
        self.assertEqual(u["swipes"], ["Привет"])
        a = json.loads(lines[2])
        self.assertFalse(a["is_user"])
        self.assertEqual(a["name"], "Ария")
        self.assertEqual(a["swipes"], ["v1", "v2"])
        self.assertEqual(a["swipe_id"], 1)
        self.assertEqual(a["extra"], {})
        self.assertTrue(text.endswith("\n"))

    def test_roundtrip_preserves_roles_texts_variants(self):
        history = [
            {"role": "user", "content": "hi"},
            {
                "role": "assistant",
                "content": "second",
                "variants": ["first", "second"],
                "variant_index": 1,
            },
        ]
        back = stchat.parse_jsonl(stchat.export_jsonl(history, "Hero"))
        self.assertEqual(back["character_name"], "Hero")
        self.assertEqual(len(back["messages"]), 2)
        self.assertEqual(back["messages"][0]["role"], "user")
        self.assertEqual(back["messages"][0]["content"], "hi")
        self.assertEqual(back["messages"][1]["role"], "assistant")
        self.assertEqual(back["messages"][1]["variants"], ["first", "second"])
        self.assertEqual(back["messages"][1]["variant_index"], 1)

    def test_exporter_format_and_scopes(self):
        self.assertIn("st", exporter.FORMATS)
        history = [
            {"role": "user", "content": "question"},
            {"role": "assistant", "content": "answer"},
        ]
        r = exporter.build_export(history, [], "Hero", fmt="st")
        self.assertTrue(r["filename"].endswith(".jsonl"))
        self.assertEqual(r["mime"], "application/x-ndjson; charset=utf-8")
        self.assertEqual(r["count"], 2)
        self.assertIn("question", r["content"])
        ai = exporter.build_export(history, [], "Hero", scope="ai", fmt="st")
        self.assertIn("answer", ai["content"])
        self.assertNotIn("question", ai["content"])
        user = exporter.build_export(history, [], "Hero", scope="user", fmt="st")
        self.assertIn("question", user["content"])
        self.assertNotIn("answer", user["content"])


class StChatApiTests(unittest.TestCase):
    def setUp(self):
        self.prev = storage.active_profile_id()
        self.before = {p["id"] for p in storage.list_profiles()}
        storage.config_store.update(
            lambda d: d.update(mock=True, api_url="http://127.0.0.1:1/v1")
        )
        storage.activate_profile(self.prev)
        storage.history_store.set([])

    def tearDown(self):
        for p in storage.list_profiles():
            if p["id"] not in self.before:
                try:
                    storage.delete_profile(p["id"])
                except ValueError:
                    pass
        storage.activate_profile(self.prev)

    def _import(self, text, filename="chat.jsonl"):
        return api.handle(
            "POST", "/api/chats/import_st", {"data": text, "filename": filename}
        )

    def test_import_creates_new_profile_and_switches(self):
        storage.append_message("user", "old message")
        old_history = storage.history_store.get()
        text = "\n".join(
            [
                json.dumps({"character_name": "Ария", "user_name": "U"}),
                json.dumps({"mes": "Привет", "is_user": True}),
                json.dumps(
                    {
                        "mes": "Ответ два",
                        "is_user": False,
                        "swipes": ["Ответ один", "Ответ два"],
                        "swipe_id": 1,
                    }
                ),
            ]
        )
        res = self._import(text)
        self.assertEqual(res["st_import"], {"messages": 2, "profile": "Ария"})
        self.assertNotEqual(res["active_profile"], self.prev)
        hist = res["history"]
        self.assertEqual([m["role"] for m in hist], ["user", "assistant"])
        self.assertEqual([m["content"] for m in hist], ["Привет", "Ответ два"])
        self.assertEqual(hist[1]["variants"], ["Ответ один", "Ответ два"])
        self.assertEqual(hist[1]["variant_index"], 1)
        self.assertEqual(storage.read_profile_file(self.prev, "history"), old_history)

    def test_name_falls_back_to_filename(self):
        text = json.dumps({"mes": "hello", "is_user": True})
        res = self._import(text, filename="my_chat.jsonl")
        self.assertEqual(res["st_import"]["profile"], "my_chat")

    def test_empty_or_broken_jsonl_is_400(self):
        for data in ("", "   ", "{broken\n[]", json.dumps({"mes": ""})):
            with self.assertRaises(api.ApiError) as cm:
                self._import(data)
            self.assertEqual(cm.exception.code, 400)
        with self.assertRaises(api.ApiError) as cm:
            self._import("x" * (stchat.MAX_IMPORT_CHARS + 1))
        self.assertEqual(cm.exception.code, 400)

    def test_import_refused_while_generating(self):
        started, release = threading.Event(), threading.Event()

        def slow(msgs, cfg, cancel=None):
            started.set()
            release.wait(10)
            return "reply"

        def run():
            try:
                api.handle("POST", "/api/chat", {"message": "hi"})
            finally:
                release.set()

        with mock.patch.object(llm, "chat", side_effect=slow):
            th = threading.Thread(target=run)
            th.start()
            try:
                self.assertTrue(started.wait(5))
                with self.assertRaises(api.ApiError) as cm:
                    self._import(json.dumps({"mes": "x", "is_user": True}))
                self.assertEqual(cm.exception.code, 409)
                self.assertEqual(cm.exception.key, "err.generation_busy")
            finally:
                release.set()
                th.join(10)

    def test_export_st_route(self):
        storage.history_store.set(
            [
                {"id": "a", "role": "user", "content": "q", "ts": 1.0},
                {"id": "b", "role": "assistant", "content": "a", "ts": 2.0},
            ]
        )
        r = api.handle("POST", "/api/export", {"scope": "full", "format": "st"})
        self.assertTrue(r["filename"].endswith(".jsonl"))
        self.assertEqual(r["mime"], "application/x-ndjson; charset=utf-8")
        lines = r["content"].strip().splitlines()
        self.assertEqual(len(lines), 3)
        self.assertEqual(json.loads(lines[2])["mes"], "a")


if __name__ == "__main__":
    unittest.main()
