"""Automatic story recap: storage, prompt window, background memory, backup."""

import io
import os
import unittest
import zipfile
from unittest import mock

from server import api, backup, llm, lorebook, memory, prompts, storage


class RecapStorageTests(unittest.TestCase):
    def setUp(self):
        self.pid = storage.active_profile_id()
        storage.clear_recap()

    def tearDown(self):
        storage.activate_profile(self.pid)
        storage.clear_recap()

    def test_default_is_empty(self):
        r = storage.get_recap()
        self.assertEqual(r["text"], "")
        self.assertEqual(r["covered_id"], "")
        self.assertEqual(r["version"], 1)

    def test_set_and_get(self):
        storage.set_recap("Краткий пересказ", "id-42")
        r = storage.get_recap()
        self.assertEqual(r["text"], "Краткий пересказ")
        self.assertEqual(r["covered_id"], "id-42")
        self.assertGreater(r["updated"], 0)

    def test_long_text_is_truncated(self):
        storage.set_recap("x" * 5000, "m1")
        self.assertEqual(len(storage.get_recap()["text"]), 4000)

    def test_clear(self):
        storage.set_recap("text", "m1")
        storage.clear_recap()
        r = storage.get_recap()
        self.assertEqual(r["text"], "")
        self.assertEqual(r["covered_id"], "")

    def test_profile_isolation(self):
        storage.set_recap("A recap", "a1")
        other = storage.create_profile("T-recap-other")
        try:
            storage.activate_profile(other)
            self.assertEqual(storage.get_recap()["text"], "")
            storage.set_recap("B recap", "b1")
            self.assertEqual(storage.recap_for(self.pid)["text"], "A recap")
            storage.activate_profile(self.pid)
            self.assertEqual(storage.get_recap()["text"], "A recap")
        finally:
            storage.activate_profile(self.pid)
            storage.delete_profile(other)

    def test_corrupt_recap_recovers_from_bak(self):
        storage.set_recap("first", "m1")
        storage.set_recap("second", "m2")
        path = os.path.join(storage._profile_dir(self.pid), "recap.json")
        with open(path, "w", encoding="utf-8") as f:
            f.write("{corrupt")
        self.assertEqual(storage.recap_for(self.pid)["text"], "first")


class SummarizeRecapTests(unittest.TestCase):
    def test_returns_model_text_and_includes_both_parts(self):
        captured = []

        def fake_chat(msgs, cfg=None, **kw):
            captured.append(msgs)
            return "  updated recap  "

        with mock.patch.object(llm, "chat", side_effect=fake_chat):
            out = llm.summarize_recap("old facts", "new events", {"lang": "en"})
        self.assertEqual(out, "updated recap")
        prompt = captured[0][0]["content"]
        self.assertIn("old facts", prompt)
        self.assertIn("new events", prompt)
        self.assertIn("Update the story recap", prompt)

    def test_russian_prompt(self):
        captured = []

        def fake_chat(msgs, cfg=None, **kw):
            captured.append(msgs)
            return "ok"

        with mock.patch.object(llm, "chat", side_effect=fake_chat):
            llm.summarize_recap("старое", "новое", {"lang": "ru"})
        prompt = captured[0][0]["content"]
        self.assertIn("Обнови пересказ истории", prompt)
        self.assertIn("Старый пересказ:", prompt)
        self.assertIn("Новые события:", prompt)

    def test_input_is_capped(self):
        captured = []

        def fake_chat(msgs, cfg=None, **kw):
            captured.append(msgs)
            return "ok"

        with mock.patch.object(llm, "chat", side_effect=fake_chat):
            llm.summarize_recap("x" * 5000, "y" * 20000, {"lang": "en"})
        prompt = captured[0][0]["content"]
        self.assertLessEqual(len(prompt), 12000 + 1000)

    def test_empty_reply_returns_empty_string(self):
        with mock.patch.object(llm, "chat", return_value="   "):
            self.assertEqual(llm.summarize_recap("a", "b", {"lang": "en"}), "")
        with mock.patch.object(llm, "chat", return_value=None):
            self.assertEqual(llm.summarize_recap("a", "b", {"lang": "en"}), "")


class MemoryLogicTests(unittest.TestCase):
    def setUp(self):
        storage.clear_recap()
        storage.history_store.set([])

    def tearDown(self):
        storage.clear_recap()
        storage.history_store.set([])

    def seed(self, n):
        out = []
        for i in range(n):
            out.append(
                storage.append_message("user" if i % 2 == 0 else "assistant", f"m{i}")
            )
        return out

    def test_due_false_when_too_few_old(self):
        h = [{"id": f"i{i}", "role": "user", "content": "x"} for i in range(7)]
        # window 2 → 5 old messages < 6
        self.assertFalse(memory.due(h, "", 2))
        self.assertFalse(memory.due(h[:5], "", 0))

    def test_due_true_when_enough_old(self):
        h = [{"id": f"i{i}", "role": "user", "content": "x"} for i in range(10)]
        self.assertTrue(memory.due(h, "", 4))
        # covered i0 → 5 old messages after it before window → not yet
        self.assertFalse(memory.due(h, "i0", 4))

    def test_due_true_after_covered_id(self):
        h = [{"id": f"i{i}", "role": "user", "content": "x"} for i in range(14)]
        self.assertTrue(memory.due(h, "i0", 4))
        self.assertFalse(memory.due(h, "i6", 4))

    def test_due_true_when_covered_missing(self):
        h = [{"id": f"i{i}", "role": "user", "content": "x"} for i in range(12)]
        self.assertTrue(memory.due(h, "gone", 4))

    def test_build_transcript(self):
        t = memory.build_transcript(
            [
                {"role": "user", "content": "hi"},
                {"role": "assistant", "content": "hello"},
            ]
        )
        self.assertEqual(t, "User: hi\nAssistant: hello")

    def test_update_recap_creates_text_and_covered_id(self):
        msgs = self.seed(10)
        cfg = {"max_history_msgs": 4, "lang": "en"}
        with mock.patch.object(
            llm, "summarize_recap", return_value="Summary text"
        ) as fake:
            new = memory.update_recap(
                storage.history_store.get(), storage.get_recap(), cfg
            )
        self.assertEqual(new["text"], "Summary text")
        self.assertEqual(new["covered_id"], msgs[5]["id"])
        self.assertEqual(storage.get_recap()["text"], "Summary text")
        args = fake.call_args[0]
        self.assertEqual(args[0], "")
        self.assertIn("User: m0", args[1])
        self.assertIn("Assistant: m5", args[1])

    def test_update_recap_missing_covered_rebuilds_from_scratch(self):
        self.seed(10)
        old = {"version": 1, "text": "stale recap", "covered_id": "gone"}
        with mock.patch.object(llm, "summarize_recap", return_value="fresh") as fake:
            new = memory.update_recap(
                storage.history_store.get(), old, {"max_history_msgs": 4}
            )
        self.assertEqual(new["text"], "fresh")
        args = fake.call_args[0]
        self.assertEqual(args[0], "")  # old recap not reused
        self.assertIn("User: m0", args[1])

    def test_update_recap_empty_reply_keeps_old(self):
        self.seed(10)
        storage.set_recap("old", "m0")
        old = storage.get_recap()
        with mock.patch.object(llm, "summarize_recap", return_value="   "):
            new = memory.update_recap(
                storage.history_store.get(), old, {"max_history_msgs": 4}
            )
        self.assertEqual(new["text"], "old")
        self.assertEqual(storage.get_recap()["text"], "old")

    def test_update_recap_error_leaves_old(self):
        self.seed(10)
        storage.set_recap("old", "gone")
        old = storage.get_recap()
        with mock.patch.object(
            llm, "summarize_recap", side_effect=llm.LLMError("down")
        ):
            with self.assertRaises(llm.LLMError):
                memory.update_recap(
                    storage.history_store.get(), old, {"max_history_msgs": 4}
                )
        self.assertEqual(storage.get_recap(), old)


class LifecycleTests(unittest.TestCase):
    def setUp(self):
        storage.config_store.update(lambda d: d.update(max_history_msgs=4))
        storage.history_store.set([])
        storage.clear_recap()

    def tearDown(self):
        storage.config_store.update(lambda d: d.update(max_history_msgs=40))
        storage.history_store.set([])
        storage.clear_recap()

    def seed(self, n=10):
        for i in range(n):
            storage.append_message("user" if i % 2 == 0 else "assistant", f"m{i}")
        return storage.history_store.get()

    def test_state_includes_recap(self):
        storage.set_recap("state recap", "m0")
        r = api.handle("GET", "/api/state", None)
        self.assertEqual(r["recap"]["text"], "state recap")

    def test_clear_history_clears_recap(self):
        self.seed()
        storage.set_recap("old", "m0")
        api.handle("POST", "/api/history/clear", {})
        self.assertEqual(storage.get_recap()["text"], "")
        self.assertEqual(storage.get_recap()["covered_id"], "")

    def test_commit_clear_after_clears_recap(self):
        self.seed()
        storage.set_recap("old", "m0")
        api.handle(
            "POST",
            "/api/story/commit",
            {"mode": "manual", "text": "Chapter text", "clear_after": True},
        )
        self.assertEqual(storage.get_recap()["text"], "")
        storage.history_store.set([])
        storage.lorebook_store.set([])

    def test_edit_old_message_clears_recap(self):
        h = self.seed()
        storage.set_recap("old", "m0")
        api.handle("POST", "/api/history/edit", {"id": h[0]["id"], "text": "edited"})
        self.assertEqual(storage.get_recap()["text"], "")

    def test_edit_inside_window_keeps_recap(self):
        h = self.seed()
        storage.set_recap("old", "m0")
        api.handle("POST", "/api/history/edit", {"id": h[9]["id"], "text": "edited"})
        self.assertEqual(storage.get_recap()["text"], "old")

    def test_delete_old_message_clears_recap(self):
        h = self.seed()
        storage.set_recap("old", "m0")
        api.handle("POST", "/api/history/delete", {"id": h[0]["id"]})
        self.assertEqual(storage.get_recap()["text"], "")

    def test_delete_inside_window_keeps_recap(self):
        h = self.seed()
        storage.set_recap("old", "m0")
        api.handle("POST", "/api/history/delete", {"id": h[9]["id"]})
        self.assertEqual(storage.get_recap()["text"], "old")


class BackupRecapTests(unittest.TestCase):
    def setUp(self):
        self.prev = storage.active_profile_id()
        self.created = []

    def tearDown(self):
        storage.activate_profile(self.prev)
        for p in self.created:
            try:
                storage.delete_profile(p)
            except ValueError:
                pass

    def test_backup_roundtrip_restores_recap(self):
        pid = storage.create_profile("RecapBackup")
        self.created.append(pid)
        storage.activate_profile(pid)
        storage.set_recap("backup recap", "m7")
        data, _ = backup.build_backup()
        storage.clear_recap()
        before = {p["id"] for p in storage.list_profiles()}
        backup.import_backup(data)
        for p in storage.list_profiles():
            if p["id"] not in before:
                self.created.append(p["id"])
        restored = [p for p in storage.list_profiles() if p["name"] == "RecapBackup"]
        self.assertEqual(len(restored), 2)  # original + imported copy
        imported = [p for p in restored if p["id"] != pid][0]
        self.assertEqual(storage.recap_for(imported["id"])["text"], "backup recap")
        self.assertEqual(storage.recap_for(imported["id"])["covered_id"], "m7")

    def test_old_archive_without_recap_imports(self):
        pid = storage.create_profile("NoRecapBackup")
        self.created.append(pid)
        storage.activate_profile(pid)
        data, _ = backup.build_backup()
        src = zipfile.ZipFile(io.BytesIO(data))
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as dst:
            for info in src.infolist():
                if info.filename.endswith("/recap.json"):
                    continue
                dst.writestr(info, src.read(info.filename))
        old_data = buf.getvalue()
        before = {p["id"] for p in storage.list_profiles()}
        summary = backup.import_backup(old_data)
        self.assertEqual(summary["skipped"], [])
        for p in storage.list_profiles():
            if p["id"] not in before:
                self.created.append(p["id"])
        imported = [
            p
            for p in storage.list_profiles()
            if p["name"] == "NoRecapBackup" and p["id"] != pid
        ]
        self.assertEqual(len(imported), 1)
        self.assertEqual(storage.recap_for(imported[0]["id"])["text"], "")


class MemoryHookTests(unittest.TestCase):
    def setUp(self):
        storage.config_store.update(
            lambda d: d.update(
                mock=True,
                lang="en",
                story_lang="",
                api_url="http://127.0.0.1:1/v1",
                max_history_msgs=4,
            )
        )
        storage.history_store.set([])
        storage.lorebook_store.set([])
        storage.clear_recap()

    def tearDown(self):
        storage.config_store.update(lambda d: d.update(max_history_msgs=40))
        storage.history_store.set([])
        storage.clear_recap()

    def seed(self, n):
        for i in range(n):
            storage.append_message("user" if i % 2 == 0 else "assistant", f"m{i}")

    def test_successful_turn_updates_recap(self):
        self.seed(8)
        with mock.patch.object(llm, "chat", return_value="reply"):
            with mock.patch.object(
                llm, "summarize_recap", return_value="Recap after turn"
            ):
                r = api.handle("POST", "/api/chat", {"message": "next"})
        self.assertEqual(r["reply"], "reply")
        self.assertEqual(storage.get_recap()["text"], "Recap after turn")
        self.assertTrue(storage.get_recap()["covered_id"])
        self.assertEqual(len(storage.history_store.get()), 10)

    def test_recap_error_never_breaks_chat(self):
        self.seed(8)
        with mock.patch.object(llm, "chat", return_value="reply"):
            with mock.patch.object(
                llm, "summarize_recap", side_effect=llm.LLMError("down")
            ):
                r = api.handle("POST", "/api/chat", {"message": "next"})
        self.assertEqual(r["reply"], "reply")
        self.assertEqual(len(storage.history_store.get()), 10)
        self.assertEqual(storage.get_recap()["text"], "")

    def test_failed_generation_does_not_touch_recap(self):
        self.seed(8)
        storage.set_recap("old recap", "m0")
        with mock.patch.object(llm, "chat", side_effect=llm.LLMError("down")):
            with self.assertRaises(llm.LLMError):
                api.handle("POST", "/api/chat", {"message": "next"})
        self.assertEqual(storage.get_recap()["text"], "old recap")

    def test_maybe_update_skips_empty_or_zero_window(self):
        with mock.patch.object(memory, "update_recap") as upd:
            memory.maybe_update(storage.history_store, {"max_history_msgs": 4})
            memory.maybe_update(storage.history_store, {"max_history_msgs": 0})
        upd.assert_not_called()


class PromptWindowTests(unittest.TestCase):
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
        storage.history_store.set([])
        storage.lorebook_store.set([])
        storage.clear_recap()

    def tearDown(self):
        storage.clear_recap()

    def seed(self, n):
        for i in range(n):
            role = "user" if i % 2 == 0 else "assistant"
            storage.append_message(role, f"msg {i}")

    def test_recent_messages_helper(self):
        h = [{"id": str(i)} for i in range(10)]
        self.assertEqual(
            [m["id"] for m in storage.recent_messages(h, 4)], ["6", "7", "8", "9"]
        )
        self.assertEqual(storage.recent_messages(h, 0), h)
        self.assertEqual(storage.recent_messages([], 5), [])

    def test_only_window_goes_to_model(self):
        self.seed(10)
        storage.config_store.update(lambda d: d.update(max_history_msgs=4))
        captured = []

        def fake_chat(messages, cfg=None, **kw):
            captured.append(messages)
            return "ok"

        with mock.patch.object(llm, "chat", side_effect=fake_chat):
            api.handle("POST", "/api/chat", {"message": "new message"})
        sent = captured[0][1:]
        self.assertEqual(len(sent), 4)
        self.assertTrue(sent[-1]["content"].startswith("new message"))
        self.assertEqual(sent[-2]["content"], "msg 9")
        self.assertNotIn("msg 0", [m["content"] for m in sent])

    def test_recap_in_system_prompt_once_and_before_style(self):
        self.seed(4)
        storage.set_recap("Old events happened.", "m0")
        captured = []

        def fake_chat(messages, cfg=None, **kw):
            captured.append(messages)
            return "ok"

        with mock.patch.object(llm, "chat", side_effect=fake_chat):
            api.handle("POST", "/api/chat", {"message": "next"})
        sysp = captured[0][0]["content"]
        self.assertEqual(sysp.count("Old events happened."), 1)
        self.assertIn("Story so far (earlier events):\nOld events happened.", sysp)
        sent_history = storage.history_store.get()[:-1]  # before the mock reply
        style = prompts.style_block(
            storage.recent_messages(sent_history, 40), "en", "story"
        )
        self.assertTrue(sysp.endswith(style))

    def test_no_recap_section_when_empty(self):
        self.seed(2)
        ctx = lorebook.build_context(
            storage.history_store.get(), storage.config_store.get()
        )
        self.assertNotIn("Story so far", ctx)
        self.assertNotIn("Ранее в истории", ctx)

    def test_recap_ru_label(self):
        storage.config_store.update(lambda d: d.update(lang="ru"))
        ctx = lorebook.build_context(
            storage.history_store.get(),
            storage.config_store.get(),
            recap="События прошлого.",
        )
        self.assertIn("Ранее в истории:\nСобытия прошлого.", ctx)

    def test_rewrite_gets_recap_and_keeps_working(self):
        self.seed(4)
        storage.set_recap("Recap text.", "m0")
        captured = []

        def fake_chat(messages, cfg=None, **kw):
            captured.append(messages)
            return "rewritten"

        target = storage.history_store.get()[-1]
        with mock.patch.object(llm, "chat", side_effect=fake_chat):
            r = api.handle(
                "POST",
                "/api/rewrite_message",
                {"id": target["id"], "instruction": "shorter"},
            )
        self.assertEqual(r["reply"], "rewritten")
        self.assertIn("Recap text.", captured[0][0]["content"])
        self.assertEqual(captured[0][-1]["role"], "user")
        self.assertIn("shorter", captured[0][-1]["content"])


if __name__ == "__main__":
    unittest.main()
