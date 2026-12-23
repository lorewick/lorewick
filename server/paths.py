"""Runtime locations and startup helpers (stdlib only).

The data-directory choice lives here so `run.py` can resolve it before
importing the rest of the server, and storage/tests share one rule:

1. explicit ``--data-dir PATH`` (handled by run.py before imports);
2. ``LOREWICK_DATA_DIR`` environment variable;
3. portable mode: ``portable.flag`` next to the app, or an existing ``./data``
   folder (never orphan an existing story collection);
4. OS user-data directory (installed/non-portable builds).
"""

import os
import sys

APP_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PORTABLE_MARKER = "portable.flag"
DATA_DIR_ENV = "LOREWICK_DATA_DIR"


class PathsError(ValueError):
    """Bad data-directory argument or path."""


def _abs(path):
    return os.path.abspath(os.path.expanduser(str(path)))


def extract_data_dir(argv):
    """Return the absolute ``--data-dir`` value from argv, or None.

    Handles both ``--data-dir PATH`` and ``--data-dir=PATH``. Does not strip
    the argument: server.main also declares it for --help and validates that
    run.py already resolved the same path before storage was imported.
    """
    value = None
    args = list(argv or [])
    i = 0
    while i < len(args):
        arg = str(args[i])
        if arg == "--data-dir":
            if i + 1 >= len(args) or not str(args[i + 1]).strip():
                raise PathsError("--data-dir requires a directory path")
            value = args[i + 1]
            i += 2
        elif arg.startswith("--data-dir="):
            raw = arg.split("=", 1)[1]
            if not raw.strip():
                raise PathsError("--data-dir requires a directory path")
            value = raw
            i += 1
        else:
            i += 1
    return _abs(value) if value is not None else None


def standard_data_dir(env=None, platform=None):
    """Per-user writable data directory for an installed (non-portable) app."""
    env = os.environ if env is None else env
    plat = sys.platform if platform is None else platform
    if plat.startswith("win"):
        base = env.get("LOCALAPPDATA") or env.get("APPDATA")
        if base:
            return os.path.join(base, "Lorewick")
        profile = env.get("USERPROFILE") or os.path.expanduser("~")
        return os.path.join(profile, "AppData", "Local", "Lorewick")
    home = env.get("HOME") or os.path.expanduser("~")
    if plat == "darwin":
        return os.path.join(home, "Library", "Application Support", "Lorewick")
    xdg = str(env.get("XDG_DATA_HOME") or "").strip()
    if xdg and os.path.isabs(xdg):
        return os.path.join(xdg, "lorewick")
    return os.path.join(home, ".local", "share", "lorewick")


def resolve_data_dir(data_dir=None, env=None, app_dir=None, platform=None):
    """Pick the data directory following the documented precedence."""
    if data_dir is not None and str(data_dir).strip():
        return _abs(data_dir)
    env = os.environ if env is None else env
    env_dir = str(env.get(DATA_DIR_ENV) or "").strip()
    if env_dir:
        return _abs(env_dir)
    root = os.path.abspath(APP_DIR if app_dir is None else app_dir)
    if os.path.isfile(os.path.join(root, PORTABLE_MARKER)):
        return os.path.join(root, "data")
    if os.path.isdir(os.path.join(root, "data")):
        return os.path.join(root, "data")
    return standard_data_dir(env, platform)


def same_path(a, b):
    """Case-normalised absolute-path comparison (Windows paths differ by case)."""
    return os.path.normcase(_abs(a)) == os.path.normcase(_abs(b))


def data_dir_error(path, exc):
    """User-facing error for an unwritable/broken data directory."""
    return (
        f"Cannot use Lorewick data directory: {path}\n"
        f"Reason: {exc}\n"
        "Check that this folder is writable (and is not a regular file), "
        "or choose another location:\n"
        "  python run.py --data-dir /path/to/data\n"
        f"  (or set {DATA_DIR_ENV}=/path/to/data)"
    )
