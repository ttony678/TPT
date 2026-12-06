#!/usr/bin/env python3
"""Unit tests for the no-target trigger bug in both checkers (Nov 26, 2026).

A price or line trigger with no target (no TP) crashed the checker: the
past-target check compared the close to target=None, raising TypeError and
stopping the setup with NEEDS AGENT. Fixed in the Bitunix checker (commit
f31be1d) and the IBKR checker (this build) by guarding every past-target
comparison with `target is not None`. No target means no past-target.

The tests run the checker's real main() in-process with the fetch layer
monkey-patched to return canned bars, so they need no live API, no gateway,
no signer, and they place no orders. Each case asserts the reported
`status`, not just "no crash".

Cases (each run against both checkers where the code paths allow):
  Price entry, no target:
    1. long, close above trigger -> trigger
    2. short, close below trigger -> trigger
    3. long, close below trigger -> no_trigger
    4. short, close above trigger -> no_trigger
    5. long, close far above trigger -> trigger, never past_target
  Line trigger, no target (flat line, slope 0, so the line value is the
  anchor2 price at every bar):
    6. long, close above the line -> trigger
    7. short, close below the line -> trigger
    8. long, close below the line -> no_trigger
    9. short, close above the line -> no_trigger
   10. long, close far above the line -> trigger, never past_target
  Regression (with a target, past-target still works):
   11. price long, close above trigger AND at/beyond target -> past_target
   12. price short, close below trigger AND at/below target -> past_target
   13. line long, close above line AND at target -> past_target
   14. line short, close below line AND at/below target -> past_target

IBKR-only (the IBKR checker has two price-entry code paths, both live):
   15. price, no target, creation-bar path: the creation bar (older)
       closes above the trigger while the newest bar closes below it ->
       trigger (the creation bar wins).
   16. price, with target, creation-bar path: the creation bar closes
       above the trigger AND at/beyond the target -> past_target.
   17. price, no target, creation-bar path falls through: the creation
       bar does not trigger, the newest bar does -> trigger.

Run: python3 tests/test_checkers_no_target.py
  (from ~/workspace/goals/trading-setup-monitoring-and-paper-trading)
or:  python3 -m unittest tests.test_checkers_no_target -v
  (from the same directory)
"""
import contextlib
import datetime as dt
import importlib.util
import io
import json
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
GOAL = os.path.dirname(HERE)
BITUNIX_CHECKER = os.path.join(
    os.path.expanduser("~"), "workspace", "custom-connectors",
    "custom.bitunix", "bin", "check_setup.py")
IBKR_CHECKER = os.path.join(
    os.path.expanduser("~"), "workspace", "custom-connectors",
    "custom.ibkr", "bin", "check_setup.py")


def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


BITUNIX = load_module("bitunix_checker", BITUNIX_CHECKER)
IBKR = load_module("ibkr_checker", IBKR_CHECKER)


def run_checker(mod, setup, patches):
    """Run a checker's main() on `setup` (a dict) with `patches` applied
    (a dict of module attribute name -> replacement). Returns the parsed
    JSON output dict. Raises AssertionError if main() exits with an error
    (err() calls sys.exit(1) after printing an error JSON)."""
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
        json.dump(setup, f)
        path = f.name
    saved_argv = sys.argv
    saved = {}
    try:
        for name, fn in patches.items():
            saved[name] = getattr(mod, name)
            setattr(mod, name, fn)
        sys.argv = ["check_setup.py", path]
        buf = io.StringIO()
        try:
            with contextlib.redirect_stdout(buf):
                mod.main()
        except SystemExit as e:
            raise AssertionError(
                "checker exited (%s); output: %s" % (e.code, buf.getvalue()))
        return json.loads(buf.getvalue())
    finally:
        for name, fn in saved.items():
            setattr(mod, name, fn)
        sys.argv = saved_argv
        os.unlink(path)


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
        # Path 1 with a target: the creation bar closes above the
        # trigger AND at/beyond the target -> past_target.
        out = run_ibkr(
            ibkr_price_setup("long", 7250, 7260, IBKR_CREATED_MIDDLE),
            7245.0, middle_close=7265.0)
        self.assertEqual(out["status"], "past_target")

    def test_17_price_no_target_creation_bar_falls_through_to_newest(self):
        # Path 1 does not trigger (creation bar closes below the
        # trigger); the newest bar closes above it -> trigger.
        out = run_ibkr(
            ibkr_price_setup("long", 7250, None, IBKR_CREATED_MIDDLE),
            7255.0, middle_close=7245.0)
        self.assertEqual(out["status"], "trigger")


if __name__ == "__main__":
    unittest.main(verbosity=2)
