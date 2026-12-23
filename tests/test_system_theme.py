"""OS theme detection (the "auto" light/dark preference).

On Linux, Lorewick reads the XDG portal color-scheme (the same source
OpenCode uses) and falls back to gsettings / GTK theme names; elsewhere the
browser's prefers-color-scheme is the fallback. Tests mock the system CLIs so
they are deterministic on any machine.
"""

import subprocess
import unittest
from unittest import mock

from server import api, system_theme


class _Proc:
    def __init__(self, stdout="", returncode=0):
        self.stdout = stdout
        self.stderr = ""
        self.returncode = returncode


def _which(name):
    return f"/usr/bin/{name}" if name in ("gdbus", "gsettings") else None


class DetectSystemThemeTests(unittest.TestCase):
    def setUp(self):
        system_theme.clear_cache()
        self.addCleanup(system_theme.clear_cache)

    def _fake_run(self, portal="", gsettings=None):
        gsettings = gsettings or {}

        def run(args, **_kwargs):
            if args and args[0].endswith("gdbus"):
                return _Proc(portal) if portal else _Proc("", 1)
            if args and args[0].endswith("gsettings"):
                schema, key = args[-2], args[-1]
                value = gsettings.get((schema, key))
                if value is None:
                    return _Proc("", 1)
                return _Proc(value)
            return _Proc("", 1)

        return run

    def test_portal_dark_light_and_no_preference(self):
        with mock.patch.object(system_theme, "sys") as sys_mod:
            sys_mod.platform = "linux"
            with mock.patch.object(system_theme.shutil, "which", side_effect=_which):
                with mock.patch.object(
                    system_theme.subprocess,
                    "run",
                    side_effect=self._fake_run(portal="(<<uint32 1>>,)"),
                ):
                    self.assertEqual(system_theme.detect_system_theme(), "dark")
                with mock.patch.object(
                    system_theme.subprocess,
                    "run",
                    side_effect=self._fake_run(portal="(<<uint32 2>>,)"),
                ):
                    self.assertEqual(system_theme.detect_system_theme(), "light")
                # portal says 0 (no preference) -> falls through to gsettings
                with mock.patch.object(
                    system_theme.subprocess,
                    "run",
                    side_effect=self._fake_run(
                        portal="(<<uint32 0>>,)",
                        gsettings={
                            ("org.x.apps.portal", "color-scheme"): "'prefer-dark'"
                        },
                    ),
                ):
                    self.assertEqual(system_theme.detect_system_theme(), "dark")

    def test_gsettings_color_scheme_fallbacks(self):
        with mock.patch.object(system_theme.sys, "platform", "linux"):
            with mock.patch.object(system_theme.shutil, "which", side_effect=_which):
                with mock.patch.object(
                    system_theme.subprocess,
                    "run",
                    side_effect=self._fake_run(
                        gsettings={
                            (
                                "org.gnome.desktop.interface",
                                "color-scheme",
                            ): "'prefer-light'"
                        }
                    ),
                ):
                    self.assertEqual(system_theme.detect_system_theme(), "light")

    def test_gtk_theme_name_fallback(self):
        with mock.patch.object(system_theme.sys, "platform", "linux"):
            with mock.patch.object(system_theme.shutil, "which", side_effect=_which):
                with mock.patch.object(
                    system_theme.subprocess,
                    "run",
                    side_effect=self._fake_run(
                        gsettings={
                            (
                                "org.gnome.desktop.interface",
                                "gtk-theme",
                            ): "'Mint-Y-Dark-Aqua'"
                        }
                    ),
                ):
                    self.assertEqual(system_theme.detect_system_theme(), "dark")
                with mock.patch.object(
                    system_theme.subprocess,
                    "run",
                    side_effect=self._fake_run(
                        gsettings={
                            ("org.gnome.desktop.interface", "gtk-theme"): "'Adwaita'"
                        }
                    ),
                ):
                    self.assertEqual(system_theme.detect_system_theme(), "light")

    def test_non_linux_lets_browser_decide(self):
        with mock.patch.object(system_theme.sys, "platform", "win32"):
            self.assertIsNone(system_theme.detect_system_theme())

    def test_current_theme_is_cached(self):
        with mock.patch.object(
            system_theme, "detect_system_theme", return_value="dark"
        ) as detect:
            self.assertEqual(system_theme.current_theme(), "dark")
            self.assertEqual(system_theme.current_theme(), "dark")
            self.assertEqual(detect.call_count, 1)
            system_theme.clear_cache()
            self.assertEqual(system_theme.current_theme(), "dark")
            self.assertEqual(detect.call_count, 2)

    def test_missing_clis_returns_none(self):
        with mock.patch.object(system_theme.sys, "platform", "linux"):
            with mock.patch.object(system_theme.shutil, "which", return_value=None):
                with mock.patch.object(
                    system_theme.subprocess, "run", side_effect=OSError("missing")
                ):
                    self.assertIsNone(system_theme.detect_system_theme())

    def test_timeout_is_swallowed(self):
        with mock.patch.object(system_theme.sys, "platform", "linux"):
            with mock.patch.object(system_theme.shutil, "which", side_effect=_which):
                with mock.patch.object(
                    system_theme.subprocess,
                    "run",
                    side_effect=subprocess.TimeoutExpired("gdbus", 1),
                ):
                    self.assertIsNone(system_theme.detect_system_theme())


class SystemThemeApiTests(unittest.TestCase):
    def test_route_returns_theme(self):
        with mock.patch.object(system_theme, "current_theme", return_value="dark"):
            r = api.handle("GET", "/api/system-theme", None)
        self.assertTrue(r["ok"])
        self.assertEqual(r["theme"], "dark")

    def test_route_can_report_no_answer(self):
        with mock.patch.object(system_theme, "current_theme", return_value=None):
            r = api.handle("GET", "/api/system-theme", None)
        self.assertIsNone(r["theme"])


if __name__ == "__main__":
    unittest.main()
