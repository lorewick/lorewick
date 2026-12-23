#!/usr/bin/env python3
"""Lorewick — chat with a lorebook memory.

Usage:
    python3 run.py                     # start the server, open the browser
    python3 run.py --port 8766         # custom port
    python3 run.py --no-browser        # headless start
    python3 run.py --data-dir PATH     # keep data in PATH
    python3 run.py --backup-export F   # export all chats+lorebooks to F, exit
    python3 run.py --backup-import F   # import a backup file, then exit
    python3 run.py --backup-export F --backup-password P   # encrypt (P)

All server logic lives in the `server` package (pure Python stdlib — no
dependencies). Portable builds use ./data next to the app; an installed build
uses the OS user-data directory; LOREWICK_DATA_DIR / --data-dir override it.
"""

import os
import sys

MIN_PYTHON = (3, 12)


def main():
    if sys.version_info < MIN_PYTHON:
        print(
            "Lorewick requires Python 3.12 or newer (found %s).\n"
            "Version 3.12 is the minimum: 3.13, 3.14, 3.15 and newer are supported."
            % sys.version.split()[0],
            file=sys.stderr,
        )
        print(
            "Install Python 3.12+ from https://www.python.org/downloads/ "
            "and run again (or use run.sh / run.cmd).",
            file=sys.stderr,
        )
        return 2

    from server import paths

    argv = sys.argv[1:]
    try:
        cli_data_dir = paths.extract_data_dir(argv)
        resolved = paths.resolve_data_dir(data_dir=cli_data_dir)
    except ValueError as e:
        print("Lorewick: %s" % e, file=sys.stderr)
        return 2

    # Set the environment BEFORE importing server.main: storage.py resolves
    # DATA_DIR on import and opens the single-instance lock / bootstrap files.
    os.environ[paths.DATA_DIR_ENV] = resolved
    try:
        from server.main import main as server_main
    except OSError as e:
        print(paths.data_dir_error(resolved, e), file=sys.stderr)
        return 1
    return server_main(argv)


if __name__ == "__main__":
    sys.exit(main())
