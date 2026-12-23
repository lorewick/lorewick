#!/usr/bin/env python3
"""Lorewick test runner.

    python3 tests/run_tests.py            # everything
    python3 tests/run_tests.py test_llm   # one module (substring match)

Import order matters: `import tests` sets LOREWICK_DATA_DIR to an isolated
fresh temporary directory BEFORE any server module is imported.
"""

import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import tests  # noqa: F401  — isolation side effect, must come first


def _flatten(suite):
    for t in suite:
        if isinstance(t, unittest.TestSuite):
            yield from _flatten(t)
        else:
            yield t


def main(argv):
    loader = unittest.TestLoader()
    found = _flatten(
        loader.discover(
            os.path.join(ROOT, "tests"), pattern="test_*.py", top_level_dir=ROOT
        )
    )
    if argv:
        names = [t for t in found if any(part in t.id() for part in argv)]
    else:
        names = list(found)
    suite = unittest.TestSuite(names)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
