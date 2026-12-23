#!/usr/bin/env python3
"""Run the offline memory eval stand in an isolated temporary data dir.

Usage: python3 scripts/eval_memory.py [--messages 280] [--lang ru] [--json]
Exit code 0 when every recall / contradiction / secrecy / budget / latency
check passes, 1 otherwise.
"""

import argparse
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--messages", type=int, default=280)
    parser.add_argument("--lang", default="ru", choices=("ru", "en"))
    parser.add_argument("--json", action="store_true", help="print full JSON report")
    args = parser.parse_args()

    tmp = tempfile.mkdtemp(prefix="lorewick-eval-")
    os.environ["LOREWICK_DATA_DIR"] = tmp
    sys.path.insert(0, str(ROOT))
    try:
        from server import eval_memory, storage

        result = eval_memory.run_eval(messages=args.messages, lang=args.lang)
        if args.json:
            print(json.dumps(result, ensure_ascii=False, indent=2))
        else:
            print(
                f"memory eval: {'OK' if result['ok'] else 'FAIL'} "
                f"({result['messages']} messages, {result['lang']})"
            )
            for check in result["checks"]:
                mark = "ok  " if check["ok"] else "FAIL"
                print(f"  [{mark}] {check['name']}: {check['detail']}")
            metrics = result["metrics"]
            print("metrics: " + " ".join(f"{k}={v}" for k, v in metrics.items()))
        if storage._data_lock_fd is not None:
            try:
                storage._data_lock_fd.close()
            except OSError:
                pass
        return 0 if result["ok"] else 1
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
