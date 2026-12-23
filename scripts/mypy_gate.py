#!/usr/bin/env python3
"""mypy baseline ratchet gate (audit INF-3).

mypy stays informational while incremental typing is in progress, but the
error count must NOT grow (the old ci.sh/workflow only printed the errors,
and the baseline silently grew 74 -> 101). This gate parses `Found N errors`
and compares it with scripts/mypy_baseline.txt:

    python3 scripts/mypy_gate.py            # gate (ci.sh + GitHub workflow)
    python3 scripts/mypy_gate.py --update   # ratchet DOWN after fixes

Growing the baseline on purpose requires editing mypy_baseline.txt in the
same commit — an explicit, reviewable decision instead of silent drift.
"""

import pathlib
import re
import shutil
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
BASELINE = ROOT / "scripts" / "mypy_baseline.txt"


def main(argv):
    update = "--update" in argv
    if shutil.which("mypy") is None:
        print("mypy gate: mypy not installed — skipped (dev setup: pip install mypy)")
        return 0
    proc = subprocess.run(
        [sys.executable, "-m", "mypy", "server"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    out = proc.stdout + proc.stderr
    m = re.search(r"Found (\d+) errors? in (\d+) files?", out)
    if m:
        current = int(m.group(1))
    elif "Success" in out:
        current = 0
    else:
        print("mypy gate: cannot parse mypy output (crash?):")
        print(out[-2000:])
        return 1
    baseline = int(BASELINE.read_text(encoding="utf-8").strip())
    print(f"mypy: {current} errors (baseline {baseline})")
    if current > baseline:
        print(f"mypy gate: FAILED — baseline grew by {current - baseline}.")
        print("Fix the new errors, or bump scripts/mypy_baseline.txt explicitly.")
        print(out[-4000:])
        return 1
    if current < baseline:
        if update:
            BASELINE.write_text(str(current) + "\n", encoding="utf-8")
            print(f"mypy gate: baseline lowered to {current}")
        else:
            print(
                f"mypy gate: {baseline - current} errors fixed — "
                "run with --update to ratchet the baseline down"
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
