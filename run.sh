#!/bin/sh
# Lorewick launcher for Linux/macOS. Finds Python 3.12+ and runs run.py.
set -u

DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
cd "$DIR" || exit 1

check_python() {
  "$1" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 12) else 1)' >/dev/null 2>&1
}

PY=""
if [ -n "${LOREWICK_PYTHON:-}" ] && check_python "$LOREWICK_PYTHON"; then
  PY="$LOREWICK_PYTHON"
fi
if [ -z "$PY" ]; then
  for candidate in python3.15 python3.14 python3.13 python3.12 python3 python; do
    if command -v "$candidate" >/dev/null 2>&1 && check_python "$candidate"; then
      PY="$candidate"
      break
    fi
  done
fi

if [ -z "$PY" ]; then
  echo "Lorewick needs Python 3.12 or newer." >&2
  echo "Install it from https://www.python.org/downloads/ (or your package manager)," >&2
  echo "then run ./run.sh again." >&2
  echo "If Python 3.12 has a custom path, set LOREWICK_PYTHON=/path/to/python3.12." >&2
  exit 1
fi

exec "$PY" "$DIR/run.py" "$@"
