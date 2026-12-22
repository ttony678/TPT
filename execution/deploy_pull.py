#!/usr/bin/env python3
"""Deploy pull: update this clone under the monitor run lock.

A `git pull` landing during a monitor run creates a mixed-version
run: the monitor process keeps the code it loaded, while checker
subprocesses spawned mid-run load the new code. This script takes
the same run lock the monitor and creation-time placement hold
($TPT_HOME/state/monitor.lock, lib/runlock.py) with a bounded wait, runs
`git pull --ff-only` in the repo root, and releases the lock on
every path, so a deploy can never interleave with a run.

Fail closed: no lock, no pull. If the lock is still held past the
bound, or the lockfile cannot be created, nothing is pulled and the
exit is non-zero with a clear message. A pull failure is reported
(git's own output, then a summary line) and the lock is still
released. Batch F item 21: every git call is time-bounded with
terminal prompts disabled (a hung pull must not hold the run lock
forever), and the clone must be on main with a clean tree before
the pull and verified again after; anything else refuses loudly
instead of deploying onto a branch or over local edits.

Generic enough for a mirror deployment: the clone is TPT_REPO
when set (validated, ADR-0031), else derived from this file's
location; no host, chat, or account specifics.

Usage:
  deploy_pull.py [--lock-dir DIR] [--lock-timeout SECONDS]
                 [--repo-root DIR]
  The flags are testing seams; defaults are TPT_REPO / the repo
  root (code),
  $TPT_HOME/state for the lock, and LOCK_TIMEOUT_SECONDS. The lock
  lives with the user files, not the repo (ADR-0025), so a deploy
  pull and a monitor run still serialize on the same lock.
"""

import argparse
import os
import subprocess
import sys

EXECUTION_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(EXECUTION_DIR)
sys.path.insert(0, os.path.join(ROOT, "lib"))
import paths  # noqa: E402  (lib/paths.py, TPT_HOME resolver)
import runlock  # noqa: E402  (lib/runlock.py, the run lock)

# How long a deploy waits for the run lock before declining to pull.
# Same bound and reasoning as creation-time placement: a monitor run
# normally takes seconds, and 120s covers a slow run (one checker
# subprocess alone may take up to its 120s timeout). Past the bound
# something is hung; retry the deploy rather than pulling unlocked.
LOCK_TIMEOUT_SECONDS = 120.0

# Bound on each git invocation under the lock. A pull that cannot
# finish in a minute is hung (network/credential prompt); prompts
# are disabled outright via GIT_TERMINAL_PROMPT=0.
GIT_TIMEOUT_SECONDS = 60.0


def deploy_pull(repo_root=None, lock_dir=None, lock_timeout=None,
                runner=subprocess.run, git_timeout=None):
    """Pull under the run lock. Returns an exit code: 0 pulled,
    1 lock still held past the bound (nothing pulled), 2 lockfile
    unusable / wrong branch / dirty tree / git timeout (nothing
    pulled, or pulled-but-unverified reported loudly), otherwise
    git's exit code."""
    if not repo_root:
        try:
            repo_root = paths.tpt_repo()
        except paths.TptRepoError as e:
            print("deploy pull: %s; not pulling" % e,
                  file=sys.stderr)
            return 2
    lock_dir = lock_dir or paths.state_dir()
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
    git_timeout = GIT_TIMEOUT_SECONDS if git_timeout is None \
        else git_timeout
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0")

    def git(*args, capture=False):
        return runner(["git", "-C", repo_root] + list(args),
                      timeout=git_timeout, env=env,
                      stdin=subprocess.DEVNULL,
                      capture_output=capture, text=capture)

    def verify(where):
        """(ok, problem): on main, clean tree."""
        branch = git("rev-parse", "--abbrev-ref", "HEAD",
                     capture=True)
        name = (branch.stdout or "").strip() \
            if branch.returncode == 0 else ""
        if name != "main":
            return False, ("%s: clone is on branch %r, not main; "
                           "refusing to deploy" % (where, name or "?"))
        status = git("status", "--porcelain", capture=True)
        if status.returncode != 0:
            return False, ("%s: git status failed (exit %d)"
                           % (where, status.returncode))
        if (status.stdout or "").strip():
            return False, ("%s: working tree is dirty; refusing to "
                           "deploy over local edits:\n%s"
                           % (where, status.stdout.strip()[:500]))
        return True, None

    try:
        try:
            ok, problem = verify("before pull")
            if not ok:
                print("deploy pull: %s" % problem, file=sys.stderr)
                return 2
            result = git("pull", "--ff-only")
        except subprocess.TimeoutExpired:
            print("deploy pull: git timed out after %gs under the "
                  "run lock; nothing deployed, lock released"
                  % git_timeout, file=sys.stderr)
            return 2
        except OSError as e:
            print("deploy pull: could not run git: %s" % e,
                  file=sys.stderr)
            return 2
        if result.returncode != 0:
            print("deploy pull: git pull --ff-only failed (exit %d)"
                  % result.returncode, file=sys.stderr)
            return result.returncode
        try:
            ok, problem = verify("after pull")
        except (subprocess.TimeoutExpired, OSError) as e:
            print("deploy pull: pulled, but post-pull verification "
                  "failed to run: %s" % e, file=sys.stderr)
            return 2
        if not ok:
            print("deploy pull: pulled, but verification failed: %s"
                  % problem, file=sys.stderr)
            return 2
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
