"""Long-story resilience: trimming at append time, two interleaved plot
lines inside ONE story (an artistic device — the user switches between the
lines turn by turn), chronicle budget, context-payload integrity, long
messages and mid-history edits.

Everything runs against the mock pipeline — no model server involved.
The story content is Russian on purpose: it exercises Cyrillic key/stem
matching and multi-byte length handling the way a real long story would.
"""

import unittest
from unittest import mock

from server import api, llm, lorebook, storage, wizard


class LongStoryBase(unittest.TestCase):
    def setUp(self):
        # deterministic environment: mock mode, unreachable-but-instant URL
        # (nothing listens on port 1), Russian, empty profile state
        storage.config_store.update(
            lambda d: d.update(
                mock=True,
                lang="ru",
                api_url="http://127.0.0.1:1/v1",
                temperature=0.9,
                max_tokens=1024,
                max_history_msgs=40,
                max_story_chars=4000,
            )
        )
        storage.history_store.set([])
        storage.lorebook_store.set([])
        storage.connections_store.set([])  # no remembered servers leaking in
        wizard.reset()

    def seed(self, *pairs):
        for role, content in pairs:
            storage.append_message(role, content)
        return storage.history_store.get()

    def cfg(self):
        return storage.config_store.get()


class FullHistoryTests(LongStoryBase):
    """The store keeps every message: max_history_msgs is only the model
    window, never a storage limit."""

    def test_history_grows_in_order(self):
        storage.config_store.update(lambda d: d.update(max_history_msgs=20))
        for i in range(50):
            storage.append_message("user" if i % 2 == 0 else "assistant", f"msg {i}")
        h = storage.history_store.get()
        self.assertEqual(len(h), 50)
        self.assertEqual([m["content"] for m in h], [f"msg {i}" for i in range(50)])
        ids = [m["id"] for m in h]
        self.assertEqual(len(set(ids)), len(ids))

    def test_chat_pipeline_keeps_every_turn(self):
        storage.config_store.update(lambda d: d.update(max_history_msgs=10))
        for i in range(8):
            r = api.handle("POST", "/api/chat", {"message": f"ход {i}"})
            self.assertIn("[mock]", r["reply"])
        h = storage.history_store.get()
        self.assertEqual(len(h), 16)
        self.assertEqual(h[0]["content"], "ход 0")
        self.assertEqual(h[0]["role"], "user")
        self.assertEqual(h[-1]["role"], "assistant")
        self.assertEqual([m["role"] for m in h], ["user", "assistant"] * 8)

    def test_ids_stay_stable(self):
        storage.config_store.update(lambda d: d.update(max_history_msgs=6))
        ids = [storage.append_message("user", f"m{i}")["id"] for i in range(10)]
        h = storage.history_store.get()
        self.assertEqual([m["id"] for m in h], ids)


class ParallelPlotTests(LongStoryBase):
    """Two plot lines interleaved inside one story: the program must keep
    both coherent — lorebook keys re-activate per line, the chronicle
    remembers both chapters, nothing mixes up."""

    def setUp(self):
        super().setUp()
        lorebook.add_entry(
            "Корсар",
            ["корсар", "каперман", "фрегат"],
            "Линия A: корсар Вейр гонится за фригатом «Северный ветер».",
        )
        lorebook.add_entry(
            "Инквизиция",
            ["инквизиция", "улика", "дознаватель"],
            "Линия B: дознаватель Марта собирает улики против ордена.",
        )

    def test_both_lines_mentioned_both_active(self):
        self.seed(
            (
                "user",
                "Корсар Вейр вышел в море, а дознаватель Марта нашла новую улику.",
            ),
            ("assistant", "Море шумело…"),
        )
        ctx = lorebook.build_context(storage.history_store.get(), self.cfg())
        self.assertIn("Корсар", ctx)
        self.assertIn("Инквизиция", ctx)

    def test_window_drops_old_line(self):
        # line A mentioned first, then a long filler pushes it out of the
        # 4000-char activation window, then line B is mentioned
        filler = "Свеча догорала, и тень её дрожала по каменной стене. " * 120
        self.assertGreater(len(filler), 4000)
        self.seed(
            ("user", "Корсар Вейр отдал приказ."),
            ("assistant", "Экипаж замер."),
            ("user", filler),
            ("user", "Дознаватель Марта снова нашла улику."),
        )
        active = lorebook.active_entries(
            storage.lorebook_store.get(), storage.history_store.get()
        )
        titles = [e["title"] for e in active]
        self.assertIn("Инквизиция", titles)
        self.assertNotIn("Корсар", titles)  # outside the window now

    def test_switching_lines_back_and_forth(self):
        # the user alternates between the lines, then returns to line A:
        # its entry must re-activate and the history must stay ordered
        self.seed(
            ("user", "Корсар Вейр приближается к гавани."),
            ("assistant", "Паруса надвигались."),
            ("user", "А дознаватель Марта тем временем допрашивала свидетеля."),
            ("assistant", "Свидетель побледнел."),
            ("user", "Но корсар Вейр был ближе, чем казалось."),
        )
        h = storage.history_store.get()
        self.assertEqual(
            [m["role"] for m in h], ["user", "assistant", "user", "assistant", "user"]
        )
        ids = [m["id"] for m in h]
        self.assertEqual(len(set(ids)), len(ids))
        ctx = lorebook.build_context(h, self.cfg())
        self.assertIn("Корсар", ctx)  # line A active again
        self.assertIn("Инквизиция", ctx)  # line B still in the window

    def test_constant_entry_always_active(self):
        lorebook.add_entry(
            "Мир", [], "Мир парусного флота: порты, гильдии, бури.", constant=True
        )
        self.seed(("user", "Обычный день без имён."), ("assistant", "Скучный."))
        active = lorebook.active_entries(
            storage.lorebook_store.get(), storage.history_store.get()
        )
        self.assertIn("Мир", [e["title"] for e in active])

    def test_chronicle_two_chapters_both_present(self):
        self.seed(("user", "Корсар Вейр ждёт штиля."), ("assistant", "Море молчало."))
        api.handle(
            "POST",
            "/api/story/commit",
            {
                "title": "Глава A",
                "mode": "manual",
                "text": "Корсар Вейр захватил шхуну у берегов Таррассона.",
            },
        )
        self.seed(("user", "Марта прочесала архив."), ("assistant", "Пыль и тишина."))
        api.handle(
            "POST",
            "/api/story/commit",
            {
                "title": "Глава B",
                "mode": "manual",
                "text": "Марта нашла улики в архиве ордена.",
            },
        )
        ctx = lorebook.build_context(storage.history_store.get(), self.cfg())
        self.assertIn("--- Глава A ---", ctx)
        self.assertIn("--- Глава B ---", ctx)

    def test_commit_clear_history_chronicle_survives(self):
        self.seed(
            ("user", "Буря настигла фрегат."), ("assistant", "Ветер выл в снастях.")
        )
        api.handle(
            "POST",
            "/api/story/commit",
            {
                "title": "Пролог",
                "mode": "manual",
                "text": "Буря уничтожила фрегат «Северный ветер».",
                "clear_after": True,
            },
        )
        self.assertEqual(storage.history_store.get(), [])
        captured = {}

        def fake_chat(messages, cfg=None, **kw):
            captured["messages"] = messages
            return "[mock] продолжение"

        with mock.patch.object(llm, "chat", side_effect=fake_chat):
            api.handle("POST", "/api/chat", {"message": "Что было дальше?"})
        sysp = captured["messages"][0]["content"]
        self.assertIn("Пролог", sysp)  # chapter still in context
        self.assertIn("«Северный ветер»", sysp)


class ChronicleBudgetTests(LongStoryBase):
    def _chapter(self, title, size):
        lorebook.add_story_entry(title, "x" * size, ["story"])

    def test_budget_respected(self):
        storage.config_store.update(lambda d: d.update(max_story_chars=1500))
        for i in (1, 2, 3, 4):
            self._chapter(f"Глава {i}", 600)
        text = lorebook.chronicle_text(storage.lorebook_store.get(), self.cfg())
        self.assertLessEqual(len(text), 1500)
        self.assertIn("Глава 4", text)  # newest first
        self.assertIn("Глава 3", text)
        self.assertNotIn("Глава 2", text)
        self.assertNotIn("Глава 1", text)

    def test_oversized_chapter_skipped_not_fatal(self):
        # regression: one chapter larger than the whole budget used to
        # `break` the loop and wipe the chronicle entirely; it must be
        # skipped so older chapters still enter the context
        lorebook.add_story_entry("Старая", "старые события", ["story"])
        lorebook.add_story_entry("Гигант", "Г" * 5000, ["story"])
        lorebook.add_story_entry("Новая", "новые события", ["story"])
        storage.config_store.update(lambda d: d.update(max_story_chars=1000))
        text = lorebook.chronicle_text(storage.lorebook_store.get(), self.cfg())
        self.assertIn("Новая", text)
        self.assertIn("Старая", text)
        self.assertIn("старые события", text)
        self.assertNotIn("Г" * 100, text)  # the giant chapter is out

    def test_single_oversized_chapter_gives_empty(self):
        self._chapter("Толстая", 5000)
        storage.config_store.update(lambda d: d.update(max_story_chars=1000))
        self.assertEqual(
            lorebook.chronicle_text(storage.lorebook_store.get(), self.cfg()), ""
        )

    def test_no_story_entries_empty(self):
        lorebook.add_entry("Ключевая", ["ключ"], "Обычная запись.")
        self.assertEqual(
            lorebook.chronicle_text(storage.lorebook_store.get(), self.cfg()), ""
        )


class LongMessageTests(LongStoryBase):
    def test_five_k_message_roundtrip(self):
        text = "Длинное повествование о море. " * 300  # ~7.5k chars
        self.assertGreater(len(text), 5000)
        storage.append_message("user", text)
        h = storage.history_store.get()
        self.assertEqual(h[-1]["content"], text)
        self.assertEqual(len(h[-1]["content"]), len(text))

    def test_long_message_sent_intact(self):
        # llm.py must not silently truncate: the full message goes to the model
        # (_generate strips outer whitespace — that is expected, the body itself
        # must survive whole)
        text = ("Сцена в порту Таррассона. " * 400).strip()
        self.assertGreater(len(text), 5000)
        captured = {}

        def fake_chat(messages, cfg=None, **kw):
            captured["messages"] = messages
            return "[mock] длинный ответ"

        with mock.patch.object(llm, "chat", side_effect=fake_chat):
            r = api.handle("POST", "/api/chat", {"message": text})
        self.assertEqual(r["reply"], "[mock] длинный ответ")
        # the full text survives whole — the language note may ride at the end
        self.assertTrue(
            any(m["content"].startswith(text) for m in captured["messages"])
        )


class ContextPayloadTests(LongStoryBase):
    def test_system_prompt_and_history_sent_intact(self):
        lorebook.add_entry("Меч", ["меч"], "Зачарованный меч отца.")
        lorebook.add_story_entry("Пролог", "В порту Таррассона прошла буря.", ["story"])
        self.seed(
            ("user", "Старый меч лежал на столе."),
            ("assistant", "Он мерцал в темноте."),
        )
        captured = {}

        def fake_chat(messages, cfg=None, **kw):
            captured["messages"] = messages
            return "Продолжение."

        with mock.patch.object(llm, "chat", side_effect=fake_chat):
            r = api.handle("POST", "/api/chat", {"message": "Меч снова засиял."})
        msgs = captured["messages"]
        self.assertEqual(msgs[0]["role"], "system")
        sysp = msgs[0]["content"]
        self.assertIn("Меч", sysp)  # key-matched lorebook entry
        self.assertIn("Пролог", sysp)  # chronicle chapter
        # the whole (trimmed) history is sent, in order, untruncated — the
        # language note may ride at the end of the last user message
        self.assertEqual([m["role"] for m in msgs[1:]], ["user", "assistant", "user"])
        self.assertTrue(msgs[-1]["content"].startswith("Меч снова засиял."))
        # the reported context_chars matches the system prompt actually sent
        self.assertEqual(r["context_chars"], len(sysp))


class MidHistoryEditTests(LongStoryBase):
    def test_regenerate_at_mid_history(self):
        self.seed(
            *[
                (("user" if i % 2 == 0 else "assistant"), f"сообщение {i}")
                for i in range(10)
            ]
        )
        h = storage.history_store.get()
        target = h[5]  # an assistant message in the middle
        self.assertEqual(target["role"], "assistant")
        captured = {}

        def fake_chat(messages, cfg=None, **kw):
            captured["messages"] = messages
            return "новая середина"

        with mock.patch.object(llm, "chat", side_effect=fake_chat):
            r = api.handle("POST", "/api/regenerate_at", {"id": target["id"]})
        h2 = storage.history_store.get()
        self.assertEqual(len(h2), 6)  # truncated at idx 5 + new reply
        self.assertEqual(h2[5]["content"], "новая середина")
        self.assertEqual(
            [m["content"] for m in h2[:5]], [f"сообщение {i}" for i in range(5)]
        )
        # the model saw the truncated history, not the old tail
        self.assertEqual(len(captured["messages"]), 6)  # system + 5 msgs
        self.assertNotIn("сообщение 9", [m["content"] for m in captured["messages"]])
        self.assertIn(r["reply"], ("новая середина",))

    def test_edit_middle_message_reactivates_lorebook(self):
        lorebook.add_entry("Мост", ["мост"], "Старый каменный мост через пропасть.")
        self.seed(("user", "Они шли вдоль реки."), ("assistant", "Река шумела внизу."))
        ctx = lorebook.build_context(storage.history_store.get(), self.cfg())
        self.assertNotIn("Мост", ctx)  # inactive before the edit
        h = storage.history_store.get()
        api.handle(
            "POST",
            "/api/history/edit",
            {"id": h[0]["id"], "text": "Они шли по старому мосту."},
        )
        h2 = storage.history_store.get()
        self.assertEqual(len(h2), 1)  # an edit drops everything after it
        self.assertEqual(h2[0]["content"], "Они шли по старому мосту.")
        self.assertTrue(h2[0].get("edited"))
        ctx2 = lorebook.build_context(h2, self.cfg())
        self.assertIn("Мост", ctx2)  # now the key matches

    def test_delete_middle_keeps_others(self):
        self.seed(
            *[
                (("user" if i % 2 == 0 else "assistant"), f"сообщение {i}")
                for i in range(6)
            ]
        )
        h = storage.history_store.get()
        api.handle("POST", "/api/history/delete", {"id": h[2]["id"]})
        h2 = storage.history_store.get()
        self.assertEqual(len(h2), 5)
        self.assertEqual(
            [m["content"] for m in h2],
            ["сообщение 0", "сообщение 1", "сообщение 3", "сообщение 4", "сообщение 5"],
        )
        self.assertEqual(h2[2]["id"], h[3]["id"])  # untouched ids stable


class SustainedStoryTests(LongStoryBase):
    """A 60-turn story alternating between two plot lines: the full store
    keeps every message, both lines stay reachable, ids stay stable."""

    def test_sustained_60_turn_story(self):
        storage.config_store.update(lambda d: d.update(max_history_msgs=40))
        lorebook.add_entry("Корсар", ["корсар"], "Линия A: корсар Вейр.")
        lorebook.add_entry("Инквизиция", ["инквизиция"], "Линия B: дознаватель Марта.")
        for i in range(60):
            if i % 2 == 0:
                text = f"Ход {i}: корсар Вейр приближается к берегам."
            else:
                text = f"Ход {i}: дознаватель Марта нашла улику об инквизиции."
            api.handle("POST", "/api/chat", {"message": text})
        h = storage.history_store.get()
        self.assertEqual(len(h), 120)
        ids = [m["id"] for m in h]
        self.assertEqual(len(set(ids)), len(ids))
        # roles strictly alternate user/assistant across the whole story
        self.assertEqual([m["role"] for m in h], ["user", "assistant"] * 60)
        # both lines are still reachable in the current context
        ctx = lorebook.build_context(h, self.cfg())
        self.assertIn("Корсар", ctx)
        self.assertIn("Инквизиция", ctx)


if __name__ == "__main__":
    unittest.main()
