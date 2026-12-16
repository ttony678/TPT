#!/usr/bin/env python3
"""Level abstraction tests.

The checkers ask a level source for the level at a bar instead of
computing fixed prices and trend-line values inline. These tests pin
both implementations and the checker verdicts that route through
them. All bars are fake; no network, no orders, no live state.
"""
import datetime as dt
import math
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _harness import load_checker, run_checker

BITUNIX = load_checker("bitunix")
IBKR = load_checker("ibkr")
level_lib = BITUNIX.level_lib
instrument = BITUNIX.instrument


def utc(y, m, d, hh, mm=0):
    return dt.datetime(y, m, d, hh, mm, tzinfo=dt.timezone.utc)


def line_cfg(price=47000.0, slope=0.0, anchor="2026-12-09 04:00"):
    return {"kind": "ray", "scale": "log",
            "anchor1": {"price": price, "time_utc": "2026-12-09 00:00"},
            "anchor2": {"price": price, "time_utc": anchor},
            "log_slope_per_bar": slope}


def bitunix_bars(closes, start=18):
    """Fake 1h bars, newest first (the Bitunix checker shape)."""
    return [{"open_utc": utc(2026, 12, 9, start - i),
             "open": c, "high": c, "low": c, "close": c}
            for i, c in enumerate(closes)]


def bitunix_setup(**overrides):
    setup = {"id": "t-level", "symbol": "BTCUSDT", "target": None,
             "direction": "long", "timeframe": "1h",
             "created": "2026-12-09T10:00:00-08:00"}
    setup.update(overrides)
    return setup


class TestFixedPriceLevel(unittest.TestCase):
    def test_constant_across_bars_and_current_bar(self):
        level = level_lib.FixedPriceLevel(47000)
        bars = [{"open_utc": utc(2026, 12, 9, 16), "close": 1.0},
                {"open_ts": 1234567890, "close": 2.0},
                {"open_utc": "2026-12-09T18:00:00Z", "close": 3.0}]
        for bar in bars:
            # The supplied value is returned exactly (int stays int),
            # preserving checker JSON types.
            self.assertIs(level.value_at(bar, bars), level.price)
            self.assertEqual(level.value_at(bar, bars), 47000)
        self.assertEqual(level.current_value(bars[-1], bars), 47000)


class TestTrendLineLevelTimestamp(unittest.TestCase):
    def test_matches_line_value_at_instant_with_log_slope(self):
        cfg = line_cfg(slope=0.01)
        level = level_lib.TrendLineLevel.timestamp(cfg, 3600)
        ray = instrument.Line.from_cfg(cfg)
        bars = [{"open_utc": utc(2026, 12, 9, h), "close": 47000.0}
                for h in (4, 5, 6, 7)]
        for bar in bars:
            self.assertEqual(
                level.value_at(bar, bars),
                BITUNIX.line_value_at_instant(cfg, 3600, bar["open_utc"]))
        self.assertEqual(level.value_at(bars[-1], bars),
                         ray.value_at_bars(3.0))
        self.assertEqual(level.current_value(
            {"open_utc": utc(2026, 12, 9, 8)}, bars),
            ray.value_at_bars(4.0))

    def test_decoupled_offsets_closed_and_current_bars(self):
        # Bitunix decoupled convention: a closed trigger bar reads the
        # line at its close instant; the forming line reads it at now.
        cfg = line_cfg(slope=0.01)
        level = level_lib.TrendLineLevel.timestamp(
            cfg, 4 * 3600, instant_offset_secs=3600,
            current_instant_offset_secs=0)
        ray = instrument.Line.from_cfg(cfg)
        bar = {"open_utc": utc(2026, 12, 9, 8), "close": 47000.0}
        self.assertEqual(level.value_at(bar, [bar]),
                         ray.value_at(4 * 3600, utc(2026, 12, 9, 9)))
        self.assertEqual(level.current_value(
            {"instant": utc(2026, 12, 9, 10, 30)}, [bar]),
            ray.value_at(4 * 3600, utc(2026, 12, 9, 10, 30)))


class TestTrendLineLevelCounted(unittest.TestCase):
    def test_counts_printed_bars_not_clock_hours(self):
        # The 22:00 UTC bar never printed (halt): the 23:00 bar is
        # two printed bars after the 20:00 anchor, not three hours.
        cfg = {"anchor2": {"price": 100.0,
                           "time_utc": "2026-12-09 20:00"},
               "log_slope_per_bar": 0.01}
        opens = [utc(2026, 12, 9, 20), utc(2026, 12, 9, 21),
                 utc(2026, 12, 9, 23), utc(2026, 12, 10, 0)]
        bars = [{"open_ts": int(o.timestamp()), "close": 100.0}
                for o in opens]
        level = level_lib.TrendLineLevel.counted(
            cfg, IBKR.count_bars_between, current_index_offset=1)
        ray = instrument.Line.from_cfg(cfg)
        self.assertEqual(level.value_at(bars[2], bars),
                         ray.value_at_bars(2))
        # The forming bar adds one index step (IBKR coupled rule).
        self.assertEqual(level.current_value(
            {"open_utc": utc(2026, 12, 10, 1)}, bars),
            ray.value_at_bars(4))

    def test_counts_4h_buckets(self):
        cfg = {"anchor2": {"price": 100.0,
                           "time_utc": "2026-12-09 23:00"},
               "log_slope_per_bar": 0.01}
        et = dt.timezone(dt.timedelta(hours=-5))
        buckets = [{"start_et": dt.datetime(2026, 12, 9, 18, tzinfo=et),
                    "close": 100.0},
                   {"start_et": dt.datetime(2026, 12, 9, 22, tzinfo=et),
                    "close": 100.0},
                   {"start_et": dt.datetime(2026, 12, 10, 2, tzinfo=et),
                    "close": 100.0}]
        level = level_lib.TrendLineLevel.counted(
            cfg, IBKR.count_4h_between, current_index_offset=1)
        ray = instrument.Line.from_cfg(cfg)
        # Anchor 23:00 UTC is the 18:00 ET bucket; 22:00 ET is one
        # bucket later.
        self.assertEqual(level.value_at(buckets[1], buckets),
                         ray.value_at_bars(1))
        self.assertEqual(level.current_value(
            {"open_utc": utc(2026, 12, 10, 11)}, buckets),
            ray.value_at_bars(3))


class TestTrendLineLevelInterpolated(unittest.TestCase):
    def test_matches_ibkr_line_value_at(self):
        cfg = {"anchor2": {"price": 100.0,
                           "time_utc": "2026-12-09 20:00"},
               "log_slope_per_bar": 0.01}
        opens = [utc(2026, 12, 9, 20), utc(2026, 12, 9, 21),
                 utc(2026, 12, 9, 23), utc(2026, 12, 10, 0)]
        bars = [{"open_ts": int(o.timestamp()), "close": 100.0}
                for o in opens]
        level = level_lib.TrendLineLevel.interpolated(cfg, "1h")
        for instant in (utc(2026, 12, 9, 23), utc(2026, 12, 9, 23, 30),
                        utc(2026, 12, 10, 0, 45)):
            self.assertEqual(
                level.value_at({"instant": instant}, bars),
                IBKR.line_value_at(cfg, bars, "1h", instant))
        ray = instrument.Line.from_cfg(cfg)
        self.assertEqual(
            level.value_at({"instant": utc(2026, 12, 9, 23, 30)}, bars),
            ray.value_at_bars(2.5))

    def test_no_line_bar_at_or_before_instant(self):
        cfg = {"anchor2": {"price": 100.0,
                           "time_utc": "2026-12-09 20:00"},
               "log_slope_per_bar": 0.01}
        level = level_lib.TrendLineLevel.interpolated(cfg, "1h")
        with self.assertRaises(RuntimeError):
            level.value_at({"instant": utc(2026, 12, 9, 19)},
                           [{"open_ts": int(
                               utc(2026, 12, 9, 20).timestamp())}])


class TestBitunixTriggerParity(unittest.TestCase):
    def _status(self, direction, close, **entry):
        cfg = BITUNIX.validate(bitunix_setup(direction=direction, **entry))
        out, _ctx = BITUNIX.evaluate_entry(
            cfg, bitunix_bars([close, close, close]), close,
            utc(2026, 12, 9, 18, 1))
        return out

    def test_price_trigger_both_directions(self):
        cases = [("long", 48000.0, "trigger"),
                 ("long", 46000.0, "no_trigger"),
                 ("short", 46000.0, "trigger"),
                 ("short", 48000.0, "no_trigger")]
        for direction, close, expected in cases:
            with self.subTest(direction=direction, close=close):
                out = self._status(direction, close,
                                   trigger_price=47000.0)
                self.assertEqual(out["status"], expected)
                self.assertEqual(out["gap"], close - 47000.0)

    def test_line_trigger_both_directions(self):
        cases = [("long", 48000.0, "trigger"),
                 ("long", 46000.0, "no_trigger"),
                 ("short", 46000.0, "trigger"),
                 ("short", 48000.0, "no_trigger")]
        for direction, close, expected in cases:
            with self.subTest(direction=direction, close=close):
                out = self._status(direction, close, line=line_cfg())
                self.assertEqual(out["status"], expected)
                self.assertEqual(out["line"], 47000.0)
                self.assertEqual(out["forming_bar_line"], 47000.0)

    def test_line_limit_price_on_sloping_line(self):
        cfg = BITUNIX.validate(bitunix_setup(
            timeframe="4h", line_timeframe="4h",
            line_limit=line_cfg(slope=0.01)))
        # No network: BTC quotePrecision is 1 (Dec 15, 2026).
        cfg.instrument.feed = type("F", (), {
            "quote_precision": staticmethod(lambda s: 1)})
        bars = [{"open_utc": utc(2026, 12, 9, 12 - 4 * i),
                 "open": 48000.0, "high": 48010.0, "low": 47990.0,
                 "close": 48000.0} for i in range(3)]
        out, _ctx = BITUNIX.evaluate_entry(
            cfg, bars, 48000.0, utc(2026, 12, 9, 18, 1))
        # Forming 4h bar opens 16:00 UTC, three 4h bars after the
        # 04:00 anchor: 47000 * exp(0.03), rounded nearest to BTC
        # quotePrecision (1 decimal, Dec 15, 2026).
        self.assertEqual(out["line_limit_price"],
                         round(47000.0 * math.exp(0.03), 1))
        self.assertEqual(out["line_limit_price"], 48431.4)


class TestBitunixExitParity(unittest.TestCase):
    def _exit(self, direction, closes, exit_cfg):
        cfg = BITUNIX.validate(bitunix_setup(
            direction=direction, trigger_price=47500.0, exit=exit_cfg,
            watermarks={"1h": "2026-12-09T16:00:00Z"}))
        fields, _close_dt = BITUNIX.evaluate_exit(
            cfg, bitunix_bars(closes), utc(2026, 12, 9, 18), closes[0])
        return fields

    def test_price_exit_walk_both_directions(self):
        # Missed bars are 17:00 then 18:00 (newest first in `closes`).
        long_hit = self._exit(
            "long", [47000.0, 45500.0, 48000.0],
            {"price": 46000, "timeframe": "1h"})
        self.assertTrue(long_hit["exit_hit"])
        self.assertEqual(long_hit["exit_bar_utc"], "2026-12-09 17:00")
        self.assertEqual(long_hit["exit_close"], 45500.0)
        self.assertEqual(long_hit["exit_price"], 46000.0)

        short_hit = self._exit(
            "short", [47000.0, 48500.0, 46000.0],
            {"price": 48000, "timeframe": "1h"})
        self.assertTrue(short_hit["exit_hit"])
        self.assertEqual(short_hit["exit_bar_utc"], "2026-12-09 17:00")
        self.assertEqual(short_hit["exit_close"], 48500.0)

        for direction, price in (("long", 46000), ("short", 48000)):
            with self.subTest(direction=direction):
                fields = self._exit(
                    direction, [47000.0, 47000.0, 48000.0],
                    {"price": price, "timeframe": "1h"})
                self.assertFalse(fields["exit_hit"])

    def test_line_exit_walk_both_directions(self):
        long_hit = self._exit(
            "long", [47000.0, 46000.0, 48000.0],
            {"line": line_cfg(), "timeframe": "1h"})
        self.assertTrue(long_hit["exit_hit"])
        self.assertEqual(long_hit["exit_line"], 47000.0)
        # Preserved asymmetry: a line exit reports the newest bar,
        # not the first hit bar (a price exit reports the hit bar).
        self.assertEqual(long_hit["exit_bar_utc"], "2026-12-09 18:00")
        self.assertEqual(long_hit["exit_close"], 47000.0)

        short_hit = self._exit(
            "short", [47000.0, 48000.0, 46000.0],
            {"line": line_cfg(), "timeframe": "1h"})
        self.assertTrue(short_hit["exit_hit"])
        self.assertEqual(short_hit["exit_line"], 47000.0)

        for direction in ("long", "short"):
            with self.subTest(direction=direction):
                fields = self._exit(
                    direction, [47000.0, 47000.0, 48000.0],
                    {"line": line_cfg(), "timeframe": "1h"})
                self.assertFalse(fields["exit_hit"])


def ibkr_bars(closes):
    """Fake 1h bars, oldest first, opening 13:00 UTC Nov 26."""
    base = dt.datetime(2026, 11, 26, 13, 0, tzinfo=dt.timezone.utc)
    return [{"open_ts": int((base + dt.timedelta(hours=i)).timestamp()),
             "open": c, "high": c, "low": c, "close": c}
            for i, c in enumerate(closes)]


def run_ibkr(setup, closes):
    bars = ibkr_bars(closes)
    return run_checker(IBKR, setup, {
        "resolve_front_month": lambda symbol: (815824257, 5),
        "fetch_1h_bars": lambda conid, period="5d": (bars, closes[-1]),
        "fetch_30m_bars": lambda conid, period="1d": (bars, closes[-1]),
        "fetch_1d_bars": lambda conid, period="1y": (bars, closes[-1],
                                                     None),
        "fetch_line_bars": lambda conid, line_tf, anchor_ts: bars,
    })


def ibkr_setup(direction, exit_cfg):
    return {"id": "t-level", "symbol": "MES", "direction": direction,
            "timeframe": "1h", "trigger_price": 7250, "target": None,
            "exit": exit_cfg, "created": "2026-11-26T16:15:00+00:00",
            "watermarks": {"1h": "2026-11-26T13:00:00Z"}}


class TestIbkrExitParity(unittest.TestCase):
    """Missed bars are the 14:00 and 15:00 bars; the hit, when there
    is one, is on the 14:00 bar and the newest bar is back safe."""

    def test_price_exit_walk_both_directions(self):
        long_hit = run_ibkr(
            ibkr_setup("long", {"price": 7240, "timeframe": "1h"}),
            [7250.0, 7230.0, 7255.0])
        self.assertTrue(long_hit["exit_hit"])
        self.assertEqual(long_hit["exit_price"], 7240.0)

        short_hit = run_ibkr(
            ibkr_setup("short", {"price": 7260, "timeframe": "1h"}),
            [7250.0, 7270.0, 7245.0])
        self.assertTrue(short_hit["exit_hit"])
        self.assertEqual(short_hit["exit_price"], 7260.0)

        for direction, price in (("long", 7240), ("short", 7260)):
            with self.subTest(direction=direction):
                out = run_ibkr(
                    ibkr_setup(direction,
                               {"price": price, "timeframe": "1h"}),
                    [7250.0, 7250.0, 7250.0])
                self.assertFalse(out["exit_hit"])

    def test_line_exit_walk_both_directions(self):
        flat = {"anchor1": {"price": 7250,
                            "time_utc": "2026-11-26 13:00"},
                "anchor2": {"price": 7250,
                            "time_utc": "2026-11-26 13:00"},
                "kind": "ray", "log_slope_per_bar": 0, "scale": "log"}
        long_hit = run_ibkr(
            ibkr_setup("long", {"line": flat, "timeframe": "1h"}),
            [7250.0, 7240.0, 7255.0])
        self.assertTrue(long_hit["exit_hit"])
        self.assertEqual(long_hit["exit_line"], 7250.0)

        short_hit = run_ibkr(
            ibkr_setup("short", {"line": flat, "timeframe": "1h"}),
            [7250.0, 7260.0, 7245.0])
        self.assertTrue(short_hit["exit_hit"])
        self.assertEqual(short_hit["exit_line"], 7250.0)

        for direction in ("long", "short"):
            with self.subTest(direction=direction):
                out = run_ibkr(
                    ibkr_setup(direction,
                               {"line": flat, "timeframe": "1h"}),
                    [7250.0, 7250.0, 7250.0])
                self.assertFalse(out["exit_hit"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
