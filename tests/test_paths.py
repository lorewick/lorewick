"""Data-directory resolution, launchers and friendly startup failures."""

import os
import shutil
import socket
import subprocess
import sys
import tempfile
import unittest

from server import paths

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RUN_PY = os.path.join(ROOT, "run.py")


class DataDirResolutionTests(unittest.TestCase):
    def test_explicit_data_dir_wins_over_env_and_marker(self):
        with tempfile.TemporaryDirectory() as td:
            app = os.path.join(td, "app")
            os.makedirs(app)
            open(os.path.join(app, paths.PORTABLE_MARKER), "w").close()
            chosen = os.path.join(td, "chosen")
            env = {paths.DATA_DIR_ENV: os.path.join(td, "from-env")}
            got = paths.resolve_data_dir(
                data_dir=chosen, env=env, app_dir=app, platform="linux"
            )
            self.assertEqual(got, os.path.abspath(chosen))

    def test_env_wins_over_portable_marker(self):
        with tempfile.TemporaryDirectory() as td:
            app = os.path.join(td, "app")
            os.makedirs(app)
            open(os.path.join(app, paths.PORTABLE_MARKER), "w").close()
            env_dir = os.path.join(td, "env-data")
            got = paths.resolve_data_dir(
                env={paths.DATA_DIR_ENV: env_dir}, app_dir=app, platform="linux"
            )
            self.assertEqual(got, os.path.abspath(env_dir))

    def test_portable_marker_and_existing_local_data_stay_next_to_app(self):
        with tempfile.TemporaryDirectory() as td:
            app = os.path.join(td, "app")
            os.makedirs(app)
            # portable marker, no data dir yet
            open(os.path.join(app, paths.PORTABLE_MARKER), "w").close()
            self.assertEqual(
                paths.resolve_data_dir(env={}, app_dir=app, platform="linux"),
                os.path.join(app, "data"),
            )
            # old portable/source checkout without the marker still keeps ./data
            os.remove(os.path.join(app, paths.PORTABLE_MARKER))
            os.makedirs(os.path.join(app, "data"))
            self.assertEqual(
                paths.resolve_data_dir(env={}, app_dir=app, platform="linux"),
                os.path.join(app, "data"),
            )

    def test_installed_build_uses_os_user_data_dirs(self):
        with tempfile.TemporaryDirectory() as td:
            app = os.path.join(td, "app")
            os.makedirs(app)
            local = os.path.join(td, "localappdata")
            roaming = os.path.join(td, "appdata")
            self.assertEqual(
                paths.resolve_data_dir(
                    env={"LOCALAPPDATA": local},
                    app_dir=app,
                    platform="win32",
                ),
                os.path.join(local, "Lorewick"),
            )
            self.assertEqual(
                paths.resolve_data_dir(
                    env={"APPDATA": roaming, "LOCALAPPDATA": ""},
                    app_dir=app,
                    platform="win32",
                ),
                os.path.join(roaming, "Lorewick"),
            )
            self.assertEqual(
                paths.resolve_data_dir(
                    env={"USERPROFILE": td},
                    app_dir=app,
                    platform="win32",
                ),
                os.path.join(td, "AppData", "Local", "Lorewick"),
            )

            home = os.path.join(td, "home")
            self.assertEqual(
                paths.resolve_data_dir(
                    env={"HOME": home}, app_dir=app, platform="darwin"
                ),
                os.path.join(home, "Library", "Application Support", "Lorewick"),
            )
            xdg = os.path.join(td, "xdg")
            self.assertEqual(
                paths.resolve_data_dir(
                    env={"HOME": home, "XDG_DATA_HOME": xdg},
                    app_dir=app,
                    platform="linux",
                ),
                os.path.join(xdg, "lorewick"),
            )
            self.assertEqual(
                paths.resolve_data_dir(
                    env={"HOME": home, "XDG_DATA_HOME": "relative"},
                    app_dir=app,
                    platform="linux",
                ),
                os.path.join(home, ".local", "share", "lorewick"),
            )

    def test_extract_data_dir_both_forms_and_missing_value(self):
        self.assertEqual(
            paths.extract_data_dir(["--data-dir", "/tmp/x", "--port", "9000"]),
            os.path.abspath("/tmp/x"),
        )
        self.assertEqual(
            paths.extract_data_dir(["--data-dir=/tmp/y", "--no-browser"]),
            os.path.abspath("/tmp/y"),
        )
        self.assertIsNone(paths.extract_data_dir(["--port", "9000"]))
        with self.assertRaises(paths.PathsError):
            paths.extract_data_dir(["--data-dir"])
        with self.assertRaises(paths.PathsError):
            paths.extract_data_dir(["--data-dir="])


class StartupCliTests(unittest.TestCase):
    def _run(self, args, env_extra, timeout=30):
        env = os.environ.copy()
        env.update(env_extra)
        return subprocess.run(
            [sys.executable, RUN_PY, *args],
            cwd=ROOT,
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout,
        )

    def test_explicit_data_dir_is_used_and_printed(self):
        with tempfile.TemporaryDirectory() as td:
            env_dir = os.path.join(td, "from-env")
            cli_dir = os.path.join(td, "from-cli")
            out = os.path.join(td, "backup.zip")
            res = self._run(
                ["--data-dir", cli_dir, "--backup-export", out],
                {"LOREWICK_DATA_DIR": env_dir},
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertTrue(os.path.isfile(out))
            self.assertTrue(os.path.isfile(os.path.join(cli_dir, "profiles.json")))
            self.assertFalse(os.path.exists(os.path.join(env_dir, "profiles.json")))
            self.assertIn("Data directory:", res.stdout)
            self.assertIn(cli_dir, res.stdout)

    def test_unwritable_data_dir_has_friendly_error(self):
        with tempfile.TemporaryDirectory() as td:
            blocker = os.path.join(td, "not-a-directory")
            with open(blocker, "w", encoding="utf-8") as f:
                f.write("x")
            bad_dir = os.path.join(blocker, "data")
            out = os.path.join(td, "backup.zip")
            res = self._run(["--backup-export", out], {"LOREWICK_DATA_DIR": bad_dir})
            self.assertEqual(res.returncode, 1, res.stderr)
            self.assertIn("Cannot use Lorewick data directory", res.stderr)
            self.assertIn(bad_dir, res.stderr)
            self.assertIn("--data-dir", res.stderr)
            self.assertIn("LOREWICK_DATA_DIR", res.stderr)
            self.assertNotIn("Traceback", res.stderr)
            self.assertFalse(os.path.exists(out))

    def test_busy_port_suggests_another_port(self):
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind(("127.0.0.1", 0))
        sock.listen(1)
        port = sock.getsockname()[1]
        self.addCleanup(sock.close)
        with tempfile.TemporaryDirectory() as td:
            res = self._run(
                ["--no-browser", "--port", str(port)],
                {"LOREWICK_DATA_DIR": td},
                timeout=20,
            )
            self.assertEqual(res.returncode, 1, res.stderr)
            self.assertIn("already in use", res.stderr)
            self.assertIn("--port", res.stderr)
            self.assertIn("Data directory:", res.stdout)


class LauncherFilesTests(unittest.TestCase):
    def test_launchers_and_portable_marker_exist_and_guard_python(self):
        sh_path = os.path.join(ROOT, "run.sh")
        cmd_path = os.path.join(ROOT, "run.cmd")
        flag_path = os.path.join(ROOT, "portable.flag")
        for path in (sh_path, cmd_path, flag_path):
            self.assertTrue(os.path.isfile(path), path)
        if os.name != "nt":
            self.assertTrue(os.access(sh_path, os.X_OK), "run.sh must be executable")
        sh = open(sh_path, encoding="utf-8").read()
        cmd = open(cmd_path, encoding="utf-8").read()
        run_py = open(RUN_PY, encoding="utf-8").read()
        self.assertIn("LOREWICK_PYTHON", sh)
        self.assertIn("python3.12", sh)
        self.assertIn("python3.15", sh)
        self.assertIn("sys.version_info >= (3, 12)", sh)
        self.assertIn('"$DIR/run.py" "$@"', sh)
        self.assertIn("LOREWICK_PYTHON", cmd)
        self.assertIn("py -3 -c", cmd)
        self.assertNotIn("py -3.12", cmd)
        self.assertIn("EnableDelayedExpansion", cmd)
        self.assertIn("if !ERRORLEVEL! EQU 0", cmd)
        self.assertIn("Programs\\Python\\Python3*", cmd)
        self.assertIn("3.15", cmd)
        self.assertIn("python\\python.exe", cmd)
        self.assertIn("sys.version_info >= (3, 12)", cmd)
        self.assertIn('"%~dp0run.py" %*', cmd)
        # cmd.exe batch files are CRLF (works on Windows; harmless on POSIX)
        self.assertIn(b"\r\n", open(cmd_path, "rb").read())
        self.assertIn("MIN_PYTHON = (3, 12)", run_py)
        self.assertIn("sys.version_info < MIN_PYTHON", run_py)
        self.assertIn("3.15 and newer are supported", run_py)
        self.assertIn("extract_data_dir", run_py)
        if shutil.which("sh"):
            syntax = subprocess.run(
                ["sh", "-n", sh_path], capture_output=True, text=True, timeout=10
            )
            self.assertEqual(syntax.returncode, 0, syntax.stderr)

    def test_run_sh_finds_python_through_env_override(self):
        if os.name == "nt" or not shutil.which("sh"):
            self.skipTest("POSIX shell test")
        with tempfile.TemporaryDirectory() as td:
            env = os.environ.copy()
            env["LOREWICK_PYTHON"] = sys.executable
            env["LOREWICK_DATA_DIR"] = td
            res = subprocess.run(
                ["sh", os.path.join(ROOT, "run.sh"), "--data-dir", td, "--help"],
                cwd=ROOT,
                env=env,
                capture_output=True,
                text=True,
                timeout=30,
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertIn("usage: lorewick", res.stdout)
            self.assertIn("--data-dir", res.stdout)


if __name__ == "__main__":
    unittest.main()
