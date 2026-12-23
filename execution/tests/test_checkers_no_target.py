import datetime as dt
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _harness import load_checker, run_checker

BITUNIX = load_checker("bitunix")
IBKR = load_checker("ibkr")


# ---------------------------------------------------------------- Bitunix
# 30m bars, newest first. The newest bar opens 2026-11-26 09:00 UTC and
# closes 09:30 UTC; `created` is 09:45 UTC, so there is no distinct
# creation bar (the creation bar IS the newest bar).

def bitunix_bars(newest_close, older_close=60500.0):
    base = dt.datetime(2026, 11, 26, 9, 0, tzinfo=dt.timezone.utc)
    bars = []
    for i, close in enumerate((newest_close, older_close, older_close)):
        open_utc = base - dt.timedelta(minutes=30 * i)
        bars.append({"open_utc": open_utc, "open": close, "high": close,
                     "low": close, "close": close})
    return bars


def bitunix_price_setup(direction, trigger, target, newest_close,
                        created="2026-11-26T09:45:00+00:00"):
    return {
        "id": "test-no-target", "symbol": "BTCUSDT", "direction": direction,
        "timeframe": "30m", "trigger_price": trigger, "target": target,
        "created": created, "watermarks": {}, "exit": None,
    }


def bitunix_line_setup(direction, line_price, target, newest_close,
                       created="2026-11-26T09:45:00+00:00"):
    return {
        "id": "test-no-target", "symbol": "BTCUSDT", "direction": direction,
        "timeframe": "30m",
        "line": {"anchor1": {"price": line_price,
                             "time_utc": "2026-11-26 08:00"},
                 "anchor2": {"price": line_price,
                             "time_utc": "2026-11-26 08:00"},
                 "kind": "ray", "log_slope_per_bar": 0, "scale": "log"},
        "line_timeframe": "30m", "target": target,
        "created": created, "watermarks": {}, "exit": None,
    }


def run_bitunix(setup, newest_close):
    bars = bitunix_bars(newest_close)
    return run_checker(BITUNIX, setup, {
        "spot_bars": lambda symbol, timeframe, limit=10,
        end_time_s=None: bars,
        "spot_last_price": lambda symbol: newest_close,
    })


# -------------------------------------------------------------------- IBKR
# 1h bars, oldest first. Bars open 2026-11-26 13:00, 14:00, 15:00 UTC;
# the newest (15:00 UTC = 10:00 ET) closes 16:00 UTC = 11:00 ET, so the
# market-close flag never fires. `created` defaults to 16:15 UTC (after
# the newest bar's close), so there is no distinct creation bar. The
# creation-bar cases pass created="2026-11-26T15:30:00+00:00", which
# makes the 14:00 bar the creation bar.

def ibkr_bars(newest_close, middle_close=7250.0, oldest_close=7250.0):
    base = dt.datetime(2026, 11, 26, 13, 0, tzinfo=dt.timezone.utc)
    bars = []
    for i, close in enumerate((oldest_close, middle_close, newest_close)):
        open_utc = base + dt.timedelta(hours=i)
        bars.append({"open_ts": int(open_utc.timestamp()),
                     "open": close, "high": close, "low": close,
                     "close": close})
    return bars


def ibkr_price_setup(direction, trigger, target, created):
    return {
        "id": "test-no-target", "symbol": "MES", "direction": direction,
        "timeframe": "1h", "trigger_price": trigger, "target": target,
        "created": created, "watermarks": {}, "exit": None,
    }


def ibkr_line_setup(direction, line_price, target, created):
    return {
        "id": "test-no-target", "symbol": "MES", "direction": direction,
        "timeframe": "1h",
        "line": {"anchor1": {"price": line_price,
                             "time_utc": "2026-11-26 13:00"},
                 "anchor2": {"price": line_price,
                             "time_utc": "2026-11-26 13:00"},
                 "kind": "ray", "log_slope_per_bar": 0, "scale": "log"},
        "line_timeframe": "1h", "target": target,
        "created": created, "watermarks": {}, "exit": None,
    }


IBKR_CREATED_NEWEST = "2026-11-26T16:15:00+00:00"
IBKR_CREATED_MIDDLE = "2026-11-26T15:30:00+00:00"


def run_ibkr(setup, newest_close, middle_close=7250.0):
    bars = ibkr_bars(newest_close, middle_close=middle_close)
    return run_checker(IBKR, setup, {
        "resolve_front_month": lambda symbol: (815824257, 5),
        "fetch_1h_bars": lambda conid, period="5d": (bars, newest_close),
        "fetch_30m_bars": lambda conid, period="1d": (bars, newest_close),
        "fetch_1d_bars": lambda conid, period="1y": (bars, newest_close,
                                                     None),
        "fetch_line_bars": lambda conid, line_tf, anchor_ts: bars,
    })


# -------------------------------------------------------------------- tests

class BitunixNoTargetTests(unittest.TestCase):
    """Bitunix checker: price and line triggers with no target."""

    def test_01_price_long_close_above_trigger(self):
        out = run_bitunix(
            bitunix_price_setup("long", 60500, None, 60534.25), 60534.25)
        self.assertEqual(out["status"], "trigger")

    def test_02_price_short_close_below_trigger(self):
        out = run_bitunix(
            bitunix_price_setup("short", 60500, None, 60480.0), 60480.0)
        self.assertEqual(out["status"], "trigger")

    def test_03_price_long_close_below_trigger(self):
        out = run_bitunix(
            bitunix_price_setup("long", 60500, None, 60480.0), 60480.0)
        self.assertEqual(out["status"], "no_trigger")

    def test_04_price_short_close_above_trigger(self):
        out = run_bitunix(
            bitunix_price_setup("short", 60500, None, 60534.25), 60534.25)
        self.assertEqual(out["status"], "no_trigger")

    def test_05_price_long_close_far_above_trigger_never_past_target(self):
        out = run_bitunix(
            bitunix_price_setup("long", 60500, None, 62000.0), 62000.0)
        self.assertEqual(out["status"], "trigger")

    def test_06_line_long_close_above_line(self):
        out = run_bitunix(
            bitunix_line_setup("long", 60500, None, 60534.25), 60534.25)
        self.assertEqual(out["status"], "trigger")

    def test_07_line_short_close_below_line(self):
        out = run_bitunix(
            bitunix_line_setup("short", 60500, None, 60480.0), 60480.0)
        self.assertEqual(out["status"], "trigger")

    def test_08_line_long_close_below_line(self):
        out = run_bitunix(
            bitunix_line_setup("long", 60500, None, 60480.0), 60480.0)
        self.assertEqual(out["status"], "no_trigger")

    def test_09_line_short_close_above_line(self):
        out = run_bitunix(
            bitunix_line_setup("short", 60500, None, 60534.25), 60534.25)
        self.assertEqual(out["status"], "no_trigger")

    def test_10_line_long_close_far_above_line_never_past_target(self):
        out = run_bitunix(
            bitunix_line_setup("long", 60500, None, 62000.0), 62000.0)
        self.assertEqual(out["status"], "trigger")

    def test_11_price_long_past_target_with_target(self):
        out = run_bitunix(
            bitunix_price_setup("long", 60500, 60600, 60650.0), 60650.0)
        self.assertEqual(out["status"], "past_target")

    def test_12_price_short_past_target_with_target(self):
        out = run_bitunix(
            bitunix_price_setup("short", 60500, 60400, 60350.0), 60350.0)
        self.assertEqual(out["status"], "past_target")

    def test_13_line_long_past_target_with_target(self):
        out = run_bitunix(
            bitunix_line_setup("long", 60500, 60600, 60600.0), 60600.0)
        self.assertEqual(out["status"], "past_target")

    def test_14_line_short_past_target_with_target(self):
        out = run_bitunix(
            bitunix_line_setup("short", 60500, 60400, 60350.0), 60350.0)
        self.assertEqual(out["status"], "past_target")


class IbkrNoTargetTests(unittest.TestCase):
    """IBKR checker: price and line triggers with no target, plus the
    creation-bar code path (1h only, path 1) alongside the newest-bar
    path (path 2)."""

    def test_01_price_long_close_above_trigger(self):
        out = run_ibkr(
            ibkr_price_setup("long", 7250, None, IBKR_CREATED_NEWEST),
            7255.0)
        self.assertEqual(out["status"], "trigger")

    def test_02_price_short_close_below_trigger(self):
        out = run_ibkr(
            ibkr_price_setup("short", 7250, None, IBKR_CREATED_NEWEST),
            7245.0)
        self.assertEqual(out["status"], "trigger")

    def test_03_price_long_close_below_trigger(self):
        out = run_ibkr(
            ibkr_price_setup("long", 7250, None, IBKR_CREATED_NEWEST),
            7245.0)
        self.assertEqual(out["status"], "no_trigger")

    def test_04_price_short_close_above_trigger(self):
        out = run_ibkr(
            ibkr_price_setup("short", 7250, None, IBKR_CREATED_NEWEST),
            7255.0)
        self.assertEqual(out["status"], "no_trigger")

    def test_05_price_long_close_far_above_trigger_never_past_target(self):
        out = run_ibkr(
            ibkr_price_setup("long", 7250, None, IBKR_CREATED_NEWEST),
            7400.0)
        self.assertEqual(out["status"], "trigger")

    def test_06_line_long_close_above_line(self):
        out = run_ibkr(
            ibkr_line_setup("long", 7250, None, IBKR_CREATED_NEWEST),
            7255.0)
        self.assertEqual(out["status"], "trigger")

    def test_07_line_short_close_below_line(self):
        out = run_ibkr(
            ibkr_line_setup("short", 7250, None, IBKR_CREATED_NEWEST),
            7245.0)
        self.assertEqual(out["status"], "trigger")

    def test_08_line_long_close_below_line(self):
        out = run_ibkr(
            ibkr_line_setup("long", 7250, None, IBKR_CREATED_NEWEST),
            7245.0)
        self.assertEqual(out["status"], "no_trigger")

    def test_09_line_short_close_above_line(self):
        out = run_ibkr(
            ibkr_line_setup("short", 7250, None, IBKR_CREATED_NEWEST),
            7255.0)
        self.assertEqual(out["status"], "no_trigger")

    def test_10_line_long_close_far_above_line_never_past_target(self):
        out = run_ibkr(
            ibkr_line_setup("long", 7250, None, IBKR_CREATED_NEWEST),
            7400.0)
        self.assertEqual(out["status"], "trigger")

    def test_11_price_long_past_target_with_target(self):
        out = run_ibkr(
            ibkr_price_setup("long", 7250, 7260, IBKR_CREATED_NEWEST),
            7265.0)
        self.assertEqual(out["status"], "past_target")

    def test_12_price_short_past_target_with_target(self):
        out = run_ibkr(
            ibkr_price_setup("short", 7250, 7240, IBKR_CREATED_NEWEST),
            7235.0)
        self.assertEqual(out["status"], "past_target")

    def test_13_line_long_past_target_with_target(self):
        out = run_ibkr(
            ibkr_line_setup("long", 7250, 7260, IBKR_CREATED_NEWEST),
            7260.0)
        self.assertEqual(out["status"], "past_target")

    def test_14_line_short_past_target_with_target(self):
        out = run_ibkr(
            ibkr_line_setup("short", 7250, 7240, IBKR_CREATED_NEWEST),
            7235.0)
        self.assertEqual(out["status"], "past_target")

    def test_15_price_no_target_creation_bar_triggers(self):
        # Path 1 (creation-bar, 1h only): the 14:00 bar (creation bar)
        # closes above the trigger while the newest (15:00) bar closes
        # below it. The creation bar wins -> trigger.
        out = run_ibkr(
            ibkr_price_setup("long", 7250, None, IBKR_CREATED_MIDDLE),
            7245.0, middle_close=7255.0)
        self.assertEqual(out["status"], "trigger")

    def test_16_price_with_target_creation_bar_past_target(self):
        # Dec 22, 2026 ETH incident: past-target is judged on the
        # newest (trigger) close / current, never the creation/prior
        # bar. Creation bar beyond the target, newest close back
        # below the trigger -> no_trigger (watching), not terminal.
        out = run_ibkr(
            ibkr_price_setup("long", 7250, 7260, IBKR_CREATED_MIDDLE),
            7245.0, middle_close=7265.0)
        self.assertEqual(out["status"], "no_trigger")

    def test_17_price_no_target_creation_bar_falls_through_to_newest(self):
        # Path 1 does not trigger (creation bar closes below the
        # trigger); the newest bar closes above it -> trigger.
        out = run_ibkr(
            ibkr_price_setup("long", 7250, None, IBKR_CREATED_MIDDLE),
            7255.0, middle_close=7245.0)
        self.assertEqual(out["status"], "trigger")


if __name__ == "__main__":
    unittest.main(verbosity=2)
