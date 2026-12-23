#!/usr/bin/env python3
"""Unit tests for the line-limit entry type (Dec 9, 2026).

A line-limit setup carries a trend line (anchors + timeframe) and a
direction, like a line setup. Instead of entering on a candle close
beyond the line, the system places a LIMIT order exactly on the line's
value at the current (forming) bar and moves it when a new bar opens.
The limit fills on any touch, including a wick. If price is already
at the line when the setup is created, the limit fills immediately on
the next run (the fill is detected the same way as a plain limit). It
inherits max_wait (expiration), target, exit, and stop exactly like
the other entry types. Bitunix only. The line value is the ray at the
current bar's open, so it is stable while a bar is forming and steps
only on a new bar: a 4h line adjusts at most once per 4h bar (every
8 monitor polls), 1h every 2 polls, 30m every poll.

Checker (Bitunix check_setup.py):
  - reports `no_trigger` with `line_limit_price` (the ray value at
    the current bar's open, rounded magnitude-aware: 4 decimals
    at/above $0.01, more below it) and still evaluates the exit.
  - anchor_check verifies the `line_limit` line's anchors, same as a
    line trigger's. The 1d line rule does NOT apply (it is about
    close-based triggers being noise; a line-limit has no close
    trigger).
  - `line`, `limit_price`, `trigger_price`, and `line_limit` are
    mutually exclusive; more than one is an error.

Monitor (monitor.py):
  - `entry_type` returns "line_limit".
  - A watching setup with no order_id places a limit at the checker's
    line_limit_price (pairing check, placement guard, cap, account
    state first, same guards as do_entry).
  - A watching setup with an open order moves the limit (cancel +
    replace) when the line value at the current bar differs from the
    stored line_limit_price; no move when it is unchanged (which is
    every poll inside a bar, since the checker value only steps on a
    new bar).
  - Fill detection is the plain limit flow: order FILLED + a position
    open -> in_trade (fill price recorded, exit watermark seeded).
  - Cancelled on the exchange -> trigger_failed, no auto-retry.
  - max_wait expiry cancels the open limit and expires the setup.
  - Waiting renders as a limit (state line @<price>, block
    "Limit: <price>"), the existing limit format, no report-format
    change.

All exchange calls are mocked/faked; no real orders, no live state.

Run from the trading goal dir:
    python3 tests/test_line_limit.py
"""
import datetime as dt
import json
import math
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _harness import (RecordingSigner, bitunix_broker, inject_broker, load_checker, load_monitor, make_ctx,
                      run_checker as harness_run_checker)

monitor = load_monitor()
import placement  # noqa: E402  (lib/placement.py)
import setup as store  # noqa: E402  (lib/setup.py, the Store + Setup)
import entry  # noqa: E402  (Dec 10 Entry abstraction; lib/ on sys.path via monitor)
BITUNIX = load_checker("bitunix")


def utc(y, m, d, hh, mm):
    return dt.datetime(y, m, d, hh, mm, tzinfo=dt.timezone.utc)


# ---------------------------------------------------------------- Checker

def line_limit_setup(**overrides):
    """A long BTC line-limit setup on 4h, flat line at 47000."""
    setup = {
        "id": "btc-long-ll-test", "symbol": "BTCUSDT", "venue": "bitunix",
        "direction": "long", "timeframe": "4h", "line_timeframe": "4h",
        "chart_feed": "BITUNIX:BTCUSDT", "anchor_check": "ok",
        "line_limit": {"kind": "ray", "scale": "log",
                       "anchor1": {"price": 47000.0,
                                   "time_utc": "2026-12-09 00:00"},
                       "anchor2": {"price": 47000.0,
                                   "time_utc": "2026-12-09 04:00"},
                       "log_slope_per_bar": 0.0},
        "target": 50000, "stop": "none", "size": 0.02,
        "exit": {"price": 46000, "timeframe": "1d"},
        "created": "2026-12-09T10:00:00-08:00", "category": "reps",
    }
    setup.update(overrides)
    return setup


def bitunix_bars(close=48000.0, timeframe="4h"):
    """Three bars at `timeframe`, newest first (4h newest opens
    2026-12-09 08:00 UTC; 1d newest opens 2026-12-08 00:00 UTC).
    Timeframe-spaced because the checker refuses non-contiguous
    bars (Batch G item 22)."""
    step = {"30m": 0.5, "1h": 1, "4h": 4, "1d": 24}[timeframe]
    base = (dt.datetime(2026, 12, 8, 0, 0, tzinfo=dt.timezone.utc)
            if timeframe == "1d" else
            dt.datetime(2026, 12, 9, 8, 0, tzinfo=dt.timezone.utc))
    return [{"open_utc": base - dt.timedelta(hours=step * i),
             "open": close, "high": close + 100.0, "low": close - 100.0,
             "close": close} for i in range(3)]


def run_checker(setup, patches=None, anchor_check=False):
    """Run the Bitunix checker's main() on `setup` with `patches` applied
    (module attribute -> replacement). Returns the parsed JSON output.
    Raises AssertionError if main() exits with an error."""
    return harness_run_checker(BITUNIX, setup, patches,
                               anchor_check=anchor_check)


def run_checker_error(setup, patches=None, anchor_check=False):
    """Run the checker expecting an error exit; returns the error JSON."""
    return harness_run_checker(BITUNIX, setup, patches, expect_exit=1,
                               anchor_check=anchor_check)


def std_patches():
    # "now" is fixed inside the 16:00 4h bar (18:01 UTC, Dec 9), so
    # checker runs are deterministic; per-test patches override it.
    return {
        "fetch_bars": lambda s, tf, src="spot", limit=10, end_time_s=None:
            bitunix_bars(timeframe=tf),
        "last_price_for_source": lambda s, src: 48050.0,
        # Venue quotePrecision (Dec 15, 2026): BTC 1, LTC 2, XRP 4;
        # sub-cent SHIB faked at 8. Never the network in tests.
        "quote_precision": lambda s: {"BTCUSDT": 1, "LTCUSDT": 2,
                                      "XRPUSDT": 4}.get(s, 8),
        "_utcnow": lambda: utc(2026, 12, 9, 18, 1),
    }


class TestCurrentBarOpen(unittest.TestCase):
    def test_4h_floors_within_bar(self):
        # Two instants inside the same 4h bar floor to the same open.
        self.assertEqual(BITUNIX.current_bar_open(utc(2026, 12, 9, 18, 1), "4h"),
                         utc(2026, 12, 9, 16, 0))
        self.assertEqual(BITUNIX.current_bar_open(utc(2026, 12, 9, 19, 59), "4h"),
                         utc(2026, 12, 9, 16, 0))

    def test_4h_steps_at_roll(self):
        self.assertEqual(BITUNIX.current_bar_open(utc(2026, 12, 9, 20, 0), "4h"),
                         utc(2026, 12, 9, 20, 0))

    def test_1h_and_30m_floor(self):
        self.assertEqual(BITUNIX.current_bar_open(utc(2026, 12, 9, 18, 31), "1h"),
                         utc(2026, 12, 9, 18, 0))
        self.assertEqual(BITUNIX.current_bar_open(utc(2026, 12, 9, 18, 31), "30m"),
                         utc(2026, 12, 9, 18, 30))
        self.assertEqual(BITUNIX.current_bar_open(utc(2026, 12, 9, 18, 1), "30m"),
                         utc(2026, 12, 9, 18, 0))

    def test_1d_floors_to_midnight(self):
        self.assertEqual(BITUNIX.current_bar_open(utc(2026, 12, 9, 18, 1), "1d"),
                         utc(2026, 12, 9, 0, 0))

    def test_1w_floors_to_monday(self):
        # 2026-12-09 is a Wednesday; the week opened Monday 2026-12-07.
        self.assertEqual(BITUNIX.current_bar_open(utc(2026, 12, 9, 18, 1), "1w"),
                         utc(2026, 12, 7, 0, 0))
        # Monday 00:00 is its own bar open.
        self.assertEqual(BITUNIX.current_bar_open(utc(2026, 12, 7, 0, 0), "1w"),
                         utc(2026, 12, 7, 0, 0))

    def test_line_value_at_current_bar_is_integer_position(self):
        # A sloped line's value at the current bar is the ray at the
        # integer bar position, not a fractional interpolation: with
        # anchor2 at 04:00 and slope 0.001 per 4h bar, the 16:00 bar
        # (3 bars after anchor2) is 47000 * exp(0.003), and the 20:00
        # bar (4 bars) is 47000 * exp(0.004).
        cfg = {"anchor2": {"price": 47000.0, "time_utc": "2026-12-09 04:00"},
               "log_slope_per_bar": 0.001}
        bar_open = BITUNIX.current_bar_open(utc(2026, 12, 9, 18, 1), "4h")
        self.assertEqual(bar_open, utc(2026, 12, 9, 16, 0))
        self.assertAlmostEqual(
            BITUNIX.line_value_at_instant(cfg, 4 * 3600, bar_open),
            47000.0 * math.exp(0.003), places=6)
        bar_open = BITUNIX.current_bar_open(utc(2026, 12, 9, 20, 0), "4h")
        self.assertAlmostEqual(
            BITUNIX.line_value_at_instant(cfg, 4 * 3600, bar_open),
            47000.0 * math.exp(0.004), places=6)


class TestCheckerLineLimit(unittest.TestCase):
    def test_flat_line_reports_no_trigger_with_price(self):
        out = run_checker(line_limit_setup(), std_patches())
        self.assertEqual(out["status"], "no_trigger")
        self.assertEqual(out.get("line_limit_price"), 47000.0)
        self.assertEqual(out.get("now_price"), 48050.0)

    def test_sloped_line_reports_current_bar_price(self):
        # The reported price is the ray at the CURRENT BAR's open, not
        # at the instant "now": with "now" fixed at 18:01 inside the
        # 16:00 4h bar, the value is the ray 3 bars after anchor2.
        setup = line_limit_setup()
        setup["line_limit"]["log_slope_per_bar"] = 0.001
        out = run_checker(setup, std_patches())
        self.assertEqual(out["status"], "no_trigger")
        self.assertEqual(out.get("line_limit_price"),
                         round(47000.0 * math.exp(0.003), 1))

    def test_line_limit_price_stable_within_bar(self):
        # Two evaluations at different instants inside the same 4h bar
        # report the IDENTICAL line_limit_price.
        setup = line_limit_setup()
        setup["line_limit"]["log_slope_per_bar"] = 0.001
        patches_a = std_patches()
        patches_a["_utcnow"] = lambda: utc(2026, 12, 9, 16, 1)
        patches_b = std_patches()
        patches_b["_utcnow"] = lambda: utc(2026, 12, 9, 19, 59)
        out_a = run_checker(setup, patches_a)
        out_b = run_checker(setup, patches_b)
        self.assertEqual(out_a.get("line_limit_price"),
                         out_b.get("line_limit_price"))
        self.assertEqual(out_a.get("line_limit_price"),
                         round(47000.0 * math.exp(0.003), 1))

    def test_line_limit_price_steps_on_bar_roll(self):
        # The next 4h bar reports a DIFFERENT line_limit_price.
        setup = line_limit_setup()
        setup["line_limit"]["log_slope_per_bar"] = 0.001
        patches_a = std_patches()
        patches_a["_utcnow"] = lambda: utc(2026, 12, 9, 19, 59)
        patches_b = std_patches()
        patches_b["_utcnow"] = lambda: utc(2026, 12, 9, 20, 0)
        out_a = run_checker(setup, patches_a)
        out_b = run_checker(setup, patches_b)
        self.assertNotEqual(out_a.get("line_limit_price"),
                            out_b.get("line_limit_price"))
        self.assertEqual(out_b.get("line_limit_price"),
                         round(47000.0 * math.exp(0.004), 1))

    def test_exit_still_evaluated(self):
        # Exit price 46000 on 1d; bars close at 45500 (below it for a
        # long) -> exit_hit True, even though there is no trigger.
        patches = std_patches()
        patches["fetch_bars"] = lambda s, tf, src="spot", limit=10, \
            end_time_s=None: bitunix_bars(close=45500.0, timeframe=tf)
        out = run_checker(line_limit_setup(), patches)
        self.assertEqual(out["status"], "no_trigger")
        self.assertTrue(out.get("exit_hit"))
        self.assertEqual(out.get("exit_price"), 46000.0)

    def test_1d_rule_does_not_apply(self):
        # A 1d setup with a line-limit on 1h is NOT refused: the 1d
        # line rule is about close-based triggers being noise, and a
        # line-limit has no close trigger.
        setup = line_limit_setup(timeframe="1d", line_timeframe="1h")
        out = run_checker(setup, std_patches())
        self.assertEqual(out["status"], "no_trigger")
        self.assertIn("line_limit_price", out)

    def test_dispatch_line_limit_plus_line_errors(self):
        setup = line_limit_setup()
        setup["line"] = dict(setup["line_limit"])
        out = run_checker_error(setup, std_patches())
        self.assertEqual(out["status"], "error")
        self.assertIn("multiple entry types", out["reason"])
        self.assertIn("line_limit", out["reason"])

    def test_dispatch_line_limit_plus_limit_price_errors(self):
        setup = line_limit_setup(limit_price=47000.0)
        out = run_checker_error(setup, std_patches())
        self.assertEqual(out["status"], "error")
        self.assertIn("multiple entry types", out["reason"])

    def test_dispatch_line_plus_limit_price_message_unchanged(self):
        # The legacy line + limit_price message is exact and unchanged.
        setup = line_limit_setup()
        setup.pop("line_limit")
        setup["line"] = {"kind": "ray", "scale": "log",
                         "anchor1": {"price": 47000.0,
                                     "time_utc": "2026-12-09 00:00"},
                         "anchor2": {"price": 47000.0,
                                     "time_utc": "2026-12-09 04:00"},
                         "log_slope_per_bar": 0.0}
        setup["limit_price"] = 47000.0
        out = run_checker_error(setup, std_patches())
        self.assertEqual(out["reason"],
                         "setup has both line and limit_price; never both")


class TestMagnitudeAwareRounding(unittest.TestCase):
    """Line-limit price rounding follows the venue quotePrecision
    (Dec 15, 2026), which keeps sub-cent precision where the venue
    allows it; round_price/price_decimals remain the display and
    anchor-comparison rule (audit item 8)."""

    def subcent_setup(self, price):
        setup = line_limit_setup(symbol="SHIBUSDT",
                                 chart_feed="BITUNIX:SHIBUSDT",
                                 target=0.0003,
                                 exit={"price": 0.0001, "timeframe": "1d"})
        setup["line_limit"]["anchor1"] = {
            "price": price, "time_utc": "2026-12-09 00:00"}
        setup["line_limit"]["anchor2"] = {
            "price": price, "time_utc": "2026-12-09 04:00"}
        return setup

    def test_subcent_line_value_keeps_precision(self):
        # 0.00015 rounded to 4 decimals was 0.0002 (a 33% error) and
        # anything below 0.00005 collapsed to 0.0. The flat sub-cent
        # line now reports its actual value.
        for price in (0.00015, 0.000123, 0.00005, 0.0000123):
            out = run_checker(self.subcent_setup(price), std_patches())
            self.assertEqual(out["status"], "no_trigger")
            self.assertEqual(out.get("line_limit_price"), price)
            self.assertGreater(out["line_limit_price"], 0)

    def test_at_or_above_one_cent_rounds_exactly_as_before(self):
        # The hard constraint: no behavior change at/above $0.01.
        # These pin the historical round(value, 4) output.
        round_price = BITUNIX.instrument.round_price
        for value in (0.01, 0.78324, 0.78326, 0.123456, 1.23456,
                      47000.123456, 47000.0):
            self.assertEqual(round_price(value, 4), round(value, 4))

    def test_rounding_rule_by_magnitude(self):
        price_decimals = BITUNIX.instrument.price_decimals
        self.assertEqual(price_decimals(47000.0, 4), 4)
        self.assertEqual(price_decimals(0.01, 4), 4)
        self.assertEqual(price_decimals(0.009, 4), 7)
        self.assertEqual(price_decimals(0.00015, 4), 8)
        self.assertEqual(price_decimals(0.000123, 4), 8)
        self.assertEqual(price_decimals(0.00005, 4), 9)


class TestCheckerLineLimitAnchorCheck(unittest.TestCase):
    def anchor_bars(self):
        # Bars whose OHLC matches the anchors to the cent: anchor1
        # 46000 at 2026-12-09 00:00 UTC, anchor2 47000 at 04:00 UTC.
        return [
            {"open_utc": utc(2026, 12, 9, 4, 0), "open": 47000.0,
             "high": 47000.0, "low": 47000.0, "close": 47000.0},
            {"open_utc": utc(2026, 12, 9, 0, 0), "open": 46000.0,
             "high": 46000.0, "low": 46000.0, "close": 46000.0},
        ]

    def test_anchor_check_verifies_line_limit(self):
        setup = line_limit_setup()
        setup["line_limit"]["anchor1"] = {"price": 46000.0,
                                          "time_utc": "2026-12-09 00:00"}
        patches = {
            "fetch_bars": lambda s, tf, src="spot", limit=10,
            end_time_s=None: self.anchor_bars(),
            "last_price_for_source": lambda s, src: 48050.0,
        # Venue quotePrecision (Dec 15, 2026): BTC 1, LTC 2, XRP 4;
        # sub-cent SHIB faked at 8. Never the network in tests.
        "quote_precision": lambda s: {"BTCUSDT": 1, "LTCUSDT": 2,
                                      "XRPUSDT": 4}.get(s, 8),
        }
        out = run_checker(setup, patches, anchor_check=True)
        self.assertEqual(out["status"], "anchor_ok")

    def test_anchor_check_subcent_correct_and_wrong(self):
        # Audit item 8: sub-cent anchors. The old round-to-2-decimals
        # comparison turned every sub-cent value into 0.0, so ANY
        # anchor false-matched. A correct anchor still verifies; a
        # wrong one (0.00016 against a 0.00015 bar) now refuses.
        bars = [
            {"open_utc": utc(2026, 12, 9, 4, 0), "open": 0.00015,
             "high": 0.00015, "low": 0.00015, "close": 0.00015},
            {"open_utc": utc(2026, 12, 9, 0, 0), "open": 0.00014,
             "high": 0.00014, "low": 0.00014, "close": 0.00014},
        ]
        patches = {
            "fetch_bars": lambda s, tf, src="spot", limit=10,
            end_time_s=None: bars,
            "last_price_for_source": lambda s, src: 0.0002,
        }

        def subcent(anchor2_price):
            setup = line_limit_setup(symbol="SHIBUSDT",
                                     chart_feed="BITUNIX:SHIBUSDT",
                                     target=0.0003,
                                     exit={"price": 0.0001,
                                           "timeframe": "1d"})
            setup["line_limit"]["anchor1"] = {
                "price": 0.00014, "time_utc": "2026-12-09 00:00"}
            setup["line_limit"]["anchor2"] = {
                "price": anchor2_price, "time_utc": "2026-12-09 04:00"}
            return setup

        out = run_checker(subcent(0.00015), patches, anchor_check=True)
        self.assertEqual(out["status"], "anchor_ok")
        out = run_checker(subcent(0.00016), patches, anchor_check=True)
        self.assertEqual(out["status"], "anchor_refused")

    def test_anchor_check_refuses_mismatched_anchor(self):
        setup = line_limit_setup()
        setup["line_limit"]["anchor1"] = {"price": 46000.0,
                                          "time_utc": "2026-12-09 00:00"}
        setup["line_limit"]["anchor2"] = {"price": 47001.0,
                                          "time_utc": "2026-12-09 04:00"}
        patches = {
            "fetch_bars": lambda s, tf, src="spot", limit=10,
            end_time_s=None: self.anchor_bars(),
            "last_price_for_source": lambda s, src: 48050.0,
        # Venue quotePrecision (Dec 15, 2026): BTC 1, LTC 2, XRP 4;
        # sub-cent SHIB faked at 8. Never the network in tests.
        "quote_precision": lambda s: {"BTCUSDT": 1, "LTCUSDT": 2,
                                      "XRPUSDT": 4}.get(s, 8),
        }
        out = run_checker(setup, patches, anchor_check=True)
        self.assertEqual(out["status"], "anchor_refused")


# ---------------------------------------------------------------- Monitor

def ll_setup_file(**overrides):
    """A line-limit setup file dict (long BTC, 4h line, flat at 47000)."""
    setup = {
        "id": "btc-long-ll", "venue": "bitunix", "symbol": "BTCUSDT",
        "direction": "long", "timeframe": "4h", "line_timeframe": "4h",
        "line_limit": {"kind": "ray", "scale": "log",
                       "anchor1": {"price": 47000.0,
                                   "time_utc": "2026-12-09 00:00"},
                       "anchor2": {"price": 47000.0,
                                   "time_utc": "2026-12-09 04:00"},
                       "log_slope_per_bar": 0.0},
        "chart_feed": "BITUNIX:BTCUSDT", "status": "watching",
        "target": 50000, "exit": {"price": 46000, "timeframe": "1d"},
        "stop": "none", "size": 0.02, "size_unit": "BTC",
        "created": "2026-12-09T10:00:00-08:00",
        "max_wait": "2 days", "category": "reps",
    }
    setup.update(overrides)
    return setup


def short_ll_setup_file(**overrides):
    """A short BTC line-limit setup file dict (flat line 47000,
    target below, exit above). Batch A: the short side had no
    line-limit coverage in this file at all."""
    setup = ll_setup_file(id="btc-short-ll", direction="short",
                          target=44000,
                          exit={"price": 48000, "timeframe": "1d"})
    setup.update(overrides)
    return setup


def ll_checker_out(line_limit_price=47000.0, now_price=48000.0):
    return {"status": "no_trigger", "line_limit_price": line_limit_price,
            "now_price": now_price, "close": now_price,
            "watermark": {"trigger": {"stored": None, "newest_open_utc": None},
                          "exit": {"stored": None,
                                   "newest_open_utc": "2026-12-09T00:00:00Z"}},
            "exit_bar_utc": "2026-12-09 00:00"}


VENUE_ACCOUNT = {
    "GET /api/v1/futures/account": {
        "code": 0, "data": {"marginCoin": "USDT", "marginMode": "CROSS",
                            "leverage": 5}},
    "GET /iserver/accounts": {
        "accounts": ["DUA190049"], "isPaper": True,
        "selectedAccount": "DUA190049"},
}


def limit_setup_file(**overrides):
    """A plain limit setup file dict (long BTC, limit 47000, no order yet)."""
    setup = {
        "id": "btc-long-limit", "venue": "bitunix", "symbol": "BTCUSDT",
        "direction": "long", "timeframe": "4h",
        "limit_price": 47000.0,
        "chart_feed": None, "anchor_check": "not_applicable",
        "target": 50000, "exit": {"price": 46000, "timeframe": "1d"},
        "stop": "none", "size": 0.02, "size_unit": "BTC",
        "status": "watching",
        "created": "2026-12-09T10:00:00-08:00",
        "max_wait": "2 days", "category": "reps",
    }
    setup.update(overrides)
    return setup


class MonitorLineLimitTest(unittest.TestCase):
    def setUp(self):
        # Per-run mocks (Dec 10): each test sets these, run_monitor
        # passes them to monitor.run(), which carries them on the
        # RunContext.
        self.checker_mock = None
        self.venue_mock = None
        self.tmp = tempfile.TemporaryDirectory()
        self.setup_dir = os.path.join(self.tmp.name, "setups")
        self.out_dir = os.path.join(self.tmp.name, "out")
        bitunix_dir = os.path.join(self.setup_dir, "bitunix", "setups")
        ibkr_dir = os.path.join(self.setup_dir, "ibkr", "setups")
        os.makedirs(bitunix_dir)
        os.makedirs(ibkr_dir)
        self.bitunix_dir = bitunix_dir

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
            ignore_ibkr_file=os.path.join(self.tmp.name, "no-such-flag"),
            bitunix_defaults_file=os.path.join(self.tmp.name,
                                               "no-such-defaults"),
            checker_mock=self.checker_mock, venue_mock=self.venue_mock)

    def test_entry_type_line_limit(self):
        self.assertEqual(store.entry_type(ll_setup_file()), "line_limit")
        # Existing types unchanged.
        self.assertEqual(store.entry_type({"line": {}}), "line")
        self.assertEqual(store.entry_type({"limit_price": 1.0}), "limit")
        self.assertEqual(store.entry_type({"trigger_price": 1.0}), "price")
        self.assertEqual(store.entry_type({}), "market")

    def test_entry_type_multiple_raises(self):
        with self.assertRaises(store.SetupError):
            store.entry_type({"line": {}, "line_limit": {}})

    def test_placement_at_line_value(self):
        self.write_setup(ll_setup_file())
        self.checker_mock = {
            "btc-long-ll": ll_checker_out(47000.0, 48000.0),
            "btc-long-ll:anchor-check": {"status": "anchor_ok"},
        }
        self.venue_mock = dict(VENUE_ACCOUNT)
        handoff = self.run_monitor(utc(2026, 12, 9, 18, 1))
        actions = [a["action"] for a in handoff["dry_run_actions"]]
        placed = [a for a in actions if a.startswith("place limit order")]
        self.assertEqual(len(placed), 1)
        self.assertIn("@ 47000.0 GTC", placed[0])
        self.assertIn("BUY 0.02 BTCUSDT", placed[0])
        report = handoff["report"] or ""
        self.assertIn("**WAIT:** BTC long @47000", report)
        self.assertIn("Limit: 47000", report)
        self.assertIn("Current: 48000", report)
        self.assertIn("Exit: 1d close below 46000", report)

    def test_no_move_when_line_unchanged(self):
        # Two polls inside the same 4h bar (18:01 and 18:31): the
        # checker value is unchanged, so the limit is not moved on
        # either run. This is the within-bar stability case: the
        # line-limit adjusts only when a new bar opens, so a 4h line
        # moves at most once per 8 polls.
        self.write_setup(ll_setup_file(order_id="ord-1",
                                       line_limit_price=47000.0))
        self.checker_mock = {
            "btc-long-ll": ll_checker_out(47000.0, 48000.0),
            "btc-long-ll:anchor-check": {"status": "anchor_ok"},
        }
        self.venue_mock = dict(VENUE_ACCOUNT)
        self.venue_mock["GET /api/v1/futures/trade/get_order_detail"] = {
            "code": 0, "data": {"status": "NEW_"}}
        for t in (utc(2026, 12, 9, 18, 1), utc(2026, 12, 9, 18, 31)):
            handoff = self.run_monitor(t)
            actions = [a["action"] for a in handoff["dry_run_actions"]]
            self.assertEqual([a for a in actions
                              if a.startswith("cancel order")], [])
            self.assertEqual([a for a in actions
                              if a.startswith("place limit order")], [])
        report = handoff["report"] or ""
        self.assertIn("**WAIT:** BTC long @47000", report)

    def test_no_move_when_price_differs_only_beyond_4_decimals(self):
        # The checker rounds line_limit_price to 4 decimals; the
        # monitor rounds too, so a stored price that differs only
        # beyond 4 decimals does not cancel and re-place on every
        # poll (item 7: the move decision must not depend on the
        # checker's rounding alone).
        self.write_setup(ll_setup_file(order_id="ord-1",
                                       line_limit_price=47000.00004))
        self.checker_mock = {
            "btc-long-ll": ll_checker_out(47000.0, 48000.0),
            "btc-long-ll:anchor-check": {"status": "anchor_ok"},
        }
        self.venue_mock = dict(VENUE_ACCOUNT)
        self.venue_mock["GET /api/v1/futures/trade/get_order_detail"] = {
            "code": 0, "data": {"status": "NEW_"}}
        handoff = self.run_monitor(utc(2026, 12, 9, 18, 1))
        actions = [a["action"] for a in handoff["dry_run_actions"]]
        self.assertEqual([a for a in actions
                          if a.startswith("cancel order")], [])
        self.assertEqual([a for a in actions
                          if a.startswith("place limit order")], [])

    def test_ibkr_line_limit_refused_at_validation(self):
        # A line-limit setup on IBKR is refused by entry_type
        # (validation), not mid-flow: the setup is stopped with an
        # error, unchanged, and no order is placed.
        setup = ll_setup_file(venue="ibkr")
        with open(os.path.join(self.setup_dir, "ibkr", "setups",
                               setup["id"] + ".json"),
                  "w", encoding="utf-8") as f:
            json.dump(setup, f)
        self.checker_mock = {}
        self.venue_mock = dict(VENUE_ACCOUNT)
        handoff = self.run_monitor(utc(2026, 12, 9, 18, 1))
        self.assertEqual(len(handoff["errors"]), 1)
        self.assertEqual(handoff["errors"][0]["setup_id"], "btc-long-ll")
        self.assertIn("Bitunix only", handoff["errors"][0]["detail"])
        self.assertNotIn("parity", handoff["errors"][0]["detail"])
        actions = [a["action"] for a in handoff["dry_run_actions"]]
        self.assertEqual([a for a in actions
                          if a.startswith("place limit order")], [])
        self.assertEqual(handoff["setups_changed"], [])

    def test_move_when_line_moves(self):
        self.write_setup(ll_setup_file(order_id="ord-1",
                                       line_limit_price=47000.0))
        self.checker_mock = {
            "btc-long-ll": ll_checker_out(47100.0, 48000.0),
            "btc-long-ll:anchor-check": {"status": "anchor_ok"},
        }
        self.venue_mock = dict(VENUE_ACCOUNT)
        self.venue_mock["GET /api/v1/futures/trade/get_order_detail"] = {
            "code": 0, "data": {"status": "NEW_"}}
        handoff = self.run_monitor(utc(2026, 12, 9, 18, 31))
        actions = [a["action"] for a in handoff["dry_run_actions"]]
        cancels = [a for a in actions if a.startswith("cancel order")]
        self.assertEqual(len(cancels), 1)
        self.assertIn("ord-1", cancels[0])
        self.assertIn("re-place at 47100.0", cancels[0])
        placed = [a for a in actions if a.startswith("place limit order")]
        self.assertEqual(len(placed), 1)
        self.assertIn("@ 47100.0 GTC", placed[0])
        report = handoff["report"] or ""
        self.assertIn("**WAIT:** BTC long @47100", report)
        self.assertIn("Limit: 47100", report)

    def test_fill_flips_to_in_trade(self):
        self.write_setup(ll_setup_file(order_id="ord-1",
                                       line_limit_price=47000.0))
        self.checker_mock = {
            "btc-long-ll": ll_checker_out(47000.0, 48000.0),
            "btc-long-ll:anchor-check": {"status": "anchor_ok"},
        }
        self.venue_mock = dict(VENUE_ACCOUNT)
        self.venue_mock["GET /api/v1/futures/trade/get_order_detail"] = {
            "code": 0, "data": {"status": "FILLED"}}
        self.venue_mock["GET /api/v1/futures/position/get_pending_positions"] = {
            "code": 0, "data": [{"positionId": "pos-1",
                                 "avgOpenPrice": 47000.0,
                                 "qty": "0.02", "side": "BUY"}]}
        handoff = self.run_monitor(utc(2026, 12, 9, 18, 1))
        report = handoff["report"] or ""
        self.assertIn("**LIVE:** BTC long", report)
        changed = [(c["setup_id"], c["old_status"], c["new_status"])
                   for c in handoff["setups_changed"]]
        self.assertIn(("btc-long-ll", "watching", "in_trade"), changed)

    def test_cancelled_order_trigger_failed(self):
        self.write_setup(ll_setup_file(order_id="ord-1",
                                       line_limit_price=47000.0))
        self.checker_mock = {
            "btc-long-ll": ll_checker_out(47000.0, 48000.0),
            "btc-long-ll:anchor-check": {"status": "anchor_ok"},
        }
        self.venue_mock = dict(VENUE_ACCOUNT)
        self.venue_mock["GET /api/v1/futures/trade/get_order_detail"] = {
            "code": 0, "data": {"status": "CANCELED"}}
        handoff = self.run_monitor(utc(2026, 12, 9, 18, 1))
        report = handoff["report"] or ""
        self.assertIn("**SKIP:** BTC long", report)
        self.assertIn("Trigger: 4h limit on the line", report)
        changed = [(c["setup_id"], c["old_status"], c["new_status"])
                   for c in handoff["setups_changed"]]
        self.assertIn(("btc-long-ll", "watching", "trigger_failed"), changed)

    def test_expiry_cancels_open_limit(self):
        # Created Dec 6 10:00 PT, max_wait 2 days -> expired by Dec 9.
        self.write_setup(ll_setup_file(
            order_id="ord-1", line_limit_price=47000.0,
            created="2026-12-06T10:00:00-08:00"))
        self.checker_mock = {
            "btc-long-ll": ll_checker_out(47000.0, 48000.0),
            "btc-long-ll:anchor-check": {"status": "anchor_ok"},
        }
        self.venue_mock = dict(VENUE_ACCOUNT)
        # expire reads the order detail to check for a partial fill
        # (Item 4); the order is unfilled here.
        self.venue_mock["GET /api/v1/futures/trade/get_order_detail"] = {
            "code": 0, "data": {"status": "NEW_", "qty": "0.02",
                                "tradeQty": "0"}}
        handoff = self.run_monitor(utc(2026, 12, 9, 18, 1))
        actions = [a["action"] for a in handoff["dry_run_actions"]]
        cancels = [a for a in actions if a.startswith("cancel order")]
        self.assertEqual(len(cancels), 1)
        self.assertIn("ord-1", cancels[0])
        self.assertIn("max_wait expiry", cancels[0])
        report = handoff["report"] or ""
        self.assertIn("**SKIP:** BTC long", report)
        self.assertIn("Reason: Expired", report)
        changed = [(c["setup_id"], c["old_status"], c["new_status"])
                   for c in handoff["setups_changed"]]
        self.assertIn(("btc-long-ll", "watching", "expired"), changed)

    def test_expiry_with_partial_position_is_in_trade(self):
        # An expiring line limit whose order is partially filled is
        # never archived: the rest is cancelled (WOULD, dry-run) and
        # what filled is the whole trade (ADR-0038).
        self.write_setup(ll_setup_file(
            order_id="ord-1", line_limit_price=47000.0,
            created="2026-12-06T10:00:00-08:00"))
        self.checker_mock = {
            "btc-long-ll": ll_checker_out(47000.0, 48000.0),
            "btc-long-ll:anchor-check": {"status": "anchor_ok"},
        }
        self.venue_mock = dict(VENUE_ACCOUNT)
        self.venue_mock["GET /api/v1/futures/trade/get_order_detail"] = {
            "code": 0, "data": {"status": "PART_FILLED", "qty": "0.02",
                                "tradeQty": "0.01"}}
        self.venue_mock["GET /api/v1/futures/position/get_pending_positions"] = {
            "code": 0, "data": [{"positionId": "p1", "symbol": "BTCUSDT",
                                 "side": "BUY", "qty": "0.01",
                                 "avgOpenPrice": "47000"}]}
        handoff = self.run_monitor(utc(2026, 12, 9, 18, 1))
        actions = [a["action"] for a in handoff["dry_run_actions"]]
        cancels = [a for a in actions if a.startswith("cancel order")]
        self.assertEqual(len(cancels), 1)
        self.assertIn("ord-1", cancels[0])
        self.assertIn("rest of a partial entry", cancels[0])
        report = handoff["report"] or ""
        self.assertIn("**LIVE:** BTC long", report)
        self.assertNotIn("Reason: Expired", report)
        # Not expired: file still in the setups dir (not archived).
        changed = [(c["setup_id"], c["old_status"], c["new_status"])
                   for c in handoff["setups_changed"]]
        self.assertEqual(changed, [("btc-long-ll", "watching", "in_trade")])
        self.assertTrue(os.path.exists(os.path.join(
            self.bitunix_dir, "btc-long-ll.json")))

    # --- Short line-limit (Batch A: first short coverage here) ---

    def test_short_placement_at_line_value(self):
        self.write_setup(short_ll_setup_file())
        self.checker_mock = {
            "btc-short-ll": ll_checker_out(47000.0, 46000.0),
            "btc-short-ll:anchor-check": {"status": "anchor_ok"},
        }
        self.venue_mock = dict(VENUE_ACCOUNT)
        handoff = self.run_monitor(utc(2026, 12, 9, 18, 1))
        actions = [a["action"] for a in handoff["dry_run_actions"]]
        placed = [a for a in actions if a.startswith("place limit order")]
        self.assertEqual(len(placed), 1)
        self.assertIn("SELL 0.02 BTCUSDT", placed[0])
        self.assertIn("@ 47000.0 GTC", placed[0])
        report = handoff["report"] or ""
        self.assertIn("**WAIT:** BTC short @47000", report)
        self.assertIn("Limit: 47000", report)
        self.assertIn("Exit: 1d close above 48000", report)

    def test_short_move_when_line_moves(self):
        # Bar roll: the line fell to 46900, the resting short limit
        # moves down with it (cancel + re-place).
        self.write_setup(short_ll_setup_file(order_id="ord-1",
                                             line_limit_price=47000.0))
        self.checker_mock = {
            "btc-short-ll": ll_checker_out(46900.0, 46000.0),
            "btc-short-ll:anchor-check": {"status": "anchor_ok"},
        }
        self.venue_mock = dict(VENUE_ACCOUNT)
        self.venue_mock["GET /api/v1/futures/trade/get_order_detail"] = {
            "code": 0, "data": {"status": "NEW_", "qty": "0.02",
                                "tradeQty": "0"}}
        handoff = self.run_monitor(utc(2026, 12, 9, 18, 31))
        actions = [a["action"] for a in handoff["dry_run_actions"]]
        cancels = [a for a in actions if a.startswith("cancel order")]
        self.assertEqual(len(cancels), 1)
        self.assertIn("ord-1", cancels[0])
        self.assertIn("re-place at 46900.0", cancels[0])
        placed = [a for a in actions if a.startswith("place limit order")]
        self.assertEqual(len(placed), 1)
        self.assertIn("SELL 0.02 BTCUSDT", placed[0])
        self.assertIn("@ 46900.0 GTC", placed[0])
        report = handoff["report"] or ""
        self.assertIn("**WAIT:** BTC short @46900", report)

    def test_short_partial_fill_is_the_whole_trade(self):
        # Half filled (0.01 of 0.02), line moved: the rest comes off
        # and nothing is placed again (ADR-0038).
        self.write_setup(short_ll_setup_file(order_id="ord-1",
                                             line_limit_price=47000.0))
        self.checker_mock = {
            "btc-short-ll": ll_checker_out(46900.0, 46000.0),
            "btc-short-ll:anchor-check": {"status": "anchor_ok"},
        }
        self.venue_mock = dict(VENUE_ACCOUNT)
        self.venue_mock["GET /api/v1/futures/trade/get_order_detail"] = {
            "code": 0, "data": {"status": "PART_FILLED", "qty": "0.02",
                                "tradeQty": "0.01"}}
        self.venue_mock["GET /api/v1/futures/position/get_pending_positions"] = {
            "code": 0, "data": [{"positionId": "p1", "symbol": "BTCUSDT",
                                 "side": "SELL", "qty": "0.01",
                                 "avgOpenPrice": "47000"}]}
        handoff = self.run_monitor(utc(2026, 12, 9, 18, 31))
        actions = [a["action"] for a in handoff["dry_run_actions"]]
        self.assertEqual([a for a in actions if a.startswith("place ")], [])
        self.assertTrue(any(a.startswith("cancel order ord-1")
                            for a in actions), actions)
        self.assertIn("**LIVE:** BTC short", handoff["report"])

    def test_short_move_past_target_closes(self):
        # The line fell through the 44000 target: a fill at the new
        # line value would already be past the TP, so the resting
        # order is cancelled and the setup closes past-target.
        self.write_setup(short_ll_setup_file(order_id="ord-1",
                                             line_limit_price=47000.0))
        self.checker_mock = {
            "btc-short-ll": ll_checker_out(43900.0, 44500.0),
            "btc-short-ll:anchor-check": {"status": "anchor_ok"},
        }
        self.venue_mock = dict(VENUE_ACCOUNT)
        self.venue_mock["GET /api/v1/futures/trade/get_order_detail"] = {
            "code": 0, "data": {"status": "NEW_", "qty": "0.02",
                                "tradeQty": "0"}}
        handoff = self.run_monitor(utc(2026, 12, 9, 18, 31))
        actions = [a["action"] for a in handoff["dry_run_actions"]]
        cancels = [a for a in actions if a.startswith("cancel order")]
        self.assertEqual(len(cancels), 1)
        self.assertIn("ord-1", cancels[0])
        self.assertEqual([a for a in actions
                          if a.startswith("place limit order")], [])
        report = handoff["report"] or ""
        self.assertIn("**SKIP:** BTC short", report)
        self.assertIn("Reason: TP exceeded", report)
        changed = [(c["setup_id"], c["old_status"], c["new_status"])
                   for c in handoff["setups_changed"]]
        self.assertIn(("btc-short-ll", "watching", "closed_past_target"),
                      changed)

    def test_short_expiry_cancels_open_limit(self):
        self.write_setup(short_ll_setup_file(
            order_id="ord-1", line_limit_price=47000.0,
            created="2026-12-06T10:00:00-08:00"))
        self.checker_mock = {
            "btc-short-ll": ll_checker_out(47000.0, 46000.0),
            "btc-short-ll:anchor-check": {"status": "anchor_ok"},
        }
        self.venue_mock = dict(VENUE_ACCOUNT)
        self.venue_mock["GET /api/v1/futures/trade/get_order_detail"] = {
            "code": 0, "data": {"status": "NEW_", "qty": "0.02",
                                "tradeQty": "0"}}
        handoff = self.run_monitor(utc(2026, 12, 9, 18, 1))
        actions = [a["action"] for a in handoff["dry_run_actions"]]
        cancels = [a for a in actions if a.startswith("cancel order")]
        self.assertEqual(len(cancels), 1)
        self.assertIn("ord-1", cancels[0])
        self.assertIn("max_wait expiry", cancels[0])
        report = handoff["report"] or ""
        self.assertIn("**SKIP:** BTC short", report)
        self.assertIn("Reason: Expired", report)
        changed = [(c["setup_id"], c["old_status"], c["new_status"])
                   for c in handoff["setups_changed"]]
        self.assertIn(("btc-short-ll", "watching", "expired"), changed)

    def test_placement_guard_past_target(self):
        # Batch E item 13: the line value itself is beyond the
        # target: close as closed_past_target, no order placed.
        self.write_setup(ll_setup_file())
        self.checker_mock = {
            "btc-long-ll": ll_checker_out(50100.0, 50100.0),
            "btc-long-ll:anchor-check": {"status": "anchor_ok"},
        }
        self.venue_mock = dict(VENUE_ACCOUNT)
        handoff = self.run_monitor(utc(2026, 12, 9, 18, 1))
        actions = [a["action"] for a in handoff["dry_run_actions"]]
        self.assertEqual([a for a in actions
                          if a.startswith("place limit order")], [])
        report = handoff["report"] or ""
        self.assertIn("**SKIP:** BTC long", report)
        self.assertIn("Reason: TP exceeded", report)
        changed = [(c["setup_id"], c["old_status"], c["new_status"])
                   for c in handoff["setups_changed"]]
        self.assertIn(("btc-long-ll", "watching", "closed_past_target"),
                      changed)

    def test_pairing_refusal_stays_watching_with_error(self):
        self.write_setup(ll_setup_file())
        self.checker_mock = {
            "btc-long-ll": ll_checker_out(47000.0, 48000.0),
            "btc-long-ll:anchor-check": {"status": "anchor_refused"},
        }
        self.venue_mock = dict(VENUE_ACCOUNT)
        handoff = self.run_monitor(utc(2026, 12, 9, 18, 1))
        actions = [a["action"] for a in handoff["dry_run_actions"]]
        self.assertEqual([a for a in actions
                          if a.startswith("place limit order")], [])
        report = handoff["report"] or ""
        self.assertIn("**ERROR:** BTC long", report)
        self.assertNotIn("**WAIT:**", report)

    def test_plain_limit_placement_calls_account_state(self):
        # Plain limit, no order_id yet: the monitor's placement path
        # runs the account-state check first (Bitunix only), with the
        # setup's declared effective values; placement still proceeds.
        # (Dec 9 fix: plain limit now enforces the default identically
        # to trigger and line-limit entries.)
        self.write_setup(limit_setup_file(leverage=10,
                                          margin_mode="ISOLATED"))
        self.checker_mock = {
            "btc-long-limit": {"status": "no_trigger", "timeframe": "4h",
                               "now_price": 48000.0},
            # Pairing check for the plain-limit retry (item 1): a
            # no-line limit setup has nothing to verify, anchor_ok.
            "btc-long-limit:anchor-check": {"status": "anchor_ok"},
        }
        self.venue_mock = dict(VENUE_ACCOUNT)
        signer = RecordingSigner({"marginMode": "CROSS", "leverage": 5})
        old = monitor._BROKER_MOCK
        monitor._BROKER_MOCK = {"bitunix": bitunix_broker(signer)}
        try:
            handoff = self.run_monitor(utc(2026, 12, 9, 18, 1))
        finally:
            monitor._BROKER_MOCK = old
        # The check read the account; in dry-run the changes are
        # recorded as WOULD actions, not POSTed (Item 5: dry-run must
        # not mutate live leverage/margin mode).
        reads = [c for c in signer.calls
                 if c[0] == "GET" and "get_leverage_margin_mode" in c[1]]
        self.assertEqual(len(reads), 1)
        self.assertEqual(signer.posts("change_margin_mode"), [])
        self.assertEqual(signer.posts("change_leverage"), [])
        # Placement still proceeds (dry-run place action recorded).
        actions = [a["action"] for a in handoff["dry_run_actions"]]
        self.assertIn("set margin mode to ISOLATED", actions)
        self.assertIn("set leverage to 10", actions)
        placed = [a for a in actions if a.startswith("place limit order")]
        self.assertEqual(len(placed), 1)
        self.assertIn("@ 47000.0 GTC", placed[0])
        self.assertIn("BUY 0.02 BTCUSDT", placed[0])

    def test_plain_limit_placement_honors_default(self):
        # Setup declares no leverage/margin mode; the global 5x Cross
        # default is honored (account is 50x Cross, so leverage is set
        # to 5 and the margin mode is left alone). Placement proceeds.
        self.write_setup(limit_setup_file())
        self.checker_mock = {
            "btc-long-limit": {"status": "no_trigger", "timeframe": "4h",
                               "now_price": 48000.0},
            # Pairing check for the plain-limit retry (item 1): a
            # no-line limit setup has nothing to verify, anchor_ok.
            "btc-long-limit:anchor-check": {"status": "anchor_ok"},
        }
        self.venue_mock = dict(VENUE_ACCOUNT)
        defaults_path = os.path.join(self.tmp.name, "bitunix-defaults.json")
        with open(defaults_path, "w", encoding="utf-8") as f:
            json.dump({"leverage": 5, "margin_mode": "CROSS"}, f)
        signer = RecordingSigner({"marginMode": "CROSS", "leverage": 50})
        old = monitor._BROKER_MOCK
        monitor._BROKER_MOCK = {"bitunix": bitunix_broker(signer)}
        try:
            handoff = monitor.run(
                utc(2026, 12, 9, 18, 1), dry_run=True,
                setup_dir=self.setup_dir, out_dir=self.out_dir,
                ignore_ibkr_file=os.path.join(self.tmp.name, "no-such-flag"),
                bitunix_defaults_file=defaults_path,
                checker_mock=self.checker_mock, venue_mock=self.venue_mock)
        finally:
            monitor._BROKER_MOCK = old
        # Dry-run: the leverage change is recorded as a WOULD action,
        # not POSTed (Item 5); the margin mode already matches, so no
        # WOULD action for it. Placement still proceeds.
        self.assertEqual(signer.posts("change_leverage"), [])
        self.assertEqual(signer.posts("change_margin_mode"), [])
        actions = [a["action"] for a in handoff["dry_run_actions"]]
        self.assertIn("set leverage to 5", actions)
        self.assertEqual(len([a for a in actions
                              if a.startswith("set margin mode")]), 0)
        self.assertEqual(len([a for a in actions
                              if a.startswith("place limit order")]), 1)


class LineLimitReplaceTest(unittest.TestCase):
    """Direct unit tests for the cancel+replace (re-place) path in
    process_line_limit_watching (item 9b): the account-state check
    runs before the cancel, a failed re-place mirrors the
    initial-placement failure accounting, and a successful re-place
    resets entry_attempts. Calls the flow directly with a fake
    signer (monitor.run in dry-run returns early from cancel/place,
    so the path is unreachable there)."""

    def run_replace(self, setup, ll_price, place_error=None):
        signer = RecordingSigner(place_error=place_error)
        # The run's checker mock, on the RunContext (Dec 10).
        ctx = monitor.RunContext(
            utc(2026, 12, 9, 18, 1), dry_run=False,
            checker_mock={setup["id"]: ll_checker_out(ll_price, 48000.0),
                          # Batch E item 14: moves re-pair.
                          setup["id"] + ":anchor-check":
                              {"status": "anchor_ok"}})
        ctx.bitunix_defaults = {}
        ctx.ibkr_paused = False
        inject_broker(ctx, bitunix_broker(signer))
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, setup["id"] + ".json")
            with open(path, "w", encoding="utf-8") as f:
                json.dump(setup, f)
            ctx.setup_paths = {setup["id"]: path}
            status = entry.LineLimitEntry().watch(ctx, setup)
        return ctx, signer, status

    def test_place_bitunix_limit_requires_price(self):
        # price is a required argument (item 9a): no default, so a
        # caller cannot silently place a line-limit at a missing
        # limit_price (KeyError footgun).
        setup = ll_setup_file()
        ctx = monitor.RunContext(utc(2026, 12, 9, 18, 1), dry_run=True)
        with self.assertRaises(TypeError):
            bitunix_broker(RecordingSigner()).place_limit(ctx, setup)
        # The Broker the monitor resolves for the setup (the run's
        # BitunixBroker on its VenueClient; the old module adapter
        # place_bitunix_limit is gone, Dec 10) has the same required
        # argument. TypeError fires before any transport call.
        with self.assertRaises(TypeError):
            placement.broker_for_setup(ctx, setup).place_limit(ctx, setup)

    def test_cancel_verify_raises_when_cancel_does_not_take(self):
        # The cancel-verify step (item 11): if the order detail still
        # reads NEW_ after the cancel POST, the Broker's cancel_order
        # raises instead of proceeding to re-place on a live order.
        class StubbornSigner:
            def __init__(self):
                self.calls = []

            def __call__(self, method, path, params=None, data=None,
                         timeout=30):
                self.calls.append((method, path))
                if "get_order_detail" in path:
                    return {"code": 0, "data": {"status": "NEW_"}}
                return {"code": 0, "data": {}}

        ctx = make_ctx(utc(2026, 12, 9, 18, 1), dry_run=False)
        setup = ll_setup_file(order_id="ord-1")
        brk = bitunix_broker(StubbornSigner())
        with self.assertRaises(RuntimeError) as cm:
            brk.cancel_order(ctx, setup, "ord-1", "test")
        self.assertIn("cancel did not take", str(cm.exception))

    def test_replace_success_resets_attempts(self):
        # A prior failure left entry_attempts at 2; a successful
        # re-place resets it to 0, mirroring the initial placement.
        setup = ll_setup_file(order_id="ord-1", line_limit_price=47000.0,
                              entry_attempts=2)
        ctx, signer, status = self.run_replace(setup, 47100.0)
        self.assertEqual(status, "watching")
        self.assertEqual(setup["order_id"], "ord-2")
        self.assertEqual(setup["line_limit_price"], 47100.0)
        self.assertEqual(setup["entry_attempts"], 0)

    def test_account_state_checked_before_cancel(self):
        setup = ll_setup_file(order_id="ord-1", line_limit_price=47000.0)
        ctx, signer, status = self.run_replace(setup, 47100.0)
        self.assertEqual(status, "watching")
        get_i = signer.index_of("GET", "get_leverage_margin_mode")
        cancel_i = signer.index_of("POST", "cancel_orders")
        self.assertGreaterEqual(get_i, 0)
        self.assertGreaterEqual(cancel_i, 0)
        self.assertLess(get_i, cancel_i)

    def test_replace_failure_retryable_uses_shared_accounting(self):
        # First failure: ERROR item, entry_attempts 1, order cleared
        # so the next run retries from scratch.
        setup = ll_setup_file(order_id="ord-1", line_limit_price=47000.0,
                              entry_attempts=0)
        ctx, signer, status = self.run_replace(setup, 47100.0,
                                               place_error="boom")
        self.assertEqual(status, "watching")
        self.assertNotIn("order_id", setup)
        self.assertNotIn("line_limit_price", setup)
        self.assertEqual(setup["entry_attempts"], 1)
        self.assertEqual(setup["last_entry_error"], "boom")
        self.assertEqual(len(ctx.error_items), 1)
        self.assertIn("Line-limit re-place failed (attempt 1 of 3)",
                      ctx.error_items[0]["reason"])

    def test_replace_failure_third_gives_trigger_failed(self):
        # Third failure: SKIP only, trigger_failed, same as the
        # initial-placement path. Batch D: the failure is a
        # definitive venue rejection (error code present); an
        # ambiguous one would keep the intent and stay watching.
        setup = ll_setup_file(order_id="ord-1", line_limit_price=47000.0,
                              entry_attempts=2)
        ctx, signer, status = self.run_replace(
            setup, 47100.0,
            place_error='bitunix error: {"code": 20003, "msg": "boom"}')
        self.assertEqual(status, "trigger_failed")
        self.assertEqual(setup["entry_attempts"], 3)
        self.assertNotIn("placement_intent", setup)
        self.assertIn("boom", setup["last_entry_error"])
        self.assertEqual(len(ctx.error_items), 0)
        self.assertEqual(len(ctx.skipped), 1)
        self.assertIn("Entry failed:", ctx.skipped[0]["reason"])


class TestQuotePrecisionRounding(unittest.TestCase):
    """Dec 15, 2026: computed line-limit prices round nearest to the
    symbol's venue quotePrecision; unreadable precision fails loud."""

    def ltc_setup(self, price=41.4198):
        setup = line_limit_setup(symbol="LTCUSDT",
                                 chart_feed="BITUNIX:LTCUSDT",
                                 target=50, exit={"price": 36,
                                                  "timeframe": "1d"})
        for anchor in ("anchor1", "anchor2"):
            setup["line_limit"][anchor]["price"] = price
        return setup

    def test_ltc_line_price_rounds_to_two_decimals(self):
        # Live case: 41.4198 sent at 4 decimals, venue rejected it
        # (code 10002); LTC quotePrecision is 2.
        out = run_checker(self.ltc_setup(), std_patches())
        self.assertEqual(out.get("line_limit_price"), 41.42)

    def test_nearest_rounding_both_directions(self):
        out = run_checker(self.ltc_setup(41.4149), std_patches())
        self.assertEqual(out.get("line_limit_price"), 41.41)
        out = run_checker(self.ltc_setup(41.4151), std_patches())
        self.assertEqual(out.get("line_limit_price"), 41.42)

    def test_unreadable_precision_fails_loud(self):
        patches = std_patches()
        def boom(symbol):
            raise RuntimeError("trading_pairs: no quotePrecision")
        patches["quote_precision"] = boom
        out = run_checker_error(self.ltc_setup(), patches)
        self.assertEqual(out["status"], "error")
        self.assertIn("quotePrecision", str(out))


class TestLineLimitBuffer(unittest.TestCase):
    """Dec 17, 2026: buffer_pct offsets the resting limit inside
    the line (short below, long above); absent = 0 legacy."""

    def buffered(self, direction, buffer_pct=0.3):
        setup = line_limit_setup(direction=direction)
        setup["line_limit"]["buffer_pct"] = buffer_pct
        return setup

    def test_long_rests_above_line(self):
        out = run_checker(self.buffered("long"), std_patches())
        self.assertEqual(out["line_limit_price"],
                         round(47000.0 * 1.003, 1))
        self.assertEqual(out["line_limit_line_value"], 47000.0)
        self.assertEqual(out["line_limit_buffer_pct"], 0.3)

    def test_short_rests_below_line(self):
        out = run_checker(self.buffered("short"), std_patches())
        self.assertEqual(out["line_limit_price"],
                         round(47000.0 * 0.997, 1))

    def test_buffer_zero_is_old_behavior(self):
        out = run_checker(self.buffered("short", 0), std_patches())
        self.assertEqual(out["line_limit_price"], 47000.0)

    def test_absent_buffer_is_legacy_zero(self):
        out = run_checker(line_limit_setup(direction="short"),
                          std_patches())
        self.assertEqual(out["line_limit_price"], 47000.0)
        self.assertEqual(out["line_limit_buffer_pct"], 0.0)

    def test_rounding_after_offset(self):
        # LTC precision 2: offset first, then round nearest.
        setup = line_limit_setup(symbol="LTCUSDT",
                                 chart_feed="BITUNIX:LTCUSDT",
                                 direction="short", target=50,
                                 exit={"price": 36, "timeframe": "1d"})
        for anchor in ("anchor1", "anchor2"):
            setup["line_limit"][anchor]["price"] = 41.42
        setup["line_limit"]["buffer_pct"] = 0.3
        out = run_checker(setup, std_patches())
        self.assertEqual(out["line_limit_price"],
                         round(41.42 * 0.997, 2))

    def test_move_recomputes_offset_on_bar_roll(self):
        setup = self.buffered("long")
        setup["line_limit"]["log_slope_per_bar"] = 0.001
        patches = std_patches()
        patches["_utcnow"] = lambda: utc(2026, 12, 9, 20, 0)
        out = run_checker(setup, patches)
        self.assertEqual(
            out["line_limit_price"],
            round(47000.0 * math.exp(0.004) * 1.003, 1))

    def test_near_miss_signed_distance(self):
        # Bars close 48000, high 48100, low 47900 vs flat 47000:
        # long approaches from above, low is 900 over the line.
        out = run_checker(self.buffered("long"), std_patches())
        self.assertAlmostEqual(out["line_limit_near_miss_pct"],
                               900.0 / 47000.0 * 100.0)
        self.assertIn("line_limit_near_miss_bar", out)

    def test_invalid_buffer_refused(self):
        out = run_checker_error(self.buffered("long", -0.1),
                                std_patches())
        self.assertEqual(out["status"], "error")
        self.assertIn("buffer_pct", str(out))

    def test_validation_rejects_buffer_on_plain_line(self):
        setup = line_limit_setup()
        setup["line"] = dict(setup.pop("line_limit"),
                             buffer_pct=0.3)
        errors = store.validate_setup(setup)
        self.assertTrue(any(e["field"] == "line.buffer_pct"
                            for e in errors), errors)



if __name__ == "__main__":
    unittest.main(verbosity=2)
