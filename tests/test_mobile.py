"""Mobile UX audit: viewport fit, safe areas, dynamic height, touch targets."""

import os
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WEB = os.path.join(ROOT, "web")


def _read(path):
    with open(os.path.join(WEB, path), encoding="utf-8") as f:
        return f.read()


class MobileTests(unittest.TestCase):
    def test_viewport_fit_cover(self):
        html = _read("index.html")
        self.assertIn("viewport-fit=cover", html)

    def test_css_safe_areas_and_breakpoints(self):
        css = _read("css/style.css")
        self.assertIn("env(safe-area-inset", css)
        self.assertIn("--app-height", css)
        self.assertIn("max-width: 760px", css)
        self.assertIn("pointer: coarse", css)
        self.assertIn("font-size: calc(16px * var(--font-scale, 1));", css)
        self.assertIn("min-width: 44px", css)
        self.assertIn("min-height: 44px", css)
        self.assertIn("overscroll-behavior: contain", css)
        self.assertIn("-webkit-text-size-adjust: 100%", css)

    def test_main_tracks_visual_viewport(self):
        js = _read("js/main.js")
        self.assertIn("visualViewport", js)
        self.assertIn("--app-height", js)
        self.assertIn("syncViewportHeight", js)

    def test_keyboard_navigation_and_auto_theme(self):
        js = _read("js/main.js")
        self.assertIn("VIEW_ORDER", js)
        self.assertIn("ArrowUp", js)
        self.assertIn("prefers-color-scheme: dark", js)
        self.assertIn("resyncTheme", js)
        self.assertIn("setInterval(resyncTheme", js)
        # Linux OS probe (XDG portal / gsettings) with browser fallback
        self.assertIn("/api/system-theme", js)
        self.assertIn("refreshServerTheme", js)
        self.assertIn("let serverTheme", js)
        self.assertIn("browserPrefersDark", js)
        css = _read("css/style.css")
        self.assertIn(".nav-btn:focus", css)
        self.assertIn(".card-opt:focus", css)


if __name__ == "__main__":
    unittest.main()
