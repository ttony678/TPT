"""Checker import path (batch 4): a checker only ever imports the lib/
beside it in its own repo.

Both checkers used to prefer <workspace>/goals/monitor/lib, outside
the repo, so a leftover copy there silently replaced deployed code.
Each test plants a decoy at that path and proves it never loads.

Run from the repo root:
    python3 execution/tests/test_checker_import_path.py
"""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _harness import ROOT

DECOY = "raise RuntimeError('OUTSIDE LIB LOADED')\n"


class TestCheckerImportPath(unittest.TestCase):
    def _import_with_decoy(self, venue):
        with tempfile.TemporaryDirectory(prefix="tpt-import-") as ws:
            # <ws>/apps/repo/<venue>: the old lookup resolved <ws> as
            # the workspace and tried <ws>/goals/monitor/lib first.
            repo = os.path.join(ws, "apps", "repo")
            ignore = shutil.ignore_patterns("__pycache__", "*.pyc")
            for name in (venue, "lib"):
                shutil.copytree(os.path.join(ROOT, name),
                                os.path.join(repo, name), ignore=ignore)
            outside = os.path.join(ws, "goals", "monitor", "lib")
            os.makedirs(outside)
            with open(os.path.join(outside, "instrument.py"), "w") as f:
                f.write(DECOY)
            code = ("import sys; sys.path.insert(0, sys.argv[1]); "
                    "import check_setup; "
                    "print(check_setup.instrument.__file__)")
            proc = subprocess.run(
                [sys.executable, "-c", code, os.path.join(repo, venue)],
                cwd=ws, capture_output=True, text=True, timeout=60)
            self.assertEqual(proc.returncode, 0, proc.stderr[-500:])
            self.assertEqual(
                os.path.realpath(proc.stdout.strip()),
                os.path.realpath(
                    os.path.join(repo, "lib", "instrument.py")))

    def test_bitunix_checker_ignores_outside_lib(self):
        self._import_with_decoy("bitunix")

    def test_ibkr_checker_ignores_outside_lib(self):
        self._import_with_decoy("ibkr")


if __name__ == "__main__":
    unittest.main()
