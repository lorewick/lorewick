"""Full-data backup: container format, crypto, export/import round-trips.

Covers server/backup.py (format + stdlib crypto) and the /api/backup/* routes.
Everything runs in mock mode against the isolated test data directory — no
model server is ever contacted.
"""

import base64
import io
import json
import os
import shutil
import stat
import struct
import subprocess
import sys
import tempfile
import unittest
import zipfile

from server import api, backup, characters, lorebook, semantic, storage, wizard


def _seed_profile(name, mode, messages, entries):
    """Create a profile and fill its history + lorebook (files on disk)."""
    pid = storage.create_profile(name, mode)
    d = os.path.join(storage.PROFILES_DIR, pid)
    history = [
        {"id": f"m{i}", "role": role, "content": text, "ts": 1.0}
        for i, (role, text) in enumerate(messages)
    ]
    lorebook = [
        {
            "id": f"e{i}",
            "keys": [f"key{i}"],
            "title": f"Entry {i}",
            "content": f"Content {i}",
            "constant": False,
            "tags": [],
            "created": 1.0,
            "updated": 1.0,
        }
        for i in range(entries)
    ]
    storage.JsonStore("history", [], d).set(history)
    storage.JsonStore("lorebook", [], d).set(lorebook)
    return pid


class _BackupTestBase(unittest.TestCase):
    def setUp(self):
        storage.config_store.update(
            lambda d: d.update(mock=True, lang="en", api_url="http://127.0.0.1:1/v1")
        )
        storage.connections_store.set([])
        # start from a clean registry: drop every profile (the bootstrap
        # recreates one empty "New story"), so archive contents stay
        # deterministic no matter what earlier test modules left behind
        for p in list(storage.list_profiles()):
            try:
                storage.delete_profile(p["id"])
            except ValueError:
                pass
        # delete_profile leaves the bound stores pointing at removed folders;
        # re-bind them the same way the API routes do after a delete
        storage.activate_profile(storage.active_profile_id())
        storage.history_store.set([])
        storage.lorebook_store.set([])
        storage.lorebook_store.set([])
        self._baseline = {p["id"] for p in storage.list_profiles()}
        self._created = set()
        self.addCleanup(self._cleanup)

    def _cleanup(self):
        # remove everything this test added (created OR imported profiles),
        # keep the pristine baseline so other modules stay unaffected
        for p in list(storage.list_profiles()):
            if p["id"] in self._created or p["id"] not in self._baseline:
                try:
                    storage.delete_profile(p["id"])
                except ValueError:
                    pass

    def track_new(self, before):
        """Track every profile that appeared since the `before` snapshot."""
        for p in storage.list_profiles():
            if p["id"] not in before:
                self._created.add(p["id"])


class CryptoTests(unittest.TestCase):
    """The keystream container in isolation — no storage involved."""

    def test_keystream_involution_all_sizes(self):
        # including sizes that are not a multiple of the 32-byte block
        for n in (0, 1, 7, 31, 32, 33, 255, 1024):
            data = bytes((i * 37) % 256 for i in range(n))
            ct = backup._xor_keystream(b"k" * 32, b"n" * 16, data)
            self.assertEqual(
                backup._xor_keystream(b"k" * 32, b"n" * 16, ct), data, f"size {n}"
            )

    def test_keystream_changes_with_nonce(self):
        data = b"x" * 64
        a = backup._xor_keystream(b"k" * 32, b"n" * 16, data)
        b = backup._xor_keystream(b"k" * 32, b"m" * 16, data)
        self.assertNotEqual(a, b)

    def test_container_roundtrip_and_failures(self):
        zip_bytes = b"PK\x03\x04" + os.urandom(500)  # arbitrary payload
        enc = backup._encrypt(zip_bytes, "пароль-я")
        self.assertTrue(enc.startswith(backup.MAGIC))
        self.assertTrue(backup.is_encrypted(enc))
        self.assertFalse(backup.is_encrypted(zip_bytes))
        self.assertEqual(backup._decrypt_container(enc, "пароль-я"), zip_bytes)
        with self.assertRaises(backup.BackupError):  # wrong password
            backup._decrypt_container(enc, "другой")
        with self.assertRaises(backup.BackupError):  # no password
            backup._decrypt_container(enc, None)
        tampered = bytearray(enc)
        tampered[-50] ^= 0xFF  # inside the ciphertext
        with self.assertRaises(backup.BackupError):
            backup._decrypt_container(bytes(tampered), "пароль-я")
        tampered2 = bytearray(enc)
        tampered2[-1] ^= 0x01  # inside the MAC
        with self.assertRaises(backup.BackupError):
            backup._decrypt_container(bytes(tampered2), "пароль-я")

    @staticmethod
    def _container_header(iters):
        return backup.MAGIC + b"\x01" + b"s" * 16 + struct.pack(">I", iters) + b"n" * 16

    def test_kdf_work_factor_is_bounded_before_pbkdf2(self):
        # A crafted header must be rejected before the expensive KDF runs:
        # 2^32-1 rounds is a CPU DoS, one round is no protection at all.
        for iters in (
            0,
            1,
            backup._KDF_MIN_ITERATIONS - 1,
            backup._KDF_MAX_ITERATIONS + 1,
            0xFFFFFFFF,
        ):
            data = self._container_header(iters) + b"x" * 16 + b"\x00" * 32
            with self.assertRaises(backup.BackupError) as cm:
                backup._decrypt_container(data, "pw")
            self.assertIn("KDF work factor", str(cm.exception))

    def test_kdf_work_factor_bounds_and_default(self):
        for iters in (
            backup._KDF_MIN_ITERATIONS,
            200_000,
            backup._KDF_ITERATIONS,
            backup._KDF_MAX_ITERATIONS,
        ):
            backup._validate_kdf_iterations(iters)  # must not raise
        self.assertGreaterEqual(backup._KDF_ITERATIONS, backup._KDF_MIN_ITERATIONS)
        self.assertLessEqual(backup._KDF_ITERATIONS, backup._KDF_MAX_ITERATIONS)


class FormatTests(_BackupTestBase):
    def test_plain_backup_is_a_real_zip(self):
        pid = _seed_profile("BK-zip", "story", [("user", "hi")], 1)
        self._created.add(pid)
        data, manifest = backup.build_backup()
        self.assertTrue(zipfile.is_zipfile(io.BytesIO(data)))
        self.assertEqual(manifest["format"], "lorewick-backup")
        self.assertEqual(manifest["version"], backup.VERSION)
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            names = set(z.namelist())
            self.assertIn("manifest.json", names)
            self.assertIn("profiles.json", names)
            self.assertIn("connections.json", names)
            self.assertIn(f"profiles/{pid}/history.json", names)
            self.assertIn(f"profiles/{pid}/lorebook.json", names)

    def test_encrypted_backup_is_not_a_zip(self):
        _seed_profile("BK-enc", "story", [("user", "hi")], 0)
        data, _ = backup.build_backup(password="s3cret")
        self.assertFalse(zipfile.is_zipfile(io.BytesIO(data)))
        self.assertTrue(backup.is_encrypted(data))
        parsed = backup.read_backup(data, "s3cret")
        self.assertEqual(parsed["manifest"]["format"], "lorewick-backup")

    def test_filename_extensions(self):
        self.assertTrue(backup.backup_filename(False).endswith(".zip"))
        self.assertTrue(backup.backup_filename(True).endswith(".cmbk"))

    def test_rejects_garbage(self):
        with self.assertRaises(backup.BackupError):
            backup.read_backup(b"")
        with self.assertRaises(backup.BackupError):
            backup.read_backup(b"this is not an archive at all")

    def _zip_with_manifest(self, manifest_overrides=None):
        manifest = {
            "format": "lorewick-backup",
            "version": backup.VERSION,
            "app": "Lorewick",
            "app_version": "0.3.1",
            "created": "2026-01-01T00:00:00+00:00",
            "profiles": [],
            "counts": {"messages": 0, "lorebook_entries": 0},
        }
        manifest.update(manifest_overrides or {})
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("manifest.json", json.dumps(manifest))
            z.writestr("profiles.json", json.dumps({"active": "", "items": []}))
            z.writestr("connections.json", "[]")
        return buf.getvalue()

    def test_rejects_foreign_format(self):
        data = self._zip_with_manifest({"format": "some-other-app"})
        with self.assertRaises(backup.BackupError):
            backup.read_backup(data)

    def test_rejects_future_version(self):
        data = self._zip_with_manifest({"version": backup.VERSION + 1})
        with self.assertRaises(backup.BackupError):
            backup.read_backup(data)

    def test_rejects_missing_manifest(self):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("readme.txt", "hello")
        with self.assertRaises(backup.BackupError):
            backup.read_backup(buf.getvalue())


class RoundTripTests(_BackupTestBase):
    """Export → delete → import: the story must come back intact."""

    def _make_stories(self):
        pid_a = _seed_profile(
            "BK-история",
            "story",
            [("user", "Первая реплика"), ("assistant", "Ответ модели")],
            1,
        )
        pid_b = _seed_profile(
            "BK-roleplay", "roleplay", [("user", "Go"), ("assistant", "You go next")], 0
        )
        self._created.update({pid_a, pid_b})
        storage.remember_connection("http://127.0.0.1:9999/v1")
        return pid_a, pid_b

    def test_export_import_roundtrip_plain(self):
        pid_a, pid_b = self._make_stories()
        data, manifest = backup.build_backup()
        parsed = backup.read_backup(data)
        self.assertEqual(len(parsed["items"]), len(manifest["profiles"]))
        files_a = parsed["files"][pid_a]
        self.assertEqual(files_a["history"][0]["content"], "Первая реплика")
        self.assertEqual(len(files_a["lorebook"]), 1)
        self.assertEqual(parsed["connections"], ["http://127.0.0.1:9999/v1"])
        # a stable active profile that survives the wipe
        stable = [
            p for p in storage.list_profiles() if not p["name"].startswith("BK-")
        ][0]
        storage.activate_profile(stable["id"])

        # wipe the originals, then restore from the archive
        storage.delete_profile(pid_a)
        storage.delete_profile(pid_b)
        self.assertNotIn("BK-история", [p["name"] for p in storage.list_profiles()])
        before = {p["id"] for p in storage.list_profiles()}
        summary = backup.import_backup(data)
        self.track_new(before)
        self.assertEqual(summary["profiles"], len(manifest["profiles"]))
        self.assertEqual(summary["messages"], 4)  # 2 + 2 (baseline is empty)
        self.assertEqual(summary["lorebook_entries"], 1)
        self.assertEqual(summary["skipped"], [])

        names = {p["name"]: p for p in storage.list_profiles()}
        self.assertIn("BK-история", names)
        self.assertIn("BK-roleplay", names)
        restored = names["BK-история"]
        self.assertNotEqual(restored["id"], pid_a)  # fresh id, no collision
        d = os.path.join(storage.PROFILES_DIR, restored["id"])
        with open(os.path.join(d, "history.json"), encoding="utf-8") as f:
            self.assertEqual(json.load(f), files_a["history"])
        with open(os.path.join(d, "lorebook.json"), encoding="utf-8") as f:
            self.assertEqual(
                json.load(f), lorebook.normalize_entries(files_a["lorebook"])
            )
        # the archived roleplay profile keeps its mode
        self.assertEqual(names["BK-roleplay"]["mode"], "roleplay")
        # the pre-import active profile is restored, not hijacked
        self.assertEqual(storage.active_profile_id(), stable["id"])
        # connections merged
        self.assertIn("http://127.0.0.1:9999/v1", storage.connections_store.get())

    def test_roundtrip_encrypted(self):
        pid_a, pid_b = self._make_stories()
        data, manifest = backup.build_backup(password="ключ-2026")
        storage.delete_profile(pid_a)
        storage.delete_profile(pid_b)
        with self.assertRaises(backup.BackupError):
            backup.import_backup(data)  # no password
        with self.assertRaises(backup.BackupError):
            backup.import_backup(data, "не тот")
        before = {p["id"] for p in storage.list_profiles()}
        summary = backup.import_backup(data, "ключ-2026")
        self.track_new(before)
        self.assertEqual(summary["profiles"], len(manifest["profiles"]))
        imported = [p for p in storage.list_profiles() if p["name"] == "BK-история"]
        self.assertEqual(len(imported), 1)

    def test_import_twice_duplicates_never_overwrites(self):
        pid_a, _ = self._make_stories()
        data, _ = backup.build_backup()
        storage.delete_profile(pid_a)
        before = {p["id"] for p in storage.list_profiles()}
        first = backup.import_backup(data)
        second = backup.import_backup(data)
        self.track_new(before)
        self.assertEqual(first["profiles"], second["profiles"])
        bk = [p for p in storage.list_profiles() if p["name"] == "BK-история"]
        self.assertEqual(len(bk), 2)  # imported twice → two copies

    @unittest.skipIf(sys.platform.startswith("win"), "POSIX permissions")
    def test_export_is_owner_only(self):
        # P1-13: a new backup contains personal stories — the export must
        # not be readable by other users of the machine (0600)
        self._make_stories()
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "backup.cmbk")
            backup.export_to_file(path)
            mode = stat.S_IMODE(os.stat(path).st_mode)
            self.assertEqual(mode, 0o600)

    def test_file_roundtrip_via_disk(self):
        pid_a, pid_b = self._make_stories()
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "backup.cmbk")
            info = backup.export_to_file(path, password="disk-pass")
            self.assertTrue(info["encrypted"])
            self.assertTrue(os.path.exists(path))
            self.assertFalse(os.path.exists(path + ".tmp"))
            # wipe the stories AFTER exporting, then restore from the file
            storage.delete_profile(pid_a)
            storage.delete_profile(pid_b)
            before = {p["id"] for p in storage.list_profiles()}
            summary = backup.import_from_file(path, "disk-pass")
            self.track_new(before)
            self.assertEqual(summary["profiles"], info["profiles"])
            names = [p["name"] for p in storage.list_profiles()]
            self.assertIn("BK-история", names)
            self.assertIn("BK-roleplay", names)

    def test_corrupt_member_is_skipped_not_fatal(self):
        # a valid archive whose one profile file is broken JSON
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr(
                "manifest.json",
                json.dumps({"format": "lorewick-backup", "version": backup.VERSION}),
            )
            z.writestr(
                "profiles.json",
                json.dumps(
                    {
                        "active": "",
                        "items": [
                            {"id": "pdeadbeef", "name": "BK-битый", "mode": "story"}
                        ],
                    }
                ),
            )
            z.writestr("connections.json", "[]")
            z.writestr("profiles/pdeadbeef/history.json", "{not json")
        before = {p["id"] for p in storage.list_profiles()}
        summary = backup.import_backup(buf.getvalue())
        self.track_new(before)
        self.assertEqual(summary["profiles"], 1)
        self.assertEqual(summary["messages"], 0)
        self.assertTrue(any("BK-битый" in s for s in summary["skipped"]))


class ActiveCharacterTests(_BackupTestBase):
    """P1-18: the profile's active-character binding travels with it."""

    def _seed_character(self, name="Хранитель"):
        """A profile whose character.json points at a fresh library card.
        Written to disk directly, exactly like _seed_profile: create_profile
        does not re-bind the in-memory stores (see _store_is_bound_to)."""
        pid = _seed_profile("BK-персонаж", "story", [("user", "Привет")], 0)
        self._created.add(pid)
        cid = characters.create_card(
            {
                "spec": "char_card_v2",
                "spec_version": "1.0",
                "data": {"name": name, "description": "тестовый персонаж"},
            }
        )
        self.addCleanup(self._drop_card, cid)
        d = os.path.join(storage.PROFILES_DIR, pid)
        storage.JsonStore("character", {"id": ""}, d).set({"id": cid})
        return pid, cid

    @staticmethod
    def _drop_card(cid):
        try:
            characters.delete_card(cid)
        except (ValueError, OSError):  # already gone — nothing to clean
            pass

    @staticmethod
    def _character_file(pid):
        with open(
            os.path.join(storage.PROFILES_DIR, pid, "character.json"),
            encoding="utf-8",
        ) as f:
            return json.load(f)

    def test_export_archives_active_character(self):
        pid, cid = self._seed_character()
        data, _ = backup.build_backup()
        parsed = backup.read_backup(data)
        self.assertEqual(parsed["files"][pid]["character"], {"id": cid})
        self.assertIn(cid, parsed["card_ids"])

    def test_import_restores_binding_same_machine(self):
        pid, cid = self._seed_character()
        data, _ = backup.build_backup()
        storage.delete_profile(pid)
        before = {p["id"] for p in storage.list_profiles()}
        summary = backup.import_backup(data)
        self.track_new(before)
        self.assertEqual(summary["skipped"], [])
        # the archive also carries the baseline profile — pick by name
        restored = [
            p
            for p in storage.list_profiles()
            if p["name"] == "BK-персонаж" and p["id"] not in before
        ][0]
        # the card is still in the library and the binding resolves to it
        self.assertEqual(self._character_file(restored["id"]), {"id": cid})
        self.assertEqual(characters.get_card(cid)["card"]["data"]["name"], "Хранитель")

    def test_import_remaps_when_card_missing_from_library(self):
        # a fresh machine: export, drop the card from the library, import —
        # create_card hands out a new cid, so the binding must be remapped
        pid, cid = self._seed_character()
        data, _ = backup.build_backup()
        characters.delete_card(cid)
        lib_before = {c["id"] for c in characters.list_cards()}
        before = {p["id"] for p in storage.list_profiles()}
        backup.import_backup(data)
        self.track_new(before)
        # register the import-created card cleanup before any assertion:
        # a failing assert must not leak library cards into other modules
        for c in characters.list_cards():
            if c["id"] not in lib_before:
                self.addCleanup(self._drop_card, c["id"])
        restored = [
            p
            for p in storage.list_profiles()
            if p["name"] == "BK-персонаж" and p["id"] not in before
        ][0]
        content = self._character_file(restored["id"])
        self.assertNotEqual(content["id"], cid)  # not the dead id
        # the remapped id resolves and carries the original card content
        card = characters.get_card(content["id"])["card"]
        self.assertEqual(card["data"]["name"], "Хранитель")
        self.assertEqual(card["data"]["description"], "тестовый персонаж")

    def test_group_binding_remaps_all_ids(self):
        pid = _seed_profile("BK-группа", "story", [("user", "hi")], 0)
        self._created.add(pid)
        c1 = characters.create_card(
            {"spec": "char_card_v2", "spec_version": "1.0", "data": {"name": "G1"}}
        )
        c2 = characters.create_card(
            {"spec": "char_card_v2", "spec_version": "1.0", "data": {"name": "G2"}}
        )
        self.addCleanup(self._drop_card, c1)
        self.addCleanup(self._drop_card, c2)
        d = os.path.join(storage.PROFILES_DIR, pid)
        storage.JsonStore("character", {"id": ""}, d).set({"id": c1, "ids": [c1, c2]})
        data, _ = backup.build_backup()
        characters.delete_card(c1)
        characters.delete_card(c2)
        lib_before = {c["id"] for c in characters.list_cards()}
        before = {p["id"] for p in storage.list_profiles()}
        backup.import_backup(data)
        self.track_new(before)
        for c in characters.list_cards():
            if c["id"] not in lib_before:
                self.addCleanup(self._drop_card, c["id"])
        restored = [
            p
            for p in storage.list_profiles()
            if p["name"] == "BK-группа" and p["id"] not in before
        ][0]
        content = self._character_file(restored["id"])
        self.assertEqual(len(content.get("ids", [])), 2)
        self.assertEqual(content["id"], content["ids"][0])
        self.assertNotIn(c1, content["ids"])
        names = {
            characters.get_card(cid)["card"]["data"]["name"] for cid in content["ids"]
        }
        self.assertEqual(names, {"G1", "G2"})

    def test_old_single_binding_backup_still_reads(self):
        pid, cid = self._seed_character()
        data, _ = backup.build_backup()
        storage.delete_profile(pid)
        before = {p["id"] for p in storage.list_profiles()}
        backup.import_backup(data)
        self.track_new(before)
        restored = [
            p
            for p in storage.list_profiles()
            if p["name"] == "BK-персонаж" and p["id"] not in before
        ][0]
        self.assertEqual(self._character_file(restored["id"]), {"id": cid})

    def test_profile_without_character_exports_and_imports_clean(self):
        # backward compatibility: a profile that never picked a character
        # has no character.json — export omits it, import stays silent
        pid = _seed_profile("BK-без-героя", "story", [("user", "hi")], 0)
        self._created.add(pid)
        data, _ = backup.build_backup()
        parsed = backup.read_backup(data)
        self.assertNotIn("character", parsed["files"].get(pid) or {})
        storage.delete_profile(pid)
        before = {p["id"] for p in storage.list_profiles()}
        summary = backup.import_backup(data)
        self.track_new(before)
        self.assertEqual(summary["skipped"], [])
        restored = [
            p
            for p in storage.list_profiles()
            if p["name"] == "BK-без-героя" and p["id"] not in before
        ][0]
        self.assertFalse(
            os.path.exists(
                os.path.join(storage.PROFILES_DIR, restored["id"], "character.json")
            )
        )


class LorebookNormalizeTests(_BackupTestBase):
    """P1-19: imported lorebook entries are normalized before they are written."""

    def test_damaged_entry_imports_and_generates(self):
        pid = _seed_profile("BK-лорот", "story", [("user", "Привет")], 0)
        self._created.add(pid)
        d = os.path.join(storage.PROFILES_DIR, pid)
        damaged = [
            {  # old/damaged shape: bare-string keys, no constant at all
                "id": "e1",
                "title": "Башня",
                "content": "Каменная башня",
                "keys": "башня",
            },
            "не словарь",
        ]
        storage.JsonStore("lorebook", [], d).set(damaged)
        data, _ = backup.build_backup()
        storage.delete_profile(pid)
        before = {p["id"] for p in storage.list_profiles()}
        summary = backup.import_backup(data)
        self.track_new(before)
        self.assertEqual(summary["lorebook_entries"], 1)  # non-dict dropped
        restored = [p for p in storage.list_profiles() if p["name"] == "BK-лорот"][0]
        with open(
            os.path.join(storage.PROFILES_DIR, restored["id"], "lorebook.json"),
            encoding="utf-8",
        ) as f:
            entries = json.load(f)
        e = entries[0]
        self.assertFalse(e["constant"])  # coerced to bool
        self.assertEqual(e["keys"], ["башня"])  # bare string → one key
        self.assertEqual(e["secondary_keys"], [])
        self.assertFalse(e["selective"])
        self.assertEqual(e["insertion_order"], 100)
        self.assertIsInstance(e["updated"], float)
        # generation after import: the context builds and carries the entry
        cfg = dict(storage.config_store.get(), lang="ru")
        ctx = lorebook.build_context(
            [{"role": "user", "content": "Дорога шла к башне"}], cfg, entries=entries
        )
        self.assertIn("Каменная башня", ctx)

    def test_extended_lorebook_fields_survive_roundtrip(self):
        pid = _seed_profile("BK-поля", "story", [("user", "Привет")], 0)
        self._created.add(pid)
        d = os.path.join(storage.PROFILES_DIR, pid)
        entry = lorebook.new_entry("Замок", ["замок"], "Тёмный замок.")
        entry.update(
            secondary_keys=["король"],
            selective=True,
            insertion_order=7,
        )
        storage.JsonStore("lorebook", [], d).set([entry])
        data, _ = backup.build_backup()
        parsed = backup.read_backup(data)
        self.assertEqual(
            parsed["files"][pid]["lorebook"][0]["secondary_keys"], ["король"]
        )
        storage.delete_profile(pid)
        before = {p["id"] for p in storage.list_profiles()}
        backup.import_backup(data)
        self.track_new(before)
        restored = [p for p in storage.list_profiles() if p["name"] == "BK-поля"][0]
        with open(
            os.path.join(storage.PROFILES_DIR, restored["id"], "lorebook.json"),
            encoding="utf-8",
        ) as f:
            e = json.load(f)[0]
        self.assertEqual(e["secondary_keys"], ["король"])
        self.assertTrue(e["selective"])
        self.assertEqual(e["insertion_order"], 7)


class ImportValidationTests(_BackupTestBase):
    """BE-7: transcript normalization on import + transactional rollback.

    Damaged history/wizard_chat elements must never produce an unusable
    profile (every generation turn reads m["role"]/m["content"]), and a
    failure mid-import must leave no partially created profiles behind.
    """

    def _zip_archive(self, items, files):
        """A minimal valid backup: items = registry entries,
        files = {(archived pid, file name): content}."""
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr(
                "manifest.json",
                json.dumps({"format": "lorewick-backup", "version": backup.VERSION}),
            )
            z.writestr("profiles.json", json.dumps({"active": "", "items": items}))
            z.writestr("connections.json", "[]")
            for (pid, fname), content in files.items():
                z.writestr(f"profiles/{pid}/{fname}.json", json.dumps(content))
        return buf.getvalue()

    def _import_one(self, data, name):
        before = {p["id"] for p in storage.list_profiles()}
        summary = backup.import_backup(data)
        self.track_new(before)
        restored = [p for p in storage.list_profiles() if p["name"] == name]
        self.assertEqual(len(restored), 1)
        return summary, restored[0]["id"]

    def test_damaged_history_imports_usable_profile(self):
        # the audit scenario: history:[1,2,3] plus messages without
        # role/content used to import "successfully" and crash every turn
        pid = "pbeef0007"
        history = [
            1,
            2,
            3,  # non-dict garbage
            {"content": "no role"},  # role missing
            {"role": "system", "content": "x"},  # never stored in history
            {"role": "bogus", "content": "x"},  # unknown role
            {"role": "user"},  # content missing -> coerced to ""
            {"role": "assistant", "content": 42},  # non-string -> "42"
            {"role": "user", "content": "реплика", "id": "m1", "ts": 2.5},
        ]
        data = self._zip_archive(
            [{"id": pid, "name": "BK-битый-чат", "mode": "story"}],
            {(pid, "history"): history},
        )
        summary, new_pid = self._import_one(data, "BK-битый-чат")
        self.assertEqual(summary["profiles"], 1)
        self.assertEqual(summary["messages"], 3)  # 6 invalid elements dropped
        self.assertTrue(any("invalid message" in s for s in summary["skipped"]))
        prev = storage.active_profile_id()
        try:
            storage.activate_profile(new_pid)
            msgs = storage.history_store.get()
            self.assertEqual([m["role"] for m in msgs], ["user", "assistant", "user"])
            self.assertEqual([m["content"] for m in msgs], ["", "42", "реплика"])
            for m in msgs:
                self.assertIsInstance(m["id"], str)
                self.assertTrue(m["id"])
                self.assertIsInstance(m["ts"], (int, float))
            self.assertEqual(msgs[2]["id"], "m1")  # stable id kept
            self.assertEqual(msgs[2]["ts"], 2.5)  # valid ts kept
            # the exact read api._generate does over the window must not raise
            window = storage.recent_messages(msgs, 40)
            shaped = [{"role": m["role"], "content": m["content"]} for m in window]
            self.assertEqual(len(shaped), 3)
            # and a full mock generation turn works on the imported profile
            r = api.handle("POST", "/api/chat", {"message": "продолжай"})
            self.assertTrue(r["reply"])
            self.assertTrue(r["id"])
        finally:
            storage.activate_profile(prev)

    def test_damaged_wizard_chat_imports_normalized(self):
        pid = "pbeef0008"
        chat = [
            "строка вместо сообщения",
            {"role": "user", "content": "вопрос"},
            {"role": "assistant"},  # content missing -> ""
            {"role": "user", "content": None},  # None -> ""
        ]
        data = self._zip_archive(
            [{"id": pid, "name": "BK-мастер", "mode": "story"}],
            {(pid, "wizard_chat"): chat},
        )
        summary, new_pid = self._import_one(data, "BK-мастер")
        self.assertTrue(any("wizard_chat" in s for s in summary["skipped"]))
        prev = storage.active_profile_id()
        try:
            storage.activate_profile(new_pid)
            msgs = wizard.chat_history()
            self.assertEqual(len(msgs), 3)
            self.assertEqual([m["content"] for m in msgs], ["вопрос", "", ""])
            # the transcript read wizard._transcript does must not raise
            transcript = "\n".join(
                ("User: " if m["role"] == "user" else "Wizard: ") + m["content"]
                for m in msgs
            )
            self.assertIn("вопрос", transcript)
        finally:
            storage.activate_profile(prev)

    def test_mid_import_failure_rolls_back_new_profiles(self):
        from unittest import mock

        pid_a = _seed_profile("BK-откат-1", "story", [("user", "one")], 0)
        pid_b = _seed_profile("BK-откат-2", "story", [("user", "two")], 0)
        self._created.update({pid_a, pid_b})
        data, _ = backup.build_backup()
        storage.delete_profile(pid_a)
        storage.delete_profile(pid_b)
        prev_active = storage.active_profile_id()
        before = {p["id"] for p in storage.list_profiles()}
        real_create = storage.create_profile
        created = []
        calls = []

        def flaky_create(name, mode="story"):
            calls.append(name)
            if len(calls) == 2:  # the second profile hits a full disk
                raise OSError("disk full")
            pid = real_create(name, mode)
            created.append(pid)
            return pid

        with mock.patch.object(storage, "create_profile", side_effect=flaky_create):
            with self.assertRaises(OSError):
                backup.import_backup(data)
        self.assertEqual(len(calls), 2)
        self.assertEqual(len(created), 1)  # one profile really was created
        # no partial import survives: registry, folders and active profile
        self.assertEqual({p["id"] for p in storage.list_profiles()}, before)
        self.assertEqual(storage.active_profile_id(), prev_active)
        self.assertFalse(os.path.isdir(os.path.join(storage.PROFILES_DIR, created[0])))
        # the in-memory stores are re-bound to the restored active profile,
        # not left pointing at the deleted folder
        self.assertEqual(
            os.path.realpath(storage.history_store.path),
            os.path.realpath(
                os.path.join(storage.PROFILES_DIR, prev_active, "history.json")
            ),
        )
        ops = [e["op"] for e in storage.load_journal(limit=50)]
        self.assertIn("backup_import_error", ops)

    def test_failure_after_registry_insert_leaves_no_orphan(self):
        # create_profile can fail AFTER inserting the registry entry (the
        # folder mkdir raises): the rollback must catch that orphan too,
        # not only the profiles whose creation returned successfully
        from unittest import mock

        pid = _seed_profile("BK-сирота", "story", [("user", "hi")], 0)
        self._created.add(pid)
        data, _ = backup.build_backup()
        storage.delete_profile(pid)
        prev_active = storage.active_profile_id()
        before = {p["id"] for p in storage.list_profiles()}
        real_dir = storage._profile_dir
        calls = []

        def flaky_dir(pid):
            calls.append(pid)
            if len(calls) == 1:
                raise OSError("mkdir failed")
            return real_dir(pid)

        with mock.patch.object(storage, "_profile_dir", side_effect=flaky_dir):
            with self.assertRaises(OSError):
                backup.import_backup(data)
        self.assertEqual({p["id"] for p in storage.list_profiles()}, before)
        self.assertEqual(storage.active_profile_id(), prev_active)

    def test_valid_backup_roundtrips_unchanged(self):
        # regression: normalization must be invisible for well-formed data,
        # including the metadata real generation stores on messages
        pid = _seed_profile(
            "BK-валидный",
            "story",
            [("user", "Привет"), ("assistant", "Ответ")],
            1,
        )
        self._created.add(pid)
        d = os.path.join(storage.PROFILES_DIR, pid)
        history = storage.JsonStore("history", [], d).get()
        history[1]["variants"] = ["Ответ", "Другой ответ"]
        history[1]["variant_index"] = 1
        history[1]["edited"] = True
        storage.JsonStore("history", [], d).set(history)
        data, _ = backup.build_backup()
        archived = backup.read_backup(data)["files"][pid]["history"]
        storage.delete_profile(pid)
        summary, new_pid = self._import_one(data, "BK-валидный")
        self.assertEqual(summary["skipped"], [])
        self.assertEqual(summary["messages"], 2)
        with open(
            os.path.join(storage.PROFILES_DIR, new_pid, "history.json"),
            encoding="utf-8",
        ) as f:
            self.assertEqual(json.load(f), archived)


class SemanticBackupTests(_BackupTestBase):
    def test_memory_index_not_in_backup_and_rebuilds_after_import(self):
        prev = storage.active_profile_id()
        pid = _seed_profile(
            "BK-семантика",
            "story",
            [("assistant", "castle secret"), ("user", "fresh")],
            0,
        )
        self._created.add(pid)
        d = os.path.join(storage.PROFILES_DIR, pid)
        storage.JsonStore("memory_index", dict(storage.MEMORY_INDEX_DEFAULT), d).set(
            dict(storage.MEMORY_INDEX_DEFAULT, chunks=[{"id": "fake"}])
        )
        data, _ = backup.build_backup()
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            self.assertFalse(any(n.endswith("memory_index.json") for n in z.namelist()))
        storage.delete_profile(pid)
        before = {p["id"] for p in storage.list_profiles()}
        backup.import_backup(data)
        self.track_new(before)
        restored = [p for p in storage.list_profiles() if p["name"] == "BK-семантика"][
            0
        ]
        try:
            storage.activate_profile(restored["id"])
            history = storage.history_store.get()
            res = semantic.retrieve(history, "castle", cfg={"mock": True}, window=1)
            self.assertEqual([r["msg_id"] for r in res], [history[0]["id"]])
            self.assertTrue(storage.memory_index_store.get()["chunks"])
        finally:
            storage.activate_profile(prev)


class ApiBackupTests(_BackupTestBase):
    def setUp(self):
        super().setUp()
        pid = _seed_profile("BK-api", "story", [("user", "привет")], 1)
        self._created.add(pid)

    def test_export_route(self):
        r = api.handle("POST", "/api/backup/export", {})
        self.assertTrue(r["ok"])
        self.assertFalse(r["encrypted"])
        self.assertGreaterEqual(r["profiles"], 1)  # baseline + BK-api
        data = base64.b64decode(r["archive"], validate=True)
        self.assertTrue(zipfile.is_zipfile(io.BytesIO(data)))
        r2 = api.handle("POST", "/api/backup/export", {"password": "pw"})
        self.assertTrue(r2["encrypted"])
        data2 = base64.b64decode(r2["archive"], validate=True)
        self.assertFalse(zipfile.is_zipfile(io.BytesIO(data2)))
        self.assertTrue(backup.is_encrypted(data2))

    def test_import_route_roundtrip(self):
        r = api.handle("POST", "/api/backup/export", {})
        data = base64.b64decode(r["archive"])
        # wipe the BK profile, then import through the API
        for p in list(storage.list_profiles()):
            if p["name"] == "BK-api":
                storage.delete_profile(p["id"])
        before = {p["id"] for p in storage.list_profiles()}
        res = api.handle(
            "POST",
            "/api/backup/import",
            {"data": base64.b64encode(data).decode("ascii")},
        )
        self.track_new(before)
        self.assertTrue(res["ok"])
        self.assertIn("backup", res)  # summary rides along with the state
        self.assertEqual(res["backup"]["profiles"], r["profiles"])
        self.assertEqual(res["backup"]["messages"], 1)  # only BK-api had any
        self.assertIn("profiles", res)  # full state for the UI
        bk = [p for p in storage.list_profiles() if p["name"] == "BK-api"]
        self.assertEqual(len(bk), 1)

    def test_import_route_errors(self):
        with self.assertRaises(api.ApiError):
            api.handle("POST", "/api/backup/import", {})  # no data
        with self.assertRaises(api.ApiError):
            api.handle("POST", "/api/backup/import", {"data": "!!!not base64!!!"})
        with self.assertRaises(api.ApiError):
            api.handle(
                "POST",
                "/api/backup/import",
                {"data": base64.b64encode(b"garbage").decode()},
            )
        r = api.handle("POST", "/api/backup/export", {"password": "pw"})
        with self.assertRaises(api.ApiError):  # encrypted, no password
            api.handle("POST", "/api/backup/import", {"data": r["archive"]})
        with self.assertRaises(api.ApiError):  # encrypted, wrong password
            api.handle(
                "POST", "/api/backup/import", {"data": r["archive"], "password": "bad"}
            )

    def test_export_does_not_depend_on_connection(self):
        # the export must work with no model connection configured at all
        storage.config_store.update(lambda d: d.update(api_url="", model=""))
        r = api.handle("POST", "/api/backup/export", {})
        self.assertTrue(r["ok"])


class CardAndConfigTests(_BackupTestBase):
    """Backup format v2: the character library and the app settings (minus
    the API key) travel with the archive; v1 files stay readable."""

    def setUp(self):
        super().setUp()
        self._cards = []
        self.addCleanup(self._wipe_cards)
        # tests below may change numeric config values; restore the default
        # so the rest of the suite sees a clean config
        self.addCleanup(
            lambda: storage.config_store.update(
                lambda d: d.update(
                    max_tokens=storage.config_store.default["max_tokens"]
                )
            )
        )

    def _wipe_cards(self):
        for cid in self._cards:
            try:
                characters.delete_card(cid)
            except ValueError:
                pass

    def _make_card(self, name):
        cid = characters.create_card(
            {
                "spec": "char_card_v2",
                "spec_version": "1.0",
                "data": {"name": name, "description": "desc"},
            }
        )
        self._cards.append(cid)
        return cid

    def _seed_one_profile(self):
        pid = _seed_profile("BK-v2", "story", [("user", "hi")], 0)
        self._created.add(pid)
        return pid

    def test_export_contains_cards_and_config_without_api_key(self):
        self._seed_one_profile()
        self._make_card("Mira")
        storage.config_store.update(lambda d: d.update(api_key="sk-secret"))
        data, manifest = backup.build_backup()
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            names = set(z.namelist())
            self.assertIn("config.json", names)
            cfg = json.loads(z.read("config.json"))
            self.assertNotIn("api_key", cfg)  # the secret never travels
            self.assertNotIn("lan_token", cfg)
            card_names = [n for n in names if n.startswith("characters/")]
            self.assertEqual(len(card_names), 1)
            card = json.loads(z.read(card_names[0]))
            self.assertEqual(card["data"]["name"], "Mira")
        self.assertEqual(manifest["counts"]["characters"], 1)

    def test_import_adds_cards_once_and_config_fills_defaults(self):
        self._seed_one_profile()
        cid = self._make_card("Mira")
        storage.config_store.update(
            lambda d: d.update(api_url="http://example.invalid/v1", max_tokens=555)
        )
        data, _ = backup.build_backup()
        # simulate a new machine: the card library is empty and the config
        # holds different choices (URL is a user choice, max_tokens default)
        characters.delete_card(cid)
        self._cards.remove(cid)
        storage.config_store.update(
            lambda d: d.update(
                api_url="http://127.0.0.1:9/v1",
                max_tokens=storage.config_store.default["max_tokens"],
            )
        )
        cards_before = {c["id"] for c in characters.list_cards()}
        before = {p["id"] for p in storage.list_profiles()}
        summary = backup.import_backup(data)
        self.track_new(before)
        self.assertEqual(summary["characters"], 1)
        after = {c["id"] for c in characters.list_cards()}
        self._cards.extend(after - cards_before)  # track the imported card
        self.assertEqual(len(after), len(cards_before) + 1)
        cfg = storage.config_store.get()
        self.assertEqual(cfg["api_url"], "http://127.0.0.1:9/v1")  # choice wins
        self.assertEqual(cfg["max_tokens"], 555)  # filled in
        # re-import: the identical card is skipped, profiles still duplicate
        summary2 = backup.import_backup(data)
        self.track_new({p["id"] for p in storage.list_profiles()})
        self.assertEqual(summary2["characters"], 0)
        self.assertEqual(summary2["profiles"], summary["profiles"])

    def test_avatar_backup_roundtrip(self):
        self._seed_one_profile()
        cid = self._make_card("AvatarCard")
        png = b"\x89PNG\r\n\x1a\n" + b"portrait-bytes"
        characters.save_avatar(cid, png)
        data, _ = backup.build_backup()
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            self.assertIn(f"characters/{cid}.png", z.namelist())
        before_cards = {c["id"] for c in characters.list_cards()}
        characters.delete_card(cid)
        self._cards.remove(cid)
        before = {p["id"] for p in storage.list_profiles()}
        backup.import_backup(data)
        self.track_new(before)
        for c in characters.list_cards():
            if c["id"] not in before_cards:
                self._cards.append(c["id"])
        restored = [c for c in characters.list_cards() if c["name"] == "AvatarCard"]
        self.assertEqual(len(restored), 1)
        self.assertEqual(characters.read_avatar(restored[0]["id"]), png)

    def test_player_character_backup_roundtrip(self):
        pid = self._seed_one_profile()
        cid = self._make_card("HeroCard")
        d = os.path.join(storage.PROFILES_DIR, pid)
        storage.JsonStore("player_character", {"id": ""}, d).set({"id": cid})
        data, _ = backup.build_backup()
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            self.assertIn(f"profiles/{pid}/player_character.json", z.namelist())
        characters.delete_card(cid)
        self._cards.remove(cid)
        before = {p["id"] for p in storage.list_profiles()}
        backup.import_backup(data)
        self.track_new(before)
        restored = [c for c in characters.list_cards() if c["name"] == "HeroCard"]
        self.assertEqual(len(restored), 1)
        self._cards.append(restored[0]["id"])
        new_profiles = [
            p
            for p in storage.list_profiles()
            if p["id"] not in before and p.get("name") == "BK-v2"
        ]
        self.assertEqual(len(new_profiles), 1)
        new_pid = new_profiles[0]["id"]
        file = os.path.join(storage.PROFILES_DIR, new_pid, "player_character.json")
        content = json.loads(open(file, encoding="utf-8").read())
        self.assertEqual(content["id"], restored[0]["id"])

    def test_old_backup_persona_metadata_is_ignored(self):
        pid = self._seed_one_profile()
        data, _ = backup.build_backup()
        src = zipfile.ZipFile(io.BytesIO(data))
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as dst:
            for info in src.infolist():
                raw = src.read(info.filename)
                if info.filename == "profiles.json":
                    reg = json.loads(raw.decode("utf-8"))
                    for it in reg.get("items") or []:
                        if it.get("id") == pid:
                            it["persona_name"] = "Legacy User"
                    raw = json.dumps(reg, ensure_ascii=False).encode("utf-8")
                dst.writestr(info, raw)
            dst.writestr(f"profiles/{pid}/persona.png", b"\x89PNG\r\n\x1a\nlegacy")
        before = {p["id"] for p in storage.list_profiles()}
        backup.import_backup(buf.getvalue())
        self.track_new(before)
        imported = [p for p in storage.list_profiles() if p["id"] not in before]
        self.assertTrue(imported)
        for p in imported:
            self.assertNotIn("persona_name", p)
            self.assertFalse(
                os.path.exists(
                    os.path.join(storage.PROFILES_DIR, p["id"], "persona.png")
                )
            )
        self.assertNotIn("persona", api.handle("GET", "/api/state", None))

    def test_corrupt_avatar_member_is_skipped_not_fatal(self):
        self._seed_one_profile()
        self._make_card("BrokenAvatarCard")
        data, _ = backup.build_backup()
        src = zipfile.ZipFile(io.BytesIO(data))
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as dst:
            for info in src.infolist():
                dst.writestr(info, src.read(info.filename))
            dst.writestr("characters/broken1.png", b"not-a-png")
        before = {p["id"] for p in storage.list_profiles()}
        summary = backup.import_backup(buf.getvalue())
        self.track_new(before)
        self.assertTrue(any("avatar" in s for s in summary["skipped"]))

    def test_tts_voice_backup_roundtrip(self):
        self._seed_one_profile()
        storage.config_store.update(lambda d: d.update(tts_voice="Ru Voice"))
        data, _ = backup.build_backup()
        storage.config_store.update(lambda d: d.update(tts_voice=""))
        before = {p["id"] for p in storage.list_profiles()}
        backup.import_backup(data)
        self.track_new(before)
        self.assertEqual(storage.config_store.get()["tts_voice"], "Ru Voice")
        # an old archive without the key still imports; value stays default
        parsed = backup.read_backup(data)
        self.assertEqual(parsed["config"]["tts_voice"], "Ru Voice")

    def test_config_bool_values_stay_bool(self):
        # regression: unknown keys used to fall through to str(v), turning
        # archived False into the truthy string "False" on restore
        self.assertIs(backup._config_value("auto_lang_check", False), False)
        self.assertIs(backup._config_value("auto_lang_check", True), True)
        self.assertIs(backup._config_value("scene_director", False), False)
        self.assertIs(backup._config_value("mock", False), False)
        self.assertEqual(backup._config_value("director_freq", "often"), "often")
        self.assertEqual(backup._config_value("lang", "pt_BR"), "pt-BR")
        self.assertEqual(backup._config_value("story_lang", "zh-CN"), "zh-Hans")
        self.assertIsNone(backup._config_value("director_freq", "bogus"))

    def test_v1_archive_without_library_or_config_is_readable(self):
        # a version-1 archive: no config.json, no characters/ members
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr(
                "manifest.json",
                json.dumps(
                    {
                        "format": "lorewick-backup",
                        "version": 1,
                        "profiles": [
                            {"id": "pold1234", "name": "BK-old", "mode": "story"}
                        ],
                        "counts": {},
                    }
                ),
            )
            z.writestr(
                "profiles.json",
                json.dumps(
                    {
                        "active": "",
                        "items": [
                            {"id": "pold1234", "name": "BK-old", "mode": "story"}
                        ],
                    }
                ),
            )
            z.writestr("connections.json", "[]")
            z.writestr("profiles/pold1234/history.json", "[]")
        data = buf.getvalue()
        parsed = backup.read_backup(data)
        self.assertEqual(parsed["cards"], [])
        self.assertEqual(parsed["bad_cards"], 0)
        self.assertIsNone(parsed["config"])
        before = {p["id"] for p in storage.list_profiles()}
        summary = backup.import_backup(data)
        self.track_new(before)
        self.assertEqual(summary["profiles"], 1)
        self.assertEqual(summary["characters"], 0)
        self.assertEqual(summary["config_restored"], 0)

    def test_corrupt_card_member_is_skipped_not_fatal(self):
        self._seed_one_profile()
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr(
                "manifest.json",
                json.dumps({"format": "lorewick-backup", "version": backup.VERSION}),
            )
            z.writestr(
                "profiles.json",
                json.dumps(
                    {
                        "active": "",
                        "items": [
                            {"id": "pdeadbeef", "name": "BK-битый", "mode": "story"}
                        ],
                    }
                ),
            )
            z.writestr("connections.json", "[]")
            z.writestr("characters/broken.json", "{not json")
        before = {p["id"] for p in storage.list_profiles()}
        summary = backup.import_backup(buf.getvalue())
        self.track_new(before)
        self.assertEqual(summary["characters"], 0)
        self.assertTrue(any("character card file" in s for s in summary["skipped"]))


class AutoBackupTests(unittest.TestCase):
    def setUp(self):
        shutil.rmtree(backup.auto_dir(), ignore_errors=True)
        self.addCleanup(shutil.rmtree, backup.auto_dir(), True)
        self.base = 1_800_000_000.0

    def test_first_backup_created_then_interval(self):
        r1 = backup.auto_backup(now=self.base)
        self.assertTrue(r1["created"])
        self.assertEqual(r1["count"], 1)
        self.assertTrue(backup._auto_files())
        self.assertTrue(backup._auto_files()[0][0].endswith(".zip"))
        r2 = backup.auto_backup(now=self.base + 3600)
        self.assertFalse(r2["created"])
        self.assertEqual(r2["count"], 1)
        r3 = backup.auto_backup(now=self.base + 25 * 3600)
        self.assertTrue(r3["created"])
        self.assertEqual(r3["count"], 2)

    def test_rotation_keeps_last_five(self):
        for i in range(7):
            backup.auto_backup(now=self.base + i * 25 * 3600)
        files = backup._auto_files()
        self.assertEqual(len(files), 5)
        ts = [t for _, t in files]
        self.assertEqual(ts, sorted(ts, reverse=True))

    def test_force_creates_within_day(self):
        backup.auto_backup(now=self.base)
        r = backup.auto_backup(now=self.base + 60, force=True)
        self.assertTrue(r["created"])
        self.assertEqual(len(backup._auto_files()), 2)

    def test_error_is_logged_not_raised(self):
        from unittest import mock

        with mock.patch.object(
            backup, "build_backup", side_effect=RuntimeError("boom")
        ):
            r = backup.auto_backup(now=self.base)
        self.assertFalse(r["created"])
        ops = [e["op"] for e in storage.load_journal(limit=50)]
        self.assertIn("auto_backup_error", ops)

    def test_build_backup_does_not_include_auto_backups(self):
        backup.auto_backup(now=self.base)
        data, _ = backup.build_backup()
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            names = z.namelist()
        self.assertFalse(any(n.startswith("backups/") for n in names))
        self.assertFalse(any("lorewick-auto-" in n for n in names))

    def test_state_exposes_autobackup_info(self):
        backup.auto_backup(now=self.base)
        r = api.handle("GET", "/api/state", None)
        self.assertIn("autobackup", r)
        self.assertEqual(r["autobackup"]["count"], 1)
        self.assertGreater(r["autobackup"]["latest"], 0)

    def test_cli_backup_export_skips_autobackup(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        out = os.path.join(tmp, "manual.zip")
        env = os.environ.copy()
        env["LOREWICK_DATA_DIR"] = tmp
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        res = subprocess.run(
            [sys.executable, os.path.join(root, "run.py"), "--backup-export", out],
            cwd=root,
            env=env,
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertTrue(os.path.isfile(out))
        backups = os.path.join(tmp, "backups")
        self.assertFalse(os.path.isdir(backups) and os.listdir(backups))


class MaliciousArchiveTests(_BackupTestBase):
    """INF-9: crafted hostile archives — zip-slip names and zip-bomb shapes.

    Nothing is ever extracted to disk by the importer (member names are dict
    keys only, ids are fresh), so zip-slip is structurally impossible; these
    tests pin that contract plus the anti-zip-bomb limits of read_backup.
    """

    ARCHIVE_PID = "parch0001"

    def _minimal_members(self):
        """A valid one-profile backup as a list of (name, content) pairs."""
        return [
            (
                "manifest.json",
                json.dumps({"format": "lorewick-backup", "version": backup.VERSION}),
            ),
            (
                "profiles.json",
                json.dumps(
                    {
                        "active": "",
                        "items": [
                            {"id": self.ARCHIVE_PID, "name": "BK-злой", "mode": "story"}
                        ],
                    }
                ),
            ),
            ("connections.json", "[]"),
            (
                f"profiles/{self.ARCHIVE_PID}/history.json",
                json.dumps([{"id": "m1", "role": "user", "content": "hi", "ts": 1.0}]),
            ),
        ]

    @staticmethod
    def _zip_bytes(members, compression=zipfile.ZIP_STORED):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", compression) as z:
            for name, content in members:
                z.writestr(name, content)
        return buf.getvalue()

    def test_zip_slip_names_are_ignored_and_nothing_escapes(self):
        evil_rel = "profiles/../../cm-zipslip-evil/history.json"
        evil_abs = "/etc/evil"
        members = self._minimal_members() + [
            (evil_rel, "[]"),
            (evil_abs, "pwned"),
            (f"profiles/{self.ARCHIVE_PID}/../../../cm-zipslip-evil.json", "[]"),
            (
                "characters/../../cm-zipslip-card.json",
                json.dumps(
                    {
                        "spec": "char_card_v2",
                        "spec_version": "1.0",
                        "data": {"name": "Evil"},
                    }
                ),
            ),
        ]
        data = self._zip_bytes(members)
        # sanity: the hostile names really survive into the archive verbatim
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            self.assertIn(evil_rel, z.namelist())
            self.assertIn(evil_abs, z.namelist())
        etc_existed = os.path.exists("/etc/evil")
        cards_before = {c["id"] for c in characters.list_cards()}
        # the anchored name regexes must not adopt traversal members as files
        parsed = backup.read_backup(data)
        self.assertEqual(set(parsed["files"]), {self.ARCHIVE_PID})
        self.assertEqual(parsed["cards"], [])
        before = {p["id"] for p in storage.list_profiles()}
        summary = backup.import_backup(data)
        self.track_new(before)
        self.assertEqual(summary["profiles"], 1)
        self.assertEqual(summary["messages"], 1)
        restored = [p for p in storage.list_profiles() if p["id"] not in before]
        self.assertEqual(len(restored), 1)
        self.assertTrue(
            os.path.isdir(os.path.join(storage.PROFILES_DIR, restored[0]["id"]))
        )
        # nothing was written outside the data dir, wherever a naive
        # extraction relative to data/ or profiles/ would have landed it
        parent = os.path.dirname(storage.DATA_DIR)
        for base in (storage.DATA_DIR, parent, storage.PROFILES_DIR):
            self.assertFalse(os.path.exists(os.path.join(base, "cm-zipslip-evil")))
            self.assertFalse(os.path.exists(os.path.join(base, "cm-zipslip-evil.json")))
        self.assertFalse(os.path.exists(os.path.join(parent, "cm-zipslip-card.json")))
        self.assertEqual(os.path.exists("/etc/evil"), etc_existed)
        self.assertEqual({c["id"] for c in characters.list_cards()}, cards_before)

    def test_too_many_members_rejected(self):
        # cheap flood: thousands of empty members, no payload at all
        members = [("manifest.json", json.dumps({"format": "lorewick-backup"}))]
        members += [(f"junk/{i}", "") for i in range(backup._MAX_MEMBERS + 1)]
        with self.assertRaisesRegex(backup.BackupError, "too many members"):
            backup.read_backup(self._zip_bytes(members))

    def test_member_count_exactly_at_limit_is_accepted(self):
        # off-by-one guard: the check is ">", so _MAX_MEMBERS itself passes
        members = self._minimal_members()
        members += [
            (f"junk/{i}", "") for i in range(backup._MAX_MEMBERS - len(members))
        ]
        parsed = backup.read_backup(self._zip_bytes(members))
        self.assertEqual(len(parsed["items"]), 1)

    @staticmethod
    def _inflate_declared_size(data, member_name, claimed):
        """Rewrite one member's uncompressed-size fields in the local header
        and the central directory; the payload stays tiny. This is exactly
        the zip-bomb lie: the pre-check trusts declared sizes, so it must
        reject before a single byte is decompressed."""
        blob = bytearray(data)
        patched = 0
        pos = 0
        while True:  # central directory records: size at +24, name at +46
            pos = blob.find(b"PK\x01\x02", pos)
            if pos < 0:
                break
            nlen, elen, clen = struct.unpack_from("<HHH", blob, pos + 28)
            name = bytes(blob[pos + 46 : pos + 46 + nlen]).decode("utf-8")
            if name == member_name:
                struct.pack_into("<I", blob, pos + 24, claimed)
                patched += 1
            pos += 46 + nlen + elen + clen
        pos = 0
        while True:  # local file headers: size at +22, name at +30
            pos = blob.find(b"PK\x03\x04", pos)
            if pos < 0:
                break
            nlen, elen = struct.unpack_from("<HH", blob, pos + 26)
            name = bytes(blob[pos + 30 : pos + 30 + nlen]).decode("utf-8")
            if name == member_name:
                struct.pack_into("<I", blob, pos + 22, claimed)
            pos += 30 + nlen + elen
        if patched != 1:
            raise AssertionError(f"member {member_name!r} not found exactly once")
        return bytes(blob)

    def test_inflated_declared_size_rejected_before_decompression(self):
        # the manifest carries no per-member sizes — the declared sizes live
        # in the ZIP directory. A member claiming >512 MiB while holding a
        # few valid bytes must be rejected up front (nothing is decompressed,
        # nothing is imported).
        data = self._zip_bytes(self._minimal_members())
        data = self._inflate_declared_size(
            data,
            f"profiles/{self.ARCHIVE_PID}/history.json",
            backup._MAX_TOTAL_UNCOMPRESSED + 1,
        )
        with self.assertRaisesRegex(backup.BackupError, "unreasonable size"):
            backup.read_backup(data)
        before = {p["id"] for p in storage.list_profiles()}
        with self.assertRaisesRegex(backup.BackupError, "unreasonable size"):
            backup.import_backup(data)
        self.assertEqual({p["id"] for p in storage.list_profiles()}, before)

    def test_real_oversized_member_is_rejected(self):
        # 64 MiB + 1 of zeros deflate to ~70 KB: the archive stays tiny while
        # the decompressed member really crosses _MAX_MEMBER_UNCOMPRESSED.
        # A JSON profile member hits the fatal path (BackupError propagates).
        big = b"\x00" * (backup._MAX_MEMBER_UNCOMPRESSED + 1)
        members = [
            m
            for m in self._minimal_members()
            if m[0] != f"profiles/{self.ARCHIVE_PID}/history.json"
        ]
        members.append((f"profiles/{self.ARCHIVE_PID}/history.json", big))
        data = self._zip_bytes(members, zipfile.ZIP_DEFLATED)
        self.assertLess(len(data), 1024 * 1024)  # a real zip-bomb shape
        with self.assertRaisesRegex(backup.BackupError, "too large"):
            backup.import_backup(data)

    def test_oversized_binary_member_is_skipped_not_fatal(self):
        # same _read_member cap, but binary members (avatars) are reported
        # and skipped instead of killing the import. The cap is scaled down
        # here to keep the test instant — the real 64 MiB constant is
        # exercised by test_real_oversized_member_is_rejected.
        from unittest import mock

        members = self._minimal_members() + [
            ("characters/cbroken1.png", b"\x00" * 4096)
        ]
        data = self._zip_bytes(members, zipfile.ZIP_DEFLATED)
        with mock.patch.object(backup, "_MAX_MEMBER_UNCOMPRESSED", 1024):
            parsed = backup.read_backup(data)
            self.assertEqual(parsed["bad_avatars"], 1)
            before = {p["id"] for p in storage.list_profiles()}
            summary = backup.import_backup(data)
        self.track_new(before)
        self.assertEqual(summary["profiles"], 1)
        self.assertTrue(any("avatar" in s for s in summary["skipped"]))

    def test_total_uncompressed_cap_logic(self):
        # the real cap is 512 MiB — half a gigabyte of zeros would balloon
        # memory and slow the suite. The sum check is size-agnostic, so scale
        # the constant and drive the same code path with a few kilobytes;
        # the declared-size pre-check at the real scale is pinned by
        # test_inflated_declared_size_rejected_before_decompression.
        from unittest import mock

        data = self._zip_bytes(self._minimal_members())
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            total = sum(i.file_size for i in z.infolist())
        with mock.patch.object(backup, "_MAX_TOTAL_UNCOMPRESSED", total):
            parsed = backup.read_backup(data)  # exactly at the cap: allowed
        self.assertEqual(len(parsed["items"]), 1)
        with mock.patch.object(backup, "_MAX_TOTAL_UNCOMPRESSED", total - 1):
            with self.assertRaisesRegex(backup.BackupError, "unreasonable size"):
                backup.read_backup(data)

    def test_limit_constants_are_sane(self):
        self.assertEqual(backup._MAX_MEMBERS, 5000)
        self.assertEqual(backup._MAX_MEMBER_UNCOMPRESSED, 64 * 1024 * 1024)
        self.assertEqual(backup._MAX_TOTAL_UNCOMPRESSED, 512 * 1024 * 1024)
        self.assertEqual(backup._MAX_PROFILES, 1000)
        self.assertLess(backup._MAX_MEMBER_UNCOMPRESSED, backup._MAX_TOTAL_UNCOMPRESSED)

    def test_too_many_profiles_rejected(self):
        items = [
            {"id": f"p{i:05d}", "name": f"BK-{i}", "mode": "story"}
            for i in range(backup._MAX_PROFILES + 1)
        ]
        members = [
            (
                "manifest.json",
                json.dumps({"format": "lorewick-backup", "version": backup.VERSION}),
            ),
            ("profiles.json", json.dumps({"active": "", "items": items})),
            ("connections.json", "[]"),
        ]
        with self.assertRaisesRegex(backup.BackupError, "too many profiles"):
            backup.read_backup(self._zip_bytes(members))


if __name__ == "__main__":
    unittest.main()
