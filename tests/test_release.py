"""The release build script — what ships, what never does."""

import os
import tempfile
import unittest
import zipfile

from scripts import build_release
from server.version import APP_VERSION


class BuildReleaseTests(unittest.TestCase):
    def _build(self):
        with tempfile.TemporaryDirectory() as td:
            names = build_release.build(
                os.path.join(td, "rel.zip"), version="9.9.9-test"
            )
            with zipfile.ZipFile(os.path.join(td, "rel.zip")) as z:
                return names, z.namelist()

    def test_archive_layout_and_contents(self):
        names, members = self._build()
        top = "lorewick-9.9.9-test/"
        self.assertTrue(all(n.startswith(top) for n in names))
        # the app itself
        self.assertIn(top + "run.py", members)
        self.assertIn(top + "run.sh", members)
        self.assertIn(top + "run.cmd", members)
        self.assertIn(top + "portable.flag", members)
        self.assertIn(top + "server/main.py", members)
        self.assertIn(top + "server/paths.py", members)
        self.assertIn(top + "web/index.html", members)
        self.assertIn(top + "tests/run_tests.py", members)
        # project documentation travels with the release
        for doc in (
            "README.md",
            "ARCHITECTURE.md",
            "DESIGN.md",
            "ROADMAP.md",
            "LICENSE",
            "CHANGELOG.md",
        ):
            self.assertIn(top + doc, members)

    def test_no_data_releases_git_or_pyc(self):
        # step 2-3: the archive never carries data/, releases/, .git/ or bytecode
        _, members = self._build()
        for n in members:
            parts = n.split("/")
            self.assertNotIn("data", parts, n)
            self.assertNotIn("releases", parts, n)
            self.assertNotIn(".git", parts, n)
            self.assertNotIn("__pycache__", parts, n)
            self.assertFalse(n.endswith((".pyc", ".pyo")), n)

    def test_data_dir_next_to_included_dirs_stays_out(self):
        # Proven on a synthetic tree, NOT the developer's working directory:
        # a fresh clone (and CI) has no data/, and the suite must stay green
        # there. data/ and releases/ sit right next to the included dirs and
        # must be skipped, including nested data/__pycache__ dirs and bytecode.
        with tempfile.TemporaryDirectory() as td:
            root = os.path.join(td, "tree")

            def put(rel, text="x"):
                full = os.path.join(root, rel)
                os.makedirs(os.path.dirname(full), exist_ok=True)
                with open(full, "w", encoding="utf-8") as f:
                    f.write(text)

            put("run.py")
            put("run.sh")
            put("run.cmd")
            put("portable.flag")
            put("server/main.py")
            put("web/index.html")
            put("tests/run_tests.py")
            # private and generated neighbours that must never ship
            put("data/config.json", '{"api_key": "secret"}')
            put("data/profiles/p1/history.json", "[]")
            put("releases/lorewick-old.zip")
            put("server/data/leak.json")
            put("web/__pycache__/index.pyc")
            put("server/stale.pyc")
            names = build_release.build(
                os.path.join(td, "rel.zip"), root=root, version="9.9.9-test"
            )
            top = "lorewick-9.9.9-test/"
            self.assertIn(top + "run.py", names)
            self.assertIn(top + "server/main.py", names)
            self.assertFalse([n for n in names if "/data/" in n], names)
            self.assertFalse([n for n in names if "/releases/" in n], names)
            self.assertFalse([n for n in names if "__pycache__" in n], names)
            self.assertFalse([n for n in names if n.endswith((".pyc", ".pyo"))], names)

    def test_cli_refuses_version_mismatch(self):
        # INF-11: the ZIP name must never disagree with the version inside
        import contextlib
        import io

        with contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as cm:
                build_release.main(["--version", "0.0.0", "--out", "/tmp/x"])
        self.assertEqual(cm.exception.code, 2)

    def test_verify_refuses_poisoned_names(self):
        # _verify is the last line of defence: a leaked data/ path, bytecode
        # or a secret-looking filename must abort — and delete the ZIP
        for bad in (
            "lorewick-9/data/config.json",
            "lorewick-9/server/x.pyc",
            "lorewick-9/server/id_rsa",
        ):
            with tempfile.TemporaryDirectory() as td:
                out = os.path.join(td, "rel.zip")
                open(out, "wb").close()  # a ZIP that must NOT survive
                with self.assertRaises(SystemExit):
                    build_release._verify([bad], out)
                self.assertFalse(os.path.exists(out), bad)
        build_release._verify(["lorewick-9/run.py"], "/nonexistent-path.zip")

    def test_version_comes_from_version_py(self):
        self.assertEqual(build_release.APP_VERSION, APP_VERSION)


if __name__ == "__main__":
    unittest.main()
