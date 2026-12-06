"""Unit tests for advancing the exit watermark each run (Nov 27).

The hazard: the exit watermark was seeded at entry and never advanced, so
the checker re-walked every bar since entry on each run. Raising an exit
level was then evaluated against old post-entry bars that closed below
the new level, and the exit fired on the first such bar. On Nov 27 01:29
The user tightened the BTC/ETH/ADA exits (BTC 60400 -> 61650, ETH 1680 ->
1725, ADA 0.1480 -> 0.1520) and the Trader agent caught it, re-seeding
each watermark manually to 2026-11-27T09:00:00Z. The durable fix is to
make the watermark advance: after each run where an in_trade setup's exit
is evaluated and does NOT fire, the monitor advances the exit watermark
to the newest closed bar on the exit timeframe, so a changed exit level
applies only to bars closing after the change.

Run from the trading goal dir:
    python3 tests/test_exit_watermark_advance.py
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
from types import SimpleNamespace

HERE = os.path.dirname(os.path.abspath(__file__))
GOAL = os.path.dirname(HERE)
MONITOR = os.path.join(GOAL, "bin", "monitor.py")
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


MON = load_module("monitor", MONITOR)
BITUNIX = load_module("bitunix_checker", BITUNIX_CHECKER)
IBKR = load_module("ibkr_checker", IBKR_CHECKER)


def run_checker(mod, setup, patches):
    """Run a checker's main() on `setup` (a dict) with `patches` applied.
    Returns the parsed JSON output dict."""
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


def fake_ctx():
    return SimpleNamespace(
        live=[],
        venues={"bitunix": SimpleNamespace(status="ok"),
                "ibkr": SimpleNamespace(status="ok")})


def in_trade_setup(symbol="ADAUSDT", venue="Bitunix", exit_price=0.152,
                   exit_tf="30m", watermarks=None):
    return {
        "id": "test-exit-wm", "symbol": symbol, "venue": venue,
        "direction": "long", "timeframe": "30m",
        "entry_price": 0.15, "target": None, "stop": None,
        "exit": {"price": exit_price, "timeframe": exit_tf},
        "watermarks": dict(watermarks or {}),
    }


def checker_out_no_hit(newest_open="2026-11-27T09:30:00Z"):
    return {
        "exit_hit": False, "now_price": 0.153, "report_bar": None,
        "basis": None,
        "watermark": {"exit": {"timeframe": "30m",
                               "newest_open_utc": newest_open,
                               "stored": "2026-11-27T09:00:00Z",
                               "status": "new"}},
    }


# ------------------------------------------------------- advance function

class AdvanceExitWatermarkTests(unittest.TestCase):
    def test_advances_to_newest_closed_bar(self):
        setup = in_trade_setup(watermarks={"30m": "2026-11-27T09:00:00Z"})
        got = MON.advance_exit_watermark(
            setup, checker_out_no_hit("2026-11-27T09:30:00Z"))
        self.assertEqual(got, "2026-11-27T09:30:00Z")
        self.assertEqual(setup["watermarks"]["30m"], "2026-11-27T09:30:00Z")

    def test_uses_exit_timeframe_not_trigger(self):
        # Exit on 1h, trigger on 30m: the 1h watermark advances, the 30m
        # trigger watermark is untouched.
        setup = in_trade_setup(exit_tf="1h", watermarks={
            "30m": "2026-11-27T09:00:00Z",
            "1h": "2026-11-27T08:00:00Z"})
        out = checker_out_no_hit("2026-11-27T09:00:00Z")
        out["watermark"]["exit"]["timeframe"] = "1h"
        got = MON.advance_exit_watermark(setup, out)
        self.assertEqual(got, "2026-11-27T09:00:00Z")
        self.assertEqual(setup["watermarks"]["1h"], "2026-11-27T09:00:00Z")
        self.assertEqual(setup["watermarks"]["30m"], "2026-11-27T09:00:00Z")

    def test_no_exit_watermark_returns_none_and_changes_nothing(self):
        setup = in_trade_setup(watermarks={"30m": "2026-11-27T09:00:00Z"})
        got = MON.advance_exit_watermark(setup, {"exit_hit": False})
        self.assertIsNone(got)
        self.assertEqual(setup["watermarks"]["30m"], "2026-11-27T09:00:00Z")

    def test_falls_back_to_exit_bar_utc(self):
        # No watermark block, but exit_bar_utc present (space-separated,
        # normalized to ISO with Z, mirroring seed_exit_watermark: the
        # input has no seconds, so the output has none either).
        setup = in_trade_setup(watermarks={"30m": "2026-11-27T09:00:00Z"})
        got = MON.advance_exit_watermark(
            setup, {"exit_hit": False, "exit_bar_utc": "2026-11-27 09:30"})
        self.assertEqual(got, "2026-11-27T09:30Z")
        self.assertEqual(setup["watermarks"]["30m"], "2026-11-27T09:30Z")

    def test_same_key_advances_trigger_too(self):
        # Exit and trigger on the same timeframe (30m): advancing the
        # exit watermark writes the same key, which is harmless for an
        # in_trade setup because the trigger is done.
        setup = in_trade_setup(watermarks={"30m": "2026-11-27T09:00:00Z"})
        MON.advance_exit_watermark(
            setup, checker_out_no_hit("2026-11-27T09:30:00Z"))
        self.assertEqual(setup["watermarks"]["30m"], "2026-11-27T09:30:00Z")


# ------------------------------------------- evaluate functions advance it

class EvaluateAdvancesTests(unittest.TestCase):
    def test_evaluate_exit_bitunix_advances_when_no_hit(self):
        setup = in_trade_setup(watermarks={"30m": "2026-11-27T09:00:00Z"})
        ctx = fake_ctx()
        position = {"positionId": "1", "unrealizedPNL": 0.05,
                    "leverage": 50, "marginMode": "CROSS"}
        status = MON.evaluate_exit_bitunix(
            ctx, setup, checker_out_no_hit("2026-11-27T09:30:00Z"), position)
        self.assertEqual(status, "in_trade")
        self.assertEqual(setup["watermarks"]["30m"], "2026-11-27T09:30:00Z")
        self.assertEqual(len(ctx.live), 1)
        self.assertEqual(ctx.live[0]["setup_id"], "test-exit-wm")

    def test_evaluate_exit_ibkr_advances_when_no_hit(self):
        setup = in_trade_setup(symbol="MES", venue="IBKR", exit_price=7200,
                               watermarks={"30m": "2026-11-27T09:00:00Z"})
        ctx = fake_ctx()
        status = MON.evaluate_exit_ibkr(
            ctx, setup, checker_out_no_hit("2026-11-27T09:30:00Z"), 12.5)
        self.assertEqual(status, "in_trade")
        self.assertEqual(setup["watermarks"]["30m"], "2026-11-27T09:30:00Z")
        self.assertEqual(len(ctx.live), 1)


# --------------------------------------- Nov 27 regression (checker level)
# ADA long, exit raised 0.1480 -> 0.1520. Bars (30m, newest first):
#   09:00 close 0.1530 (above the new exit, no fire)
#   08:30 close 0.1500 (below the new exit: the historical bar)
#   08:00 close 0.1540, 07:30 close 0.1540 (above, no fire)

def ada_bars():
    base = dt.datetime(2026, 11, 26, 7, 30, tzinfo=dt.timezone.utc)
    closes = [0.1540, 0.1540, 0.1500, 0.1530]  # oldest first
    bars = []
    for i, close in enumerate(closes):
        open_utc = base + dt.timedelta(minutes=30 * i)
        bars.append({"open_utc": open_utc, "open": close, "high": close,
                     "low": close, "close": close})
    return list(reversed(bars))  # newest first, as spot_bars returns


def ada_exit_setup(watermark_30m):
    return {
        "id": "test-ada-exit", "symbol": "ADAUSDT", "direction": "long",
        "timeframe": "30m",
        "exit": {"price": 0.152, "timeframe": "30m"},
        "target": None, "created": "2026-11-26T18:38:00+00:00",
        "watermarks": {"30m": watermark_30m},
    }


def run_bitunix_exit(setup):
    bars = ada_bars()
    return run_checker(BITUNIX, setup, {
        "spot_bars": lambda symbol, timeframe, limit=10,
        end_time_s=None: bars,
        "spot_last_price": lambda symbol: 0.153,
    })


class Nov27RegressionTests(unittest.TestCase):
    def test_raised_exit_does_not_fire_once_watermark_advanced(self):
        # Watermark advanced past the historical bar (08:30): the missed
        # walk covers only the newest bar (09:00, close 0.1530), so the
        # raised exit (0.152) does NOT fire.
        out = run_bitunix_exit(ada_exit_setup("2026-11-26T08:30:00Z"))
        self.assertFalse(out["exit_hit"])
        self.assertEqual(
            [b["open_utc"] for b in out["missed_bars"]],
            ["2026-11-26T09:00:00Z"])

    def test_raised_exit_fires_when_watermark_still_at_entry(self):
        # Watermark still at entry (07:30): the missed walk includes the
        # historical bar (08:30, close 0.1500 < 0.152), so the raised exit
        # DOES fire. This is the Nov 27 incident; the test would have
        # caught it.
        out = run_bitunix_exit(ada_exit_setup("2026-11-26T07:30:00Z"))
        self.assertTrue(out["exit_hit"])
        self.assertEqual(out["exit_close"], 0.15)
        self.assertIn("2026-11-26T08:30:00Z",
                      [b["open_utc"] for b in out["missed_bars"]])


# --------------------------------------------- IBKR checker exit watermark

def ibkr_bars():
    base = dt.datetime(2026, 11, 26, 13, 0, tzinfo=dt.timezone.utc)
    bars = []
    for i, close in enumerate((7250.0, 7250.0, 7260.0)):
        open_utc = base + dt.timedelta(hours=i)
        bars.append({"open_ts": int(open_utc.timestamp()),
                     "open": close, "high": close, "low": close,
                     "close": close})
    return bars


class IbkrExitWatermarkTests(unittest.TestCase):
    def test_ibkr_checker_returns_exit_watermark_block(self):
        # The monitor's advance reads watermark.exit.newest_open_utc;
        # confirm the IBKR checker emits that block for a setup with an
        # exit (1h exit timeframe, the simplest path).
        setup = {
            "id": "test-ibkr-exit-wm", "symbol": "MES", "direction": "long",
            "timeframe": "1h", "trigger_price": 7240, "target": None,
            "exit": {"price": 7200, "timeframe": "1h"},
            "created": "2026-11-26T16:15:00+00:00",
            "watermarks": {"1h": "2026-11-26T13:00:00Z"},
        }
        bars = ibkr_bars()
        out = run_checker(IBKR, setup, {
            "resolve_front_month": lambda symbol: (815824257, 5),
            "fetch_1h_bars": lambda conid, period="5d": (bars, 7260.0),
            "fetch_30m_bars": lambda conid, period="1d": (bars, 7260.0),
            "fetch_1d_bars": lambda conid, period="1y": (bars, 7260.0, None),
            "fetch_line_bars": lambda conid, line_tf, anchor_ts: bars,
        })
        wm = (out.get("watermark") or {}).get("exit") or {}
        self.assertIn("newest_open_utc", wm)
        self.assertEqual(wm["newest_open_utc"], "2026-11-26T15:00:00Z")


if __name__ == "__main__":
    unittest.main(verbosity=2)
