"""Storage layer: profiles, ids, atomic writes, backup recovery, history."""

import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from server import storage


class ProfileTests(unittest.TestCase):
    def test_bootstrap_gives_one_active_profile(self):
        profiles = storage.list_profiles()
        self.assertGreaterEqual(len(profiles), 1)
        active = storage.active_profile_id()
        self.assertIn(active, [p["id"] for p in profiles])
        self.assertTrue(re.match(r"^p[0-9a-f]{8}$", active))

    def test_create_rename_delete(self):
        pid = storage.create_profile("T-тест-1")
        self.assertTrue(re.match(r"^p[0-9a-f]{8}$", pid))
        self.assertEqual(storage.active_profile_id(), pid)  # create activates
        storage.activate_profile(pid)

        storage.rename_profile(pid, "T-тест-1b")
        self.assertEqual(storage.profile_name(pid), "T-тест-1b")

        pid2 = storage.create_profile("T-тест-2")
        storage.activate_profile(pid)
        new_active = storage.delete_profile(pid2)
        self.assertEqual(new_active, pid)  # deleting a non-active keeps active

        # deleting the active one activates a remaining profile
        storage.delete_profile(pid)
        remaining = storage.list_profiles()
        self.assertGreaterEqual(len(remaining), 1)
        self.assertIn(storage.active_profile_id(), [p["id"] for p in remaining])

    def test_last_profile_deletion_replaces(self):
        # the app always keeps at least one story
        for p in list(storage.list_profiles()):
            storage.delete_profile(p["id"])
        after = storage.list_profiles()
        self.assertEqual(
            len(after), 1
        )  # the deleted last one is replaced by a fresh story
        self.assertIn(storage.active_profile_id(), [p["id"] for p in after])

    def test_invalid_profile_ids_rejected(self):
        for bad in ("../etc", "pXXXXXXXX", "", "p12345678/../../x", None):
            self.assertIsNone(storage.rename_profile(bad, "x"))
            with self.assertRaises(ValueError):
                storage.delete_profile(bad)
            with self.assertRaises(ValueError):
                storage.read_profile_file(bad, "history")
        # nothing escaped the profiles directory
        self.assertFalse(os.path.exists(os.path.join(storage.DATA_DIR, "..", "etc")))


class ModeTests(unittest.TestCase):
    """Chat modes: every profile is created in exactly one mode."""

    def test_create_with_mode(self):
        pid_s = storage.create_profile("T-mode-story", "story")
        self.assertEqual(storage.profile_mode(pid_s), "story")
        pid_r = storage.create_profile("T-mode-roleplay", "roleplay")
        self.assertEqual(storage.profile_mode(pid_r), "roleplay")
        # create activates — the active profile follows the mode
        self.assertEqual(storage.active_mode(), "roleplay")
        storage.activate_profile(pid_s)
        self.assertEqual(storage.active_mode(), "story")
        storage.delete_profile(pid_r)
        storage.delete_profile(pid_s)

    def test_create_defaults_to_story(self):
        pid = storage.create_profile("T-mode-default")
        self.assertEqual(storage.profile_mode(pid), "story")
        storage.delete_profile(pid)

    def test_invalid_mode_rejected(self):
        for bad in ("bogus", "", None, "STORY!", 42):
            with self.assertRaises(ValueError):
                storage.create_profile("T-mode-bad", bad)

    def test_mode_case_and_space_tolerant(self):
        pid = storage.create_profile("T-mode-case", " Roleplay ")
        self.assertEqual(storage.profile_mode(pid), "roleplay")
        storage.delete_profile(pid)

    def test_normalize_mode(self):
        self.assertEqual(storage.normalize_mode("story"), "story")
        self.assertEqual(storage.normalize_mode("ROLEPLAY"), "roleplay")
        for bad in ("bogus", "", None, 42, True):
            self.assertIsNone(storage.normalize_mode(bad))

    def test_backfill_legacy_profile(self):
        # a registry entry written before modes existed must read back as
        # "story" — _bootstrap() backfills the field on the next boot
        pid = storage.create_profile("T-mode-legacy")
        data = storage._registry.get()
        for p in data["items"]:
            if p["id"] == pid:
                p.pop("mode", None)
        storage._registry.set(data)
        storage._bootstrap()
        self.assertEqual(storage.profile_mode(pid), "story")
        storage.delete_profile(pid)

    def test_bootstrap_removes_legacy_persona_field_and_file(self):
        pid = storage.create_profile("T-persona-legacy")
        data = storage._registry.get()
        for p in data["items"]:
            if p["id"] == pid:
                p["persona_name"] = "Old User"
        storage._registry.set(data)
        d = os.path.join(storage.PROFILES_DIR, pid)
        os.makedirs(d, exist_ok=True)
        legacy_file = os.path.join(d, "persona.png")
        with open(legacy_file, "wb") as f:
            f.write(b"\x89PNG\r\n\x1a\nlegacy")
        storage._bootstrap()
        self.assertNotIn("persona_name", storage.get_profile(pid))
        self.assertFalse(os.path.exists(legacy_file))
        storage.delete_profile(pid)


class JsonStoreTests(unittest.TestCase):
    def setUp(self):
        self.dir = os.path.join(storage.DATA_DIR, "jstest")
        os.makedirs(self.dir, exist_ok=True)

    def test_set_get_update(self):
        s = storage.JsonStore("t1", {"a": 0}, self.dir)
        self.assertEqual(s.get(), {"a": 0})
        s.set({"a": 1, "b": [2]})
        self.assertEqual(s.get(), {"a": 1, "b": [2]})
        s.update(lambda d: d.update(a=5))
        self.assertEqual(s.get()["a"], 5)
        # get() returns a deep copy — mutating it does not affect the store
        g = s.get()
        g["a"] = 999
        self.assertEqual(s.get()["a"], 5)

    def test_backup_recovery_on_corruption(self):
        s = storage.JsonStore("t2", {}, self.dir)
        s.set({"v": 1})
        s.set({"v": 2})  # this write refreshes the .bak with {"v": 1}
        main = os.path.join(self.dir, "t2.json")
        with open(main, "w", encoding="utf-8") as f:
            f.write("{corrupted!!")
        s2 = storage.JsonStore("t2", {}, self.dir)
        self.assertEqual(s2.get(), {"v": 1})  # recovered from .bak

    def test_atomic_write_leaves_no_tmp(self):
        s = storage.JsonStore("t3", [], self.dir)
        s.set([1, 2, 3])
        self.assertTrue(os.path.isfile(os.path.join(self.dir, "t3.json")))
        self.assertFalse(os.path.exists(os.path.join(self.dir, "t3.json.tmp")))

    def test_failed_write_keeps_memory_and_disk_in_sync(self):
        # P1-07: a failed write (disk full, read-only dir…) must not leave
        # memory holding a "saved" state the file never got
        s = storage.JsonStore("t4", {"v": 1}, self.dir)
        s.set({"v": 2})
        main = os.path.join(self.dir, "t4.json")
        with open(main, encoding="utf-8") as f:
            disk_before = f.read()

        with mock.patch(
            "os.replace", side_effect=OSError(28, "No space left on device")
        ):
            with self.assertRaises(OSError):
                s.set({"v": 3})
            with self.assertRaises(OSError):
                s.update(lambda d: d.update(v=4))

        self.assertEqual(s.get(), {"v": 2})  # memory unchanged
        with open(main, encoding="utf-8") as f:  # file unchanged
            self.assertEqual(f.read(), disk_before)
        self.assertFalse(os.path.exists(main + ".tmp"))  # no half-written tmp
        # and a later healthy write works as usual
        s.set({"v": 5})
        self.assertEqual(s.get(), {"v": 5})

    def test_bak_replace_failure_keeps_main_write_and_old_backup(self):
        # BE-14: .bak is best effort — a failure while rotating it must not
        # break the main write, damage the previous good backup, or leave
        # a half-written backup tmp behind.
        s = storage.JsonStore("t6", {}, self.dir)
        s.set({"v": 1})
        s.set({"v": 2})  # .bak now holds {"v": 1}
        with open(s.bak_path, encoding="utf-8") as f:
            bak_before = f.read()

        real_replace = os.replace

        def fail_bak_replace(src, dst):
            if dst == s.bak_path:
                raise OSError(28, "No space left on device")
            return real_replace(src, dst)

        with mock.patch("os.replace", side_effect=fail_bak_replace):
            s.set({"v": 3})  # the main write still succeeds

        self.assertEqual(s.get(), {"v": 3})
        with open(s.path, encoding="utf-8") as f:
            self.assertEqual(json.load(f), {"v": 3})
        with open(s.bak_path, encoding="utf-8") as f:
            self.assertEqual(f.read(), bak_before)  # old good .bak intact
        self.assertFalse(os.path.exists(s.bak_path + ".tmp"))
        self.assertFalse(os.path.exists(s.path + ".tmp"))
        # the intact old backup still rescues a corrupt main file
        with open(s.path, "w", encoding="utf-8") as f:
            f.write("{corrupted!!")
        self.assertEqual(storage.JsonStore("t6", {}, self.dir).get(), {"v": 1})

    def test_bak_tmp_open_failure_keeps_main_write(self):
        # BE-14: the same guarantee when the backup tmp cannot even be
        # created (read-only dir, permissions…) — the save must go through.
        s = storage.JsonStore("t7", {}, self.dir)
        s.set({"v": 1})
        s.set({"v": 2})  # .bak now holds {"v": 1}
        real_open = open

        def fail_bak_open(path, *args, **kwargs):
            if path == s.bak_path + ".tmp":
                raise OSError(13, "Permission denied")
            return real_open(path, *args, **kwargs)

        with mock.patch("builtins.open", side_effect=fail_bak_open):
            s.set({"v": 3})

        self.assertEqual(s.get(), {"v": 3})
        with open(s.path, encoding="utf-8") as f:
            self.assertEqual(json.load(f), {"v": 3})
        with open(s.bak_path, encoding="utf-8") as f:
            self.assertEqual(json.load(f), {"v": 1})
        self.assertFalse(os.path.exists(s.bak_path + ".tmp"))
        self.assertFalse(os.path.exists(s.path + ".tmp"))

    def test_corrupt_main_never_overwrites_good_bak(self):
        # BE-14: the validation before the refresh survives the atomic
        # rewrite — a corrupt main file must not replace a good .bak.
        s = storage.JsonStore("t8", {}, self.dir)
        s.set({"v": 1})
        s.set({"v": 2})  # .bak holds {"v": 1}
        with open(s.path, "w", encoding="utf-8") as f:
            f.write("{corrupted!!")
        s.set({"v": 3})  # refresh must skip the corrupt main file
        with open(s.bak_path, encoding="utf-8") as f:
            self.assertEqual(json.load(f), {"v": 1})
        # and recovery from that .bak still works
        with open(s.path, "w", encoding="utf-8") as f:
            f.write("{corrupted!!")
        self.assertEqual(storage.JsonStore("t8", {}, self.dir).get(), {"v": 1})

    def test_update_failure_inside_fn_leaves_store_untouched(self):
        # P1-07: update() works on a copy — an exception inside fn must not
        # half-mutate the live data
        s = storage.JsonStore("t5", {"a": 1, "b": [2]}, self.dir)

        def bad_fn(d):
            d["a"] = 99
            raise ValueError("boom")

        with self.assertRaises(ValueError):
            s.update(bad_fn)
        self.assertEqual(s.get(), {"a": 1, "b": [2]})


class HistoryTests(unittest.TestCase):
    def setUp(self):
        storage.history_store.set([])
        self._limit = storage.config_store.get().get("max_history_msgs")

    def tearDown(self):
        storage.config_store.update(lambda d: d.update(max_history_msgs=self._limit))
        storage.history_store.set([])

    def test_append_assigns_id_and_ts(self):
        m1 = storage.append_message("user", "привет")
        m2 = storage.append_message("assistant", "hi")
        self.assertTrue(m1["id"] and m2["id"])
        self.assertNotEqual(m1["id"], m2["id"])
        self.assertGreater(m2["ts"], 0)
        hist = storage.history_store.get()
        self.assertEqual(len(hist), 2)
        self.assertEqual(hist[0]["role"], "user")

    def test_find_message_index(self):
        m = storage.append_message("user", "x")
        hist = storage.history_store.get()
        self.assertEqual(storage.find_message_index(hist, m["id"]), 0)
        self.assertEqual(storage.find_message_index(hist, 0), 0)
        with self.assertRaises(ValueError):
            storage.find_message_index(hist, "nope")
        with self.assertRaises(ValueError):
            storage.find_message_index(hist, 42)
        with self.assertRaises(ValueError):
            storage.find_message_index(hist, None)

    def test_full_history_is_kept_regardless_of_max_history(self):
        storage.config_store.update(lambda d: d.update(max_history_msgs=4))
        for i in range(10):
            m = storage.append_message("user", f"msg{i}")
            self.assertNotIn("trimmed", m)
        hist = storage.history_store.get()
        self.assertEqual(len(hist), 10)
        self.assertEqual([m["content"] for m in hist], [f"msg{i}" for i in range(10)])
        # the stored JSON stays clean — no "trimmed" key in any record
        import json

        with open(storage.history_store.path, encoding="utf-8") as f:
            for rec in json.load(f):
                self.assertNotIn("trimmed", rec)

    def test_profile_switch_isolates_history(self):
        pid_a = storage.active_profile_id()
        storage.append_message("user", "in-A")
        pid_b = storage.create_profile("T-isolation")
        storage.activate_profile(
            pid_b
        )  # create activates the registry, switch rebinds stores
        self.assertEqual(storage.history_store.get(), [])
        storage.activate_profile(pid_a)
        self.assertEqual(len(storage.history_store.get()), 1)


class JournalTests(unittest.TestCase):
    def test_journal_appends_and_loads(self):
        storage.log_operation("test_op", "detail-123")
        entries = storage.load_journal(limit=50)
        self.assertTrue(entries)
        self.assertIn("test_op", [e["op"] for e in entries])
        last = [e for e in entries if e["op"] == "test_op"][-1]
        self.assertEqual(last["detail"], "detail-123")

    def test_rotation_at_the_limit(self):
        # P2-06: a small limit via the constructor — old records are dropped
        # (that is the point), the newest survive exactly once
        import json
        import tempfile

        with tempfile.TemporaryDirectory() as td:
            j = storage.Journal(
                path=os.path.join(td, "journal.jsonl"), max_bytes=300, keep=3
            )
            for i in range(30):
                j.log("op-%02d" % i, "x" * 60)
            ops = []
            for name in os.listdir(td):
                with open(os.path.join(td, name), encoding="utf-8") as f:
                    ops.extend(json.loads(line)["op"] for line in f if line.strip())
            self.assertEqual(len(ops), len(set(ops)))  # no record twice
            # listdir order is arbitrary — check membership, not sequence
            self.assertEqual(max(ops), "op-29")  # the newest is always kept
            self.assertLess(len(ops), 30)  # old ones were dropped
            # no more than `keep` archives, and the live file stays small
            archives = [n for n in os.listdir(td) if n != "journal.jsonl"]
            self.assertEqual(len(archives), 3)
            self.assertLessEqual(
                os.path.getsize(os.path.join(td, "journal.jsonl")), 300
            )

    def test_rotation_keeps_the_newest(self):
        import tempfile

        with tempfile.TemporaryDirectory() as td:
            j = storage.Journal(
                path=os.path.join(td, "journal.jsonl"), max_bytes=200, keep=2
            )
            for i in range(10):
                j.log("old" if i < 8 else "new", "y" * 40)
            with open(j.path + ".1", encoding="utf-8") as f:
                self.assertNotIn("new", f.read())  # oldest archives drop first
            with open(j.path, encoding="utf-8") as f:
                self.assertIn("new", f.read())

    def test_zero_limit_disables_rotation(self):
        import tempfile

        with tempfile.TemporaryDirectory() as td:
            j = storage.Journal(
                path=os.path.join(td, "journal.jsonl"), max_bytes=0, keep=3
            )
            for _i in range(50):
                j.log("forever", "z" * 60)
            self.assertEqual(
                [n for n in os.listdir(td) if n != "journal.jsonl"], []
            )  # one ever-growing file, no archives


class StoryLangTests(unittest.TestCase):
    """story_lang(): the story language resolves to an explicit override when
    set, otherwise it follows the interface "lang"."""

    def test_follows_interface_when_unset(self):
        self.assertEqual(storage.story_lang({"lang": "en"}), "en")
        self.assertEqual(storage.story_lang({"lang": "ru"}), "ru")
        self.assertEqual(storage.story_lang({"lang": "en", "story_lang": ""}), "en")
        self.assertEqual(storage.story_lang({"lang": "ru", "story_lang": ""}), "ru")

    def test_explicit_override_wins(self):
        self.assertEqual(storage.story_lang({"lang": "en", "story_lang": "ru"}), "ru")
        self.assertEqual(storage.story_lang({"lang": "ru", "story_lang": "en"}), "en")

    def test_invalid_values_fall_back_to_interface(self):
        self.assertEqual(storage.story_lang({"lang": "ru", "story_lang": "xx"}), "ru")
        self.assertEqual(storage.story_lang({"lang": "en", "story_lang": None}), "en")

    def test_case_and_space_tolerated(self):
        self.assertEqual(storage.story_lang({"lang": "en", "story_lang": "RU"}), "ru")
        self.assertEqual(storage.story_lang({"lang": "en", "story_lang": " ru "}), "ru")


class DataLockTests(unittest.TestCase):
    """P1-09: a second instance on the same data/ must be refused."""

    def test_lock_is_exclusive_and_lives_in_the_data_dir(self):
        # one test on purpose: the lock is held for the whole process, so a
        # second test method could never acquire it "successfully" again
        self.assertTrue(storage.acquire_data_lock())
        self.assertTrue(os.path.isfile(os.path.join(storage.DATA_DIR, ".lock")))
        # two open file descriptions on the same file collide even within
        # one process — exactly how a second server instance would fail
        with self.assertRaises(RuntimeError) as cm:
            storage.acquire_data_lock()
        self.assertIn("already running", str(cm.exception))

    def test_lock_second_process_is_refused_before_any_write(self):
        # P1-09 follow-up: the lock is taken at storage import, BEFORE
        # _bootstrap() can write profiles.json/journal. A second process on
        # the same data dir must fail the lock and leave every file untouched.
        try:
            storage.acquire_data_lock()  # held by the other test in the class
        except RuntimeError:
            pass

        def snapshot():
            files = {}
            for dirpath, _dirs, names in os.walk(storage.DATA_DIR):
                for name in names:
                    if name == ".lock":
                        continue
                    path = os.path.join(dirpath, name)
                    with open(path, "rb") as f:
                        files[path] = f.read()
            return files

        before = snapshot()
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        env = dict(os.environ)
        env["LOREWICK_DATA_DIR"] = storage.DATA_DIR
        with tempfile.TemporaryDirectory() as td:
            backup_path = os.path.join(td, "never-written.zip")
            code = (
                "import sys; from server.main import main; "
                f"sys.exit(main(['--backup-export', {backup_path!r}]))"
            )
            proc = subprocess.run(
                [sys.executable, "-c", code],
                cwd=root,
                env=env,
                capture_output=True,
                text=True,
                timeout=30,
            )
            self.assertEqual(proc.returncode, 1, proc.stderr)
            self.assertIn("already running", proc.stderr)
            self.assertFalse(os.path.exists(backup_path))
        self.assertEqual(snapshot(), before)


class DataDirGuardTests(unittest.TestCase):
    """A plain `python -m unittest discover` must never touch the live data."""

    def test_unittest_without_isolated_dir_is_refused(self):
        env = {k: v for k, v in os.environ.items() if k != "LOREWICK_DATA_DIR"}
        with mock.patch.dict(os.environ, env, clear=True):
            with self.assertRaises(RuntimeError):
                storage._refuse_real_data_under_unittest()

    def test_isolated_dir_is_allowed(self):
        with mock.patch.dict(
            os.environ,
            {"LOREWICK_DATA_DIR": "/tmp/cm3-isolated-test-data"},
            clear=True,
        ):
            storage._refuse_real_data_under_unittest()  # must not raise


class IdCollisionTests(unittest.TestCase):
    """BE-15: a uuid collision must regenerate the id, never overwrite."""

    def test_profile_id_collision_regenerates(self):
        first = storage.create_profile("Collision A")
        self.addCleanup(storage.delete_profile, first)

        class Taken:
            hex = first[1:] + "0" * 24

        class Fresh:
            hex = "f" * 32

        with mock.patch.object(storage.uuid, "uuid4", side_effect=[Taken(), Fresh()]):
            second = storage.create_profile("Collision B")
        self.addCleanup(storage.delete_profile, second)
        self.assertNotEqual(first, second)
        self.assertEqual(storage.profile_name(first), "Collision A")
        self.assertEqual(storage.profile_name(second), "Collision B")


if __name__ == "__main__":
    unittest.main()
