"""P1-05 regression: concurrent config saves must not lose fields.

Two threads save DIFFERENT fields through the full api.handle path at the
same instant (threading.Barrier forces the collision). With the old
get()->mutate->set() pattern in _save_config the last write replaced the
whole config and silently dropped the other thread's field; since the
fix, patches are applied atomically under the JsonStore lock.
"""

import threading
import unittest

from server import api, storage


class ConcurrentSaveTests(unittest.TestCase):
    def setUp(self):
        storage.config_store.update(
            lambda d: d.update(mock=True, lang="en", temperature=0.9, max_tokens=1024)
        )

    def _round(self, body_a, body_b):
        """One forced-collision round; returns the config after both saves."""
        barrier = threading.Barrier(2, timeout=10)
        errors = []

        def save(body):
            try:
                barrier.wait()  # both threads enter _save_config together
                api.handle("POST", "/api/config", body)
            except Exception as e:  # surface thread failures to the test
                errors.append(e)

        threads = [
            threading.Thread(target=save, args=(body_a,)),
            threading.Thread(target=save, args=(body_b,)),
        ]
        for t in threads:
            t.start()
        for t in threads:
            t.join(15)
        self.assertEqual(errors, [], f"save thread raised: {errors}")
        return storage.config_store.get()

    def test_two_saves_of_different_fields_both_survive(self):
        # several rounds: the collision window is tiny, so one lucky pass
        # must not mask a regression
        for i in range(25):
            cfg = self._round({"temperature": 0.42}, {"max_tokens": 333})
            self.assertEqual(cfg["temperature"], 0.42, f"round {i}: temperature lost")
            self.assertEqual(cfg["max_tokens"], 333, f"round {i}: max_tokens lost")

    def test_disjoint_string_fields_both_survive(self):
        # the realistic scenario from the audit: a settings-tab save racing
        # an autosave of a different field (here: model + language)
        cfg = self._round({"model": "test-model"}, {"lang": "ru"})
        self.assertEqual(cfg["model"], "test-model")
        self.assertEqual(cfg["lang"], "ru")

    def test_invalid_value_still_does_not_disturb_the_other_save(self):
        # thread A writes an out-of-range number (clamped), thread B writes
        # a plain field — the clamp must not resurrect stale state
        cfg = self._round({"temperature": 99}, {"stream": False})
        self.assertEqual(cfg["stream"], False)
        self.assertLessEqual(cfg["temperature"], 2.0)  # clamped, not 99


if __name__ == "__main__":
    unittest.main()
