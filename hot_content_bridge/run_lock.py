# coding=utf-8
"""Cross-process / cross-thread global run lock (non-blocking, fcntl.flock based).

Why this exists:
    The hot-list pipeline (pipeline_runner) and RSS sync (rss_sync) both end up
    driving the same crawl4ai/Playwright engine. If they run at the same time on
    a 4-core VM, CPU stacks up to 400% and the machine becomes unreachable. This
    lock serialises them: whoever fails to grab the lock simply skips this cycle.

Design notes:
    - fcntl.flock (stdlib) instead of a third-party lock lib: zero new deps, and
      the kernel releases the lock automatically if the process is killed, so no
      stale lock ever needs manual cleanup.
    - Non-blocking (LOCK_NB) + skip instead of queue: for scheduled jobs queueing
      is pointless; skipping guarantees at most one crawl flow at any time.
    - Re-entrant within the same thread: the daemon may already hold the lock and
      then call the pipeline, which requests the same lock again. flock itself is
      not re-entrant, so short-circuit to avoid self-deadlock.
"""

from __future__ import annotations

import fcntl
import logging
import os
import threading
import time
from contextlib import contextmanager
from typing import Iterator, Optional

logger = logging.getLogger(__name__)

# Per-thread record of currently held lock paths (enables re-entrancy)
_local = threading.local()


def _held_set() -> set:
    held = getattr(_local, "held", None)
    if held is None:
        held = set()
        _local.held = held
    return held


def is_lock_held(lock_path: str) -> bool:
    """Whether the current thread already holds this lock (diagnostics/tests)."""
    return os.path.abspath(lock_path) in _held_set()


@contextmanager
def run_lock(lock_path: str, *, enabled: bool = True) -> Iterator[bool]:
    """Non-blocking global run lock.

    Usage:
        with run_lock(path, enabled=enabled) as acquired:
            if not acquired:
                logger.info("another crawl is running, skip this cycle")
                return
            ... do the crawl ...

    Args:
        lock_path: lock file path (created if missing)
        enabled: when False the mutex is disabled and access is always granted

    Yields:
        True  = lock acquired (or mutex disabled), safe to proceed
        False = lock held by another task, caller should skip this cycle
    """
    if not enabled:
        yield True
        return

    key = os.path.abspath(lock_path)
    held = _held_set()
    if key in held:
        # Same-thread re-entrancy: outer scope already holds it, do not self-lock
        yield True
        return

    fd: Optional[int] = None
    try:
        try:
            fd = os.open(key, os.O_CREAT | os.O_RDWR, 0o644)
        except OSError as exc:
            # Lock file not writable: degrade to no mutex rather than block work
            logger.warning("cannot open lock file %s: %s; running without mutex", key, exc)
            yield True
            return

        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            logger.info("another crawl task is running (lock %s held); skipping this cycle", key)
            yield False
            return

        # Record the owner so ops can tell who is holding the lock
        try:
            os.ftruncate(fd, 0)
            stamp = time.strftime("%Y-%m-%d %H:%M:%S")
            os.write(fd, f"pid={os.getpid()} tid={threading.get_ident()} at={stamp}".encode("utf-8"))
            os.fsync(fd)
        except OSError:
            pass

        held.add(key)
        try:
            yield True
        finally:
            held.discard(key)
            try:
                fcntl.flock(fd, fcntl.LOCK_UN)
            except OSError:
                pass
    finally:
        if fd is not None:
            try:
                os.close(fd)
            except OSError:
                pass
