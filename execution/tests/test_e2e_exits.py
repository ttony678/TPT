#!/usr/bin/env python3
"""Exit races through the real code (ADR-0035 batch 3).

These passed when written; they hold the behavior in place.

Run from the repo root: python3 execution/tests/test_e2e_exits.py
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _tradeworld import LOST, TradeWorld, WorldCase  # noqa: E402

MARKET = "OPEN BUY MARKET 0.02"
CANCEL_TPSL = "tpsl/cancel_order"
CLOSE = "CLOSE BUY MARKET 0.02"


class ExitTests(WorldCase):
    def enter(self, w, **fields):
        w.write_setup(trigger_price=47100.0, **dict(
            {"exit": {"price": 46900.0, "timeframe": "30m"}}, **fields))
        w.close_bar(47150.0)
        w.run_monitor()
        self.stands(w, 0.02, "in_trade", [MARKET], "**LIVE:** BTC long")

    def exit_bar(self, w):
        w.close_bar(46850.0)
        w.run_monitor()

    def test_target_fills_while_its_order_is_being_cancelled(self):
        with TradeWorld() as w:
            self.enter(w)
            w.venue.fault(CANCEL_TPSL,
                          do=lambda: w.venue.move_price(48000.0))
            self.exit_bar(w)
            self.stands(w, 0, "in_trade", [MARKET, CANCEL_TPSL])
            self.assertIn("NEEDS AGENT", w.errors())
            w.close_bar(47900.0)
            w.run_monitor()
            self.stands(w, 0, "closed_tp", [MARKET, CANCEL_TPSL],
                        "Realized: +17.00")

    def test_rate_limited_close_is_retried_once(self):
        with TradeWorld() as w:
            self.enter(w)
            w.venue.fault("trade/place_order", 10006)
            self.exit_bar(w)
            self.stands(w, 0.02, "in_trade",
                        [MARKET, CANCEL_TPSL, CANCEL_TPSL, CLOSE])
            self.assertIn("UNPROTECTED", w.errors())
            w.close_bar(46840.0)
            w.run_monitor()
            self.stands(w, 0, "closed_exit", [
                MARKET, CANCEL_TPSL, CANCEL_TPSL, CLOSE, CLOSE],
                "**EXIT:** BTC long")
            self.assertEqual(len(w.venue.history), 1)

    def test_lost_close_reply_is_settled_from_history(self):
        with TradeWorld() as w:
            self.enter(w)
            w.venue.fault("trade/place_order", LOST, "after")
            self.exit_bar(w)
            sent = [MARKET, CANCEL_TPSL, CANCEL_TPSL, CLOSE]
            self.stands(w, 0, "in_trade", sent)
            w.close_bar(46840.0)
            w.run_monitor()
            self.stands(w, 0, "closed_exit", sent, "Realized: -6.00")

    def test_close_waits_for_late_history(self):
        with TradeWorld() as w:
            self.enter(w)
            w.venue.history_lag = 10
            self.exit_bar(w)
            sent = [MARKET, CANCEL_TPSL, CANCEL_TPSL, CLOSE]
            self.stands(w, 0, "in_trade", sent)
            w.close_bar(46840.0)
            w.run_monitor()
            self.stands(w, 0, "closed_exit", sent, "Realized: -6.00")

    def test_stop_loss(self):
        with TradeWorld() as w:
            self.enter(w, exit=None)
            w.close_bar(45950.0)
            w.run_monitor()
            self.stands(w, 0, "closed_other", [MARKET], "Realized: -23.00")
            self.assertIn("SL 46000 filled", w.file()["close_reason"])

    def test_closed_by_hand_on_the_exchange(self):
        with TradeWorld() as w:
            self.enter(w)
            pid = w.file()["position_id"]
            w.close_bar(47300.0)
            w.venue.reduce_position(pid)
            w.run_monitor()
            self.stands(w, 0, "closed_other", [MARKET], "Realized: +3.00")

    def test_opposite_hedge_leg_is_untouched(self):
        with TradeWorld() as w:
            w.venue.open_position("SELL", 0.05, target=45000.0,
                                  stop=49000.0)
            self.enter(w)
            self.exit_bar(w)
            self.stands(w, 0, "closed_exit", [
                MARKET, CANCEL_TPSL, CANCEL_TPSL, CLOSE],
                "**EXIT:** BTC long")
            self.assertEqual(w.venue.held("SELL"), 0.05)
            self.assertEqual(len(w.venue.tpsl), 2)

    def test_partial_limit_exit_takes_the_remainder_off_first(self):
        with TradeWorld() as w:
            w.write_setup(limit_price=46950.0, exit={
                "price": 46900.0, "timeframe": "30m"})
            w.place_cli()
            w.venue.fill(w.venue.orders[0], 0.008)
            w.close_bar(47000.0)
            w.run_monitor()
            limit = "OPEN BUY LIMIT 0.02 46950.0"
            self.stands(w, 0.008, "watching", [limit])
            # The bar closes under the exit, but its last trade does
            # not reach the resting remainder on this fake's book.
            w.venue.orders[0]["price"] = "1"
            self.exit_bar(w)
            self.stands(w, 0, "closed_exit", [
                limit, "trade/cancel_orders", CANCEL_TPSL, CANCEL_TPSL,
                "CLOSE BUY MARKET 0.008"], "**EXIT:** BTC long")
            self.assertEqual(w.venue.resting(), [])


class CloseCliTests(WorldCase):
    enter = ExitTests.enter

    def test_close(self):
        with TradeWorld() as w:
            self.enter(w)
            code, out = w.close_cli("--reason", "news")
            self.assertEqual((code, out["result"]), (0, "closed"))
            self.stands(w, 0, "closed_manual",
                        [MARKET, CANCEL_TPSL, CANCEL_TPSL, CLOSE])
            self.assertIn("news", w.file()["close_reason"])

    def test_lost_reply_is_settled_by_the_next_run(self):
        with TradeWorld() as w:
            self.enter(w)
            w.venue.fault("trade/place_order", LOST, "after")
            code, out = w.close_cli("--reason", "news")
            self.assertEqual((code, out["result"]),
                             (2, "pending_reconciliation"))
            w.close_bar(47150.0)
            w.run_monitor()
            self.stands(w, 0, "closed_manual",
                        [MARKET, CANCEL_TPSL, CANCEL_TPSL, CLOSE],
                        "**EXIT:** BTC long")


if __name__ == "__main__":
    unittest.main()
