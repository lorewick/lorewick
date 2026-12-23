"""Small OS compatibility helpers: safe chmod and cross-platform data lock."""

import os
import sys


def bind_reuse_allowed(platform=None):
    """Whether SO_REUSEADDR may be enabled for the HTTP listener.

    POSIX servers rely on it for quick restarts; on Windows SO_REUSEADDR
    lets a second process bind an already-used port, hiding EADDRINUSE and
    potentially hijacking the socket. Windows therefore binds exclusively.
    """
    plat = sys.platform if platform is None else platform
    return plat != "win32"


def safe_chmod(path, mode):
    """chmod where supported (POSIX); silently skipped on Windows/read-only FS."""
    try:
        os.chmod(path, mode)
    except (OSError, NotImplementedError):
        pass


def lock_exclusive_nonblocking(fd):
    """Take an exclusive non-blocking lock on an open file descriptor.

    POSIX uses fcntl.flock; Windows uses msvcrt.locking on one byte (the file
    must not be empty, so one space is written when needed). Raises OSError
    when another instance holds the lock.
    """
    if sys.platform == "win32":
        import msvcrt

        fd.seek(0, os.SEEK_END)
        if fd.tell() == 0:
            fd.write(" ")
            fd.flush()
        fd.seek(0)
        msvcrt.locking(fd.fileno(), msvcrt.LK_NBLCK, 1)
    else:
        import fcntl

        fcntl.flock(fd.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
