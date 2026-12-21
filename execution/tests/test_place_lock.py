#!/usr/bin/env python3
"""Tests for creation-time placement taking the monitor run lock.

execution/place.py acquires the same flock the monitor holds for its
whole run ($TPT_HOME/state/monitor.lock, lib/runlock.py) before it reads
the setup, and holds it across the read-place-writeback sequence, so
creation placement can never interleave with a monitor run. It waits
for the lock up to a bounded timeout (a monitor run normally takes
seconds); past the bound, or when the lockfile cannot be created, it
places nothing, leaves the setup file untouched, and reports the
deferral in the JSON result (the monitor's next run retries a limit
setup with no order_id). Dry-run takes the lock too. Tests pass a
short bound so the suite stays fast.

Run:
    python3 tests/test_place_lock.py
"""
import json
import os
import sys
import threading
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _harness import FakeBroker, load_monitor  # noqa: E402
import test_entry_refactor as ter  # noqa: E402
import test_place_cli as tpc  # noqa: E402

monitor = load_monitor()
import place  # noqa: E402  (execution/place.py)
import runlock  # noqa: E402  (lib/runlock.py)

NOW = ter.utc(2026, 12, 9, 13, 0)


class PlaceLockTests(tpc.CliCase):
    def hold_lock(self, filename=None):
        """Hold the run lock from this process (a separate fd, so
        flock contention is real, in-process and cross-process)."""
        os.makedirs(self.lock_dir, exist_ok=True)
        fd = runlock.acquire(
            self.lock_dir, timeout=0,
            filename=filename or runlock.LOCK_FILENAME)
        self.assertIsNotNone(fd)
        self.addCleanup(self._release_quietly, fd)
        return fd

    @staticmethod
    def _release_quietly(fd):
        try:
            runlock.release(fd)
        except OSError:
            pass

    def place_in_process(self, path, setup, fb=None, **kw):
        kw.setdefault("lock_dir", self.lock_dir)
        return place.place_setup(
            path, now=NOW, checker_mock=tpc.limit_checker(setup),
            venue_mock=dict(tpc.CATCH_ALL),
            ignore_ibkr_file=self.no_flag,
            bitunix_defaults_file=self.defaults,
            brokers={"bitunix": fb or FakeBroker()}, **kw)

    def test_lock_free_places_and_releases(self):
        s = ter.limit_setup()
        path = self.write(s)
        code, out = self.place_in_process(path, s)
        self.assertEqual((code, out["result"]), (0, "placed"))
        self.assertTrue(os.path.exists(
            os.path.join(self.lock_dir, "monitor.lock")))
        # Released on the success path: the lock is free again.
        fd = runlock.acquire(self.lock_dir, timeout=0)
        self.assertIsNotNone(fd)
        runlock.release(fd)

    def test_waits_for_lock_then_places(self):
        s = ter.limit_setup()
        path = self.write(s)
        fd = self.hold_lock()
        timer = threading.Timer(0.4, runlock.release, args=(fd,))
        start = time.monotonic()
        timer.start()
        try:
            code, out = self.place_in_process(path, s, lock_timeout=5.0)
        finally:
            timer.join()
        elapsed = time.monotonic() - start
        self.assertEqual((code, out["result"]), (0, "placed"))
        self.assertGreaterEqual(elapsed, 0.35)  # it really waited
        self.assertEqual(json.loads(self.read(path))["order_id"],
                         "fake-order")

    def test_lock_held_past_bound_defers_without_touching_anything(self):
        s = ter.limit_setup()
        path = self.write(s)
        before = self.read(path)
        self.hold_lock()
        fb = FakeBroker()
        start = time.monotonic()
        code, out = self.place_in_process(path, s, fb=fb, lock_timeout=0.3)
        elapsed = time.monotonic() - start
        self.assertEqual((code, out["result"]), (1, "not_placed"))
        self.assertIn("monitor lock", out["reason"])
        self.assertIn("deferred to the monitor's next run", out["reason"])
        self.assertFalse(out["saved"])
        self.assertEqual(self.read(path), before)
        self.assertEqual(fb.names(), [])  # exchange never touched
        self.assertLess(elapsed, 5.0)  # bounded wait, suite stays fast

    def test_uncreatable_lockfile_fails_closed(self):
        s = ter.limit_setup()
        path = self.write(s)
        before = self.read(path)
        # monitor.lock as a directory: the lockfile cannot be opened.
        os.makedirs(os.path.join(self.lock_dir, "monitor.lock"))
        fb = FakeBroker()
        code, out = self.place_in_process(path, s, fb=fb, lock_timeout=0.3)
        self.assertEqual((code, out["result"]), (2, "error"))
        self.assertIn("not placing without the monitor lock", out["reason"])
        self.assertFalse(out["saved"])
        self.assertEqual(self.read(path), before)
        self.assertEqual(fb.names(), [])

    def test_dry_run_takes_the_lock_too(self):
        # Batch F item 21: dry-run takes the DRY lock, so it can
        # never block a live monitor run; it still serializes
        # against other dry runs.
        s = ter.limit_setup()
        path = self.write(s)
        before = self.read(path)
        self.hold_lock(filename="monitor-dry.lock")
        code, out = self.place_in_process(
            path, s, dry_run=True, lock_timeout=0.3)
        self.assertEqual((code, out["result"]), (1, "not_placed"))
        self.assertIn("monitor lock", out["reason"])
        self.assertEqual(self.read(path), before)

    def test_lock_released_on_error_path(self):
        path = os.path.join(self.dir, "broken.json")
        with open(path, "w") as f:
            f.write("{not json")
        code, out = place.place_setup(
            path, now=NOW, checker_mock={}, venue_mock=dict(tpc.CATCH_ALL),
            ignore_ibkr_file=self.no_flag,
            bitunix_defaults_file=self.defaults, lock_dir=self.lock_dir)
        self.assertEqual((code, out["result"]), (2, "error"))
        fd = runlock.acquire(self.lock_dir, timeout=0)
        self.assertIsNotNone(fd)  # released despite the error
        runlock.release(fd)

    def test_cli_lock_timeout_reports_deferral_in_json(self):
        s = ter.limit_setup()
        path = self.write(s)
        before = self.read(path)
        self.hold_lock()  # held by this process; the CLI is another
        code, out = self.cli(path, tpc.limit_checker(s), lock_timeout=0.3)
        self.assertEqual((code, out["result"]), (1, "not_placed"))
        self.assertIn("monitor lock", out["reason"])
        self.assertIn("deferred to the monitor's next run", out["reason"])
        self.assertEqual(out["setup_id"], s["id"])
        self.assertEqual(self.read(path), before)


if __name__ == "__main__":
    unittest.main(verbosity=2)
