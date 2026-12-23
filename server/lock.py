"""Interface lock — a privacy password in front of the UI and the API.

The password never lives in plain text: it is stored as a PBKDF2-HMAC-SHA256
hash (the same KDF family as the backup encryption) in ``data/lock.json``.
The "locked" flag itself lives in memory only — a server restart with a
password on disk always comes back locked, which is the point of the
feature: the app never opens itself while the machine is shared.

Scope — a privacy screen, not a vault. While locked, every ``/api/*`` call
is answered with 423 (see api._route), so neither the UI nor a stray script
can read the stories. It does NOT encrypt the data on disk: for that the OS
disk encryption and the encrypted backup export are the tools.
"""

import hashlib
import hmac
import json
import os
import secrets
import threading
import time

from . import osutil, storage

_ITERATIONS = 600_000  # raised from 200k (P1-11); files keep their stored count
_ALGO = "pbkdf2-hmac-sha256"
_MIN_LEN = 8  # raised from 4 (P1-11); older passwords still unlock

# Failed-unlock rate ladder (P1-11): (failure threshold, cooldown seconds).
# Deliberately NOT a permanent lockout — waiting always allows another try.
_RATE_STEPS = ((5, 5.0), (10, 30.0))
_now = time.monotonic  # injectable: tests rewind the clock instead of sleeping
_attempts = 0  # consecutive failures since the last success / reset
_last_fail = 0.0  # _now() of the most recent failure


class RateLimited(Exception):
    """Too many failed unlocks — wait out the cooldown, then retry (P1-11)."""

    def __init__(self, retry_after):
        super().__init__(f"too many failed attempts — try again in {retry_after:.0f} s")
        self.retry_after = retry_after


def _gate():
    """Raise RateLimited while the post-failure cooldown is in effect."""
    now = _now()
    for threshold, delay in reversed(_RATE_STEPS):
        if _attempts >= threshold and now - _last_fail < delay:
            raise RateLimited(delay - (now - _last_fail))


def _note_fail():
    global _attempts, _last_fail
    _attempts += 1
    _last_fail = _now()


def _reset_rate():
    global _attempts
    _attempts = 0


_state = {
    "configured": False,
    "locked": False,
    "salt": b"",
    "digest": b"",
    "iters": _ITERATIONS,
}
_mu = threading.Lock()


def _path():
    return os.path.join(storage.DATA_DIR, "lock.json")


def _derive(password, salt, iters):
    return hashlib.pbkdf2_hmac("sha256", str(password).encode("utf-8"), salt, iters, 32)


def _read():
    """Load lock.json into memory. A missing or corrupt file simply means
    "no password is set" — the app must never lock itself into a corner."""
    with _mu:
        _state.update(
            configured=False, locked=False, salt=b"", digest=b"", iters=_ITERATIONS
        )
        _reset_rate()  # a fresh read starts a fresh ladder (P1-11)
        try:
            with open(_path(), encoding="utf-8") as f:
                d = json.load(f)
            salt = bytes.fromhex(str(d.get("salt") or ""))
            digest = bytes.fromhex(str(d.get("hash") or ""))
            iters = int(d.get("iterations") or _ITERATIONS)
            if salt and digest:
                _state.update(
                    configured=True, locked=True, salt=salt, digest=digest, iters=iters
                )
        except (OSError, ValueError, TypeError):
            pass  # no lock file (or garbage in it) — run unlocked


def configured():
    return _state["configured"]


def is_locked():
    return _state["locked"]


def set_password(password):
    """Set or replace the password. Raises ValueError when too short."""
    password = str(password or "")
    if len(password) < _MIN_LEN:
        raise ValueError(f"password too short (minimum {_MIN_LEN} characters)")
    salt = secrets.token_bytes(16)
    digest = _derive(password, salt, _ITERATIONS)
    with _mu:
        _state.update(
            configured=True, locked=False, salt=salt, digest=digest, iters=_ITERATIONS
        )
    d = {
        "algo": _ALGO,
        "iterations": _ITERATIONS,
        "salt": salt.hex(),
        "hash": digest.hex(),
    }
    tmp = _path() + ".tmp"
    try:
        # BE-14: the hash is a secret too — create the tmp owner-only from
        # the start and fsync it before the rename, so there is neither a
        # world-readable window nor a half-written lock.json after a crash.
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(d, f)
            f.flush()
            os.fsync(f.fileno())
        osutil.safe_chmod(tmp, 0o600)  # normalize umask, still before replace
        os.replace(tmp, _path())
    except OSError:
        # a failed write must not leave a half-written tmp behind; the old
        # lock.json (if any) stays untouched
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def verify(password):
    with _mu:
        salt, digest, iters = _state["salt"], _state["digest"], _state["iters"]
    return bool(salt) and hmac.compare_digest(_derive(password, salt, iters), digest)


def lock():
    """Engage the lock (only meaningful with a password on disk)."""
    with _mu:
        if _state["configured"]:
            _state["locked"] = True


def unlock(password):
    """Verify and release. Returns False on a wrong password.

    Raises RateLimited while the failed-attempt cooldown (P1-11) is in
    effect; a success resets the ladder."""
    with _mu:
        if not _state["configured"]:
            return True
        _gate()
        salt, digest, iters = _state["salt"], _state["digest"], _state["iters"]
    ok = hmac.compare_digest(_derive(password, salt, iters), digest)
    with _mu:
        if ok:
            _state["locked"] = False
            _reset_rate()
        else:
            _note_fail()
    return ok


def clear():
    """Remove the password entirely — the app goes back to no lock."""
    with _mu:
        _state.update(
            configured=False, locked=False, salt=b"", digest=b"", iters=_ITERATIONS
        )
        _reset_rate()
    try:
        os.remove(_path())
    except OSError:
        pass


_read()  # boot: a password on disk means the server starts locked
