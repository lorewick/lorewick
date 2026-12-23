"""Per-story appearance: palette style + wallpaper picture.

Covers the storage helpers (registry fields, wallpaper.img read/write), the
/api/profile/appearance and /api/wallpaper/* routes, and the backup
round-trip that carries both through the zip archive. Everything runs in
mock mode against the isolated test data directory.
"""

import base64
import io
import json
import struct
import unittest
import zipfile
import zlib

from server import api, backup, storage


def _png(w=8, h=8):
    """Tiny valid PNG (RGB gradient), built with stdlib only."""
    rows = []
    for y in range(h):
        row = bytearray([0])
        for x in range(w):
            row += bytes((x * 32 % 256, y * 32 % 256, 128))
        rows.append(bytes(row))

    def chunk(tag, data):
        return (
            struct.pack(">I", len(data))
            + tag
            + data
            + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
        )

    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(b"".join(rows), 9))
        + chunk(b"IEND", b"")
    )


class WallpaperApiTests(unittest.TestCase):
    def setUp(self):
        storage.config_store.update(
            lambda d: d.update(mock=True, lang="en", api_url="http://127.0.0.1:1/v1")
        )
        self.pid = storage.active_profile_id()
        self._reset_active()
        self.addCleanup(self._reset_active)

    def _reset_active(self):
        storage.clear_wallpaper(self.pid)
        storage.set_profile_pan(self.pid, 0, 0)
        storage.set_profile_scale(self.pid, 1)
        storage.set_profile_palette(self.pid, "everyday")

    def test_default_palette_is_everyday(self):
        self.assertEqual(storage.profile_palette(self.pid), "everyday")

    def test_appearance_route_sets_palette(self):
        r = api.handle("POST", "/api/profile/appearance", {"palette": "neon"})
        self.assertTrue(r["ok"])
        self.assertEqual(storage.profile_palette(self.pid), "neon")
        item = next(p for p in r["profiles"] if p["id"] == self.pid)
        self.assertEqual(item["palette"], "neon")

    def test_appearance_route_rejects_unknown_palette(self):
        with self.assertRaises(api.ApiError) as cm:
            api.handle("POST", "/api/profile/appearance", {"palette": "rainbow"})
        self.assertEqual(cm.exception.key, "err.bad_palette")

    def test_wallpaper_get_empty(self):
        r = api.handle("GET", "/api/wallpaper", {})
        self.assertFalse(r["has"])
        self.assertEqual((r["x"], r["y"]), (0, 0))

    def test_set_then_get_roundtrip(self):
        data = _png()
        r = api.handle(
            "POST", "/api/wallpaper/set", {"data": base64.b64encode(data).decode()}
        )
        self.assertTrue(r["ok"])
        g = api.handle("GET", "/api/wallpaper", {})
        self.assertTrue(g["has"])
        self.assertEqual(g["mime"], "image/png")
        self.assertEqual(base64.b64decode(g["data"]), data)
        self.assertEqual((g["x"], g["y"]), (0, 0))  # a fresh picture: centred

    def test_set_resets_previous_pan(self):
        api.handle("POST", "/api/wallpaper/pan", {"x": 30, "y": 30})
        api.handle(
            "POST", "/api/wallpaper/set", {"data": base64.b64encode(_png()).decode()}
        )
        g = api.handle("GET", "/api/wallpaper", {})
        self.assertEqual((g["x"], g["y"]), (0, 0))

    def test_set_rejects_bad_base64(self):
        with self.assertRaises(api.ApiError):
            api.handle("POST", "/api/wallpaper/set", {"data": "not base64 !"})

    def test_set_rejects_non_image(self):
        with self.assertRaises(api.ApiError) as cm:
            api.handle(
                "POST",
                "/api/wallpaper/set",
                {"data": base64.b64encode(b"plain text").decode()},
            )
        self.assertEqual(cm.exception.key, "err.wp_bad_format")

    def test_set_rejects_oversize(self):
        old = storage.WALLPAPER_MAX_BYTES
        storage.WALLPAPER_MAX_BYTES = 16
        try:
            with self.assertRaises(api.ApiError) as cm:
                api.handle(
                    "POST",
                    "/api/wallpaper/set",
                    {"data": base64.b64encode(_png()).decode()},
                )
            self.assertEqual(cm.exception.key, "err.wp_too_large")
        finally:
            storage.WALLPAPER_MAX_BYTES = old

    def test_pan_clamps_and_persists(self):
        api.handle("POST", "/api/wallpaper/pan", {"x": 99999, "y": -99999})
        g = api.handle("GET", "/api/wallpaper", {})
        self.assertEqual(g["x"], storage.PAN_MAX)
        self.assertEqual(g["y"], -storage.PAN_MAX)
        api.handle("POST", "/api/wallpaper/pan", {"x": 12, "y": -8})
        g = api.handle("GET", "/api/wallpaper", {})
        self.assertEqual((g["x"], g["y"]), (12, -8))

    def test_scale_route_clamps_and_persists(self):
        r = api.handle("POST", "/api/wallpaper/scale", {"scale": 1.5})
        self.assertEqual(r["scale"], 1.5)
        g = api.handle("GET", "/api/wallpaper", {})
        self.assertEqual(g["scale"], 1.5)
        r = api.handle("POST", "/api/wallpaper/scale", {"scale": 9})
        self.assertEqual(r["scale"], storage.SCALE_MAX)
        r = api.handle("POST", "/api/wallpaper/scale", {"scale": "abc"})
        self.assertEqual(r["scale"], 1.0)
        # a pan press must not drop the zoom
        api.handle("POST", "/api/wallpaper/scale", {"scale": 1.4})
        api.handle("POST", "/api/wallpaper/pan", {"x": 5, "y": 5})
        self.assertEqual(api.handle("GET", "/api/wallpaper", {})["scale"], 1.4)
        self.assertEqual(storage.profile_pan(self.pid), {"x": 5, "y": 5})

    def test_set_resets_scale(self):
        api.handle("POST", "/api/wallpaper/scale", {"scale": 1.5})
        api.handle(
            "POST", "/api/wallpaper/set", {"data": base64.b64encode(_png()).decode()}
        )
        self.assertEqual(api.handle("GET", "/api/wallpaper", {})["scale"], 1)

    def test_clear_resets(self):
        api.handle(
            "POST", "/api/wallpaper/set", {"data": base64.b64encode(_png()).decode()}
        )
        api.handle("POST", "/api/wallpaper/pan", {"x": 30, "y": 30})
        api.handle("POST", "/api/wallpaper/clear", {})
        g = api.handle("GET", "/api/wallpaper", {})
        self.assertFalse(g["has"])
        self.assertEqual((g["x"], g["y"]), (0, 0))
        self.assertEqual(g["scale"], 1)

    def test_wallpaper_is_per_profile(self):
        other = storage.create_profile("wp-other", "story")
        self.addCleanup(storage.delete_profile, other)
        # create_profile activates the new profile — go back before uploading
        api.handle("POST", "/api/profile/switch", {"id": self.pid})
        api.handle(
            "POST", "/api/wallpaper/set", {"data": base64.b64encode(_png()).decode()}
        )
        api.handle("POST", "/api/profile/switch", {"id": other})
        self.assertFalse(api.handle("GET", "/api/wallpaper", {})["has"])
        api.handle("POST", "/api/profile/switch", {"id": self.pid})
        self.assertTrue(api.handle("GET", "/api/wallpaper", {})["has"])


class WallpaperBackupTests(unittest.TestCase):
    def setUp(self):
        storage.config_store.update(
            lambda d: d.update(mock=True, lang="en", api_url="http://127.0.0.1:1/v1")
        )
        self.before = {p["id"] for p in storage.list_profiles()}
        self.addCleanup(self._cleanup)

    def _cleanup(self):
        # drop every profile this module added (baseline stays pristine)
        for p in list(storage.list_profiles()):
            if p["id"] not in self.before:
                try:
                    storage.delete_profile(p["id"])
                except ValueError:
                    pass
        storage.activate_profile(storage.active_profile_id())

    def test_backup_carries_wallpaper_and_palette(self):
        pid = storage.active_profile_id()
        data = _png()
        storage.set_profile_palette(pid, "book")
        storage.save_wallpaper(pid, data)
        storage.set_profile_pan(pid, 25, -15)
        storage.set_profile_scale(pid, 1.5)

        blob, _manifest = backup.build_backup()
        z = zipfile.ZipFile(io.BytesIO(blob))
        self.assertIn(f"profiles/{pid}/wallpaper.img", z.namelist())
        self.assertEqual(z.read(f"profiles/{pid}/wallpaper.img"), data)
        reg = json.loads(z.read("profiles.json"))
        item = next(i for i in reg["items"] if i["id"] == pid)
        self.assertEqual(item["palette"], "book")
        self.assertEqual(item["wallpaper"], {"x": 25, "y": -15, "scale": 1.5})

        # import creates fresh profiles: the imported copy gets picture,
        # palette, pan and zoom; the original keeps its own
        storage.clear_wallpaper(pid)
        storage.set_profile_pan(pid, 0, 0)
        storage.set_profile_scale(pid, 1)
        backup.import_backup(blob)
        imported = [
            p["id"]
            for p in storage.list_profiles()
            if p["id"] not in self.before and storage.read_wallpaper(p["id"]) == data
        ]
        self.assertEqual(len(imported), 1)
        npid = imported[0]
        self.assertEqual(storage.profile_palette(npid), "book")
        self.assertEqual(storage.profile_pan(npid), {"x": 25, "y": -15})
        self.assertEqual(storage.profile_scale(npid), 1.5)
        self.assertIsNone(storage.read_wallpaper(pid))  # original untouched
