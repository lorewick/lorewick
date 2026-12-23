"""Detect the OS light/dark preference for the "auto" theme.

Browsers on some Linux desktops (Cinnamon/Mint, for example) do not always
propagate GTK dark-theme changes into CSS ``prefers-color-scheme``. OpenCode
solves this on Linux by reading the XDG desktop portal setting
``org.freedesktop.appearance color-scheme`` over D-Bus. We do the same here
with the standard library + system CLIs (no Python dependencies):

1. XDG portal ``org.freedesktop.appearance color-scheme`` via ``gdbus``
   (0 = no preference, 1 = prefer dark, 2 = prefer light);
2. ``org.x.apps.portal`` / ``org.gnome.desktop.interface`` ``color-scheme``
   gsettings (``prefer-dark`` / ``prefer-light``);
3. GTK theme name from gsettings (Cinnamon/GNOME/MATE) or ``GTK_THEME``
   (a name containing "dark" means dark, otherwise light);
4. anything unavailable / non-Linux → ``None`` so the browser's own
   ``prefers-color-scheme`` fallback is used.
"""

import os
import re
import shutil
import subprocess
import sys
import threading
import time

CACHE_TTL = 1.5  # seconds — frontend polls every few seconds
_PROCESS_TIMEOUT = 0.7

_lock = threading.Lock()
_cache_at = 0.0
_cache_theme: str | None = None


def clear_cache():
    """Forget the cached value (tests, or callers that want a fresh probe)."""
    global _cache_at, _cache_theme
    with _lock:
        _cache_at = 0.0
        _cache_theme = None


def _run(args):
    try:
        proc = subprocess.run(
            args,
            capture_output=True,
            text=True,
            timeout=_PROCESS_TIMEOUT,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    if proc.returncode != 0:
        return ""
    return (proc.stdout or "").strip()


def _portal_scheme():
    """XDG portal color-scheme: 1 dark, 2 light, 0/no value = no preference."""
    gdbus = shutil.which("gdbus")
    if not gdbus:
        return None
    out = _run(
        [
            gdbus,
            "call",
            "--session",
            "--dest",
            "org.freedesktop.portal.Desktop",
            "--object-path",
            "/org/freedesktop/portal/desktop",
            "--method",
            "org.freedesktop.portal.Settings.Read",
            "org.freedesktop.appearance",
            "color-scheme",
        ]
    )
    m = re.search(r"uint32\s+(\d+)", out)
    if not m:
        return None
    return {"1": "dark", "2": "light"}.get(m.group(1))


def _gsettings_value(schema, key):
    gsettings = shutil.which("gsettings")
    if not gsettings:
        return ""
    out = _run([gsettings, "get", schema, key])
    if not out:
        return ""
    return out.strip().strip("'\"")


def _scheme_from_name(name):
    low = name.strip().lower()
    if not low:
        return None
    if "dark" in low:
        return "dark"
    if "light" in low:
        return "light"
    # Any concrete GTK theme without "dark" in its name is a light theme
    # (Adwaita, Mint-Y, …); "default" only means "not specified".
    if low in ("default", "prefer-default", "none"):
        return None
    return "light"


def _detect_linux():
    scheme = _portal_scheme()
    if scheme:
        return scheme
    for schema in ("org.x.apps.portal", "org.gnome.desktop.interface"):
        value = _gsettings_value(schema, "color-scheme")
        if value == "prefer-dark":
            return "dark"
        if value == "prefer-light":
            return "light"
    for schema in (
        "org.gnome.desktop.interface",
        "org.cinnamon.desktop.interface",
        "org.mate.desktop.interface",
    ):
        value = _gsettings_value(schema, "gtk-theme")
        scheme = _scheme_from_name(value)
        if scheme:
            return scheme
    env_scheme = _scheme_from_name(os.environ.get("GTK_THEME", ""))
    if env_scheme:
        return env_scheme
    return None


def detect_system_theme():
    """Return ``\"dark\"``, ``\"light\"`` or ``None`` (let the browser decide)."""
    if not sys.platform.startswith("linux"):
        return None
    return _detect_linux()


def current_theme(force=False):
    """Cached OS theme for API polling (probe is short; repeated calls cheap)."""
    global _cache_at, _cache_theme
    now = time.monotonic()
    with _lock:
        if not force and now - _cache_at < CACHE_TTL:
            return _cache_theme
        theme = detect_system_theme()
        _cache_at = time.monotonic()
        _cache_theme = theme
        return theme
