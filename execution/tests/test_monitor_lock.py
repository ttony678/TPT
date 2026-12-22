#!/usr/bin/env python3
"""Tests for the monitor run lock (Item 2, Dec 11, 2026).

bin/monitor.py serializes runs with a non-blocking exclusive flock on
<hidden>/monitor.lock, held for the whole run. A second run starting
while one holds the lock returns a skipped handoff: it places nothing,
writes no run log and no last-run.json (so it cannot clobber the
running run's handoff), and exits cleanly. The OS releases the lock if
the process crashes, unlike a pidfile.

Run from the trading goal dir:
    python3 tests/test_monitor_lock.py
"""
import datetime as dt
import fcntl
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _harness import load_monitor  # noqa: E402

monitor = load_monitor()

VENUE_MOCK = {
    "GET /api/v1/futures/account": {"code": 0,
                                    "data": {"marginCoin": "USDT"}},
    "GET /iserver/accounts": {"accounts": ["DUA190049"], "isPaper": True,
                              "selectedAccount": "DUA190049"},
}


def utc(y, m, d, hh, mm):
    return dt.datetime(y, m, d, hh, mm, tzinfo=dt.timezone.utc)


def co(status, now_price, **kw):
    """A checker-mock output (the shape run_scenario's co() builds)."""
    o = {"status": status, "now_price": now_price,
         "now_price_asof": dt.datetime.now(dt.timezone.utc).strftime(
                        "%Y-%m-%dT%H:%M:%SZ"), "close": now_price,
         "timeframe": "30m",
         "watermark": {"trigger": {"newest_open_utc": "2026-12-11T01:30:00Z"},
                       "exit": {"newest_open_utc": "2026-12-11T01:30:00Z"}},
         "report_bar": {"timeframe": "30m", "window": "5:30 PM - 6:00 PM"}}
    o.update(kw)
    return o


def trigger_setup(**overrides):
    """A watching line-trigger setup that would place on a trigger."""
    s = {"id": "btc-long-line", "venue": "bitunix", "symbol": "BTCUSDT",
         "direction": "long", "timeframe": "30m", "line_timeframe": "30m",
         "line": {"kind": "ray", "scale": "log",
                  "anchor1": {"price": 47000.0,
                              "time_utc": "2026-12-09 00:00"},
                  "anchor2": {"price": 47000.0,
                              "time_utc": "2026-12-09 04:00"},
                  "log_slope_per_bar": 0.0},
         "chart_feed": "BITUNIX:BTCUSDT", "status": "watching",
         "target": 50000, "exit": {"price": 46000, "timeframe": "1d"},
         "stop": "none", "size": 0.02, "size_unit": "BTC",
         "created": "2026-12-09T10:00:00-08:00",
         "max_wait": "2 days", "category": "reps"}
    s.update(overrides)
    return s


class LockTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="lock-test-")
        self.setup_dir = os.path.join(self.tmp.name, "setups")
        self.out_dir = os.path.join(self.tmp.name, "out")
        bitunix_dir = os.path.join(self.setup_dir, "bitunix", "setups")
        ibkr_dir = os.path.join(self.setup_dir, "ibkr", "setups")
        os.makedirs(bitunix_dir)
        os.makedirs(ibkr_dir)
        self.bitunix_dir = bitunix_dir
        # IBKR paused by flag, so the run never touches the IBKR venue.
        self.flag = os.path.join(self.tmp.name, "ignore-ibkr")
        with open(self.flag, "w", encoding="utf-8") as f:
            f.write("")
        self.checker_mock = {}
        self.venue_mock = dict(VENUE_MOCK)

    def tearDown(self):
        self.tmp.cleanup()

    def write_setup(self, setup):
        with open(os.path.join(self.bitunix_dir, setup["id"] + ".json"),
                  "w", encoding="utf-8") as f:
            json.dump(setup, f)

    def run_monitor(self, now_utc):
        return monitor.run(
            now_utc, dry_run=True,
            setup_dir=self.setup_dir, out_dir=self.out_dir,
            ignore_ibkr_file=self.flag,
            bitunix_defaults_file=os.path.join(self.tmp.name,
                                               "no-such-defaults"),
            checker_mock=self.checker_mock, venue_mock=self.venue_mock,
            lock_timeout=0.2)

    def test_second_run_skipped_while_lock_held(self):
        # A setup that WOULD place on this run (trigger + anchor ok).
        self.write_setup(trigger_setup())
        self.checker_mock = {
            "btc-long-line": co("trigger", 47100.0),
            "btc-long-line:anchor-check": {"status": "anchor_ok"},
        }
        os.makedirs(self.out_dir, exist_ok=True)
        # Dry runs take their own lock (Batch E item 12).
        lock_path = os.path.join(self.out_dir, "monitor-dry.lock")
        fd = os.open(lock_path, os.O_RDWR | os.O_CREAT, 0o644)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            handoff = self.run_monitor(utc(2026, 12, 11, 2, 1))
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
            os.close(fd)
        self.assertTrue(handoff.get("skipped"))
        # Batch F item 21: past the bounded wait the skip is loud.
        self.assertIn("lock still held", handoff["reason"])
        self.assertEqual(len(handoff["errors"]), 1)
        # No report, no handoff file, no run log: nothing was placed
        # and nothing of the running run's output was clobbered.
        self.assertNotIn("report", handoff)
        self.assertNotIn("dry_run_actions", handoff)
        self.assertFalse(os.path.exists(
            os.path.join(self.out_dir, "last-run.json")))
        self.assertFalse(os.path.exists(
            os.path.join(self.out_dir, "last-run-dry.json")))
        self.assertEqual(sorted(os.listdir(self.out_dir)),
                         ["monitor-dry.lock"])
        # The setup file is untouched: no order id was written.
        with open(os.path.join(self.bitunix_dir, "btc-long-line.json"),
                  encoding="utf-8") as f:
            self.assertNotIn("order_id", json.load(f))
        # Premise check: unlocked, the same setup DOES place, so the
        # skipped run above is not vacuous.
        handoff = self.run_monitor(utc(2026, 12, 11, 2, 31))
        actions = [a["action"] for a in handoff["dry_run_actions"]]
        self.assertTrue(any(a.startswith("place market order")
                            for a in actions))

    def test_two_sequential_runs_both_succeed(self):
        self.write_setup(trigger_setup())
        self.checker_mock = {
            "btc-long-line": co("no_trigger", 47100.0),
            "btc-long-line:anchor-check": {"status": "anchor_ok"},
        }
        first = self.run_monitor(utc(2026, 12, 11, 2, 1))
        second = self.run_monitor(utc(2026, 12, 11, 2, 31))
        self.assertNotIn("skipped", first)
        self.assertNotIn("skipped", second)
        self.assertTrue(os.path.exists(
            os.path.join(self.out_dir, "last-run-dry.json")))
        self.assertFalse(os.path.exists(
            os.path.join(self.out_dir, "last-run.json")))

    def test_lock_released_after_exception(self):
        # A crash inside the run must not leave the lock held: the
        # next run starts normally.
        with mock.patch.object(monitor, "_run_inner",
                               side_effect=RuntimeError("boom")):
            with self.assertRaises(RuntimeError):
                self.run_monitor(utc(2026, 12, 11, 2, 1))
        handoff = self.run_monitor(utc(2026, 12, 11, 2, 31))
        self.assertNotIn("skipped", handoff)

    def test_lockfile_uncreatable_fails_closed(self):
        # The lock must fail closed: when the lockfile cannot be
        # created, the run raises instead of running unlocked.
        with self.assertRaises(monitor.SystemicError):
            monitor._acquire_run_lock(
                os.path.join(self.tmp.name, "not-a-dir"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
