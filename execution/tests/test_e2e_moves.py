#!/usr/bin/env python3
"""Partials, moves and crashes across runs (ADR-0035 batch 5).

Run from the repo root: python3 execution/tests/test_e2e_moves.py
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _tradeworld import Died, TradeWorld, WorldCase, flat_line  # noqa: E402

CANCEL = "trade/cancel_orders"


def line_limit(w, **fields):
    w.write_setup(line_limit=flat_line(slope=-0.001, buffer_pct=0.0),
                  chart_feed="BITUNIX:BTCUSDT", anchor_check="ok", **fields)


class MoveTests(WorldCase):
    def test_partial_then_bar_roll_places_the_remainder_only(self):
        with TradeWorld() as w:
            line_limit(w)
            first = w.place_cli()[1]["price"]
            w.venue.fill(w.venue.orders[0], 0.008)
            w.advance(5)
            w.run_monitor()
            self.assertEqual(w.file()["filled_qty"], 0.008)
            w.close_bar(47000.0)
            w.run_monitor()
            second = w.file()["line_limit_price"]
            sent = ["OPEN BUY LIMIT 0.02 %s" % first, CANCEL,
                    "OPEN BUY LIMIT 0.012 %s" % second]
            self.stands(w, 0.008, "watching", sent)

            w.close_bar(46850.0, low=46800.0)
            w.run_monitor()
            self.stands(w, 0.02, "in_trade", sent, "**LIVE:** BTC long")

    def test_two_partials_across_two_moves(self):
        with TradeWorld() as w:
            line_limit(w)
            w.place_cli()
            for part in (0.005, 0.006):
                w.venue.fill(w.venue.resting()[0], part)
                w.close_bar(47000.0)
                w.run_monitor()
            opens = [x.split()[3] for x in w.sent() if x.startswith("OPEN")]
            self.assertEqual(opens, ["0.02", "0.015", "0.009"])
            self.stands(w, 0.011, "watching", w.sent())
            self.assertEqual(w.venue.exposure(), 0.02)

    def test_fill_during_the_cancel_is_not_placed_again(self):
        with TradeWorld() as w:
            line_limit(w)
            w.place_cli()
            w.venue.fault(CANCEL, do=lambda: w.venue.fill(
                w.venue.resting()[0], 0.004))
            w.close_bar(47000.0)
            w.run_monitor()
            self.assertEqual(w.sent()[-1].split()[3], "0.016")
            self.stands(w, 0.004, "watching", w.sent())

    def test_cancel_that_shows_late_is_retried(self):
        with TradeWorld() as w:
            line_limit(w)
            w.place_cli()
            order = w.venue.orders[0]
            w.venue.fault(CANCEL, when="after",
                          do=lambda: order.update(status="NEW_"))
            w.close_bar(47000.0)
            w.run_monitor()
            self.assertEqual(len(w.venue.resting()), 1)
            self.assertEqual(w.file()["order_id"], order["orderId"])
            w.close_bar(47000.0)
            w.run_monitor()
            self.stands(w, 0, "watching", w.sent(), "**WAIT:** BTC long")
            self.assertEqual(len(w.venue.resting()), 1)

    def test_partial_at_max_wait_keeps_only_what_filled(self):
        with TradeWorld() as w:
            w.write_setup(limit_price=46500.0, max_wait="1 days",
                          created="2026-12-14T13:00:00+00:00")
            w.place_cli()
            w.venue.fill(w.venue.orders[0], 0.008)
            w.close_bar(47000.0)
            w.run_monitor()
            w.close_bar(47000.0)
            w.close_bar(47000.0)
            w.run_monitor()
            self.assertEqual(w.venue.exposure(), 0.008)
            self.assertEqual(w.venue.resting(), [])
            self.stands(w, 0.008, "watching", [
                "OPEN BUY LIMIT 0.02 46500.0", CANCEL], "**ERROR:**")


class CrashTests(WorldCase):
    """Kill the run at each write to the venue, before and after it
    takes. The next runs must neither lose nor double anything; the
    fake venue fails the scenario if exposure could pass the size."""

    def crash_then_continue(self, build, closes, n, when):
        """None when the story has fewer than `n` writes, else the
        world after three more quiet runs."""
        with TradeWorld() as w:
            build(w)
            w.venue.die_at = (n, when)
            died = False
            for close in closes + [closes[-1]] * 3:
                w.close_bar(close)
                try:
                    w.run_monitor()
                except Died:
                    died = True
            if not died:
                return None
            state = w.file()
            held, resting = w.venue.held(), len(w.venue.resting())
            self.assertLessEqual(resting, 1)
            if state["status"].startswith("closed"):
                self.assertEqual((held, resting), (0, 0))
            elif w.errors():
                self.assertIn("NEEDS AGENT", w.errors())
            elif state["status"] == "in_trade":
                self.assertEqual(state["position_id"],
                                 w.venue.positions[0]["positionId"])
            else:
                self.assertEqual(state["order_id"],
                                 w.venue.resting()[0]["orderId"])
            return state["status"], held, not w.errors()

    def every_crash(self, build, closes):
        ends = {}
        for when in ("before", "after"):
            n = 1
            while True:
                with self.subTest(post=n, when=when):
                    end = self.crash_then_continue(build, closes, n, when)
                if end is None:
                    break
                ends[n, when] = end
                n += 1
        return ends

    def test_entry_and_exit(self):
        ends = self.every_crash(
            lambda w: w.write_setup(trigger_price=47100.0, exit={
                "price": 46900.0, "timeframe": "30m"}),
            [47150.0, 46850.0])
        self.assertEqual(len(ends), 8)
        # Nothing was sent, but the venue cannot prove it (20007).
        self.assertEqual(ends.pop((1, "before")), ("watching", 0, False))
        self.assertEqual(set(ends.values()), {("closed_exit", 0, True)})

    def test_line_limit_move(self):
        def build(w):
            line_limit(w)
            w.place_cli()

        # The placement is the first write; the move is the next two.
        # Dying before the cancel or after the replacement heals; the
        # two in between wait on a replacement the venue calls
        # "not found, try later" (the cost of the F1 fix).
        ends = {}
        for when in ("before", "after"):
            for n in (2, 3):
                with self.subTest(post=n, when=when):
                    ends[n, when] = self.crash_then_continue(
                        build, [47000.0], n, when)
        self.assertEqual(ends, {
            (2, "before"): ("watching", 0, True),
            (2, "after"): ("watching", 0, False),
            (3, "before"): ("watching", 0, False),
            (3, "after"): ("watching", 0, True)})


if __name__ == "__main__":
    unittest.main()
