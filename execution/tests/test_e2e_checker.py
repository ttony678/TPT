#!/usr/bin/env python3
"""What the monitor does with the real checker's answers (ADR-0035
batch 4): refusals, a feed that is down, and bars that come late.

Run from the repo root: python3 execution/tests/test_e2e_checker.py
"""
import contextlib
import datetime as dt
import io
import json
import os
import sys
import unittest
import unittest.mock as mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _tradeworld import (  # noqa: E402
    START, UTC, TradeWorld, WorldCase, flat_line, load_checker)

MARKET = "OPEN BUY MARKET 0.02"
CLOSE = "CLOSE BUY MARKET 0.02"
EXIT = {"price": 46900.0, "timeframe": "30m"}


class PairingTests(WorldCase):
    """F4: a refusal exits 1, exactly like a checker failure."""

    def line_setup(self, w, price, **fields):
        w.write_setup(**dict(dict(
            line=flat_line(price), chart_feed="BITUNIX:BTCUSDT",
            anchor_check="ok"), **fields))

    def test_right_anchors_enter(self):
        with TradeWorld() as w:
            self.line_setup(w, 47000.0)
            w.close_bar(47150.0)
            w.run_monitor()
            self.stands(w, 0.02, "in_trade", [MARKET], "**LIVE:** BTC long")

    def test_wrong_anchor_refuses_and_says_so(self):
        for real in (False, True):
            with self.subTest(real_process=real), \
                    TradeWorld(real_checker=real) as w:
                self.line_setup(w, 47001.0)
                w.close_bar(47150.0)
                w.run_monitor()
                self.stands(w, 0, "watching", [],
                            ["**ERROR:** BTC long", "Pairing refused"])
                self.assertNotIn("entry_attempts", w.file())

    def test_wrong_anchor_refuses_at_creation(self):
        with TradeWorld() as w:
            self.line_setup(w, 47001.0, line=None, line_limit=flat_line(
                47001.0, buffer_pct=0.0))
            code, out = w.place_cli()
            self.assertEqual((code, out["result"]), (1, "not_placed"))
            self.assertIn("Pairing refused", out["reason"])
            self.assertEqual(w.sent(), [])

    def test_anchor_history_unreachable_is_not_a_refusal(self):
        # A refusal uses the trigger up. A feed hiccup must not: the
        # same trigger enters once the feed answers.
        with TradeWorld() as w:
            self.line_setup(w, 47000.0)
            w.close_bar(47150.0)
            w.venue.anchor_feed_down = True
            w.run_monitor()
            self.stands(w, 0, "watching", [])
            self.assertIn("unreachable", w.errors())
            self.assertNotIn("Pairing refused", w.report())
            w.venue.anchor_feed_down = False
            w.advance(5)
            w.run_monitor()
            self.stands(w, 0.02, "in_trade", [MARKET], "**LIVE:** BTC long")


    def test_ibkr_gateway_down_is_not_a_refusal(self):
        checker = load_checker("ibkr")
        line = flat_line(6000.0)
        setup = {"id": "mes-x", "symbol": "MES", "timeframe": "30m",
                 "line": line, "direction": "long",
                 "chart_feed": checker.CHART_FEED_FOR_SYMBOL["MES"]}
        bars = [{"open_ts": 0, "open": 1.0, "high": 1.0, "low": 1.0,
                 "close": 1.0}]
        down = OSError("gateway down")
        for broken in ({"resolve_front_month": down},
                       {"fetch_1h_bars": down},
                       {"fetch_1h_bars": [([], None)]},
                       {"fetch_30m_bars": down},
                       {"fetch_30m_bars": [([], None)]}):
            calls = dict({"resolve_front_month": [(1, 5)],
                          "fetch_1h_bars": [(bars, None)],
                          "fetch_30m_bars": [(bars, None)]}, **broken)
            out = io.StringIO()
            with self.subTest(broken=broken), \
                    contextlib.redirect_stdout(out), \
                    mock.patch.multiple(checker, **{
                        k: mock.Mock(side_effect=v)
                        for k, v in calls.items()}):
                self.assertEqual(checker.anchor_check(setup), 1)
                self.assertEqual(json.loads(out.getvalue())["status"],
                                 "error")


class FeedTests(WorldCase):
    def test_feed_down_in_trade_is_loud_and_the_target_still_counts(self):
        # ADR-0036 (Tony's pick): the position lists in ERROR with
        # its terms, never nowhere, and the run schedules retries.
        with TradeWorld() as w:
            w.write_setup(trigger_price=47100.0, exit=EXIT)
            w.close_bar(47150.0)
            w.run_monitor()
            w.venue.feed_down = True
            w.close_bar(46850.0)
            w.run_monitor()
            self.stands(w, 0.02, "in_trade", [MARKET],
                        ["**ERROR:** BTC long",
                         "Feed down, exit not checked; retrying "
                         "every 5m until the next poll"])
            self.assertNotIn("**LIVE:**", w.report())
            self.assertTrue(w.result["feed_retry"]["pending"])
            self.assertIn("feed down", w.errors())
            self.assertEqual(len(w.venue.tpsl), 2)

            w.close_bar(48050.0)
            w.run_monitor()
            self.stands(w, 0, "closed_tp", [MARKET], "**EXIT:** BTC long")

    def test_exit_bar_missed_while_the_feed_was_down_still_exits(self):
        with TradeWorld() as w:
            w.write_setup(trigger_price=47100.0, exit=EXIT)
            w.close_bar(47150.0)
            w.run_monitor()
            w.venue.feed_down = True
            w.close_bar(46850.0)
            w.run_monitor()
            w.venue.feed_down = False
            w.close_bar(47050.0)
            w.run_monitor()
            self.stands(w, 0, "closed_exit", w.sent(), "**EXIT:** BTC long")
            self.assertEqual(w.sent()[-1], CLOSE)

    def test_bars_missed_while_blind_are_each_judged_once(self):
        with TradeWorld() as w:
            w.write_setup(trigger_price=47100.0, exit=EXIT)
            w.close_bar(47150.0)
            w.run_monitor()
            late = [dt.datetime(2026, 12, 15, h, m, tzinfo=UTC)
                    for h, m in ((12, 30), (13, 0), (13, 30))]
            w.venue.hidden_bars = {("30m", at) for at in late}
            for close in (47120.0, 47130.0, 47140.0):
                w.close_bar(close)
                w.run_monitor()
            self.assertIn("Bitunix stale", w.report())
            self.stands(w, 0.02, "in_trade", [MARKET],
                        ["**ERROR:** BTC long",
                         "Bar feed stale, exit not checked"])

            w.venue.hidden_bars = set()
            w.close_bar(47150.0)
            w.run_monitor()
            self.stands(w, 0.02, "in_trade", [MARKET], "**LIVE:** BTC long")
            self.assertEqual(w.file()["watermarks"]["30m"],
                             "2026-12-15T14:00:00Z")
            w.close_bar(46850.0)
            w.run_monitor()
            self.stands(w, 0, "closed_exit", w.sent(), "**EXIT:** BTC long")

    def test_late_4h_bar_is_judged_once(self):
        # The 4h bar is built from its half hours while the venue has
        # not published it, and must not trigger again once it has.
        with TradeWorld() as w:
            w.write_setup(timeframe="4h", trigger_price=47100.0)
            opened = START.replace(minute=0)
            for close in [47000.0] * 7 + [47150.0]:
                w.close_bar(close)
            w.venue.hidden_bars = {("4h", opened)}
            w.run_monitor()
            self.stands(w, 0.02, "in_trade", [MARKET], "**LIVE:** BTC long")
            self.assertEqual(w.sleeps, [])
            w.venue.hidden_bars = set()
            w.close_bar(47160.0)
            w.run_monitor()
            self.stands(w, 0.02, "in_trade", [MARKET], "**LIVE:** BTC long")


if __name__ == "__main__":
    unittest.main()
