"""World Info bridge: our lorebook entries ↔ SillyTavern world book format."""

import unittest

from server import worldinfo

ENTRIES = [
    {
        "id": "a1",
        "title": "Башня",
        "keys": ["башня", "вышка"],
        "content": "Каменная башня.",
        "constant": True,
        "tags": ["world"],
    },
    {
        "id": "a2",
        "title": "Река",
        "keys": ["река"],
        "content": "Река тёмная.",
        "constant": False,
        "tags": [],
    },
]


class ToWorldInfoTests(unittest.TestCase):
    def test_shape(self):
        book = worldinfo.to_worldinfo(ENTRIES, name="Мир", description="d")
        self.assertEqual(book["name"], "Мир")
        self.assertEqual(book["description"], "d")
        self.assertEqual(list(book["entries"]), ["0", "1"])
        e0 = book["entries"]["0"]
        self.assertEqual(e0["uid"], 0)
        self.assertEqual(e0["key"], ["башня", "вышка"])
        self.assertEqual(e0["comment"], "Башня")
        self.assertEqual(e0["content"], "Каменная башня.")
        self.assertTrue(e0["constant"])
        self.assertFalse(book["entries"]["1"]["constant"])
        self.assertFalse(e0["disable"])
        self.assertEqual(e0["order"], 100)

    def test_empty_book(self):
        book = worldinfo.to_worldinfo([])
        self.assertEqual(book["entries"], {})

    def test_exports_internal_fields(self):
        entries = [
            {
                "title": "Замок",
                "keys": ["замок"],
                "secondary_keys": ["король"],
                "selective": True,
                "insertion_order": 7,
                "content": "Текст.",
            }
        ]
        e = worldinfo.to_worldinfo(entries)["entries"]["0"]
        self.assertEqual(e["keysecondary"], ["король"])
        self.assertTrue(e["selective"])
        self.assertEqual(e["order"], 7)
        self.assertEqual(e["position"], 0)
        self.assertFalse(e["disable"])

    def test_ordinary_entry_keeps_old_defaults(self):
        e = worldinfo.to_worldinfo(ENTRIES)["entries"]["0"]
        self.assertEqual(e["keysecondary"], [])
        self.assertFalse(e["selective"])
        self.assertEqual(e["order"], 100)


class FromWorldInfoTests(unittest.TestCase):
    def test_defaults_applied(self):
        book = {
            "entries": {
                "0": {
                    "uid": 0,
                    "key": [" Меч "],
                    "comment": "Меч",
                    "content": "Старый меч.",
                }
            }
        }
        entries = worldinfo.from_worldinfo(book)
        self.assertEqual(len(entries), 1)
        e = entries[0]
        self.assertEqual(e["title"], "Меч")
        self.assertEqual(e["keys"], ["меч"])
        self.assertEqual(e["content"], "Старый меч.")
        self.assertFalse(e["constant"])
        self.assertEqual(e["tags"], [])
        self.assertTrue(e["id"])

    def test_roundtrip_preserves_content(self):
        book = worldinfo.to_worldinfo(ENTRIES)
        entries = worldinfo.from_worldinfo(book)
        self.assertEqual(len(entries), 2)
        self.assertEqual(entries[0]["title"], "Башня")
        self.assertEqual(entries[0]["keys"], ["башня", "вышка"])
        self.assertEqual(entries[0]["content"], "Каменная башня.")
        self.assertTrue(entries[0]["constant"])
        self.assertEqual(entries[1]["content"], "Река тёмная.")

    def test_array_entries_tolerated(self):
        book = {"entries": [{"keys": ["x"], "content": "y", "comment": "X"}]}
        entries = worldinfo.from_worldinfo(book)
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["title"], "X")

    def test_empty_stub_skipped(self):
        book = {"entries": {"0": {"uid": 0, "key": [], "comment": "", "content": "  "}}}
        self.assertEqual(worldinfo.from_worldinfo(book), [])

    def test_roundtrip_preserves_internal_fields(self):
        entries = [
            {
                "title": "Замок",
                "keys": ["замок"],
                "secondary_keys": ["король", "трон"],
                "selective": True,
                "insertion_order": 7,
                "content": "Текст.",
                "constant": False,
                "tags": [],
            }
        ]
        back = worldinfo.from_worldinfo(worldinfo.to_worldinfo(entries))[0]
        self.assertEqual(back["secondary_keys"], ["король", "трон"])
        self.assertTrue(back["selective"])
        self.assertEqual(back["insertion_order"], 7)

    def test_disabled_entry_skipped(self):
        book = {
            "entries": {
                "0": {
                    "key": ["замок"],
                    "comment": "Замок",
                    "content": "Текст.",
                    "disable": True,
                },
                "1": {
                    "key": ["лес"],
                    "comment": "Лес",
                    "content": "Лес.",
                    "disable": False,
                },
            }
        }
        entries = worldinfo.from_worldinfo(book)
        self.assertEqual([e["title"] for e in entries], ["Лес"])

    def test_old_book_without_new_fields_reads(self):
        book = {
            "entries": {
                "0": {"key": ["меч"], "comment": "Меч", "content": "Старый меч."}
            }
        }
        e = worldinfo.from_worldinfo(book)[0]
        self.assertEqual(e["secondary_keys"], [])
        self.assertFalse(e["selective"])
        self.assertEqual(e["insertion_order"], 100)

    def test_garbage_order_defaults(self):
        book = {
            "entries": {
                "0": {
                    "key": ["меч"],
                    "comment": "Меч",
                    "content": "Меч.",
                    "order": "высокий",
                }
            }
        }
        e = worldinfo.from_worldinfo(book)[0]
        self.assertEqual(e["insertion_order"], 100)

    def test_rejects_bad_shapes(self):
        for bad in ([], {"entries": 5}, {"entries": {"0": "text"}}):
            with self.assertRaises(worldinfo.WorldInfoError):
                worldinfo.from_worldinfo(bad)
