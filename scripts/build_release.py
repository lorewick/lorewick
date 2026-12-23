#!/usr/bin/env python3
"""Build a release ZIP.

The ZIPs in releases/ used to be hand-built — easy to forget data/
exclusion or to ship a stale version. This script is the single, tested
way to cut one:

    python3 scripts/build_release.py            # → releases/lorewick-<ver>.zip
    python3 scripts/build_release.py --out DIR  # tests / dry runs

Version comes from server/version.py (the single source of truth), the
archive carries a lorewick-<version>/ top folder like the hand-built
ones, and the build REFUSES to include data/, releases/, .git/,
__pycache__/ or any .pyc — plus a post-build scan for secret-looking
filenames.
"""

import argparse
import os
import sys
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from server.version import APP_VERSION

# directories and files that ship in the release
INCLUDE_DIRS = ("server", "web", "tests", "brand")
INCLUDE_FILES = ("run.py", "run.sh", "run.cmd", "portable.flag")
INCLUDE_DOCS = (
    "README.md",
    "ARCHITECTURE.md",
    "DESIGN.md",
    "ROADMAP.md",
    "LICENSE",
    "CHANGELOG.md",
    "THIRD_PARTY_NOTICES.md",
    ".gitignore",
)
# never shipped, no matter what (step 2)
EXCLUDE_DIR_NAMES = {"data", "releases", ".git", "__pycache__", "node_modules"}
EXCLUDE_SUFFIXES = (".pyc", ".pyo", ".bak", ".tmp", ".coverage")
# a release must never carry private keys or credential files
SECRET_HINTS = ("id_rsa", "id_ed25519", ".pem", ".key", "credentials", "secrets")


def _walk_files(base, top, root):
    """Yield (abs_path, arc_name) for every shippable file under base."""
    for dirpath, dirnames, filenames in os.walk(base):
        dirnames[:] = sorted(d for d in dirnames if d not in EXCLUDE_DIR_NAMES)
        for name in sorted(filenames):
            if name.endswith(EXCLUDE_SUFFIXES):
                continue
            full = os.path.join(dirpath, name)
            rel = os.path.relpath(full, root)
            yield full, f"{top}/{rel}"


def build(out_path, root=ROOT, version=APP_VERSION):
    """Create the release ZIP; returns the list of archive member names."""
    top = f"lorewick-{version}"
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    names = []
    with zipfile.ZipFile(out_path, "w", zipfile.ZIP_DEFLATED) as z:
        for rel_dir in INCLUDE_DIRS:
            base = os.path.join(root, rel_dir)
            if os.path.isdir(base):
                for full, arc in _walk_files(base, top, root):
                    z.write(full, arc)
                    names.append(arc)
        for rel_file in INCLUDE_FILES + INCLUDE_DOCS:
            full = os.path.join(root, rel_file)
            if os.path.isfile(full):
                z.write(full, f"{top}/{rel_file}")
                names.append(f"{top}/{rel_file}")
    _verify(names, out_path)
    return names


def _verify(names, out_path):
    """Fail loudly if the archive leaked data/, caches or secrets."""
    problems = []
    for n in names:
        parts = n.split("/")
        if "data" in parts or "releases" in parts or ".git" in parts:
            problems.append(f"forbidden path in archive: {n}")
        if n.endswith(EXCLUDE_SUFFIXES):
            problems.append(f"bytecode in archive: {n}")
        low = n.lower()
        if any(h in low for h in SECRET_HINTS):
            problems.append(f"secret-looking file in archive: {n}")
    if problems:
        # never leave a bad release on disk
        if os.path.exists(out_path):
            os.remove(out_path)
        raise SystemExit("release build refused:\n  " + "\n  ".join(problems))


def main(argv=None):
    ap = argparse.ArgumentParser(description="Build a Lorewick release ZIP")
    ap.add_argument(
        "--out",
        default=os.path.join(ROOT, "releases"),
        help="output directory (default: releases/)",
    )
    ap.add_argument(
        "--version",
        default=APP_VERSION,
        help="must equal server/version.py (the single source of truth)",
    )
    args = ap.parse_args(argv)
    # INF-11: a ZIP whose name disagrees with the version inside is a
    # release accident — bump server/version.py first, then build.
    if args.version != APP_VERSION:
        ap.error(
            f"--version {args.version} != APP_VERSION {APP_VERSION}: "
            "bump server/version.py (and pyproject.toml / web/sw.js) first"
        )
    out = os.path.join(args.out, f"lorewick-{args.version}.zip")
    names = build(out, version=args.version)
    print(f"built {out} ({len(names)} files, version {args.version})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
