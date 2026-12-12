"""Unit tests for line-trigger setups getting a WAIT branch (Nov 28).

A line-trigger setup in `watching` status was invisible in the report
while waiting: it was evaluated every run but had no WAIT branch (only
price and limit entries did). The user (Nov 28 10:52 PT): "Couldn't it be
mostly the same except trigger is 'close under trend'?"

The fix (Nov 28): a line setup in watching gets a WAIT state line and
waiting block, mostly the same as a price entry, except the trigger is
the line condition instead of a price. The state line reads
`**WAIT:** BTC short — 4h close below the line` (no @price; there is
no single price for a line). The waiting block shows Trigger (the line
condition), Current, and TP/Exit only when present. No Status line, no
line-value line. A setup that already has an ERROR item this run
(pairing refusal or market-close trigger) is skipped from WAIT, so the
ERROR item is its only report presence (the ERROR-never-also-in-WAIT
invariant).

Run from the trading goal dir:
    python3 tests/test_line_wait_branch.py
"""
import datetime as dt
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _harness import load_monitor, make_ctx

monitor = load_monitor()
import report as reporter  # noqa: E402  (lib/report.py, the Reporter; `report` is a local here)


def utc(y, m, d, hh, mm):
    return dt.datetime(y, m, d, hh, mm, tzinfo=dt.timezone.utc)


def fake_ctx(now_utc, waiting=None, exits=None, live=None, skipped=None,
             error_items=None, checker_cache=None):
    # A real RunContext (a superset of the old SimpleNamespace fake);
    # the render functions only read now, venues, and the lists.
    return make_ctx(now_utc, waiting=waiting or [], exits=exits or [],
                    live=live or [], skipped=skipped or [],
                    error_items=error_items or [],
                    checker_cache=checker_cache or {})


def line_wait(**overrides):
    """A line-setup waiting entry, as the main loop appends it."""
    entry = {
        "ticker": "BTC", "direction": "short", "venue": "Bitunix",
        "setup_id": "btc-short-20261128", "wait_kind": "line",
        "trigger": "4h close below the line", "tp": None, "exit": None,
        "now_price": 58831.12,
    }
    entry.update(overrides)
    return entry


def price_wait(**overrides):
    """A price-entry waiting entry, as the main loop appends it."""
    entry = {
        "ticker": "LTCUSDT", "direction": "long", "venue": "Bitunix",
        "setup_id": "ltc-long-entry4557-20261127", "wait_kind": "price",
        "limit": 45.57, "trigger": "4h close above 45.57", "tp": 46.9,
        "exit": "4h close below 44.05", "now_price": 43.7,
    }
    entry.update(overrides)
    return entry


class TestLineWaitStateLine(unittest.TestCase):
    def test_line_wait_state_line_no_at_price(self):
        # A line setup's WAIT item carries the trigger text, not @price.
        ctx = fake_ctx(utc(2026, 11, 28, 18, 1), waiting=[line_wait()])
        report = reporter.render_report(ctx)
        self.assertIn("**WAIT:** BTC short — 4h close below the line",
                      report)
        wait_line = report.split("**WAIT:**")[1].split("\n")[0]
        self.assertNotIn("@", wait_line)

    def test_price_wait_state_line_unchanged(self):
        # A price entry still renders exactly as before.
        ctx = fake_ctx(utc(2026, 11, 28, 18, 1), waiting=[price_wait()])
        report = reporter.render_report(ctx)
        self.assertIn("**WAIT:** LTCUSDT long @45.57", report)

    def test_mixed_wait_state_line(self):
        # Price, limit, and line setups all list in the WAIT section.
        ctx = fake_ctx(utc(2026, 11, 28, 18, 1),
                       waiting=[price_wait(), line_wait()])
        report = reporter.render_report(ctx)
        self.assertIn(
            "**WAIT:** LTCUSDT long @45.57, BTC short — 4h close below the line",
            report)


class TestLineWaitBlock(unittest.TestCase):
    def test_line_wait_block_trigger_current_no_tp_no_exit(self):
        # No TP, no exit: header + Trigger + Current only. No Limit
        # line, no Status line, no line-value line.
        block = reporter.render_block(line_wait(), "wait")
        lines = block.splitlines()
        self.assertEqual(lines[0], "**BTC short — Bitunix (waiting)**")
        self.assertEqual(lines[1], "Trigger: 4h close below the line")
        self.assertEqual(lines[2], "Current: 58831.12")
        self.assertEqual(len(lines), 3)
        self.assertNotIn("Limit:", block)
        self.assertNotIn("Status:", block)

    def test_line_wait_block_with_tp_and_exit(self):
        # A line setup with a TP and an exit renders those lines.
        block = reporter.render_block(
            line_wait(tp=41.08, exit="1h close above 44.5"), "wait")
        lines = block.splitlines()
        self.assertEqual(lines[0], "**BTC short — Bitunix (waiting)**")
        self.assertEqual(lines[1], "Trigger: 4h close below the line")
        self.assertEqual(lines[2], "Current: 58831.12")
        self.assertEqual(lines[3], "TP: 41.08")
        self.assertEqual(lines[4], "Exit: 1h close above 44.5")
        self.assertEqual(len(lines), 5)

    def test_price_wait_block_unchanged(self):
        # A price entry's waiting block is exactly as before.
        block = reporter.render_block(price_wait(), "wait")
        lines = block.splitlines()
        self.assertEqual(lines[0], "**LTCUSDT long — Bitunix (waiting)**")
        self.assertEqual(lines[1], "Trigger: 4h close above 45.57")
        self.assertEqual(lines[2], "Current: 43.7")
        self.assertEqual(lines[3], "TP: 46.9")
        self.assertEqual(lines[4], "Exit: 4h close below 44.05")
        self.assertEqual(len(lines), 5)


class TestLineWaitErrorGuard(unittest.TestCase):
    """The ERROR-never-also-in-WAIT invariant for line setups.

    A pairing refusal or market-close trigger keeps the setup watching
    but records an ERROR item; the main loop's line WAIT append skips
    any setup that already has an ERROR item this run, so the ERROR
    item is its only report presence. This runs the monitor in-process
    with a mocked checker (trigger fires, anchor-check refuses) and a
    mocked venue, and checks the report has ERROR but no WAIT for it.
    """

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.setup_dir = os.path.join(self.tmp.name, "setups")
        self.out_dir = os.path.join(self.tmp.name, "out")
        bitunix_dir = os.path.join(self.setup_dir, "bitunix", "setups")
        ibkr_dir = os.path.join(self.setup_dir, "ibkr", "setups")
        os.makedirs(bitunix_dir)
        os.makedirs(ibkr_dir)
        setup = {
            "id": "btc-short-test", "venue": "bitunix",
            "symbol": "BTCUSDT", "direction": "short",
            "timeframe": "4h", "line_timeframe": "4h",
            "line": {"kind": "ray", "scale": "log",
                     "anchor1": {"price": 55158.58,
                                 "time_utc": "2026-11-21 04:00"},
                     "anchor2": {"price": 57300.05,
                                 "time_utc": "2026-11-25 12:00"},
                     "log_slope_per_bar": 0.0014649687315064432},
            "chart_feed": "BITUNIX:BTCUSDT", "status": "watching",
            "trigger": "4h close below the line",
            "target": None, "exit": None, "stop": "none",
            "size": 0.017, "size_unit": "BTC",
            "created": "2026-11-28T10:07:52-08:00",
            "max_wait": "2 days", "category": "reps",
        }
        with open(os.path.join(bitunix_dir, "btc-short-test.json"),
                  "w", encoding="utf-8") as f:
            json.dump(setup, f)
        # The trigger fires, so do_entry runs; the anchor-check refuses,
        # so pairing fails and the setup stays watching with an ERROR item.
        # Per-run mocks (Dec 10): passed to monitor.run(), carried on
        # the RunContext.
        self.checker_mock = {
            "btc-short-test": {"status": "trigger",
                               "now_price": 58831.12},
            "btc-short-test:anchor-check": {"status": "anchor_refused"},
        }
        self.venue_mock = {
            "GET /api/v1/futures/account": {
                "code": 0, "data": {"marginCoin": "USDT"}},
            "GET /iserver/accounts": {
                "accounts": ["DUA190049"], "isPaper": True,
                "selectedAccount": "DUA190049"},
        }

    def tearDown(self):
        self.tmp.cleanup()

    def test_pairing_refusal_error_only_no_wait(self):
        handoff = monitor.run(
            utc(2026, 11, 28, 18, 1), dry_run=True,
            setup_dir=self.setup_dir, out_dir=self.out_dir,
            ignore_ibkr_file=os.path.join(self.tmp.name, "no-such-flag"),
            bitunix_defaults_file=os.path.join(self.tmp.name,
                                               "no-such-defaults"),
            checker_mock=self.checker_mock, venue_mock=self.venue_mock)
        report = handoff["report"] or ""
        self.assertIn("**ERROR:** BTC short", report)
        self.assertNotIn("**WAIT:**", report)
        self.assertNotIn("(waiting)", report)


if __name__ == "__main__":
    unittest.main(verbosity=2)
