#!/usr/bin/env bash
# Local CI — mirrors the GitHub workflow and is the source of truth for
# "green" before a commit/release.
# Blocking: Python tests, coverage floor, JS tests/syntax, web linters,
# prettier format, browser UI audit, ruff check/format.
# mypy: baseline ratchet gate (scripts/mypy_gate.py) — informational tool,
# but the error count must not grow (scripts/mypy_baseline.txt).
#
# Honesty rule (audit INF-5): a missing BLOCKING tool is recorded as a skip
# and the run exits non-zero at the end — "ALL GREEN" must mean fully
# verified, not "whatever was installed passed". For partial dev runs use:
#   scripts/ci.sh --lenient
set -euo pipefail
cd "$(dirname "$0")/.."

LENIENT=0
if [ "${1:-}" = "--lenient" ]; then LENIENT=1; fi
SKIPPED=()
note_skip() { SKIPPED+=("$1"); echo "SKIP (blocking): $1"; }

echo "== Python test suite =="
# When coverage.py is available, run the suite through it so the report has
# fresh data (the floor lives in pyproject.toml).
COV="$(command -v coverage || true)"
if [ -z "$COV" ] && [ -x "$HOME/.local/bin/coverage" ]; then COV="$HOME/.local/bin/coverage"; fi
if [ -n "$COV" ]; then
  "$COV" run tests/run_tests.py
  "$COV" report
else
  note_skip "coverage floor (pip install coverage)"
  python3 tests/run_tests.py
fi

echo "== JS unit tests =="
if command -v node >/dev/null 2>&1; then
  node --test web/js/tests/
else
  note_skip "JS unit tests (node not found)"
fi

echo "== JS syntax check =="
if command -v node >/dev/null 2>&1; then
  for f in web/js/*.js web/js/views/*.js scripts/ui_audit.mjs; do
    node --input-type=module --check < "$f" || exit 1
  done
  echo "JS syntax OK"
else
  note_skip "JS syntax check (node not found)"
fi

echo "== Web lint (ESLint / Stylelint / html-validate / Prettier) =="
NODE_BIN="$PWD/node_modules/.bin"
if [ -x "$NODE_BIN/eslint" ]; then
  "$NODE_BIN/eslint" --max-warnings=0 web/js
else
  note_skip "eslint (dev setup: npm install)"
fi
if [ -x "$NODE_BIN/stylelint" ]; then
  "$NODE_BIN/stylelint" web/css/style.css
else
  note_skip "stylelint (dev setup: npm install)"
fi
if [ -x "$NODE_BIN/html-validate" ]; then
  "$NODE_BIN/html-validate" web/index.html
else
  note_skip "html-validate (dev setup: npm install)"
fi
if [ -x "$NODE_BIN/prettier" ]; then
  "$NODE_BIN/prettier" --check "web/**/*.{js,css,html}" package.json eslint.config.mjs stylelint.config.mjs prettier.config.mjs
else
  note_skip "prettier format (dev setup: npm install)"
fi

echo "== Web browser audit (Playwright + axe) =="
if [ -d "$PWD/node_modules/playwright-core" ] && [ -d "$PWD/node_modules/axe-core" ]; then
  # ui_audit.mjs itself exits 0 with a "skipped" note when no Chrome is
  # found — detect that so a missing browser cannot masquerade as green.
  if OUT="$(node scripts/ui_audit.mjs 2>&1)"; then
    echo "$OUT"
    if printf '%s' "$OUT" | grep -q "skipped"; then
      note_skip "browser UI audit (no Chrome/Chromium — set CHROME_PATH)"
    fi
  else
    echo "$OUT"
    echo "ui-audit: blocking problems found"
    exit 1
  fi
else
  note_skip "browser UI audit (dev setup: npm install)"
fi

echo "== Ruff =="
RUFF="$(command -v ruff || true)"
if [ -z "$RUFF" ] && [ -x "$HOME/.local/bin/ruff" ]; then RUFF="$HOME/.local/bin/ruff"; fi
if [ -n "$RUFF" ]; then
  "$RUFF" check server tests scripts run.py
  "$RUFF" format --check server tests scripts run.py
else
  note_skip "ruff (pip install ruff)"
fi

echo "== mypy (baseline ratchet gate) =="
if command -v mypy >/dev/null 2>&1 || [ -x "$HOME/.local/bin/mypy" ]; then
  python3 scripts/mypy_gate.py
else
  echo "mypy not found — skipped (informational tool)"
fi

if [ "${#SKIPPED[@]}" -gt 0 ]; then
  echo "== SKIPPED BLOCKING CHECKS: ${SKIPPED[*]} =="
  if [ "$LENIENT" -eq 1 ]; then
    echo "== PARTIAL RUN (--lenient): green for what ran, NOT fully verified =="
    exit 0
  fi
  echo "== NOT FULLY VERIFIED — install the missing tools or rerun with --lenient =="
  exit 1
fi
echo "== ALL GREEN =="
