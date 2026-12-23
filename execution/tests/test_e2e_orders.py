#!/usr/bin/env python3
"""Never double an order, never lose a position (ADR-0035 batch 2).

Whole runs through the real code; see _tradeworld.py. The fake venue
fails any scenario in which the setup's own orders could come to hold
more than its size.

Run from the repo root: python3 execution/tests/test_e2e_orders.py
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _tradeworld import (LOST, TradeWorld, WorldCase,  # noqa: E402
                         flat_line)

EXIT = {"price": 46900.0, "timeframe": "30m"}
MARKET = "OPEN BUY MARKET 0.02"
LIMIT = "OPEN BUY LIMIT 0.02 46500.0"
CANCEL_TPSL = "tpsl/cancel_order"


class LostReplyTests(WorldCase):
    """F1: the reply is lost and the venue's reads run behind."""

    def test_limit_found_later_is_never_placed_twice(self):
        with TradeWorld() as w:
            w.write_setup(limit_price=46500.0)
            w.venue.fault("trade/place_order", LOST, "after")
            w.venue.order_lag = 20
            code, _out = w.place_cli()
            self.assertEqual(code, 1)

            w.advance(4)
            w.run_monitor()
            self.stands(w, 0, "watching", [LIMIT])
            self.assertIn("20007", w.errors())
            self.assertIn("NEEDS AGENT", w.errors())

            w.close_bar(47000.0)
            w.run_monitor()
            self.stands(w, 0, "watching", [LIMIT], "**WAIT:** BTC long")
            self.assertEqual(w.file()["order_id"],
                             w.venue.orders[0]["orderId"])
            self.assertNotIn("placement_intent", w.file())
            self.assertEqual(w.errors(), "")

    def test_market_found_later_is_never_placed_twice(self):
        with TradeWorld() as w:
            w.write_setup(trigger_price=47100.0, exit=EXIT)
            w.venue.fault("trade/place_order", LOST, "after")
            w.venue.order_lag = w.venue.position_lag = 45
            w.close_bar(47150.0)
            w.run_monitor()
            self.stands(w, 0.02, "trigger_retry", [MARKET])

            w.close_bar(47160.0)
            w.run_monitor()
            self.stands(w, 0.02, "trigger_retry", [MARKET])
            self.assertIn("20007", w.errors())

            w.close_bar(47170.0)
            w.run_monitor()
            self.stands(w, 0.02, "in_trade", [MARKET], "**LIVE:** BTC long")
            w.close_bar(46850.0)
            w.run_monitor()
            self.stands(w, 0, "closed_exit", [
                MARKET, CANCEL_TPSL, CANCEL_TPSL,
                "CLOSE BUY MARKET 0.02"], "**EXIT:** BTC long")

    def test_order_that_never_arrived_waits_and_says_so(self):
        # The cost of the F1 fix: 20007 forever reads as "unknown", so
        # the setup is flagged every run and never placed or archived,
        # even past its max_wait.
        with TradeWorld() as w:
            w.write_setup(limit_price=46500.0, max_wait="1 days",
                          created="2026-12-14T13:00:00+00:00")
            w.venue.fault("trade/place_order", LOST, "before")
            w.place_cli()
            for _ in range(4):
                w.close_bar(47000.0)
                w.run_monitor()
                self.stands(w, 0, "watching", [LIMIT])
                self.assertIn("NEEDS AGENT", w.errors())
                self.assertIn("placement_intent", w.file())
            self.assertEqual(w.venue.orders, [])

    def test_lost_reply_with_current_reads_is_adopted_next_run(self):
        with TradeWorld() as w:
            w.write_setup(trigger_price=47100.0, exit=EXIT)
            w.venue.fault("trade/place_order", LOST, "after")
            w.close_bar(47150.0)
            w.run_monitor()
            w.close_bar(47160.0)
            w.run_monitor()
            self.stands(w, 0.02, "in_trade", [MARKET], "**LIVE:** BTC long")


class LooksBeforeItSendsAgainTests(WorldCase):
    """Every way in that could send the lost order a second time
    (ADR-0039): place.py, an edit's repair, a line move, a re-place.
    Each is asked again while the venue still answers 20007, and once
    more when it can see the order. One order goes out in all."""

    CANCEL = "trade/cancel_orders"

    def lose_next(self, w):
        w.venue.fault("trade/place_order", LOST, "after")
        w.venue.order_lag = 20

    def adopted(self, w, sent):
        self.assertEqual(w.sent(), sent)
        self.assertEqual([o["orderId"] for o in w.venue.resting()],
                         [w.file()["order_id"]])
        self.assertNotIn("placement_intent", w.file())
        self.assertEqual(w.file()["status"], "watching")

    def test_place_cli_run_again(self):
        with TradeWorld() as w:
            w.write_setup(limit_price=46500.0)
            self.lose_next(w)
            w.place_cli()
            code, out = w.place_cli()
            self.assertEqual(code, 2)
            self.assertIn("NEEDS AGENT", out["reason"])
            self.assertIn("20007", out["reason"])
            self.assertEqual(w.sent(), [LIMIT])
            self.assertIn("placement_intent", w.file())

            w.advance(25)
            code, out = w.place_cli()
            self.assertEqual((code, out["status"]), (0, "watching"))
            self.adopted(w, [LIMIT])

    def test_edit_cli_repairs_a_lost_move(self):
        with TradeWorld() as w:
            w.write_setup(limit_price=46500.0)
            w.place_cli()
            w.close_bar(47000.0)
            w.edit_cli("--set", "limit_price=46600")
            self.lose_next(w)
            w.run_monitor()
            sent = [LIMIT, self.CANCEL, "OPEN BUY LIMIT 0.02 46600"]
            self.assertEqual(w.sent(), sent)

            code, out = w.edit_cli("--set", "note=again")
            self.assertEqual(code, 2)
            self.assertIn("NEEDS AGENT", out["reason"])
            self.assertEqual(w.sent(), sent)
            self.assertIn("placement_intent", w.file())
            self.assertIn("pending_op", w.file())

            w.advance(25)
            code, out = w.edit_cli("--set", "note=again")
            self.assertEqual(code, 0, out)
            self.adopted(w, sent)
            self.assertNotIn("pending_op", w.file())

    def test_monitor_repairs_a_lost_move(self):
        with TradeWorld() as w:
            w.write_setup(limit_price=46500.0)
            w.place_cli()
            w.close_bar(47000.0)
            w.edit_cli("--set", "limit_price=46600")
            self.lose_next(w)
            w.run_monitor()
            sent = [LIMIT, self.CANCEL, "OPEN BUY LIMIT 0.02 46600"]
            w.advance(4)
            w.run_monitor()
            self.stands(w, 0, "watching", sent)
            self.assertIn("20007", w.errors())
            w.close_bar(47000.0)
            w.run_monitor()
            self.stands(w, 0, "watching", sent)
            self.adopted(w, sent)

    def test_line_move(self):
        with TradeWorld() as w:
            w.write_setup(line_limit=flat_line(slope=-0.001, buffer_pct=0.0),
                          chart_feed="BITUNIX:BTCUSDT", anchor_check="ok")
            w.place_cli()
            w.close_bar(47000.0)
            self.lose_next(w)
            w.run_monitor()
            sent = w.sent()
            self.assertEqual(sent[1], self.CANCEL)
            self.assertEqual(len(sent), 3)
            w.advance(4)
            w.run_monitor()
            self.stands(w, 0, "watching", sent)
            self.assertIn("20007", w.errors())
            w.venue.order_lag = 0
            w.run_monitor()
            self.adopted(w, sent)

    def test_re_place_after_a_refused_creation(self):
        with TradeWorld() as w:
            w.write_setup(limit_price=46500.0)
            w.venue.fault("trade/place_order", 20003, "before")
            w.place_cli()
            self.assertNotIn("placement_intent", w.file())
            w.close_bar(47000.0)
            self.lose_next(w)
            w.run_monitor()
            w.advance(4)
            w.run_monitor()
            self.stands(w, 0, "watching", [LIMIT, LIMIT])
            self.assertEqual(len(w.venue.orders), 1)
            self.assertIn("20007", w.errors())
            w.close_bar(47000.0)
            w.run_monitor()
            self.adopted(w, [LIMIT, LIMIT])


class ShortFillTests(WorldCase):
    """F2: a market entry fills only in part."""

    def enter(self, w, fraction):
        w.write_setup(trigger_price=47100.0, exit=EXIT)
        w.venue.fill_fraction = fraction
        w.close_bar(47150.0)
        w.run_monitor()

    def test_half_fill_is_owned_from_the_entry_run(self):
        with TradeWorld() as w:
            self.enter(w, 0.5)
            self.stands(w, 0.01, "in_trade", [MARKET],
                        ["**LIVE:** BTC long", "Bitunix, 5x"])
            s = w.file()
            self.assertEqual(s["filled_qty"], 0.01)
            self.assertEqual(s["position_id"],
                             w.venue.positions[0]["positionId"])
            self.assertNotIn("entry_price_unverified", s)

    def test_exit_bar_closes_the_held_half(self):
        with TradeWorld() as w:
            self.enter(w, 0.5)
            w.close_bar(46850.0)
            w.run_monitor()
            self.stands(w, 0, "closed_exit", [
                MARKET, CANCEL_TPSL, CANCEL_TPSL,
                "CLOSE BUY MARKET 0.01"],
                ["**EXIT:** BTC long", "Realized: -3.00"])

    def test_half_fill_seen_only_on_the_next_run(self):
        with TradeWorld() as w:
            w.venue.position_lag = 5
            self.enter(w, 0.5)
            self.assertNotIn("position_id", w.file())
            w.close_bar(46850.0)
            w.run_monitor()
            self.stands(w, 0, "closed_exit", [
                MARKET, CANCEL_TPSL, CANCEL_TPSL,
                "CLOSE BUY MARKET 0.01"], "**EXIT:** BTC long")

    def test_nothing_filled_is_flagged_every_run(self):
        with TradeWorld() as w:
            self.enter(w, 0)
            for _ in range(2):
                w.close_bar(47150.0)
                w.run_monitor()
                self.stands(w, 0, "in_trade", [MARKET])
                self.assertIn("filled nothing", w.errors())
                self.assertIn("NEEDS AGENT", w.errors())


class HiddenPositionTests(WorldCase):
    """F3: the position opened and closed between two looks at it."""

    def test_target_fills_before_the_position_was_ever_seen(self):
        with TradeWorld() as w:
            w.write_setup(trigger_price=47100.0, exit=EXIT)
            w.venue.position_lag = 5
            w.close_bar(47150.0)
            w.run_monitor()
            self.assertNotIn("position_id", w.file())
            w.close_bar(48050.0)
            w.run_monitor()
            self.stands(w, 0, "closed_tp", [MARKET],
                        ["**EXIT:** BTC long (W", "Realized: +17.00"])
            self.assertEqual(w.file()["entry_price"], 47150.0)
            self.assertEqual(w.errors(), "")

    def test_same_for_a_limit_fill(self):
        with TradeWorld() as w:
            w.write_setup(limit_price=46500.0)
            w.place_cli()
            w.close_bar(46600.0, low=46450.0)
            w.venue.position_lag = 60
            w.run_monitor()
            self.assertNotIn("position_id", w.file())
            w.close_bar(48050.0)
            w.run_monitor()
            self.stands(w, 0, "closed_tp", [LIMIT], "Realized: +30.00")

    def test_short_fill_hidden_then_stopped_out(self):
        with TradeWorld() as w:
            w.write_setup(trigger_price=47100.0)
            w.venue.position_lag, w.venue.fill_fraction = 5, 0.5
            w.close_bar(47150.0)
            w.run_monitor()
            w.close_bar(45900.0)
            w.run_monitor()
            self.stands(w, 0, "closed_other", [MARKET], "Realized: -11.50")

    def test_history_that_runs_late_is_retried(self):
        with TradeWorld() as w:
            w.write_setup(trigger_price=47100.0)
            w.venue.position_lag, w.venue.history_lag = 5, 45
            w.close_bar(47150.0)
            w.run_monitor()
            w.close_bar(48050.0)
            w.run_monitor()
            self.stands(w, 0, "in_trade", [MARKET])
            self.assertIn("NEEDS AGENT", w.errors())
            w.close_bar(48060.0)
            w.run_monitor()
            self.stands(w, 0, "closed_tp", [MARKET], "**EXIT:** BTC long")

    def test_someone_elses_trade_is_never_claimed(self):
        # Same symbol, side and size, but it opened before the entry
        # order was sent: the owner's own trade, not this setup's.
        with TradeWorld() as w:
            other = w.venue.open_position("BUY", 0.02)
            w.close_bar(47000.0)
            w.venue.reduce_position(other["positionId"])
            w.write_setup(trigger_price=47100.0)
            w.venue.position_lag, w.venue.history_lag = 5, 45
            w.close_bar(47150.0)
            w.run_monitor()
            w.close_bar(48050.0)
            w.run_monitor()
            self.stands(w, 0, "in_trade", [MARKET])
            self.assertNotIn("position_id", w.file())
            self.assertIn("NEEDS AGENT", w.errors())


if __name__ == "__main__":
    unittest.main()
