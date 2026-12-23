"""PWA shell: manifest, icons, service worker paths, registration hooks."""

import json
import os
import re
import struct
import unittest

from server.version import APP_VERSION

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WEB = os.path.join(ROOT, "web")


class PwaTests(unittest.TestCase):
    def test_manifest_is_valid_and_icons_exist(self):
        with open(os.path.join(WEB, "manifest.webmanifest"), encoding="utf-8") as f:
            m = json.load(f)
        for key in (
            "name",
            "short_name",
            "start_url",
            "scope",
            "display",
            "background_color",
            "theme_color",
            "icons",
        ):
            self.assertIn(key, m)
        self.assertEqual(m["start_url"], "/")
        self.assertEqual(m["scope"], "/")
        self.assertEqual(m["display"], "standalone")
        sizes = set()
        for icon in m["icons"]:
            path = os.path.join(WEB, icon["src"])
            self.assertTrue(os.path.isfile(path), icon["src"])
            self.assertEqual(icon["type"], "image/png")
            self.assertIn("maskable", icon.get("purpose", ""))
            with open(path, "rb") as f:
                data = f.read()
            self.assertTrue(data.startswith(b"\x89PNG\r\n\x1a\n"))
            w, h = struct.unpack(">II", data[16:24])
            sizes.add(icon["sizes"])
            self.assertEqual(icon["sizes"], f"{w}x{h}")
        self.assertEqual(sizes, {"192x192", "512x512"})

    def test_index_links_pwa_assets(self):
        with open(os.path.join(WEB, "index.html"), encoding="utf-8") as f:
            html = f.read()
        self.assertIn('rel="manifest" href="/manifest.webmanifest"', html)
        self.assertIn('name="theme-color" content="#16161c"', html)
        self.assertIn('rel="apple-touch-icon" href="/icons/icon-192.png"', html)

    def test_service_worker_shell_and_version(self):
        with open(os.path.join(WEB, "sw.js"), encoding="utf-8") as f:
            sw = f.read()
        self.assertIn(f'SHELL_VERSION = "{APP_VERSION}"', sw)
        self.assertIn('startsWith("/api/")', sw)
        shell_match = re.search(r"const SHELL = \[(.*?)\];", sw, re.DOTALL)
        self.assertIsNotNone(shell_match)
        paths = re.findall(r'"([^"]+)"', shell_match.group(1))
        self.assertIn("/", paths)
        self.assertIn("/index.html", paths)
        self.assertFalse(any(p.startswith("/api") for p in paths))
        for p in paths:
            if p == "/":
                continue
            self.assertTrue(os.path.isfile(os.path.join(WEB, p.lstrip("/"))), p)
        self.assertIn("/js/pwa.js", paths)
        self.assertIn("/js/views/chat.js", paths)

        self.assertIn('cache: "reload"', sw)
        self.assertIn(".filter((k) => k !== CACHE)", sw)

    def test_shell_covers_every_js_module(self):
        # Regression (FE-1): langcheck.js was missing from SHELL — offline,
        # the cached index.html loaded but chat.js's static import failed,
        # so the whole ESM graph (and the app) never started. Every shipped
        # JS module must be precached; existence checks alone cannot catch
        # a missing entry.
        with open(os.path.join(WEB, "sw.js"), encoding="utf-8") as f:
            sw = f.read()
        shell_match = re.search(r"const SHELL = \[(.*?)\];", sw, re.DOTALL)
        self.assertIsNotNone(shell_match)
        paths = set(re.findall(r'"([^"]+)"', shell_match.group(1)))
        missing = []
        for dirpath, dirnames, filenames in os.walk(os.path.join(WEB, "js")):
            dirnames[:] = [d for d in dirnames if d != "tests"]
            for name in sorted(filenames):
                if not name.endswith(".js"):
                    continue
                rel = os.path.relpath(os.path.join(dirpath, name), WEB)
                url = "/" + rel.replace(os.sep, "/")
                if url not in paths:
                    missing.append(url)
        self.assertEqual(missing, [])

    def test_pwa_registration_wired(self):
        pwa_path = os.path.join(WEB, "js", "pwa.js")
        self.assertTrue(os.path.isfile(pwa_path))
        with open(pwa_path, encoding="utf-8") as f:
            pwa = f.read()
        self.assertIn("SKIP_WAITING", pwa)
        self.assertIn("controllerchange", pwa)
        with open(os.path.join(WEB, "js", "main.js"), encoding="utf-8") as f:
            main = f.read()
        self.assertIn('import { initPwa } from "./pwa.js"', main)
        self.assertIn("initPwa();", main)


if __name__ == "__main__":
    unittest.main()
