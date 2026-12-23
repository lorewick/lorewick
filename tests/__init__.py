"""Test package: sets up data-directory isolation BEFORE any server module
is imported (importing server.storage bootstraps profiles and writes disk).

run_tests.py imports this package first; test modules then import server.*
freely and all share one fresh temporary data directory (mkdtemp per run,
removed at interpreter exit). A unique per-run path means a parallel run
(another checkout, another user, another process) can never wipe the data
of a live suite — the old fixed /tmp/cm3-tests-data path was destructive.

server.storage also refuses to start under unittest when
LOREWICK_DATA_DIR is unset (see _refuse_real_data_under_unittest), so a
direct `python -m unittest discover -s tests` fails loudly instead of
writing into the live ./data directory.
"""

import atexit
import os
import shutil
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_TMP = tempfile.mkdtemp(prefix="cm3-tests-")
atexit.register(shutil.rmtree, _TMP, ignore_errors=True)
os.environ["LOREWICK_DATA_DIR"] = _TMP

DATA_DIR = _TMP

# The product default is mock=False (real model), so the test environment
# opts INTO mock once here — every test then runs offline without repeating
# the flag, and a settings reset inside a test would not silently reconnect.
from server import storage as _storage

_cfg = dict(_storage.config_store.default)
_cfg["mock"] = True
_storage.config_store.set(_cfg)
