"""Windows compatibility helpers: safe chmod and msvcrt/fcntl data lock."""

import os
import sys
import tempfile
import types
import unittest
from unittest import mock

import ntpath
from types import SimpleNamespace

from server import main, osutil


class SafeChmodTests(unittest.TestCase):
    def test_ignores_os_error(self):
        with mock.patch("os.chmod", side_effect=OSError("denied")) as chmod:
            osutil.safe_chmod("/tmp/x", 0o600)
        chmod.assert_called_once()

    def test_ignores_not_implemented(self):
        with mock.patch("os.chmod", side_effect=NotImplementedError()):
            osutil.safe_chmod("/tmp/x", 0o600)


class PosixLockTests(unittest.TestCase):
    def test_second_lock_fails(self):
        fd, path = tempfile.mkstemp()
        try:
            with os.fdopen(fd, "w+") as f1, open(path, "w+") as f2:
                osutil.lock_exclusive_nonblocking(f1)
                with self.assertRaises(OSError):
                    osutil.lock_exclusive_nonblocking(f2)
        finally:
            os.unlink(path)


class WindowsLockTests(unittest.TestCase):
    def _fake_msvcrt(self, error=None):
        calls = []

        def locking(fd, mode, nbytes):
            calls.append((fd, mode, nbytes))
            if error:
                raise error

        mod = types.ModuleType("msvcrt")
        mod.LK_NBLCK = 2
        mod.locking = locking
        mod.calls = calls
        return mod

    def test_windows_branch_writes_byte_and_locks(self):
        fake = self._fake_msvcrt()
        with tempfile.TemporaryFile("w+") as f:
            with (
                mock.patch.object(sys, "platform", "win32"),
                mock.patch.dict(sys.modules, {"msvcrt": fake}),
            ):
                osutil.lock_exclusive_nonblocking(f)
            self.assertEqual(fake.calls, [(f.fileno(), 2, 1)])
            self.assertEqual(f.tell(), 0)
            f.seek(0, os.SEEK_END)
            self.assertGreaterEqual(f.tell(), 1)

    def test_windows_branch_propagates_os_error(self):
        fake = self._fake_msvcrt(error=OSError("locked"))
        with tempfile.TemporaryFile("w+") as f:
            with (
                mock.patch.object(sys, "platform", "win32"),
                mock.patch.dict(sys.modules, {"msvcrt": fake}),
            ):
                with self.assertRaises(OSError):
                    osutil.lock_exclusive_nonblocking(f)


class WindowsStaticPathTests(unittest.TestCase):
    """Static-file resolution must work with Windows ntpath semantics.

    os.path.normpath('/css/style.css') returns a leading backslash on
    Windows; joining it to the web root used to resolve to C:\\css\\... and
    reject every asset. The resolver splits URL components instead.
    """

    def _resolve(self, root, url_path):
        return main._resolve_static_target(
            root,
            url_path,
            pathmod=ntpath,
            realpath=lambda p: p,
            normcase=ntpath.normcase,
        )

    def test_assets_stay_inside_windows_web_root(self):
        root = r"C:\Users\Иван\Lorewick\web"
        self.assertEqual(
            self._resolve(root, "/css/style.css"),
            r"C:\Users\Иван\Lorewick\web\css\style.css",
        )
        self.assertEqual(
            self._resolve(root, "/js/main.js"),
            r"C:\Users\Иван\Lorewick\web\js\main.js",
        )
        self.assertEqual(
            self._resolve(root, "/index.html"),
            r"C:\Users\Иван\Lorewick\web\index.html",
        )

    def test_traversal_and_drive_tricks_are_refused(self):
        root = r"C:\Users\Иван\Lorewick\web"
        for bad in (
            "/../server/main.py",
            "/..%2f..%2fserver/main.py",
            "/css/../../server/main.py",
            "/C:/Windows/win.ini",
            "/css\\..\\..\\server\\main.py",
            "/%00",
        ):
            self.assertIsNone(self._resolve(root, bad), bad)

    def test_windows_bind_is_exclusive_not_reused(self):
        self.assertFalse(osutil.bind_reuse_allowed("win32"))
        self.assertTrue(osutil.bind_reuse_allowed("linux"))
        self.assertEqual(main.Server.allow_reuse_address, osutil.bind_reuse_allowed())
        src = open(main.__file__, encoding="utf-8").read()
        self.assertIn('hasattr(socket, "SO_EXCLUSIVEADDRUSE")', src)

    def test_windows_busy_port_error_is_friendly(self):
        err = SimpleNamespace(errno=0, winerror=10048)
        self.assertTrue(main._port_in_use(err))
        msg = main._bind_error_message("127.0.0.1", 8766, err)
        self.assertIn("already in use", msg)
        self.assertIn("--port 8767", msg)


if __name__ == "__main__":
    unittest.main()
