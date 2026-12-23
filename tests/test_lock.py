"""Interface lock + settings reset.

Covers the PBKDF2 password store (server/lock.py), the /api/lock/* routes,
the 423 gate that closes every other endpoint while the interface is locked,
and the settings-reset route (defaults restored, infrastructure keys and
stories untouched). Everything runs against the isolated test data dir; the
password file is removed after every test so no other module inherits a
locked server.
"""

import hashlib
import json
import os
import sys
import time
import unittest
from unittest import mock

from server import api, lock, storage
from server.errors import ApiError


class LockStoreTests(unittest.TestCase):
    def setUp(self):
        lock.clear()
        self.addCleanup(lock.clear)

    def test_starts_unlocked_without_password(self):
        self.assertFalse(lock.configured())
        self.assertFalse(lock.is_locked())

    def test_set_verify_lock_unlock_clear(self):
        lock.set_password("s3cr3t-x")
        self.assertTrue(lock.configured())
        self.assertFalse(lock.is_locked())  # setting a password never locks
        self.assertTrue(lock.verify("s3cr3t-x"))
        self.assertFalse(lock.verify("wrong"))
        lock.lock()
        self.assertTrue(lock.is_locked())
        self.assertFalse(lock.unlock("wrong"))
        self.assertTrue(lock.is_locked())  # a wrong password keeps it shut
        self.assertTrue(lock.unlock("s3cr3t-x"))
        self.assertFalse(lock.is_locked())
        lock.clear()
        self.assertFalse(lock.configured())
        self.assertFalse(lock.verify("s3cr3t-x"))

    def test_short_password_rejected(self):
        with self.assertRaises(ValueError):
            lock.set_password("abc")
        with self.assertRaises(ValueError):
            lock.set_password("1234567")  # 7 chars: the P1-11 minimum is 8

    def test_replace_password(self):
        lock.set_password("firstpw1")
        lock.set_password("secondpw2")
        self.assertFalse(lock.verify("firstpw1"))
        self.assertTrue(lock.verify("secondpw2"))

    def test_password_file_is_not_plaintext(self):
        lock.set_password("s3cr3t-x")
        with open(lock._path(), encoding="utf-8") as f:
            raw = f.read()
        self.assertNotIn("s3cr3t-x", raw)
        self.assertIn("pbkdf2", raw)

    @unittest.skipIf(sys.platform.startswith("win"), "POSIX permissions")
    def test_password_file_is_owner_only(self):
        # BE-14: the PBKDF2 hash is a secret — lock.json must be 0600, and
        # rotating the password must keep the permissions
        lock.set_password("s3cr3t-x")
        self.assertEqual(os.stat(lock._path()).st_mode & 0o777, 0o600)
        lock.set_password("another-pw9")
        self.assertEqual(os.stat(lock._path()).st_mode & 0o777, 0o600)

    def test_password_write_fsyncs_before_replace(self):
        # BE-14: tmp -> fsync -> os.replace, and the tmp is already 0600
        # when it is renamed into place (no world-readable window)
        events = []
        real_fsync, real_replace = os.fsync, os.replace

        def traced_fsync(fd):
            events.append("fsync")
            return real_fsync(fd)

        def traced_replace(src, dst):
            events.append("replace")
            self.assertEqual(events, ["fsync", "replace"])  # fsync first
            if not sys.platform.startswith("win"):
                self.assertEqual(os.stat(src).st_mode & 0o777, 0o600)
            return real_replace(src, dst)

        with (
            mock.patch("os.fsync", side_effect=traced_fsync),
            mock.patch("os.replace", side_effect=traced_replace),
        ):
            lock.set_password("s3cr3t-x")
        self.assertEqual(events, ["fsync", "replace"])
        self.assertTrue(lock.verify("s3cr3t-x"))
        self.assertFalse(os.path.exists(lock._path() + ".tmp"))

    def test_failed_replace_keeps_previous_password_file(self):
        # BE-14: a failed rename must leave the previous lock.json intact
        # and clean up the tmp (no half-written secret left behind)
        lock.set_password("firstpw1")
        with open(lock._path(), encoding="utf-8") as f:
            before = f.read()
        with mock.patch("os.replace", side_effect=OSError(28, "No space left")):
            with self.assertRaises(OSError):
                lock.set_password("secondpw2")
        with open(lock._path(), encoding="utf-8") as f:
            self.assertEqual(f.read(), before)
        self.assertFalse(os.path.exists(lock._path() + ".tmp"))


class LockGateTests(unittest.TestCase):
    def setUp(self):
        storage.config_store.update(
            lambda d: d.update(mock=True, lang="en", api_url="http://127.0.0.1:1/v1")
        )
        lock.clear()
        self.addCleanup(lock.clear)

    def test_locked_closes_everything_else(self):
        api.handle("POST", "/api/lock/set", {"password": "abcd1234"})
        api.handle("POST", "/api/lock/lock", {})
        self.assertTrue(lock.is_locked())
        # the lock screen's own endpoints still answer
        st = api.handle("GET", "/api/lock/status", {})
        self.assertTrue(st["configured"] and st["locked"])
        with self.assertRaises(ApiError) as cm:
            api.handle("GET", "/api/state", {})
        self.assertEqual(cm.exception.code, 423)
        self.assertEqual(cm.exception.key, "err.locked")
        with self.assertRaises(ApiError) as cm:
            api.handle("POST", "/api/config", {"lang": "ru"})
        self.assertEqual(cm.exception.code, 423)
        # a wrong password stays wrong, the right one opens
        with self.assertRaises(ApiError) as cm:
            api.handle("POST", "/api/lock/unlock", {"password": "nope"})
        self.assertEqual(cm.exception.code, 401)
        api.handle("POST", "/api/lock/unlock", {"password": "abcd1234"})
        self.assertFalse(lock.is_locked())
        api.handle("GET", "/api/state", {})  # open again

    def test_state_carries_lock_flag(self):
        st = api.handle("GET", "/api/state", {})
        self.assertEqual(st["lock"], {"configured": False, "locked": False})

    def test_lock_without_password_refused(self):
        with self.assertRaises(ApiError) as cm:
            api.handle("POST", "/api/lock/lock", {})
        self.assertEqual(cm.exception.key, "err.lock_none")

    def test_set_short_refused(self):
        with self.assertRaises(ApiError) as cm:
            api.handle("POST", "/api/lock/set", {"password": "ab"})
        self.assertEqual(cm.exception.key, "err.lock_short")

    def _stream_events(self, body):
        events = []
        handled = api.handle_stream(
            "POST",
            "/api/generate/stream",
            body,
            lambda name, data: events.append((name, data)),
        )
        self.assertTrue(handled)
        return events

    def test_locked_closes_sse_stream(self):
        # Regression (BE-2): handle_stream is dispatched straight from
        # main.do_POST and bypasses _route's 423 gate — the lock must be
        # enforced there too, or one streaming request bypasses the privacy
        # screen (generates, reads and mutates history while locked).
        api.handle("POST", "/api/lock/set", {"password": "abcd1234"})
        api.handle("POST", "/api/lock/lock", {})
        before = storage.history_store.get()
        events = self._stream_events({"op": "chat", "message": "hi"})
        self.assertEqual(len(events), 1)
        name, data = events[0]
        self.assertEqual(name, "error")
        self.assertEqual(data.get("error_key"), "err.locked")
        # nothing was generated or written
        self.assertEqual(storage.history_store.get(), before)
        # every streaming op is closed, not just chat
        for op in ("regenerate", "continue", "scene_next"):
            events = self._stream_events({"op": op})
            self.assertEqual([n for n, _ in events], ["error"])
            self.assertEqual(events[0][1].get("error_key"), "err.locked")
        # unlocking opens the stream again (mock model answers offline)
        api.handle("POST", "/api/lock/unlock", {"password": "abcd1234"})
        events = self._stream_events({"op": "chat", "message": "hi"})
        self.assertIn("done", [n for n, _ in events])


class LockRateLimitTests(unittest.TestCase):
    """P1-11: the failed-unlock ladder — cooldowns, reset on success and
    legacy short passwords that must keep working. The clock is injected,
    so no test sleeps for real seconds."""

    class FakeClock:
        def __init__(self):
            self.t = 1000.0

        def __call__(self):
            return self.t

        def advance(self, s):
            self.t += s

    def setUp(self):
        lock.clear()
        self.addCleanup(lock.clear)
        self.clock = self.FakeClock()
        lock._now = self.clock
        self.addCleanup(setattr, lock, "_now", time.monotonic)

    def _unlock(self, password):
        return api.handle("POST", "/api/lock/unlock", {"password": password})

    def test_legacy_short_password_still_unlocks(self):
        # a lock.json written by an older version: 6-char password, 200k
        # iterations — the new rules must not lock anyone out
        pw = "old123"
        salt = os.urandom(16)
        d = {
            "algo": "pbkdf2-hmac-sha256",
            "iterations": 200_000,
            "salt": salt.hex(),
            "hash": hashlib.pbkdf2_hmac(
                "sha256", pw.encode("utf-8"), salt, 200_000, 32
            ).hex(),
        }
        with open(lock._path(), "w", encoding="utf-8") as f:
            json.dump(d, f)
        lock._read()
        self.assertTrue(lock.configured())
        self.assertTrue(lock.is_locked())
        self.assertTrue(lock.unlock(pw))

    def test_five_failures_then_cooldown(self):
        lock.set_password("longpw123")
        for _ in range(5):
            with self.assertRaises(ApiError) as cm:
                self._unlock("bad")
            self.assertEqual(cm.exception.code, 401)
        # the 6th attempt inside the 5 s window: rate limited (429), and the
        # password is not even derived
        with self.assertRaises(ApiError) as cm:
            self._unlock("bad")
        self.assertEqual(cm.exception.code, 429)
        self.assertEqual(cm.exception.key, "err.lock_rate_limited")
        # waiting lifts the cooldown — never a permanent lockout
        self.clock.advance(6)
        with self.assertRaises(ApiError) as cm:
            self._unlock("bad")
        self.assertEqual(cm.exception.code, 401)  # tried again, still wrong

    def test_ten_failures_get_the_longer_cooldown(self):
        lock.set_password("longpw123")
        for _ in range(10):
            self.clock.advance(6)  # let every attempt through the 5 s gate
            with self.assertRaises(ApiError) as cm:
                self._unlock("bad")
            self.assertEqual(cm.exception.code, 401)
        with self.assertRaises(ApiError) as cm:  # 30 s window now applies
            self._unlock("bad")
        self.assertEqual(cm.exception.code, 429)
        self.clock.advance(29)
        with self.assertRaises(ApiError) as cm:
            self._unlock("bad")
        self.assertEqual(cm.exception.code, 429)
        self.clock.advance(2)
        with self.assertRaises(ApiError) as cm:
            self._unlock("bad")
        self.assertEqual(cm.exception.code, 401)

    def test_success_resets_the_ladder(self):
        lock.set_password("longpw123")
        for _ in range(4):
            with self.assertRaises(ApiError):
                self._unlock("bad")
        self._unlock("longpw123")  # a success clears the counter
        self.assertEqual(lock._attempts, 0)
        for _ in range(4):  # the ladder starts over: 401, not 429
            with self.assertRaises(ApiError) as cm:
                self._unlock("bad")
            self.assertEqual(cm.exception.code, 401)


class SettingsResetTests(unittest.TestCase):
    def setUp(self):
        self._saved = dict(storage.config_store.get())
        storage.config_store.update(
            lambda d: d.update(mock=True, lang="en", api_url="http://127.0.0.1:1/v1")
        )
        self.addCleanup(lock.clear)
        self.addCleanup(lambda: storage.config_store.set(self._saved))

    def test_reset_restores_defaults_keeps_infrastructure(self):
        storage.config_store.update(
            lambda d: d.update(
                lang="ru",
                temperature=1.7,
                max_tokens=42,
                api_url="http://example.com/v1",
                system_prompt="custom",
                tts_voice="Some Voice",
            )
        )
        storage.set_profile_palette(storage.active_profile_id(), "gothic")
        res = api.handle("POST", "/api/settings/reset", {})
        cfg = res["config"]
        d = storage.config_store.default
        for k in (
            "lang",
            "temperature",
            "max_tokens",
            "api_url",
            "system_prompt",
            "top_p",
            "frequency_penalty",
            "model",
            "provider",
            "max_history_msgs",
            "max_story_chars",
            "tts_voice",
        ):
            self.assertEqual(cfg[k], d[k], k)
        # infrastructure survives: schema version, LAN switch and its token
        self.assertEqual(cfg["version"], 2)
        self.assertEqual(cfg["lan"], self._saved.get("lan"))
        self.assertEqual(cfg["lan_token"], self._saved.get("lan_token"))
        # the interface style of the active story goes back to everyday
        prof = [
            p for p in storage.list_profiles() if p["id"] == storage.active_profile_id()
        ][0]
        self.assertEqual(prof.get("palette"), "everyday")

    def test_reset_keeps_stories(self):
        before = storage.history_store.get()
        api.handle("POST", "/api/settings/reset", {})
        self.assertEqual(storage.history_store.get(), before)


if __name__ == "__main__":
    unittest.main()
