"""Character cards: V2 spec normalization, validation, storage, API routes."""

import base64
import json
import os
import shutil
import struct
import unittest
from unittest import mock

from server import api, characters, storage


def _wipe():
    """The whole test run shares one data dir — cards are per-test cleanup."""
    shutil.rmtree(characters._CHARACTERS_DIR, ignore_errors=True)
    try:
        if storage.story_characters_store is not None:
            storage.story_characters_store.set([])
        if storage.player_character_store is not None:
            storage.player_character_store.set({"id": ""})
        if storage.character_store is not None:
            storage.character_store.set({"id": ""})
    except Exception:
        pass


def _raw_card(name="Mira", **extra):
    card = {
        "spec": "char_card_v2",
        "spec_version": "1.0",
        "data": {"name": name, "description": "  хранитель ключей  "},
    }
    card["data"].update(extra)
    return card


class NormalizeTests(unittest.TestCase):
    def test_official_v2_normalized(self):
        card = characters.normalize_card(_raw_card())
        self.assertEqual(card["spec"], "char_card_v2")
        self.assertEqual(card["spec_version"], "1.0")
        self.assertEqual(card["data"]["name"], "Mira")
        self.assertEqual(card["data"]["description"], "хранитель ключей")
        # missing text fields get empty-string defaults, lists get []
        self.assertEqual(card["data"]["personality"], "")
        self.assertEqual(card["data"]["alternate_greetings"], [])
        self.assertEqual(card["data"]["tags"], [])

    def test_dialect_chara_card_v2(self):
        raw = {"spec": "chara_card_v2", "spec_version": "2.0", "data": {"name": "Mira"}}
        card = characters.normalize_card(raw)
        self.assertEqual(card["spec"], "char_card_v2")
        self.assertEqual(card["spec_version"], "1.0")

    def test_flat_v1_wrapped(self):
        raw = {
            "name": "Old",
            "description": "d",
            "first_mes": "hi",
            "alternate_greetings": "single",
        }
        card = characters.normalize_card(raw)
        self.assertEqual(card["spec"], "char_card_v2")
        self.assertEqual(card["data"]["name"], "Old")
        self.assertEqual(card["data"]["first_mes"], "hi")
        self.assertEqual(card["data"]["alternate_greetings"], ["single"])

    def test_unknown_fields_preserved(self):
        raw = _raw_card()
        raw["data"]["custom_note"] = {"keep": True}
        raw["extensions"] = {"lorewick": {"tag": "x"}}
        card = characters.normalize_card(raw)
        self.assertEqual(card["data"]["custom_note"], {"keep": True})
        self.assertEqual(card["extensions"], {"lorewick": {"tag": "x"}})

    def test_rejects_garbage(self):
        with self.assertRaises(characters.CharacterError):
            characters.normalize_card([])
        with self.assertRaises(characters.CharacterError):
            characters.normalize_card({"spec": "char_card_v2"})

    def test_validate_requires_name(self):
        card = characters.normalize_card({"data": {"name": "   "}})
        with self.assertRaises(characters.CharacterError):
            characters.validate_card(card)


class StorageTests(unittest.TestCase):
    def setUp(self):
        _wipe()

    def tearDown(self):
        _wipe()

    def test_create_get_update_delete(self):
        cid = characters.create_card(_raw_card())
        self.assertTrue(cid.startswith("c") and len(cid) == 9)
        payload = characters.get_card(cid)
        self.assertEqual(payload["card"]["data"]["name"], "Mira")
        self.assertIn("created", payload["meta"])
        updated = characters.update_card(cid, {"name": "Mira Vale", "tags": "fantasy"})
        self.assertEqual(updated["card"]["data"]["name"], "Mira Vale")
        self.assertEqual(updated["card"]["data"]["tags"], ["fantasy"])
        characters.delete_card(cid)
        with self.assertRaises(ValueError):
            characters.get_card(cid)

    def test_card_id_collision_regenerates(self):
        # BE-15: a colliding uuid must not silently overwrite the first card
        cid1 = characters.create_card(_raw_card())
        self.addCleanup(characters.delete_card, cid1)

        class Taken:
            hex = cid1[1:] + "0" * 24

        class Fresh:
            hex = "e" * 32

        with mock.patch.object(
            characters.uuid, "uuid4", side_effect=[Taken(), Fresh()]
        ):
            cid2 = characters.create_card(_raw_card())
        self.addCleanup(characters.delete_card, cid2)
        self.assertNotEqual(cid1, cid2)
        self.assertEqual(characters.get_card(cid1)["card"]["data"]["name"], "Mira")

    def test_list_summaries(self):
        a = characters.create_card(_raw_card("A"))
        b = characters.create_card(
            _raw_card(
                "B",
                character_book={
                    "entries": [{"keys": ["moon"], "content": "the moon is silver"}]
                },
            )
        )
        listed = characters.list_cards()
        self.assertEqual([c["name"] for c in listed], ["B", "A"])
        self.assertEqual(listed[0]["id"], b)
        self.assertEqual(listed[0]["book_entries"], 1)
        self.assertEqual(listed[1]["book_entries"], 0)
        self.assertEqual(a[0], "c")

    def test_invalid_cid_rejected(self):
        for bad in ("../../etc", "x", "", "cZZZZZZZ"):
            with self.assertRaises(ValueError):
                characters.get_card(bad)
        with self.assertRaises(ValueError):
            characters.update_card("nope", {"name": "x"})

    def test_book_defaults_filled(self):
        cid = characters.create_card(
            _raw_card(
                "B",
                character_book={"entries": [{"keys": ["moon"], "content": "silver"}]},
            )
        )
        book = characters.get_card(cid)["card"]["data"]["character_book"]
        entry = book["entries"][0]
        self.assertEqual(entry["keys"], ["moon"])
        self.assertTrue(entry["enabled"])
        self.assertFalse(entry["constant"])
        self.assertEqual(entry["insertion_order"], 100)
        self.assertEqual(entry["position"], "before_char")
        self.assertEqual(book["extensions"], {})

    def test_export_is_pure_spec(self):
        cid = characters.create_card(_raw_card("B"))
        exported = characters.export_card(cid)
        self.assertEqual(exported["spec"], "char_card_v2")
        self.assertNotIn("meta", exported)
        self.assertEqual(exported["data"]["name"], "B")


class BookRoundtripTests(unittest.TestCase):
    def setUp(self):
        _wipe()

    def tearDown(self):
        _wipe()

    def test_book_survives_export_import(self):
        raw = _raw_card(
            "B",
            character_book={
                "name": "moon lore",
                "entries": [
                    {
                        "keys": ["moon", "silver"],
                        "content": "  silver  ",
                        "constant": True,
                        "enabled": False,
                    }
                ],
            },
        )
        cid = characters.create_card(raw)
        reimported = characters.create_card(characters.export_card(cid))
        book = characters.get_card(reimported)["card"]["data"]["character_book"]
        self.assertEqual(book["name"], "moon lore")
        entry = book["entries"][0]
        self.assertEqual(entry["keys"], ["moon", "silver"])
        self.assertEqual(entry["content"], "silver")
        self.assertTrue(entry["constant"])
        self.assertFalse(entry["enabled"])


class ApiTests(unittest.TestCase):
    def setUp(self):
        _wipe()
        storage.lorebook_store.set([])

    def tearDown(self):
        _wipe()
        storage.lorebook_store.set([])

    def test_import_list_export_delete(self):
        res = api.handle("POST", "/api/characters/import", _raw_card("API"))
        cid = res["id"]
        self.assertTrue(res["ok"])
        self.assertEqual(res["characters"][0]["name"], "API")
        got = api.handle("GET", f"/api/characters/export/{cid}", {})
        self.assertEqual(got["card"]["data"]["name"], "API")
        api.handle("POST", "/api/characters/delete", {"id": cid})
        self.assertEqual(api.handle("GET", "/api/characters", {})["characters"], [])

    def test_import_rejects_nameless_card(self):
        with self.assertRaises(ValueError):
            api.handle("POST", "/api/characters/import", {"data": {"name": ""}})

    def test_worldinfo_export_import_roundtrip(self):
        storage.lorebook_store.set([])
        from server import lorebook

        lorebook.add_entry("Башня", ["башня"], "Каменная башня.", constant=True)
        res = api.handle("POST", "/api/worldinfo/export", {})
        book = res["book"]
        self.assertEqual(book["entries"]["0"]["key"], ["башня"])
        self.assertTrue(book["entries"]["0"]["constant"])
        storage.lorebook_store.set([])
        imp = api.handle("POST", "/api/worldinfo/import", {"book": book})
        self.assertEqual(imp["added"], 1)
        entries = lorebook.list_entries()
        self.assertEqual(entries[0]["title"], "Башня")
        self.assertTrue(entries[0]["constant"])
        storage.lorebook_store.set([])


class ActiveCharacterTests(unittest.TestCase):
    """The active-card selection, prompt injection and first_mes seeding."""

    def setUp(self):
        _wipe()
        storage.lorebook_store.set([])
        storage.history_store.set([])
        storage.character_store.set({"id": ""})

    def tearDown(self):
        _wipe()
        storage.character_store.set({"id": ""})

    def _mira(self):
        return _raw_card(
            "Мира",
            description="Хранитель ключей.",
            personality="Ворчливая, но добрая.",
            first_mes="Дверь башни скрипит…",
            system_prompt="Ты — Мира.",
            character_book={
                "entries": [
                    {
                        "keys": ["лунный ключ"],
                        "content": "Лунный ключ открывает верхний ярус.",
                    },
                    {
                        "keys": ["солнечный ключ"],
                        "content": "Солнечный ключ сломан.",
                        "constant": True,
                    },
                    {"keys": ["скрытый"], "content": "Тайна.", "enabled": False},
                ]
            },
        )

    def test_select_deselect_and_unknown(self):
        cid = characters.create_card(self._mira())
        res = api.handle("POST", "/api/characters/active", {"id": cid})
        self.assertEqual(res["active_character"], cid)
        self.assertEqual(characters.active_id(), cid)
        self.assertEqual(characters.active_data()["name"], "Мира")
        api.handle("POST", "/api/characters/active", {"id": ""})
        self.assertEqual(characters.active_id(), "")
        with self.assertRaises(ValueError):
            characters.set_active("cdeadbeef")

    def test_delete_clears_selection(self):
        cid = characters.create_card(self._mira())
        characters.set_active(cid)
        characters.delete_card(cid)
        self.assertEqual(characters.active_id(), "")
        self.assertIsNone(characters.active_data())

    def test_state_exposes_active_character(self):
        cid = characters.create_card(self._mira())
        characters.set_active(cid)
        st = api.handle("GET", "/api/state", {})
        self.assertEqual(st["active_character"], cid)

    def test_block_stacks_constants_and_matches(self):
        data = characters.normalize_card(self._mira())["data"]
        block = characters.character_block(
            data, [{"role": "user", "content": "Мне нужен лунный ключ."}], "ru"
        )
        self.assertIn("Мира", block)
        self.assertIn("Хранитель ключей.", block)
        self.assertIn("Лунный ключ открывает верхний ярус.", block)
        self.assertIn("Солнечный ключ сломан.", block)  # constant — always in
        self.assertNotIn("Тайна.", block)  # disabled — never in

    def test_character_book_secondary_key_requires_both(self):
        raw = _raw_card(
            "Лиза",
            character_book={
                "entries": [
                    {
                        "keys": ["волк"],
                        "secondary_keys": ["луна"],
                        "selective": True,
                        "content": "Волк воет только при луне.",
                    }
                ]
            },
        )
        data = characters.normalize_card(raw)["data"]
        block = characters.character_block(
            data, [{"role": "user", "content": "Волк рядом."}], "ru"
        )
        self.assertNotIn("Волк воет только при луне.", block)
        block2 = characters.character_block(
            data, [{"role": "user", "content": "Волк и луна."}], "ru"
        )
        self.assertIn("Волк воет только при луне.", block2)

    def test_character_book_case_sensitive(self):
        data = characters.normalize_card(
            _raw_card(
                "Лиза",
                character_book={
                    "entries": [
                        {
                            "keys": ["Moon"],
                            "case_sensitive": True,
                            "content": "Лунный секрет.",
                        }
                    ]
                },
            )
        )["data"]
        lower = characters.character_block(
            data, [{"role": "user", "content": "the moon is up"}], "ru"
        )
        self.assertNotIn("Лунный секрет.", lower)
        exact = characters.character_block(
            data, [{"role": "user", "content": "the Moon is up"}], "ru"
        )
        self.assertIn("Лунный секрет.", exact)

    def test_character_book_insertion_order(self):
        data = characters.normalize_card(
            _raw_card(
                "Лиза",
                character_book={
                    "entries": [
                        {"keys": ["ключ"], "insertion_order": 50, "content": "Позже."},
                        {"keys": ["ключ"], "insertion_order": 10, "content": "Раньше."},
                    ]
                },
            )
        )["data"]
        block = characters.character_block(
            data, [{"role": "user", "content": "ключ"}], "ru"
        )
        self.assertLess(block.index("Раньше."), block.index("Позже."))

    def test_character_book_constant_and_model_messages(self):
        data = characters.normalize_card(
            _raw_card(
                "Лиза",
                character_book={
                    "entries": [
                        {"keys": ["нет"], "constant": True, "content": "Всегда."},
                        {"keys": ["башня"], "content": "Башня видна."},
                    ]
                },
            )
        )["data"]
        block = characters.character_block(
            data, [{"role": "assistant", "content": "Башня росла вдали."}], "ru"
        )
        self.assertIn("Всегда.", block)
        self.assertIn("Башня видна.", block)

    def test_block_empty_without_material(self):
        data = characters.normalize_card({"data": {"name": "X"}})["data"]
        self.assertNotIn("Лор", characters.character_block(data, [], "ru"))

    def test_build_context_precedence_and_role_override(self):
        from server import lorebook

        data = characters.normalize_card(self._mira())["data"]
        ctx = lorebook.build_context(
            [], {"lang": "ru"}, entries=[], mode="story", character=data
        )
        self.assertIn("Персонаж (активный): Мира", ctx)
        self.assertTrue(ctx.startswith("Ты — Мира."))  # card system_prompt wins
        # character lore stacks BEFORE the world lorebook
        lorebook.add_entry("Башня", ["башня"], "Каменная башня.", constant=True)
        ctx2 = lorebook.build_context([], {"lang": "ru"}, mode="story", character=data)
        self.assertLess(
            ctx2.index("Лор персонажа"), ctx2.index("Lorebook (актуальные записи):")
        )
        # roleplay keeps the built-in GM role: a card cannot break the contract
        ctx3 = lorebook.build_context(
            [], {"lang": "ru"}, entries=[], mode="roleplay", character=data
        )
        self.assertNotIn("Ты — Мира.", ctx3)
        self.assertIn("мастер игры", ctx3)

    def test_clear_history_seeds_first_mes(self):
        cid = characters.create_card(self._mira())
        characters.set_active(cid)
        storage.append_message("user", "начало")
        res = api.handle("POST", "/api/history/clear", {})
        self.assertEqual(len(res["history"]), 1)
        self.assertEqual(res["history"][0]["role"], "assistant")
        self.assertIn("Дверь башни скрипит", res["history"][0]["content"])

    def test_clear_history_without_character(self):
        storage.append_message("user", "начало")
        res = api.handle("POST", "/api/history/clear", {})
        self.assertEqual(res["history"], [])


class AvatarTests(unittest.TestCase):
    def setUp(self):
        _wipe()

    def tearDown(self):
        _wipe()

    def test_save_read_list_delete_avatar(self):
        cid = characters.create_card(_raw_card("Mira"))
        png = _png([(b"IHDR", b"\x00" * 13), (b"IEND", b"")])
        self.assertTrue(characters.save_avatar(cid, png))
        self.assertEqual(characters.read_avatar(cid), png)
        listed = characters.list_cards()[0]
        self.assertTrue(listed["avatar"])
        self.assertTrue(listed["avatar_ver"])
        # non-PNG and oversized are rejected
        self.assertFalse(characters.save_avatar(cid, b"not a png"))
        self.assertFalse(
            characters.save_avatar(
                cid, b"\x89PNG\r\n\x1a\n" + b"x" * characters.AVATAR_MAX_BYTES
            )
        )
        characters.delete_card(cid)
        self.assertEqual(characters.read_avatar(cid), b"")

    def test_avatar_api_route(self):
        cid = characters.create_card(_raw_card("Mira"))
        res = api.handle("GET", f"/api/characters/avatar/{cid}", {})
        self.assertFalse(res["has"])
        png = _png([(b"IEND", b"")])
        characters.save_avatar(cid, png)
        res2 = api.handle("GET", f"/api/characters/avatar/{cid}", {})
        self.assertTrue(res2["has"])
        self.assertEqual(res2["mime"], "image/png")
        self.assertEqual(base64.b64decode(res2["data"]), png)
        self.assertTrue(res2["ver"])
        with self.assertRaises(ValueError):
            api.handle("GET", "/api/characters/avatar/nope", {})

    def test_avatar_upload_and_clear_api_routes(self):
        cid = characters.create_card(_raw_card("Mira"))
        characters.add_to_story(cid)
        png = _png([(b"IEND", b"")])
        res = api.handle(
            "POST",
            "/api/characters/avatar/set",
            {"id": cid, "data": base64.b64encode(png).decode()},
        )
        self.assertTrue(res["characters"][0]["avatar"])
        self.assertEqual(characters.read_avatar(cid), png)
        cleared = api.handle("POST", "/api/characters/avatar/clear", {"id": cid})
        self.assertFalse(cleared["characters"][0]["avatar"])
        self.assertEqual(characters.read_avatar(cid), b"")
        with self.assertRaises(api.ApiError) as cm:
            api.handle(
                "POST",
                "/api/characters/avatar/set",
                {"id": cid, "data": base64.b64encode(b"nope").decode()},
            )
        self.assertEqual(cm.exception.key, "err.avatar_bad_format")

    def test_import_png_saves_avatar(self):
        payload = base64.b64encode(json.dumps(_raw_card("PngAvatar")).encode())
        png = _png(
            [
                (b"IHDR", b"\x00" * 13),
                (b"tEXt", b"chara\x00" + payload),
                (b"IEND", b""),
            ]
        )
        res = api.handle(
            "POST",
            "/api/characters/import_png",
            {"png": base64.b64encode(png).decode()},
        )
        self.assertEqual(characters.read_avatar(res["id"]), png)
        self.assertTrue(res["characters"][0]["avatar"])


def _png(chunks):
    """A minimal PNG frame: signature + the given (type, data) chunks."""
    out = [b"\x89PNG\r\n\x1a\n"]
    for ctype, data in chunks:
        out.append(
            struct.pack(">I", len(data)) + ctype + data + struct.pack(">I", 0)
        )  # crc is not checked by the parser
    return b"".join(out)


class StoryCharactersTests(unittest.TestCase):
    def setUp(self):
        _wipe()
        self.prev = storage.active_profile_id()
        storage.activate_profile(self.prev)
        storage.character_store.set({"id": ""})
        storage.story_characters_store.set([])

    def tearDown(self):
        _wipe()
        storage.character_store.set({"id": ""})
        storage.activate_profile(self.prev)

    def test_new_story_starts_empty_and_adds_existing_card(self):
        storage.activate_profile(self.prev)
        storage.story_characters_store.set([])
        res = api.handle("POST", "/api/characters/import", _raw_card("Mira"))
        cid = res["id"]
        self.assertEqual([c["id"] for c in res["characters"]], [cid])
        st = api.handle("GET", "/api/state", None)
        self.assertEqual([c["id"] for c in st["characters"]], [cid])

        fresh = storage.create_profile("Fresh story")
        try:
            storage.activate_profile(fresh)
            st2 = api.handle("GET", "/api/state", None)
            self.assertEqual(st2["characters"], [])
            self.assertEqual(
                api.handle("GET", "/api/characters", None)["characters"], []
            )
            library = api.handle("GET", "/api/characters/library", None)["characters"]
            self.assertIn(cid, [c["id"] for c in library])

            added = api.handle("POST", "/api/characters/add_to_story", {"id": cid})
            self.assertEqual(added["id"], cid)  # shared library card, no clone
            self.assertEqual([c["id"] for c in added["characters"]], [cid])
            self.assertEqual([c["name"] for c in added["characters"]], ["Mira"])
            removed = api.handle("POST", "/api/characters/delete", {"id": cid})
            self.assertEqual(removed["characters"], [])
            # removing from the story does not destroy the library source
            library2 = api.handle("GET", "/api/characters/library", None)["characters"]
            self.assertEqual([c["id"] for c in library2], [cid])
        finally:
            storage.activate_profile(self.prev)
            try:
                storage.delete_profile(fresh)
            except ValueError:
                pass

    def test_add_many_existing_cards_and_validates_first(self):
        storage.activate_profile(self.prev)
        storage.story_characters_store.set([])
        storage.character_store.set({"id": ""})
        a = api.handle("POST", "/api/characters/import", _raw_card("Aria"))["id"]
        b = api.handle("POST", "/api/characters/import", _raw_card("Boris"))["id"]
        # move both cards to the library only (delete removes from the story)
        api.handle("POST", "/api/characters/delete", {"id": a})
        api.handle("POST", "/api/characters/delete", {"id": b})
        self.assertEqual(api.handle("GET", "/api/characters", None)["characters"], [])

        res = api.handle("POST", "/api/characters/add_to_story", {"ids": [a, b, a]})
        self.assertEqual(res["ids"], [a, b])
        self.assertEqual(sorted(c["id"] for c in res["characters"]), sorted([a, b]))
        self.assertEqual(
            sorted(c["name"] for c in res["characters"]), ["Aria", "Boris"]
        )
        lib_ids = [
            c["id"]
            for c in api.handle("GET", "/api/characters/library", None)["characters"]
        ]
        self.assertEqual(sorted(lib_ids), sorted([a, b]))

        # an invalid id in a batch must not leave a partial import behind
        with self.assertRaises(api.ApiError) as cm:
            api.handle("POST", "/api/characters/add_to_story", {"ids": [a, "bad"]})
        self.assertEqual(cm.exception.code, 400)
        self.assertEqual(
            len(api.handle("GET", "/api/characters", None)["characters"]), 2
        )
        for bad in ([], "x"):
            with self.assertRaises(api.ApiError):
                api.handle("POST", "/api/characters/add_to_story", {"ids": bad})

    def test_player_character_selection_removes_npc_binding(self):
        storage.activate_profile(self.prev)
        storage.story_characters_store.set([])
        storage.character_store.set({"id": ""})
        hero = api.handle("POST", "/api/characters/import", _raw_card("Hero"))["id"]
        npc = api.handle("POST", "/api/characters/import", _raw_card("Npc"))["id"]
        storage.character_store.set({"id": hero, "ids": [hero, npc]})
        storage.scene_store.set(
            {
                "version": 1,
                "initialized": True,
                "present": [hero, npc],
                "location": "Hall",
                "updated": 0.0,
            }
        )
        # both were imported into the story; selecting hero removes it from
        # the NPC roster, active cast and current scene
        res = api.handle("POST", "/api/characters/player", {"id": hero})
        self.assertEqual(res["player_character"]["id"], hero)
        self.assertEqual(res["player_character"]["name"], "Hero")
        self.assertEqual([c["id"] for c in res["characters"]], [npc])
        self.assertEqual(characters.active_ids(), [npc])
        self.assertEqual(res["scene"]["present"], [npc])
        self.assertEqual(characters.player_card_id(), hero)
        # the player card cannot be added back as an NPC in the same story
        with self.assertRaises(api.ApiError) as cm:
            api.handle("POST", "/api/characters/add_to_story", {"ids": [hero]})
        self.assertEqual(cm.exception.code, 400)
        with self.assertRaises(api.ApiError):
            api.handle("POST", "/api/characters/add_to_story", {"id": hero})
        # a second player choice replaces the first; clearing is supported
        res2 = api.handle("POST", "/api/characters/player", {"id": npc})
        self.assertEqual(res2["player_character"]["id"], npc)
        self.assertEqual(res2["characters"], [])
        cleared = api.handle("POST", "/api/characters/player", {"id": ""})
        self.assertIsNone(cleared["player_character"])
        # deleting the selected player card also clears the selection
        api.handle("POST", "/api/characters/player", {"id": hero})
        api.handle("POST", "/api/characters/library/delete", {"id": hero})
        self.assertIsNone(characters.player_card_summary())

    def test_dedupe_library_merges_same_name_and_remaps_refs(self):
        storage.activate_profile(self.prev)
        storage.story_characters_store.set([])
        storage.character_store.set({"id": ""})
        fresh = storage.create_profile("Dedupe story", "story")
        try:
            storage.activate_profile(fresh)
            storage.story_characters_store.set([])
            storage.character_store.set({"id": ""})
            storage.history_store.set([])
            storage.scene_store.set(dict(storage.SCENE_DEFAULT))
            storage.memory_store.set(dict(storage.MEMORY_DEFAULT))
            old = characters.create_card(_raw_card("Mira"))
            keep = characters.create_card(_raw_card("Mira", description="newest"))
            characters.update_card(keep, {"description": "Mira updated"})
            png = _png([(b"IEND", b"")])
            characters.save_avatar(old, png)
            d = os.path.join(storage.PROFILES_DIR, fresh)

            storage.story_characters_store.set([old, keep])
            storage.JsonStore("player_character", {"id": ""}, d).set({"id": old})
            storage.character_store.set({"id": old, "ids": [old, keep]})
            storage.scene_store.set(dict(storage.SCENE_DEFAULT, present=[old, keep]))
            storage.memory_store.set(
                {
                    "version": 1,
                    "last_msg_id": "",
                    "scenes": [
                        {
                            "id": "s1",
                            "ts": 1.0,
                            "msg_ids": [],
                            "participants": [old, keep],
                            "summary": "scene",
                        }
                    ],
                    "chapters": [],
                    "characters": {
                        old: {"location": "old", "updated": 1.0},
                        keep: {"location": "new", "updated": 2.0},
                    },
                    "threads": [],
                    "source_msg_ids": {},
                    "last_scene": {"present": [old, keep], "location": "Hall"},
                    "updated": 1.0,
                }
            )
            storage.history_store.set(
                [
                    {
                        "id": "m1",
                        "role": "assistant",
                        "content": "hi",
                        "ts": 1.0,
                        "character_id": old,
                        "character_ids": [old, keep],
                        "hero": {"id": old, "name": "Mira"},
                        "speaker_ids": [old],
                        "segments": [
                            {
                                "kind": "speaker",
                                "speaker_id": old,
                                "name": "Mira",
                                "text": "hi",
                            }
                        ],
                    }
                ]
            )

            removed = characters.dedupe_library()
            self.assertEqual(removed, 1)
            self.assertEqual([c["id"] for c in characters.list_cards()], [keep])
            self.assertEqual(characters.read_avatar(keep), png)
            self.assertEqual(
                storage.JsonStore("player_character", {"id": ""}, d).get(),
                {"id": keep},
            )
            self.assertEqual(storage.JsonStore("story_characters", [], d).get(), [])
            self.assertEqual(
                storage.JsonStore("character", {"id": ""}, d).get(), {"id": ""}
            )
            self.assertEqual(
                storage.JsonStore("scene", dict(storage.SCENE_DEFAULT), d).get()[
                    "present"
                ],
                [],
            )
            mem = storage.JsonStore("memory", dict(storage.MEMORY_DEFAULT), d).get()
            self.assertEqual(mem["last_scene"]["present"], [keep])
            self.assertEqual(mem["scenes"][0]["participants"], [keep])
            self.assertEqual(list(mem["characters"]), [keep])
            self.assertEqual(mem["characters"][keep]["location"], "new")
            hist = storage.JsonStore("history", [], d).get()
            self.assertEqual(hist[0]["character_id"], keep)
            self.assertEqual(hist[0]["character_ids"], [keep])
            self.assertEqual(hist[0]["speaker_ids"], [keep])
            self.assertEqual(hist[0]["segments"][0]["speaker_id"], keep)
            self.assertEqual(hist[0]["hero"]["id"], keep)
            # active in-memory stores were rebound to the remapped files
            self.assertEqual(characters.story_card_ids(), [])
            self.assertEqual(characters.player_card_id(), keep)
            self.assertEqual(storage.character_store.get().get("id"), "")
            with self.assertRaises(ValueError):
                characters.get_card(old)
            self.assertEqual(characters.dedupe_library(), 0)
        finally:
            storage.activate_profile(self.prev)
            storage.delete_profile(fresh)

    def test_duplicate_card_in_library_only(self):
        storage.activate_profile(self.prev)
        storage.story_characters_store.set([])
        storage.character_store.set({"id": ""})
        cid = api.handle("POST", "/api/characters/import", _raw_card("Mira"))["id"]
        png = _png([(b"IEND", b"")])
        characters.save_avatar(cid, png)
        res = api.handle(
            "POST", "/api/characters/duplicate", {"id": cid, "name": "Mira (copy)"}
        )
        new_id = res["id"]
        self.assertNotEqual(new_id, cid)
        self.assertEqual(res["card"]["data"]["name"], "Mira (copy)")
        self.assertEqual(characters.read_avatar(new_id), png)
        # the duplicate is not added to the active story
        self.assertEqual(
            [c["id"] for c in api.handle("GET", "/api/characters", None)["characters"]],
            [cid],
        )
        lib_ids = [c["id"] for c in res["library"]]
        self.assertIn(cid, lib_ids)
        self.assertIn(new_id, lib_ids)
        with self.assertRaises(api.ApiError):
            api.handle("POST", "/api/characters/duplicate", {"id": "c00000000"})

    def test_delete_library_card_cleans_all_story_bindings(self):
        storage.activate_profile(self.prev)
        storage.story_characters_store.set([])
        storage.character_store.set({"id": ""})
        cid = api.handle("POST", "/api/characters/import", _raw_card("Mira"))["id"]
        api.handle("POST", "/api/characters/active", {"id": cid})

        fresh = storage.create_profile("Other story")
        try:
            storage.activate_profile(fresh)
            storage.story_characters_store.set([cid])
            storage.character_store.set({"id": cid})
            storage.activate_profile(self.prev)

            res = api.handle("POST", "/api/characters/library/delete", {"id": cid})
            self.assertEqual(res["characters"], [])
            self.assertEqual(res["active_character"], "")
            self.assertNotIn(cid, [c["id"] for c in res["library"]])
            with self.assertRaises(ValueError):
                characters.get_card(cid)
            self.assertEqual(storage.read_profile_file(fresh, "story_characters"), [])
            ch = storage.JsonStore(
                "character",
                {"id": ""},
                os.path.join(storage.PROFILES_DIR, fresh),
            ).get()
            self.assertEqual(ch.get("id"), "")
        finally:
            storage.activate_profile(self.prev)
            storage.delete_profile(fresh)
        with self.assertRaises(api.ApiError):
            api.handle("POST", "/api/characters/library/delete", {"id": "c00000000"})

    def test_backup_preserves_story_membership(self):
        from server import backup

        storage.activate_profile(self.prev)
        storage.story_characters_store.set([])
        res = api.handle("POST", "/api/characters/import", _raw_card("Mira"))
        cid = res["id"]
        storage.story_characters_store.set([cid])
        data, _ = backup.build_backup()
        parsed = backup.read_backup(data)
        self.assertEqual(parsed["files"][self.prev]["story_characters"], [cid])


class GroupActiveTests(unittest.TestCase):
    def setUp(self):
        _wipe()
        storage.lorebook_store.set([])
        storage.history_store.set([])
        storage.character_store.set({"id": ""})
        self.a = characters.create_card(_raw_card("A", first_mes="First A"))
        self.b = characters.create_card(_raw_card("B", first_mes="First B"))

    def tearDown(self):
        _wipe()
        storage.character_store.set({"id": ""})
        storage.history_store.set([])

    def test_group_set_get_and_shape(self):
        ids = characters.set_active_group([self.b, self.a, self.b])
        self.assertEqual(ids, [self.b, self.a])
        self.assertEqual(characters.active_ids(), [self.b, self.a])
        self.assertEqual(characters.active_id(), self.b)
        self.assertEqual([d["name"] for d in characters.active_datas()], ["B", "A"])
        self.assertEqual(
            storage.character_store.get(), {"id": self.b, "ids": [self.b, self.a]}
        )
        characters.set_active_group([])
        self.assertEqual(characters.active_ids(), [])
        self.assertEqual(storage.character_store.get(), {"id": ""})

    def test_single_set_active_keeps_old_shape(self):
        characters.set_active(self.a)
        self.assertEqual(storage.character_store.get(), {"id": self.a})
        self.assertEqual(characters.active_ids(), [self.a])

    def test_group_limits_and_unknown(self):
        cards = [self.a, self.b] + [
            characters.create_card(_raw_card(f"X{i}")) for i in range(3)
        ]
        with self.assertRaises(ValueError):
            characters.set_active_group(cards[:5])
        with self.assertRaises(ValueError):
            characters.set_active_group(["cdeadbeef"])
        with self.assertRaises(ValueError):
            characters.set_active_group("nope")

    def test_cast_block_and_context(self):
        datas = characters.active_datas()
        characters.set_active_group([self.a, self.b])
        datas = characters.active_datas()
        single = characters.cast_block([datas[0]], [], "en")
        self.assertEqual(single, characters.character_block(datas[0], [], "en"))
        en = characters.cast_block(datas, [], "en")
        self.assertIn("Characters in the scene", en)
        self.assertIn("A", en)
        self.assertIn("B", en)
        ru = characters.cast_block(datas, [], "ru")
        self.assertIn("Персонажи в сцене", ru)
        from server import lorebook

        ctx = lorebook.build_context(
            [],
            {"lang": "en", "system_prompt": "Role."},
            entries=[],
            cast=datas,
            mode="story",
        )
        self.assertIn("Characters in the scene", ctx)
        self.assertIn("A", ctx)
        self.assertIn("B", ctx)

    def test_api_state_and_active_routes(self):
        st = api.handle("GET", "/api/state", None)
        self.assertIn("active_characters", st)
        res = api.handle("POST", "/api/characters/active", {"ids": [self.b, self.a]})
        self.assertEqual(res["active_character"], self.b)
        self.assertEqual(res["active_characters"], [self.b, self.a])
        old = api.handle("POST", "/api/characters/active", {"id": self.a})
        self.assertEqual(old["active_character"], self.a)
        self.assertEqual(old["active_characters"], [self.a])
        with self.assertRaises(api.ApiError) as cm:
            api.handle("POST", "/api/characters/active", {"ids": "x"})
        self.assertEqual(cm.exception.code, 400)

    def test_delete_leaves_group_member_and_clears_last(self):
        characters.set_active_group([self.a, self.b])
        api.handle("POST", "/api/characters/delete", {"id": self.a})
        self.assertEqual(characters.active_ids(), [self.b])
        api.handle("POST", "/api/characters/delete", {"id": self.b})
        self.assertEqual(characters.active_ids(), [])

    def test_clear_history_seeds_only_first_first_mes(self):
        characters.set_active_group([self.b, self.a])
        storage.append_message("user", "start")
        res = api.handle("POST", "/api/history/clear", {})
        self.assertEqual(len(res["history"]), 1)
        self.assertEqual(res["history"][0]["content"], "First B")


class PngImportTests(unittest.TestCase):
    """Cards from catalogs ship as PNGs with the JSON in a tEXt "chara" chunk."""

    def setUp(self):
        _wipe()

    def tearDown(self):
        _wipe()

    def test_chara_chunk_base64_extracted(self):
        card = _raw_card("Mira")
        payload = base64.b64encode(json.dumps(card).encode())
        png = _png(
            [(b"IHDR", b"\x00" * 13), (b"tEXt", b"chara\x00" + payload), (b"IEND", b"")]
        )
        raw = characters.extract_card_from_png(png)
        self.assertEqual(raw["data"]["name"], "Mira")

    def test_chara_chunk_plain_json_extracted(self):
        png = _png(
            [
                (b"tEXt", b"chara\x00" + json.dumps(_raw_card("Mira")).encode()),
                (b"IEND", b""),
            ]
        )
        self.assertEqual(characters.extract_card_from_png(png)["data"]["name"], "Mira")

    def test_other_text_chunks_ignored(self):
        png = _png(
            [
                (b"tEXt", b"prompt\x00not json at all"),
                (b"tEXt", b"chara\x00" + base64.b64encode(b'{"data": {"name": "M"}}')),
                (b"IEND", b""),
            ]
        )
        self.assertEqual(characters.extract_card_from_png(png)["data"]["name"], "M")

    def test_png_without_chara_rejected(self):
        with self.assertRaises(characters.CharacterError):
            characters.extract_card_from_png(
                _png([(b"IHDR", b"\x00" * 13), (b"IEND", b"")])
            )

    def test_not_a_png_rejected(self):
        with self.assertRaises(characters.CharacterError):
            characters.extract_card_from_png(b'{"data": {"name": "M"}}')

    def test_import_png_api_route(self):
        payload = base64.b64encode(json.dumps(_raw_card("APIpng")).encode())
        png = _png([(b"tEXt", b"chara\x00" + payload), (b"IEND", b"")])
        res = api.handle(
            "POST",
            "/api/characters/import_png",
            {"png": base64.b64encode(png).decode()},
        )
        self.assertEqual(res["card"]["data"]["name"], "APIpng")
        api.handle("POST", "/api/characters/delete", {"id": res["id"]})

    def test_parse_json_card_returns_normalized_without_saving(self):
        before = [c["id"] for c in characters.list_cards()]
        card = _raw_card(
            "Parsed",
            tags=["a", "b"],
            personality="Calm",
            character_book={"entries": [{"keys": ["k"], "content": "Lore fact"}]},
        )
        res = api.handle("POST", "/api/characters/parse", {"card": card})
        parsed = res["card"]
        self.assertEqual(parsed["spec"], "char_card_v2")
        self.assertEqual(parsed["data"]["name"], "Parsed")
        self.assertEqual(parsed["data"]["tags"], ["a", "b"])
        self.assertEqual(parsed["data"]["personality"], "Calm")
        self.assertEqual(
            parsed["data"]["character_book"]["entries"][0]["content"], "Lore fact"
        )
        self.assertEqual([c["id"] for c in characters.list_cards()], before)

    def test_parse_png_card_route(self):
        payload = base64.b64encode(json.dumps(_raw_card("DraftPng")).encode())
        png = _png([(b"tEXt", b"chara\x00" + payload), (b"IEND", b"")])
        before = [c["id"] for c in characters.list_cards()]
        res = api.handle(
            "POST",
            "/api/characters/parse",
            {"png": base64.b64encode(png).decode()},
        )
        self.assertEqual(res["card"]["data"]["name"], "DraftPng")
        self.assertEqual([c["id"] for c in characters.list_cards()], before)

    def test_parse_rejects_bad_files(self):
        for body in (
            {"card": []},
            {"card": {"data": {"name": ""}}},
            {"png": base64.b64encode(b"not a png").decode()},
            {},
        ):
            with self.assertRaises(api.ApiError) as cm:
                api.handle("POST", "/api/characters/parse", body)
            self.assertEqual(cm.exception.code, 400)
            self.assertEqual(cm.exception.key, "err.import_bad_file")
