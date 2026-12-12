"""Run lock: one flock serializing the monitor run and creation-time
placement (Dec 11, 2026).

The monitor holds an exclusive flock on <state>/monitor.lock for its
whole run, so two overlapping runs can never place the same setup's
order twice (audit item 2). Creation-time placement
(execution/place.py) takes the same lock across its whole
read-place-writeback sequence, so it can never interleave with a
monitor run reading or writing the same setup file or placing for the
same slot. An flock (not a pidfile): the OS releases it if the holder
crashes.

Two acquisition styles, one mechanism:
  monitor:  timeout=0, non-blocking. Contention means another run is
            in progress; the second run exits skipped and silent.
  place.py: a bounded wait. Creation placement is interactive and a
            monitor run normally takes seconds, so it polls for the
            lock up to its bound, then declines to place (the
            monitor's next run retries a limit setup with no
            order_id). It never places unlocked.

Fail closed: when the lockfile cannot be created or opened, acquire
raises LockError. Callers must not proceed without the lock.
"""

import fcntl
import os
import time

LOCK_FILENAME = "monitor.lock"
# Batch E item 12: a dry run takes its OWN lock. It mutates no
# setup file and places no order, so it must never make a live
# run skip silently; two dry runs still serialize against each
# other, and dry-run output files are separate (monitor.py).
DRY_LOCK_FILENAME = "monitor-dry.lock"

# Poll interval while waiting for the lock (place.py). Short against a
# monitor run measured in seconds; the wait is bounded by the caller's
# timeout, never open-ended.
POLL_SECONDS = 0.25


class LockError(Exception):
    """The lockfile cannot be created or opened. Fail closed: never
    run or place without the lock."""


def acquire(hidden, timeout=0.0, filename=LOCK_FILENAME):
    """Acquire the exclusive run lock on <hidden>/monitor.lock.

    Returns the fd on success (release it with release()). Returns
    None when another holder still has the lock after `timeout`
    seconds of polling (timeout=0 is a single non-blocking attempt).
    Raises LockError when the lockfile cannot be created or opened
    (including a missing `hidden` directory; callers that want the
    directory created do it themselves, as the monitor run does).
    """
    lock_path = os.path.join(hidden, filename)
    try:
        fd = os.open(lock_path, os.O_RDWR | os.O_CREAT, 0o644)
    except OSError as e:
        raise LockError("cannot create run lock %s: %s" % (lock_path, e))
    deadline = time.monotonic() + max(0.0, timeout)
    while True:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return fd
        except BlockingIOError:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                os.close(fd)
                return None
            time.sleep(min(POLL_SECONDS, remaining))


def release(fd):
    """Release a run lock acquired by acquire()."""
    try:
        fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)
