#!/usr/bin/env python3
"""Missed-trigger catch-up (ADR-0044): fake-venue whole trades plus
checker/entry units. A trigger that closes while the monitor is
down or blind is named in the report and enters late only while the
setup is still valid (target not past, max_wait by trigger time,
stop/exit not hit, placement guards pass)."""
import datetime as dt
import os
import sys
import unittest
import unittest.mock as mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _harness import load_checker, run_checker  # noqa: E402
from _tradeworld import TradeWorld, WorldCase, flat_line  # noqa: E402
import instrument  # noqa: E402
import entry as entry_lib  # noqa: E402
from setup import SetupError  # noqa: E402

BITUNIX = load_checker("bitunix")
IBKR = load_checker("ibkr")
MARKET = "OPEN BUY MARKET 0.02"
UTC = dt.timezone.utc


class CatchUpWorldTests(WorldCase):
    def blind_close(self, w, close):
        opened = dt.datetime.fromtimestamp(
            w.now.timestamp() // 1800 * 1800, UTC)
        w.venue.hidden_bars.add(("30m", opened))
        w.close_bar(close)

    def blind_trigger(self, w, **fields):
        w.write_setup(trigger_price=47100.0, **fields)
        w.run_monitor()
        self.blind_close(w, 47150.0)
        w.run_monitor()
        self.stands(w, 0, "watching", [])

    def test_blind_across_trigger_enters_late_when_still_valid(self):
        with TradeWorld() as w:
            self.blind_trigger(w)
            self.blind_close(w, 47050.0)  # retraced across level
            w.run_monitor()
            w.venue.hidden_bars = set()
            w.run_monitor()
            self.stands(w, 0.02, "in_trade", [MARKET],
                        ["**LIVE:** BTC long", "Catch-up: missed 30m "
                         "trigger", "entered late"])
            self.assertEqual(w.result["catch_up"][0]["outcome"],
                             "entered_late")
            self.assertEqual(
                w.result["catch_up"][0]["trigger_level"], 47100.0)
            # Exactly once: the next run does not re-enter.
            w.close_bar(47060.0)
            w.run_monitor()
            self.stands(w, 0.02, "in_trade", [MARKET], "**LIVE:**")

    def test_downtime_across_trigger_enters_late(self):
        with TradeWorld() as w:
            w.write_setup(trigger_price=47100.0)
            w.run_monitor()
            w.close_bar(47150.0)  # no monitor run: downtime
            w.close_bar(47050.0)
            w.run_monitor()
            self.stands(w, 0.02, "in_trade", [MARKET],
                        "Catch-up: missed 30m trigger")

    def test_blind_across_trigger_past_target_is_mental_winner(self):
        with TradeWorld() as w:
            self.blind_trigger(w)
            self.blind_close(w, 48050.0)
            w.venue.hidden_bars = set()
            w.run_monitor()
            self.stands(w, 0, "closed_past_target", [],
                        ["**SKIP:** BTC long", "TP exceeded",
                         "missed 30m trigger", "mental winner"])
            self.assertTrue(w.archived())

    def test_stop_crossed_while_blind_invalidates(self):
        with TradeWorld() as w:
            self.blind_trigger(w)
            self.blind_close(w, 45900.0)  # stop crossed on a close
            self.blind_close(w, 47050.0)
            w.venue.hidden_bars = set()
            w.run_monitor()
            self.stands(w, 0, "watching", [],
                        ["**SKIP:** BTC long",
                         "Missed trigger invalidated by stop"])
            # A future trigger still enters normally.
            w.close_bar(47150.0)
            w.run_monitor()
            self.stands(w, 0.02, "in_trade", [MARKET], "**LIVE:**")
            self.assertNotIn("Catch-up:", w.report())

    def test_exit_hit_while_blind_invalidates(self):
        with TradeWorld() as w:
            self.blind_trigger(
                w, exit={"price": 46900.0, "timeframe": "1h"})
            self.blind_close(w, 46850.0)
            self.blind_close(w, 47050.0)
            w.venue.hidden_bars = set()
            w.run_monitor()
            self.stands(w, 0, "watching", [],
                        ["Missed trigger invalidated by exit"])

    def test_trigger_inside_max_wait_enters_after_deadline(self):
        with TradeWorld() as w:
            w.write_setup(trigger_price=47100.0, max_wait="1 days")
            w.run_monitor()
            self.blind_close(w, 47150.0)  # inside max_wait
            w.advance(24 * 60)
            self.blind_close(w, 47050.0)  # past the deadline
            w.venue.hidden_bars = set()
            w.run_monitor()
            self.stands(w, 0.02, "in_trade", [MARKET],
                        "Catch-up: missed 30m trigger")

    def test_trigger_after_max_wait_expires_named(self):
        with TradeWorld() as w:
            w.write_setup(trigger_price=47100.0, max_wait="1 days")
            w.run_monitor()
            w.advance(24 * 60 + 60)
            w.close_bar(47150.0)  # after the deadline
            w.close_bar(47050.0)
            w.run_monitor()
            self.stands(w, 0, "expired", [],
                        ["Expired; missed 30m trigger",
                         "after max_wait"])
            self.assertTrue(w.archived())

    def test_blind_past_max_wait_defers_expiry(self):
        with TradeWorld() as w:
            w.write_setup(trigger_price=47100.0, max_wait="1 days")
            w.run_monitor()
            w.advance(24 * 60 + 60)
            w.venue.feed_down = True
            with mock.patch.object(instrument, "_fetch_retry_sleep",
                                   lambda seconds: None):
                w.run_monitor()
            w.venue.feed_down = False
            self.stands(w, 0, "watching", [])
            self.assertFalse(w.archived())
            w.close_bar(47050.0)
            w.run_monitor()
            self.stands(w, 0, "expired", [], "Expired")

    def test_placement_failure_retries_same_missed_trigger(self):
        with TradeWorld() as w:
            self.blind_trigger(w)
            self.blind_close(w, 47050.0)
            w.venue.hidden_bars = set()
            w.venue.fault("trade/place_order", 20003, "before")
            w.run_monitor()
            self.assertEqual(w.file()["status"], "trigger_retry")
            self.assertIn("missed 30m trigger", w.report())
            w.run_monitor()
            self.stands(w, 0.02, "in_trade", [MARKET, MARKET],
                        "Catch-up: missed 30m trigger")

    def test_guard_refusal_consumes_missed_trigger_loudly(self):
        with TradeWorld() as w:
            self.blind_trigger(w)
            self.blind_close(w, 47050.0)
            w.venue.hidden_bars = set()
            # Another live BTC long claims the direction (lockout).
            import json
            dummy = dict(w.file(), id="btc-y", status="in_trade",
                         entry_price=47000.0, position_id="dummy",
                         order_id="dummy",
                         created="2026-12-15T11:01:00+00:00")
            dummy.pop("trigger_price", None)
            dummy["limit_price"] = 47000.0
            with open(os.path.join(w.home, "setups", "bitunix",
                                   "btc-y.json"), "w") as f:
                json.dump(dummy, f)
            w.run_monitor()
            self.assertEqual(w.file()["status"], "watching")
            self.assertIn("missed 30m trigger", w.report())
            self.assertIn("trigger consumed", w.report())
            self.assertEqual(w.result["catch_up"][0]["outcome"],
                             "guard_refused")
            os.remove(os.path.join(w.home, "setups", "bitunix",
                                   "btc-y.json"))
            w.close_bar(47060.0)  # no fresh trigger: consumed
            w.run_monitor()
            self.stands(w, 0, "watching", [])

    def test_current_price_beyond_stop_invalidates(self):
        with TradeWorld() as w:
            self.blind_trigger(w)
            self.blind_close(w, 46500.0)
            w.venue.hidden_bars = set()
            w.venue.move_price(45900.0)
            w.run_monitor()
            self.stands(w, 0, "watching", [],
                        ["Missed trigger invalidated by stop",
                         "missed 30m trigger"])

    def test_creation_bar_hit_blind_stop_invalidates(self):
        # Hit closed before creation; blind through the stop. A
        # stale hit gets the same validity checks as a missed one.
        with TradeWorld() as w:
            w.close_bar(47150.0)
            w.write_setup(trigger_price=47100.0)
            self.blind_close(w, 45900.0)  # stop crossed
            self.blind_close(w, 47050.0)
            w.venue.hidden_bars = set()
            w.run_monitor()
            self.stands(w, 0, "watching", [],
                        ["Stale trigger invalidated by stop"])

    def test_line_trigger_catch_up(self):
        with TradeWorld() as w:
            w.write_setup(line=flat_line(price=47000.0),
                          chart_feed="BITUNIX:BTCUSDT",
                          anchor_check="ok")
            w.run_monitor()
            self.blind_close(w, 47150.0)
            w.run_monitor()
            self.blind_close(w, 46950.0)
            w.venue.hidden_bars = set()
            w.run_monitor()
            self.stands(w, 0.02, "in_trade", [MARKET],
                        "Catch-up: missed 30m trigger")


def bitunix_setup(**over):
    setup = {"id": "t", "symbol": "BTCUSDT", "direction": "long",
             "timeframe": "30m", "trigger_price": 47100.0,
             "target": 48000.0, "stop": 46000.0,
             "created": "2026-12-15T12:01:00+00:00",
             "watermarks": {"30m": "2026-12-15T11:30:00Z"}}
    setup.update(over)
    return setup


def bitunix_bars(closes):
    base = dt.datetime(2026, 12, 15, 12, 30, tzinfo=UTC)
    return [{"open_utc": base - dt.timedelta(minutes=30 * i),
             "open": c, "high": c, "low": c, "close": c}
            for i, c in enumerate(closes)]


class CatchUpCheckerTests(unittest.TestCase):
    def evaluate(self, setup, closes):
        cfg = BITUNIX.validate(setup)
        out, _ctx = BITUNIX.evaluate_entry(
            cfg, bitunix_bars(closes), closes[0],
            dt.datetime(2026, 12, 15, 13, 1, tzinfo=UTC))
        return out

    def test_walk_names_first_missed_bar_and_level(self):
        out = self.evaluate(bitunix_setup(), [47050.0, 47150.0, 47000.0])
        self.assertEqual(out["status"], "trigger")
        self.assertTrue(out["catch_up"])
        self.assertEqual(out["trigger_hit_bar"]["open_utc"],
                         "2026-12-15T12:00:00Z")
        self.assertEqual(out["trigger_level"], 47100.0)
        self.assertEqual(out["evaluated_bar"]["open_utc"],
                         "2026-12-15T12:00:00Z")
        self.assertEqual(out["newest_closed_bar"]["open_utc"],
                         "2026-12-15T12:30:00Z")

    def test_short_mirror_and_no_target(self):
        out = self.evaluate(
            bitunix_setup(direction="short", trigger_price=46900.0,
                          target=None, stop=48000.0),
            [46950.0, 46850.0, 47000.0])
        self.assertEqual(out["status"], "trigger")
        self.assertTrue(out["catch_up"])

    def test_incomplete_coverage_fails_loud(self):
        out = self.evaluate(
            bitunix_setup(watermarks={"30m": "2026-12-01T00:00:00Z"}),
            [47050.0, 47150.0, 47000.0])
        self.assertIn("trigger_evaluation_incomplete", out)
        # Span beyond the 500-bar cap: coverage impossible, so a
        # past-max_wait setup expires loudly instead of wedging.
        self.assertTrue(out["trigger_coverage_impossible"])
        transient = self.evaluate(
            bitunix_setup(watermarks={"30m": "2026-12-15T09:00:00Z"}),
            [47050.0, 47150.0, 47000.0])
        self.assertIn("trigger_evaluation_incomplete", transient)
        self.assertNotIn("trigger_coverage_impossible", transient)

    def test_expiry_outcome_incomplete_impossible_expires(self):
        setup = bitunix_setup(max_wait="1 days")
        out = {"status": "no_trigger", "catch_up": False,
               "trigger_evaluation_incomplete": "incomplete",
               "trigger_coverage_impossible": True}
        self.assertEqual(
            entry_lib.catch_up_expiry_outcome(setup, out),
            "incomplete_expire")
        del out["trigger_coverage_impossible"]
        with self.assertRaises(SetupError):
            entry_lib.catch_up_expiry_outcome(setup, out)

    def test_creation_bar_stale_hit_stop_invalidated(self):
        out = self.evaluate(
            bitunix_setup(created="2026-12-15T12:01:00+00:00",
                          watermarks={}),
            [47050.0, 45900.0, 47150.0])
        # Creation bar 11:30 triggered; 12:00 close crossed stop.
        self.assertTrue(out["stale_hit"])
        self.assertFalse(out["catch_up"])
        self.assertEqual(out["invalidated_after_trigger"]["kind"],
                         "stop")

    def test_retrigger_after_stop_invalidation_wins(self):
        out = self.evaluate(
            bitunix_setup(watermarks={"30m": "2026-12-15T10:30:00Z"}),
            [47150.0, 47050.0, 45900.0, 47150.0])
        # Newest bar re-triggers after the stop close: fresh hit.
        self.assertEqual(out["status"], "trigger")
        self.assertFalse(out["stale_hit"])
        self.assertIsNone(out["invalidated_after_trigger"])
        self.assertEqual(out["trigger_hit_bar"]["open_utc"],
                         "2026-12-15T12:30:00Z")

    def test_past_target_after_stop_is_not_mental_winner(self):
        out = self.evaluate(
            bitunix_setup(watermarks={"30m": "2026-12-15T11:00:00Z"}),
            [48050.0, 45900.0, 47150.0])
        self.assertEqual(out["status"], "trigger")
        self.assertEqual(out["invalidated_after_trigger"]["kind"],
                         "stop")

    def test_ibkr_price_walk_and_market_close_hit(self):
        base = dt.datetime(2026, 11, 26, 20, 0, tzinfo=UTC)  # 15 ET
        bars = []
        for i, close in enumerate((7250.0, 7310.0, 7280.0)):
            open_utc = base + dt.timedelta(hours=i)
            bars.append({"open_ts": int(open_utc.timestamp()),
                         "open": close, "high": close, "low": close,
                         "close": close})
        setup = {"id": "t", "symbol": "MES", "direction": "long",
                 "timeframe": "1h", "trigger_price": 7300.0,
                 "target": 7500.0, "stop": 7200.0,
                 "created": "2026-11-26T20:15:00+00:00",
                 "watermarks": {"1h": "2026-11-26T20:00:00Z"}}
        out = run_checker(IBKR, setup, {
            "resolve_front_month": lambda symbol: (1, 5),
            "fetch_1h_bars": lambda conid, period="5d": (bars, 7280.0),
            "fetch_30m_bars": lambda conid, period="1d": (bars, 7280.0),
            "fetch_1d_bars": lambda conid, period="1y": (bars, 7280.0,
                                                         None),
        })
        self.assertEqual(out["status"], "trigger")
        self.assertTrue(out["catch_up"])
        self.assertEqual(out["trigger_hit_bar"]["open_utc"],
                         "2026-11-26T21:00:00Z")
        # Hit bar closed 22:00 UTC = 17:00 ET: session end, manual.
        self.assertTrue(out["market_close_trigger"])

    def test_ibkr_catch_up_short_4h_exit_bucket_incomplete(self):
        import types
        from zoneinfo import ZoneInfo
        et = ZoneInfo("America/New_York")
        closes = {6: 7200.0, 7: 7210.0, 8: 7220.0, 9: 7310.0,
                  10: 7280.0, 11: 7270.0, 13: 7250.0, 14: 7280.0,
                  15: 7290.0, 16: 7295.0}  # 12:00 ET bar missing
        bars = []
        for hour, close in sorted(closes.items()):
            open_et = dt.datetime(2026, 12, 9, hour, tzinfo=et)
            bars.append({"open_ts": int(open_et.timestamp()),
                         "open": close, "high": close, "low": close,
                         "close": close})
        now = dt.datetime(2026, 12, 9, 17, 30, tzinfo=et)

        class FrozenDateTime(dt.datetime):
            @classmethod
            def now(cls, tz=None):
                return now if tz is None else now.astimezone(tz)
        older = [{"open_ts": bars[0]["open_ts"] - 3600 * i,
                  "open": 7200.0, "high": 7200.0, "low": 7200.0,
                  "close": 7200.0} for i in range(48, 0, -1)]
        setup = {"id": "t", "symbol": "MES", "direction": "long",
                 "timeframe": "1h", "trigger_price": 7300.0,
                 "target": 7500.0, "stop": 7200.0,
                 "exit": {"price": 7260.0, "timeframe": "4h"},
                 "created": "2026-12-09T13:15:00+00:00",
                 "watermarks": {"1h": "2026-12-09T13:00:00Z"}}
        out = run_checker(IBKR, setup, {
            "resolve_front_month": lambda symbol: (1, 5),
            "fetch_1h_bars": lambda conid, period="5d": (
                (bars if period == "5d" else older + bars), 7295.0),
            "fetch_30m_bars": lambda conid, period="1d": (bars, 7295.0),
            "fetch_1d_bars": lambda conid, period="1y": (bars, 7295.0,
                                                         None),
            "dt": types.SimpleNamespace(
                datetime=FrozenDateTime, timedelta=dt.timedelta,
                timezone=dt.timezone, time=dt.time, date=dt.date),
        })
        self.assertTrue(out["catch_up"])
        self.assertIn("exit_evaluation_incomplete", out)
        self.assertIn("catch-up exit walk",
                      out["exit_evaluation_incomplete"])

    def test_entry_incomplete_raises_without_advancing(self):
        import types
        ctx = types.SimpleNamespace(
            log=lambda line: None, main_notes=[], catch_up=[],
            skipped=[], error_items=[], dry_run=False)
        setup = bitunix_setup()
        out = {"status": "no_trigger", "catch_up": False,
               "trigger_evaluation_incomplete": "incomplete (NEEDS AGENT)"}
        with self.assertRaises(SetupError):
            entry_lib.TriggerEntry().watch(ctx, setup, out)
        self.assertEqual(setup["watermarks"]["30m"],
                         "2026-12-15T11:30:00Z")


if __name__ == "__main__":
    unittest.main()
