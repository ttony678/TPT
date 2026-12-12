#!/usr/bin/env python3
"""Deploy pull: update this clone under the monitor run lock.

A `git pull` landing during a monitor run creates a mixed-version
run: the monitor process keeps the code it loaded, while checker
subprocesses spawned mid-run load the new code. This script takes
the same run lock the monitor and creation-time placement hold
(data/state/monitor.lock, lib/runlock.py) with a bounded wait, runs
`git pull --ff-only` in the repo root, and releases the lock on
every path, so a deploy can never interleave with a run.

Fail closed: no lock, no pull. If the lock is still held past the
bound, or the lockfile cannot be created, nothing is pulled and the
exit is non-zero with a clear message. A pull failure is reported
(git's own output, then a summary line) and the lock is still
released.

Generic enough for a mirror deployment: paths derive from this
file's location; no host, chat, or account specifics.

Usage:
  deploy_pull.py [--lock-dir DIR] [--lock-timeout SECONDS]
                 [--repo-root DIR]
  The flags are testing seams; defaults are the repo root, its
  data/state dir, and LOCK_TIMEOUT_SECONDS.
"""

import argparse
import os
import subprocess
import sys

EXECUTION_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(EXECUTION_DIR)
sys.path.insert(0, os.path.join(ROOT, "lib"))
import runlock  # noqa: E402  (lib/runlock.py, the run lock)

# How long a deploy waits for the run lock before declining to pull.
# Same bound and reasoning as creation-time placement: a monitor run
# normally takes seconds, and 120s covers a slow run (one checker
# subprocess alone may take up to its 120s timeout). Past the bound
# something is hung; retry the deploy rather than pulling unlocked.
LOCK_TIMEOUT_SECONDS = 120.0


def deploy_pull(repo_root=None, lock_dir=None, lock_timeout=None,
                runner=subprocess.run):
    """Pull under the run lock. Returns an exit code: 0 pulled,
    1 lock still held past the bound (nothing pulled), 2 lockfile
    unusable (nothing pulled), otherwise git's exit code."""
    repo_root = repo_root or ROOT
    lock_dir = lock_dir or os.path.join(repo_root, "data", "state")
    timeout = LOCK_TIMEOUT_SECONDS if lock_timeout is None else lock_timeout
    try:
        os.makedirs(lock_dir, exist_ok=True)
        lock_fd = runlock.acquire(lock_dir, timeout=timeout)
    except (runlock.LockError, OSError) as e:
        print("deploy pull: cannot acquire monitor lock in %s: %s; "
              "not pulling without the monitor lock" % (lock_dir, e),
              file=sys.stderr)
        return 2
    if lock_fd is None:
        print("deploy pull: monitor lock still held after waiting %gs; "
              "not pulling (a run is in progress or hung); retry"
              % timeout, file=sys.stderr)
        return 1
    try:
        try:
            result = runner(["git", "-C", repo_root,
                             "pull", "--ff-only"])
        except OSError as e:
            print("deploy pull: could not run git: %s" % e,
                  file=sys.stderr)
            return 2
        if result.returncode != 0:
            print("deploy pull: git pull --ff-only failed (exit %d)"
                  % result.returncode, file=sys.stderr)
            return result.returncode
        print("deploy pull: up to date with origin (pulled under the "
              "monitor run lock)")
        return 0
    finally:
        runlock.release(lock_fd)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--lock-dir", default=None,
                    help="run-lock directory (testing only)")
    ap.add_argument("--lock-timeout", type=float, default=None,
                    help="lock wait bound in seconds (testing only)")
    ap.add_argument("--repo-root", default=None,
                    help="repo root to pull in (testing only)")
    args = ap.parse_args(argv)
    return deploy_pull(repo_root=args.repo_root, lock_dir=args.lock_dir,
                       lock_timeout=args.lock_timeout)


if __name__ == "__main__":
    sys.exit(main())
