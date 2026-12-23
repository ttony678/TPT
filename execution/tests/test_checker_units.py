#!/usr/bin/env python3
"""Direct unit tests for the checker units (Dec 9, item 4).

main() is now a thin wrapper over validate / evaluate_entry /
evaluate_exit / report_bar. These tests call the units directly with
fake bars (no subprocess, no network), proving they are testable in
isolation. The subprocess-level tests (test_line_limit.py and friends)
still prove the end-to-end output is unchanged.

All exchange calls are mocked/faked; no real orders, no live state.

Run from the trading goal dir:
    python3 tests/test_checker_units.py
"""
import datetime as dt
import os
import sys
import unittest
import unittest.mock as mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _harness import load_checker

BITUNIX = load_checker("bitunix")


def utc(y, m, d, hh, mm=0):
    return dt.datetime(y, m, d, hh, mm, tzinfo=dt.timezone.utc)


def bars_for(closes, start=18):
    """Fake 1h bars, newest first, opens start, start-1, ... UTC Dec 9."""
    return [{"open_utc": utc(2026, 12, 9, start - i),
             "open": c, "high": c + 10.0, "low": c - 10.0,
             "close": c} for i, c in enumerate(closes)]


def flat_line(price=47000.0):
    return {"kind": "ray", "scale": "log",
            "anchor1": {"price": price, "time_utc": "2026-12-09 00:00"},
            "anchor2": {"price": price, "time_utc": "2026-12-09 04:00"},
            "log_slope_per_bar": 0.0}


def base_setup(**overrides):
    setup = {"id": "t-unit", "symbol": "BTCUSDT", "target": 50000,
             "direction": "long", "timeframe": "1h",
             "created": "2026-12-09T10:00:00-08:00"}
    setup.update(overrides)
    return setup


class TestClassifyClose(unittest.TestCase):
    def test_long_trigger_and_no_trigger(self):
        self.assertEqual(BITUNIX.classify_close("long", 48000, 47000, 50000),
                         "trigger")
        self.assertEqual(BITUNIX.classify_close("long", 46000, 47000, 50000),
                         "no_trigger")
        # Exactly at the level is not a trigger (needs a close beyond).
        self.assertEqual(BITUNIX.classify_close("long", 47000, 47000, 50000),
                         "no_trigger")

    def test_long_past_target(self):
        self.assertEqual(BITUNIX.classify_close("long", 51000, 47000, 50000),
                         "past_target")
        # At the target is past-target (at or beyond).
        self.assertEqual(BITUNIX.classify_close("long", 50000, 47000, 50000),
                         "past_target")
        # No target means no past-target, however far the close ran.
        self.assertEqual(BITUNIX.classify_close("long", 51000, 47000, None),
                         "trigger")

    def test_short_trigger_and_past_target(self):
        self.assertEqual(BITUNIX.classify_close("short", 46000, 47000, 44000),
                         "trigger")
        self.assertEqual(BITUNIX.classify_close("short", 48000, 47000, 44000),
                         "no_trigger")
        self.assertEqual(BITUNIX.classify_close("short", 43000, 47000, 44000),
                         "past_target")
        self.assertEqual(BITUNIX.classify_close("short", 44000, 47000, 44000),
                         "past_target")


class TestFirstTriggeringCandidate(unittest.TestCase):
    def test_first_triggering_bar_wins(self):
        cands = [(utc(2026, 12, 9, 16), 48000.0),
                 (utc(2026, 12, 9, 18), 46000.0)]
        status, o, c, level = BITUNIX.first_triggering_candidate(
            cands, "long", 50000,
            BITUNIX.level_lib.FixedPriceLevel(47000.0),
            [{"open_utc": o, "close": c} for o, c in cands])
        self.assertEqual(status, "trigger")
        self.assertEqual(o, utc(2026, 12, 9, 16))
        self.assertEqual(c, 48000.0)
        self.assertEqual(level, 47000.0)

    def test_nothing_triggering_falls_back_to_newest(self):
        cands = [(utc(2026, 12, 9, 16), 46000.0),
                 (utc(2026, 12, 9, 18), 46500.0)]
        status, o, c, level = BITUNIX.first_triggering_candidate(
            cands, "long", 50000,
            BITUNIX.level_lib.FixedPriceLevel(47000.0),
            [{"open_utc": o, "close": c} for o, c in cands])
        self.assertEqual(status, "no_trigger")
        self.assertEqual(o, utc(2026, 12, 9, 18))
        self.assertEqual(c, 46500.0)

    def test_past_target_on_first_candidate_falls_through(self):
        # Dec 22, 2026 ETH: prior/creation bar past the target,
        # newest trigger close inside it -> trigger on the newest.
        cands = [(utc(2026, 12, 9, 16), 51000.0),
                 (utc(2026, 12, 9, 18), 48000.0)]
        status, o, c, _level = BITUNIX.first_triggering_candidate(
            cands, "long", 50000,
            BITUNIX.level_lib.FixedPriceLevel(47000.0),
            [{"open_utc": o, "close": c} for o, c in cands])
        self.assertEqual(status, "trigger")
        self.assertEqual(o, utc(2026, 12, 9, 18))
        self.assertEqual(c, 48000.0)

    def test_past_target_on_newest_candidate_wins(self):
        # Creation bar triggers inside the target, newest close past
        # it: mental winner, past_target on the newest.
        cands = [(utc(2026, 12, 9, 16), 48000.0),
                 (utc(2026, 12, 9, 18), 51000.0)]
        status, o, c, _level = BITUNIX.first_triggering_candidate(
            cands, "long", 50000,
            BITUNIX.level_lib.FixedPriceLevel(47000.0),
            [{"open_utc": o, "close": c} for o, c in cands])
        self.assertEqual(status, "past_target")
        self.assertEqual(o, utc(2026, 12, 9, 18))

    def test_short_prior_past_target_falls_through(self):
        cands = [(utc(2026, 12, 9, 16), 43000.0),
                 (utc(2026, 12, 9, 18), 46000.0)]
        status, o, c, _level = BITUNIX.first_triggering_candidate(
            cands, "short", 44000,
            BITUNIX.level_lib.FixedPriceLevel(47000.0),
            [{"open_utc": o, "close": c} for o, c in cands])
        self.assertEqual(status, "trigger")
        self.assertEqual(c, 46000.0)


class TestValidate(unittest.TestCase):
    def test_valid_setup_derives_config(self):
        cfg = BITUNIX.validate(base_setup(line=flat_line()))
        self.assertEqual(cfg.symbol, "BTCUSDT")
        self.assertEqual(cfg.timeframe, "1h")
        self.assertEqual(cfg.tf_secs, 3600)
        self.assertEqual(cfg.line_tf, "1h")
        self.assertEqual(cfg.bar_source, "spot")
        self.assertEqual(cfg.price_source, "bitunix_spot")

    def test_bad_category_refused(self):
        with self.assertRaises(BITUNIX.CheckerError) as cm:
            BITUNIX.validate(base_setup(category="bogus"))
        self.assertIn("thesis or reps", str(cm.exception.reason))

    def test_multiple_entry_types_refused(self):
        with self.assertRaises(BITUNIX.CheckerError) as cm:
            BITUNIX.validate(base_setup(line=flat_line(),
                                        limit_price=47000.0))
        self.assertEqual(cm.exception.reason,
                         "setup has both line and limit_price; never both")

    def test_1d_rule_refused(self):
        with self.assertRaises(BITUNIX.CheckerError) as cm:
            BITUNIX.validate(base_setup(timeframe="1d",
                                        line=flat_line(),
                                        line_timeframe="1h"))
        self.assertIn("4h or higher", str(cm.exception.reason))

    def test_unsupported_timeframe_refused(self):
        with self.assertRaises(BITUNIX.CheckerError) as cm:
            BITUNIX.validate(base_setup(timeframe="2h"))
        self.assertIn("not supported", str(cm.exception.reason))

    def test_bad_bar_source_refused(self):
        with self.assertRaises(BITUNIX.CheckerError) as cm:
            BITUNIX.validate(base_setup(bar_source="yahoo"))
        self.assertIn("not supported", str(cm.exception.reason))

    def test_perp_source_accepted(self):
        cfg = BITUNIX.validate(base_setup(bar_source="perp"))
        self.assertEqual(cfg.bar_source, "perp")
        self.assertEqual(cfg.price_source, "bitunix_perp")


class TestEvaluateEntry(unittest.TestCase):
    def test_price_entry_trigger(self):
        cfg = BITUNIX.validate(base_setup(trigger_price=47500.0))
        out, ctx = BITUNIX.evaluate_entry(
            cfg, bars_for([48000.0, 47000.0, 46500.0]), 48050.0,
            utc(2026, 12, 9, 19, 1))
        self.assertEqual(out["status"], "trigger")
        self.assertEqual(out["trigger_price"], 47500.0)
        self.assertEqual(out["gap"], 500.0)
        self.assertEqual(out["closed_bar_utc"], "2026-12-09 18:00")
        self.assertEqual(ctx["trigger_close_dt"], utc(2026, 12, 9, 19))

    def test_price_entry_no_trigger(self):
        cfg = BITUNIX.validate(base_setup(trigger_price=47500.0))
        out, _ctx = BITUNIX.evaluate_entry(
            cfg, bars_for([47000.0, 47000.0, 47000.0]), 47050.0,
            utc(2026, 12, 9, 19, 1))
        self.assertEqual(out["status"], "no_trigger")

    def test_line_trigger_coupled_flat_line(self):
        cfg = BITUNIX.validate(base_setup(line=flat_line()))
        out, _ctx = BITUNIX.evaluate_entry(
            cfg, bars_for([48000.0, 47000.0, 47000.0]), 48050.0,
            utc(2026, 12, 9, 19, 1))
        self.assertEqual(out["status"], "trigger")
        self.assertEqual(out["line"], 47000.0)
        self.assertEqual(out["gap"], 1000.0)
        self.assertEqual(out["forming_bar_line"], 47000.0)

    def test_creation_bar_triggers_first(self):
        # Created 17:30 UTC: the creation bar is the 16:00 bar (closes
        # 17:00). It triggers (48000 above 47500); the newest bar
        # (47000) does not. The output refers to the creation bar.
        cfg = BITUNIX.validate(base_setup(
            trigger_price=47500.0,
            created="2026-12-09T17:30:00+00:00"))
        out, _ctx = BITUNIX.evaluate_entry(
            cfg, bars_for([47000.0, 47000.0, 48000.0]), 47050.0,
            utc(2026, 12, 9, 19, 1))
        self.assertEqual(out["status"], "trigger")
        self.assertEqual(out["closed_bar_utc"], "2026-12-09 16:00")
        self.assertEqual(out["close"], 48000.0)

    def test_prior_bar_past_target_trigger_close_inside_enters(self):
        # Dec 22, 2026 ETH incident: created 23:54 PT Dec 21, prior
        # 4h close 1508.42 was past the 1480.45 target, but the
        # trigger 4h close 1453.01 over 1448.02 and current 1453.35
        # were inside it. Past-target is judged on the trigger
        # (newest) close / current, never the prior bar: trigger.
        cfg = BITUNIX.validate(base_setup(
            symbol="ETHUSDT", timeframe="4h", trigger_price=1448.02,
            target=1480.45, created="2026-12-21T23:54:36-08:00"))
        bars = [
            {"open_utc": utc(2026, 12, 22, 4), "open": 1508.42,
             "high": 1508.54, "low": 1446.56, "close": 1453.01},
            {"open_utc": utc(2026, 12, 22, 0), "open": 1490.0,
             "high": 1510.0, "low": 1485.0, "close": 1508.42},
            {"open_utc": utc(2026, 12, 21, 20), "open": 1470.0,
             "high": 1495.0, "low": 1465.0, "close": 1490.0},
        ]
        out, _ctx = BITUNIX.evaluate_entry(
            cfg, bars, 1453.35, utc(2026, 12, 22, 8, 22))
        self.assertEqual(out["status"], "trigger")
        self.assertEqual(out["close"], 1453.01)
        self.assertEqual(out["closed_bar_utc"], "2026-12-22 04:00")

    def test_newest_close_past_target_is_mental_winner(self):
        # Same shape, but the trigger (newest) close itself is past
        # the target: past_target, no trade, even though the prior
        # bar is the one that first crossed it.
        cfg = BITUNIX.validate(base_setup(
            symbol="ETHUSDT", timeframe="4h", trigger_price=1448.02,
            target=1480.45, created="2026-12-21T23:54:36-08:00"))
        bars = [
            {"open_utc": utc(2026, 12, 22, 4), "open": 1508.42,
             "high": 1510.0, "low": 1485.0, "close": 1490.0},
            {"open_utc": utc(2026, 12, 22, 0), "open": 1490.0,
             "high": 1510.0, "low": 1485.0, "close": 1508.42},
            {"open_utc": utc(2026, 12, 21, 20), "open": 1470.0,
             "high": 1495.0, "low": 1465.0, "close": 1490.0},
        ]
        out, _ctx = BITUNIX.evaluate_entry(
            cfg, bars, 1490.0, utc(2026, 12, 22, 8, 22))
        self.assertEqual(out["status"], "past_target")
        self.assertEqual(out["close"], 1490.0)

    def test_prior_past_target_newest_no_trigger_stays_watching(self):
        # Prior bar past the target, newest close back below the
        # trigger: no_trigger (watching), never terminal past_target.
        cfg = BITUNIX.validate(base_setup(
            symbol="ETHUSDT", timeframe="4h", trigger_price=1448.02,
            target=1480.45, created="2026-12-21T23:54:36-08:00"))
        bars = [
            {"open_utc": utc(2026, 12, 22, 4), "open": 1508.42,
             "high": 1508.54, "low": 1430.0, "close": 1440.0},
            {"open_utc": utc(2026, 12, 22, 0), "open": 1490.0,
             "high": 1510.0, "low": 1485.0, "close": 1508.42},
            {"open_utc": utc(2026, 12, 21, 20), "open": 1470.0,
             "high": 1495.0, "low": 1465.0, "close": 1490.0},
        ]
        out, _ctx = BITUNIX.evaluate_entry(
            cfg, bars, 1440.0, utc(2026, 12, 22, 8, 22))
        self.assertEqual(out["status"], "no_trigger")
        self.assertEqual(out["close"], 1440.0)

    def test_market_entry_no_trigger(self):
        cfg = BITUNIX.validate(base_setup())
        out, _ctx = BITUNIX.evaluate_entry(
            cfg, bars_for([48000.0, 48000.0, 48000.0]), 48050.0,
            utc(2026, 12, 9, 19, 1))
        self.assertEqual(out["status"], "no_trigger")
        self.assertEqual(out["note"], "no line; market-entry setup")

    def test_line_limit_reports_current_bar_price(self):
        cfg = BITUNIX.validate(base_setup(
            timeframe="4h", line_timeframe="4h",
            line_limit=flat_line()))
        # No network: BTC quotePrecision is 1 (Dec 15, 2026).
        cfg.instrument.feed = type("F", (), {
            "quote_precision": staticmethod(lambda s: 1)})
        bars = [{"open_utc": utc(2026, 12, 9, 12 - 4 * i),
                 "open": 48000.0, "high": 48010.0, "low": 47990.0,
                 "close": 48000.0} for i in range(3)]
        out, _ctx = BITUNIX.evaluate_entry(
            cfg, bars, 48050.0, utc(2026, 12, 9, 18, 1))
        self.assertEqual(out["status"], "no_trigger")
        self.assertEqual(out["line_limit_price"], 47000.0)
        self.assertIn("line-limit", out["note"])

    def test_base_output_shared_keys(self):
        cfg = BITUNIX.validate(base_setup(trigger_price=47500.0))
        out, _ctx = BITUNIX.evaluate_entry(
            cfg, bars_for([48000.0, 47000.0, 46500.0]), 48050.0,
            utc(2026, 12, 9, 19, 1))
        for key in ("status", "setup", "price_source", "timeframe",
                    "closed_bar_utc", "close", "now_price", "bar", "bars",
                    "watermark"):
            self.assertIn(key, out)


class TestEvaluateExit(unittest.TestCase):
    def test_no_exit(self):
        cfg = BITUNIX.validate(base_setup(trigger_price=47500.0))
        fields, close_dt = BITUNIX.evaluate_exit(
            cfg, bars_for([48000.0, 47000.0, 46500.0]),
            utc(2026, 12, 9, 18), 48000.0)
        self.assertEqual(fields, {})
        self.assertIsNone(close_dt)

    def test_exit_both_price_and_line_refused(self):
        cfg = BITUNIX.validate(base_setup(
            trigger_price=47500.0,
            exit={"price": 46000, "line": flat_line(),
                  "timeframe": "1h"}))
        with self.assertRaises(BITUNIX.CheckerError) as cm:
            BITUNIX.evaluate_exit(
                cfg, bars_for([48000.0, 47000.0, 46500.0]),
                utc(2026, 12, 9, 18), 48000.0)
        self.assertIn("never both", str(cm.exception.reason))

    def test_price_exit_hits_first_missed_bar(self):
        # Watermark at the 16:00 bar: missed bars are 17:00 (45500)
        # and 18:00 (47000), oldest first. Long exit 46000 fires on
        # the 17:00 bar, not the newest.
        cfg = BITUNIX.validate(base_setup(
            trigger_price=47500.0,
            exit={"price": 46000, "timeframe": "1h"},
            watermarks={"1h": "2026-12-09T16:00:00Z"}))
        fields, close_dt = BITUNIX.evaluate_exit(
            cfg, bars_for([47000.0, 45500.0, 48000.0]),
            utc(2026, 12, 9, 18), 47000.0)
        self.assertTrue(fields["exit_hit"])
        self.assertEqual(fields["exit_bar_utc"], "2026-12-09 17:00")
        self.assertEqual(fields["exit_close"], 45500.0)
        self.assertEqual(len(fields["missed_bars"]), 2)
        self.assertEqual(close_dt, utc(2026, 12, 9, 18))

    def test_price_exit_no_hit(self):
        cfg = BITUNIX.validate(base_setup(
            trigger_price=47500.0,
            exit={"price": 46000, "timeframe": "1h"},
            watermarks={"1h": "2026-12-09T16:00:00Z"}))
        fields, _close_dt = BITUNIX.evaluate_exit(
            cfg, bars_for([47000.0, 47000.0, 48000.0]),
            utc(2026, 12, 9, 18), 47000.0)
        self.assertFalse(fields["exit_hit"])
        self.assertEqual(fields["exit_price"], 46000.0)

    def test_line_exit_hit(self):
        cfg = BITUNIX.validate(base_setup(
            trigger_price=47500.0,
            exit={"line": flat_line(), "timeframe": "1h"},
            watermarks={"1h": "2026-12-09T16:00:00Z"}))
        fields, _close_dt = BITUNIX.evaluate_exit(
            cfg, bars_for([47000.0, 46000.0, 48000.0]),
            utc(2026, 12, 9, 18), 47000.0)
        self.assertTrue(fields["exit_hit"])
        self.assertEqual(fields["exit_line"], 47000.0)

    def _bars_30m(self, newest, count, closes=None):
        bars = []
        for i in range(count):
            close = (closes[i] if closes is not None else 47000.0)
            bars.append({
                "open_utc": newest - dt.timedelta(minutes=30 * i),
                "open": close, "high": close, "low": close,
                "close": close})
        return bars  # newest first

    def test_stale_exit_watermark_widens_fetch_and_walks_all_missed(self):
        # Audit item 9(a): watermark 15 bars behind on 30m. The
        # normal 10-bar window cannot reach the first unevaluated
        # bar; the exit fetch widens to gap + 1 = 16 and the exit in
        # the older part of the window (first missed bar) fires.
        newest = utc(2026, 12, 9, 7, 30)
        stored = newest - dt.timedelta(minutes=30 * 15)
        cfg = BITUNIX.validate(base_setup(
            timeframe="30m", trigger_price=47500.0,
            exit={"price": 46000, "timeframe": "30m"},
            watermarks={"30m": stored.strftime("%Y-%m-%dT%H:%M:%SZ")}))
        initial = self._bars_30m(newest, 10)
        wide_closes = [47000.0] * 16
        wide_closes[14] = 45500.0  # first missed bar (stored + 30m)
        wide = self._bars_30m(newest, 16, wide_closes)
        calls = []

        def fake_fetch(symbol, timeframe, bar_source, limit=10,
                       end_time_s=None):
            calls.append((symbol, timeframe, bar_source, limit))
            return wide

        with mock.patch.object(BITUNIX, "fetch_bars", fake_fetch):
            fields, _close_dt = BITUNIX.evaluate_exit(
                cfg, initial, newest, 47000.0)
        self.assertEqual(calls, [("BTCUSDT", "30m", "spot", 16)])
        self.assertEqual(fields["exit_fetch_limit"], 16)
        self.assertEqual(len(fields["missed_bars"]), 15)
        self.assertTrue(fields["exit_hit"])
        self.assertEqual(fields["exit_close"], 45500.0)
        self.assertNotIn("exit_evaluation_incomplete", fields)

    def test_normal_exit_watermark_does_not_widen_fetch(self):
        # Audit item 9(b): watermark inside the normal 10-bar window
        # is unchanged behavior, with no extra fetch.
        cfg = BITUNIX.validate(base_setup(
            trigger_price=47500.0,
            exit={"price": 46000, "timeframe": "1h"},
            watermarks={"1h": "2026-12-09T08:00:00Z"}))
        with mock.patch.object(
                BITUNIX, "fetch_bars",
                side_effect=AssertionError("must not refetch")):
            fields, _close_dt = BITUNIX.evaluate_exit(
                cfg, bars_for([47000.0] * 10),
                utc(2026, 12, 9, 18), 47000.0)
        self.assertEqual(len(fields["missed_bars"]), 10)
        self.assertNotIn("exit_fetch_limit", fields)
        self.assertNotIn("exit_evaluation_incomplete", fields)

    def test_exit_watermark_beyond_500_bars_is_incomplete(self):
        # Audit item 9(c): 501 bars behind on 30m. The fetch caps at
        # the API maximum (500), still cannot reach the first
        # unevaluated bar, and the output says so explicitly instead
        # of silently truncating the walk.
        newest = utc(2026, 12, 9, 7, 30)
        stored = newest - dt.timedelta(minutes=30 * 501)
        cfg = BITUNIX.validate(base_setup(
            timeframe="30m", trigger_price=47500.0,
            exit={"price": 46000, "timeframe": "30m"},
            watermarks={"30m": stored.strftime("%Y-%m-%dT%H:%M:%SZ")}))
        initial = self._bars_30m(newest, 10)
        wide = self._bars_30m(newest, 500)
        calls = []

        def fake_fetch(symbol, timeframe, bar_source, limit=10,
                       end_time_s=None):
            calls.append(limit)
            return wide

        with mock.patch.object(BITUNIX, "fetch_bars", fake_fetch):
            fields, _close_dt = BITUNIX.evaluate_exit(
                cfg, initial, newest, 47000.0)
        self.assertEqual(calls, [500])
        self.assertEqual(fields["exit_fetch_limit"], 500)
        self.assertEqual(len(fields["missed_bars"]), 500)
        self.assertIn("501 30m bars behind",
                      fields["exit_evaluation_incomplete"])
        self.assertIn("NEEDS AGENT",
                      fields["exit_evaluation_incomplete"])

    def test_stale_exit_watermark_other_timeframe_widens_fetch(self):
        # Exit timeframe differs from the trigger timeframe: the
        # initial exit fetch is the normal 10, then the widened
        # refetch covers the 15-bar gap.
        newest = utc(2026, 12, 9, 7, 30)
        stored = newest - dt.timedelta(minutes=30 * 15)
        cfg = BITUNIX.validate(base_setup(
            timeframe="1h", trigger_price=47500.0,
            exit={"price": 46000, "timeframe": "30m"},
            watermarks={"30m": stored.strftime("%Y-%m-%dT%H:%M:%SZ")}))
        calls = []

        def fake_fetch(symbol, timeframe, bar_source, limit=10,
                       end_time_s=None):
            calls.append(limit)
            return self._bars_30m(newest, limit)

        with mock.patch.object(BITUNIX, "fetch_bars", fake_fetch):
            fields, _close_dt = BITUNIX.evaluate_exit(
                cfg, bars_for([47000.0] * 10), utc(2026, 12, 9, 18),
                47000.0)
        self.assertEqual(calls, [10, 16])
        self.assertEqual(len(fields["missed_bars"]), 15)
        self.assertNotIn("exit_evaluation_incomplete", fields)

    def test_exit_watermark_exactly_500_bars_behind_is_covered(self):
        # Boundary: 500 bars behind needs no watermark bar in the
        # fetch; the 500 fetched bars are exactly the missed bars.
        newest = utc(2026, 12, 9, 7, 30)
        stored = newest - dt.timedelta(minutes=30 * 500)
        cfg = BITUNIX.validate(base_setup(
            timeframe="30m", trigger_price=47500.0,
            exit={"price": 46000, "timeframe": "30m"},
            watermarks={"30m": stored.strftime("%Y-%m-%dT%H:%M:%SZ")}))
        with mock.patch.object(
                BITUNIX, "fetch_bars",
                lambda symbol, timeframe, bar_source, limit=10,
                end_time_s=None: self._bars_30m(newest, limit)):
            fields, _close_dt = BITUNIX.evaluate_exit(
                cfg, self._bars_30m(newest, 10), newest, 47000.0)
        self.assertEqual(fields["exit_fetch_limit"], 500)
        self.assertEqual(len(fields["missed_bars"]), 500)
        self.assertNotIn("exit_evaluation_incomplete", fields)


class TestReportBar(unittest.TestCase):
    def test_none_returns_none(self):
        self.assertIsNone(BITUNIX.report_bar(None))

    def test_1h_close(self):
        # 19:00 UTC is 11:00 AM PT (PST); the 1h bar is 10-11 AM PT.
        rb = BITUNIX.report_bar(utc(2026, 12, 9, 19))
        self.assertEqual(rb["timeframe"], "1h")
        self.assertIn("10:00 AM - 11:00 AM", rb["window"])

    def test_1w_close_monday_midnight(self):
        rb = BITUNIX.report_bar(utc(2026, 12, 7, 0))
        self.assertEqual(rb["timeframe"], "1w")


if __name__ == "__main__":
    unittest.main(verbosity=2)
