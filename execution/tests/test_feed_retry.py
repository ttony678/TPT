#!/usr/bin/env python3
"""Feed-down ERROR block and five-minute retries (ADR-0036).

Run from the repo root: python3 execution/tests/test_feed_retry.py
"""
import datetime as dt
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _tradeworld import START, UTC, TradeWorld, WorldCase  # noqa: E402
import feed_retry  # noqa: E402
from setup import PT  # noqa: E402

MARKET = "OPEN BUY MARKET 0.02"
CLOSE = "CLOSE BUY MARKET 0.02"
EXIT = {"price": 46900.0, "timeframe": "30m"}
REASON = [{"setup_id": "x", "venue": "bitunix", "detail": "down"}]


def pt(hour, minute):
    return dt.datetime(2026, 12, 22, hour, minute, tzinfo=PT)


class PollMathTests(unittest.TestCase):
    def test_next_poll(self):
        self.assertEqual(feed_retry.next_poll(pt(5, 1)), pt(5, 31))
        self.assertEqual(feed_retry.next_poll(pt(5, 6)), pt(5, 31))
        self.assertEqual(feed_retry.next_poll(pt(5, 31)), pt(6, 1))
        self.assertEqual(feed_retry.next_poll(pt(5, 0)), pt(5, 1))
        self.assertTrue(feed_retry.is_poll_time(pt(5, 31)))
        self.assertFalse(feed_retry.is_poll_time(pt(5, 36)))

    def test_window_keeps_deadline_and_clears(self):
        with tempfile.TemporaryDirectory() as d:
            info = feed_retry.update(d, pt(5, 1), REASON)
            self.assertTrue(info["pending"])
            self.assertEqual(info["deadline"], pt(5, 31).isoformat())
            state = feed_retry.read_state(d)
            self.assertFalse(feed_retry.due(state, pt(5, 5)))
            self.assertTrue(feed_retry.due(state, pt(5, 6)))
            self.assertFalse(feed_retry.due(state, pt(5, 31)))
            # Still down on a retry: deadline does not move.
            info = feed_retry.update(d, pt(5, 26), REASON)
            self.assertEqual(info["deadline"], pt(5, 31).isoformat())
            self.assertIsNone(info["next_retry_at"])
            # Recovered: state clears.
            self.assertEqual(feed_retry.update(d, pt(5, 27), []),
                             {"pending": False})
            self.assertIsNone(feed_retry.read_state(d))

    def test_unreadable_state_is_no_retry(self):
        with tempfile.TemporaryDirectory() as d:
            with open(feed_retry.state_path(d), "w") as f:
                f.write("not json")
            self.assertIsNone(feed_retry.read_state(d))
            self.assertFalse(feed_retry.due(None, pt(5, 6)))


class RetryRunTests(WorldCase):
    def enter(self, w):
        w.write_setup(trigger_price=47100.0, exit=EXIT)
        w.close_bar(47150.0)
        w.run_monitor()
        self.stands(w, 0.02, "in_trade", [MARKET], "**LIVE:** BTC long")

    def test_feed_down_retries_every_5m_until_recovery(self):
        with TradeWorld() as w:
            self.enter(w)
            w.venue.feed_down = True
            w.close_bar(46850.0)  # exit bar closes while feed down
            w.run_monitor()
            self.stands(w, 0.02, "in_trade", [MARKET],
                        ["**ERROR:** BTC long",
                         "Feed down, exit not checked"])
            self.assertTrue(w.result["feed_retry"]["pending"])

            # Five minutes later the retry job runs the full
            # monitor; still down, still ERROR, nothing closed.
            w.advance(5)
            w.run_monitor(feed_retry_only=True)
            self.stands(w, 0.02, "in_trade", [MARKET],
                        "**ERROR:** BTC long")
            self.assertTrue(w.result["feed_retry"]["pending"])

            # Feed back before the next poll: the retry evaluates
            # the missed exit bar and closes, state clears.
            w.venue.feed_down = False
            w.advance(5)
            w.run_monitor(feed_retry_only=True)
            self.stands(w, 0, "closed_exit",
                        [MARKET, "tpsl/cancel_order",
                         "tpsl/cancel_order", CLOSE],
                        "**EXIT:** BTC long")
            self.assertFalse(w.result["feed_retry"]["pending"])

    def test_retry_only_is_silent_noop_without_pending(self):
        with TradeWorld() as w:
            self.enter(w)
            before = w.result["run_time"]
            w.advance(5)
            result = w.run_monitor(feed_retry_only=True)
            self.assertTrue(result["skipped"])
            self.assertEqual(result["errors"], [])
            # No handoff write: the previous run's handoff stands.
            import json
            with open(os.path.join(w.home, "state", "last-run.json")) \
                    as f:
                self.assertEqual(json.load(f)["run_time"], before)

    def test_retry_only_never_runs_at_poll_minute(self):
        with TradeWorld() as w:
            self.enter(w)
            w.venue.feed_down = True
            w.close_bar(46850.0)
            w.run_monitor()
            self.assertTrue(w.result["feed_retry"]["pending"])
            # Next regular poll minute: the regular job owns it.
            w.advance(30)
            result = w.run_monitor(feed_retry_only=True)
            self.assertTrue(result["skipped"])

    def test_blind_waiting_retries_and_enters_on_recovery(self):
        with TradeWorld() as w:
            w.write_setup(trigger_price=47100.0)
            w.close_bar(47150.0)
            opened = START.replace(minute=0)
            w.venue.hidden_bars = {("30m", opened)}
            w.run_monitor()
            self.stands(w, 0, "watching", [], "Bitunix stale")
            self.assertTrue(w.result["feed_retry"]["pending"])
            w.venue.hidden_bars = set()
            w.advance(5)
            w.run_monitor(feed_retry_only=True)
            self.stands(w, 0.02, "in_trade", [MARKET],
                        "**LIVE:** BTC long")
            self.assertFalse(w.result["feed_retry"]["pending"])


if __name__ == "__main__":
    unittest.main()
