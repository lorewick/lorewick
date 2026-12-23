"""Chat export: scopes, formats, localization, filename safety, HTML escaping."""

import base64
import io
import json
import unittest
import xml.etree.ElementTree as ET
import zipfile

from server import exporter

HISTORY = [
    {"id": "m1", "role": "user", "content": "Она вошла в башню.", "ts": 1700000000.0},
    {
        "id": "m2",
        "role": "assistant",
        "content": "Дверь скрипнула…",
        "ts": 1700000060.0,
    },
    {"id": "m3", "role": "user", "content": "Что там?", "ts": 1700000120.0},
]
ENTRIES = [
    {
        "id": "e1",
        "title": "Башня",
        "keys": ["башня"],
        "content": "Каменная башня.",
        "constant": False,
        "tags": ["wizard"],
    },
]


class ScopeTests(unittest.TestCase):
    def test_full_scope_keeps_everything(self):
        r = exporter.build_export(HISTORY, [], "Story", scope="full", fmt="txt")
        self.assertEqual(r["count"], 3)
        self.assertIn("Она вошла в башню.", r["content"])
        self.assertIn("Дверь скрипнула…", r["content"])

    def test_ai_scope(self):
        r = exporter.build_export(HISTORY, [], "Story", scope="ai", fmt="txt")
        self.assertEqual(r["count"], 1)
        self.assertIn("Дверь скрипнула…", r["content"])
        self.assertNotIn("Что там?", r["content"])

    def test_user_scope(self):
        r = exporter.build_export(HISTORY, [], "Story", scope="user", fmt="txt")
        self.assertEqual(r["count"], 2)
        self.assertNotIn("Дверь скрипнула…", r["content"])

    def test_unknown_scope_rejected(self):
        with self.assertRaises(ValueError):
            exporter.build_export(HISTORY, [], "S", scope="all", fmt="txt")
        with self.assertRaises(ValueError):
            exporter.build_export(HISTORY, [], "S", scope="full", fmt="pdf")


class FormatTests(unittest.TestCase):
    def test_txt_has_role_labels_and_timestamps(self):
        import datetime

        expected_date = datetime.datetime.fromtimestamp(1700000000.0).strftime(
            "%Y-%m-%d"
        )
        r = exporter.build_export(HISTORY, [], "Story", fmt="txt", cfg={"lang": "en"})
        self.assertIn("You:", r["content"])
        self.assertIn("Model:", r["content"])
        self.assertIn(expected_date, r["content"])  # ts rendered as local date

    def test_txt_russian_labels(self):
        r = exporter.build_export(HISTORY, [], "Story", fmt="txt", cfg={"lang": "ru"})
        self.assertIn("Вы:", r["content"])
        self.assertIn("Модель:", r["content"])
        self.assertIn("Экспорт чата", r["content"])

    def test_json_structure(self):
        r = exporter.build_export(HISTORY, ENTRIES, "Story", fmt="json")
        payload = json.loads(r["content"])
        self.assertEqual(payload["app"], "Lorewick")
        self.assertEqual(payload["count"], 3)
        self.assertEqual(payload["messages"][0]["id"], "m1")
        self.assertEqual(payload["messages"][0]["role_label"], "You")
        self.assertEqual(payload["lorebook"][0]["title"], "Башня")
        self.assertEqual(r["mime"], "application/json; charset=utf-8")

    def test_markdown(self):
        r = exporter.build_export(HISTORY, ENTRIES, "Story", fmt="md")
        self.assertIn("# Chat export", r["content"])
        self.assertIn("**You**", r["content"])
        self.assertIn("## Lorebook", r["content"])

    def test_html_escapes_content(self):
        history = [
            {
                "id": "x",
                "role": "user",
                "content": "<script>alert('xss')</script>",
                "ts": 1700000000.0,
            }
        ]
        r = exporter.build_export(history, [], "S", fmt="html")
        self.assertNotIn("<script>", r["content"])
        self.assertIn("&lt;script&gt;", r["content"])
        self.assertIn("<!doctype html>", r["content"])
        self.assertEqual(r["mime"], "text/html; charset=utf-8")

    def test_html_unknown_role_falls_back_to_user_class(self):
        history = [{"id": "x", "role": "system", "content": "hi", "ts": None}]
        r = exporter.build_export(history, [], "S", fmt="html")
        self.assertIn("class='msg user'", r["content"])


class EpubTests(unittest.TestCase):
    def _epub(self, history=HISTORY, entries=None, scope="full", lang="en"):
        r = exporter.build_export(
            history,
            entries or [],
            "Story",
            scope=scope,
            fmt="epub",
            cfg={"lang": lang},
        )
        raw = base64.b64decode(r["content"], validate=True)
        return r, zipfile.ZipFile(io.BytesIO(raw))

    def test_epub_is_in_formats_and_filename_mime(self):
        self.assertIn("epub", exporter.FORMATS)
        r, z = self._epub()
        self.assertTrue(r["filename"].endswith(".epub"))
        self.assertEqual(r["mime"], "application/epub+zip")
        self.assertEqual(r["encoding"], "base64")
        self.assertEqual(r["count"], 3)
        self.assertTrue(zipfile.is_zipfile(io.BytesIO(base64.b64decode(r["content"]))))

    def test_mimetype_first_and_uncompressed(self):
        _, z = self._epub()
        info = z.infolist()[0]
        self.assertEqual(info.filename, "mimetype")
        self.assertEqual(info.compress_type, zipfile.ZIP_STORED)
        self.assertEqual(z.read("mimetype"), b"application/epub+zip")

    def test_required_members_and_xml_parse(self):
        _, z = self._epub(entries=ENTRIES)
        names = set(z.namelist())
        for required in (
            "META-INF/container.xml",
            "OEBPS/content.opf",
            "OEBPS/nav.xhtml",
            "OEBPS/style.css",
            "OEBPS/text.xhtml",
        ):
            self.assertIn(required, names)
        for xml_name in (
            "META-INF/container.xml",
            "OEBPS/content.opf",
            "OEBPS/nav.xhtml",
            "OEBPS/text.xhtml",
        ):
            ET.fromstring(z.read(xml_name))

    def test_escaping_and_text(self):
        history = [
            {
                "id": "x",
                "role": "user",
                "content": "Line one\n<script>alert(1)</script>",
                "ts": 1700000000.0,
            }
        ]
        _, z = self._epub(history=history)
        text = z.read("OEBPS/text.xhtml").decode("utf-8")
        self.assertNotIn("<script>", text)
        self.assertIn("&lt;script&gt;", text)
        self.assertIn("Line one", text)

    def test_scope_filters_messages(self):
        _, z_ai = self._epub(scope="ai")
        text = z_ai.read("OEBPS/text.xhtml").decode("utf-8")
        self.assertIn("Дверь скрипнула", text)
        self.assertNotIn("Что там?", text)
        r_ai, _ = self._epub(scope="ai")
        self.assertEqual(r_ai["count"], 1)

    def test_lorebook_only_when_included(self):
        _, z_no = self._epub(entries=[])
        self.assertNotIn("Каменная башня.", z_no.read("OEBPS/text.xhtml").decode())
        _, z_yes = self._epub(entries=ENTRIES, lang="ru")
        text = z_yes.read("OEBPS/text.xhtml").decode("utf-8")
        self.assertIn("Лорбук", text)
        self.assertIn("Каменная башня.", text)


class FilenameTests(unittest.TestCase):
    def test_filename_shape(self):
        name = exporter.build_filename("Моя история", "full", "md")
        self.assertTrue(name.startswith("lorewick_"))
        self.assertTrue(name.endswith(".md"))
        self.assertIn("Моя история", name)  # cyrillic survives

    def test_filename_is_sanitized(self):
        name = exporter.build_filename("../../etc/passwd", "ai", "txt")
        self.assertNotIn("/", name[12:])  # no traversal outside the prefix
        self.assertNotIn("..", name)
        self.assertTrue(name.endswith(".txt"))

    def test_filename_capped(self):
        name = exporter.build_filename("x" * 500, "full", "txt")
        self.assertLess(len(name), 120)

    def test_empty_name_falls_back(self):
        self.assertIn("chat", exporter.build_filename("", "full", "txt"))


class MiscTests(unittest.TestCase):
    def test_stamp_invalid_is_empty(self):
        self.assertEqual(exporter._stamp(None), "")
        self.assertEqual(exporter._stamp(" garbage "), "")
        self.assertNotEqual(exporter._stamp(1700000000.0), "")

    def test_no_lobook_section_without_entries(self):
        r = exporter.build_export(HISTORY, [], "Story", fmt="txt")
        self.assertNotIn("Lorebook", r["content"])

    def test_export_is_str_terminated(self):
        r = exporter.build_export(HISTORY, [], "Story", fmt="txt")
        self.assertTrue(r["content"].endswith("\n"))


if __name__ == "__main__":
    unittest.main()
