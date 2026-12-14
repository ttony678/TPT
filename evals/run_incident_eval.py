#!/usr/bin/env python3
"""Incident/revert eval runner (ADR-0021).

For each registered incident: copy the repo to a temp dir, apply
the minimal revert that reintroduces the bug, run only the
expected test file(s). Caught = tests fail with the bug back.
Escaped = tests pass, meaning the suite no longer guards that
incident. The real tree is never modified.

Exit 0 when every incident is caught, 1 on any escape, 2 on a
stale revert patch or runner error (named, fail loud).

Usage: python3 evals/run_incident_eval.py [--only <incident-id>]
"""

import os
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from incidents import INCIDENTS

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
IGNORE = shutil.ignore_patterns(".git", "data", "__pycache__",
                                "*.pyc", ".pytest_cache")
TEST_TIMEOUT = 300


class StalePatch(Exception):
    pass


def apply_revert(tree, incident):
    for rel, fixed, buggy in incident["revert"]:
        path = os.path.join(tree, rel)
        with open(path) as f:
            text = f.read()
        count = text.count(fixed)
        if count != 1:
            raise StalePatch(
                "%s: revert snippet in %s matches %d times, "
                "expected exactly 1; update evals/incidents.py"
                % (incident["id"], rel, count))
        with open(path, "w") as f:
            f.write(text.replace(fixed, buggy))


def run_incident(incident):
    """Returns (caught, detail). Raises StalePatch."""
    with tempfile.TemporaryDirectory(prefix="tpt-incident-") as tmp:
        tree = os.path.join(tmp, "repo")
        shutil.copytree(ROOT, tree, ignore=IGNORE)
        apply_revert(tree, incident)
        failures = []
        for rel in incident["tests"]:
            proc = subprocess.run(
                [sys.executable, os.path.join(tree, rel)],
                cwd=tree, capture_output=True, text=True,
                timeout=TEST_TIMEOUT)
            if proc.returncode != 0:
                tail = (proc.stdout + proc.stderr).strip().splitlines()
                failures.append("%s: %s" % (
                    rel, tail[-1][:160] if tail else "exit %d"
                    % proc.returncode))
        if failures:
            return True, "; ".join(failures)
        return False, "expected tests passed with the bug reintroduced"


def main(argv):
    only = None
    if len(argv) == 3 and argv[1] == "--only":
        only = argv[2]
    elif len(argv) != 1:
        print(__doc__)
        return 2
    selected = [i for i in INCIDENTS if only is None or i["id"] == only]
    if not selected:
        print("no incident with id %r" % only)
        return 2
    caught = 0
    print("%-42s %-8s %s" % ("incident", "result", "detail"))
    for incident in selected:
        try:
            ok, detail = run_incident(incident)
        except StalePatch as e:
            print("%-42s %-8s %s" % (incident["id"], "STALE", e))
            return 2
        except subprocess.TimeoutExpired:
            print("%-42s %-8s test timeout" % (incident["id"], "ERROR"))
            return 2
        caught += ok
        print("%-42s %-8s %s" % (incident["id"],
                                 "caught" if ok else "ESCAPED", detail))
    print("catch rate: %d/%d" % (caught, len(selected)))
    return 0 if caught == len(selected) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
