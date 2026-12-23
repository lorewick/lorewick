"""Character avatar APIs and assistant character metadata."""

import base64
import unittest
from unittest import mock

from server import api, characters, llm, storage

PNG = b"\x89PNG\r\n\x1a\n" + b"avatar-test-bytes"


class CharacterAvatarApiTests(unittest.TestCase):
    def setUp(self):
        self._hist = storage.history_store.get()
        self._story = storage.story_characters_store.get()
        self._cfg = storage.config_store.get()
        self.addCleanup(lambda: storage.history_store.set(self._hist))
        self.addCleanup(lambda: storage.story_characters_store.set(self._story))
        self.addCleanup(lambda: storage.config_store.set(self._cfg))
        storage.history_store.set([])
        storage.story_characters_store.set([])
        storage.config_store.update(
            lambda d: d.update(
                mock=False,
                api_url="http://127.0.0.1:1/v1",
                lang="en",
                story_lang="",
            )
        )
        self.cid = api.handle(
            "POST",
            "/api/characters/import",
            {
                "spec": "char_card_v2",
                "spec_version": "1.0",
                "data": {"name": "AvatarTest"},
            },
        )["id"]
        self.addCleanup(self._delete_card, self.cid)

    def _delete_card(self, cid):
        try:
            characters.delete_card(cid)
        except ValueError:
            pass

    def test_persona_state_and_routes_removed(self):
        st = api.handle("GET", "/api/state", None)
        self.assertNotIn("persona", st)
        self.assertIn("player_character", st)
        for method, path, body in (
            ("POST", "/api/profile/persona", {"name": "X"}),
            ("GET", "/api/profile/avatar", None),
            ("POST", "/api/profile/avatar/set", {"data": ""}),
            ("POST", "/api/profile/avatar/clear", {}),
        ):
            with self.assertRaises(api.ApiError) as cm:
                api.handle(method, path, body)
            self.assertEqual(cm.exception.code, 404, path)

    def test_character_avatar_upload_and_clear_routes(self):
        res = api.handle(
            "POST",
            "/api/characters/avatar/set",
            {"id": self.cid, "data": base64.b64encode(PNG).decode()},
        )
        self.assertTrue(res["characters"][0]["avatar"])
        got = api.handle("GET", f"/api/characters/avatar/{self.cid}", None)
        self.assertTrue(got["has"])
        self.assertEqual(base64.b64decode(got["data"]), PNG)

        cleared = api.handle("POST", "/api/characters/avatar/clear", {"id": self.cid})
        self.assertFalse(cleared["characters"][0]["avatar"])
        self.assertFalse(
            api.handle("GET", f"/api/characters/avatar/{self.cid}", None)["has"]
        )

    def test_character_avatar_rejects_bad_payload(self):
        with self.assertRaises(api.ApiError) as cm:
            api.handle(
                "POST",
                "/api/characters/avatar/set",
                {"id": self.cid, "data": base64.b64encode(b"not png").decode()},
            )
        self.assertEqual(cm.exception.key, "err.avatar_bad_format")
        with self.assertRaises(api.ApiError):
            api.handle(
                "POST", "/api/characters/avatar/set", {"id": "c00000000", "data": ""}
            )

    def test_generated_reply_stores_character_metadata(self):
        api.handle("POST", "/api/characters/active", {"ids": [self.cid]})
        with mock.patch.object(llm, "chat", return_value="Ответ персонажа."):
            api.handle("POST", "/api/chat", {"message": "Привет"})
        hist = storage.history_store.get()
        self.assertEqual(hist[-1]["role"], "assistant")
        self.assertEqual(hist[-1]["character_id"], self.cid)
        self.assertEqual(hist[-1]["character_ids"], [self.cid])


if __name__ == "__main__":
    unittest.main()
