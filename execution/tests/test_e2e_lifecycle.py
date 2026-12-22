#!/usr/bin/env python3
"""Whole trades through the real code, happy paths (ADR-0035 batch 1).

Only the process call, HTTP, the clock and sleep are fake
(_tradeworld.py). Each step checks the venue position, the setup
file, the orders sent, and the report.

Run from the repo root: python3 execution/tests/test_e2e_lifecycle.py
"""
import os
import subprocess
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _tradeworld import TradeWorld, WorldCase, flat_line  # noqa: E402

CANCEL_TPSL = "tpsl/cancel_order"


class LifecycleTests(WorldCase):
    def test_long_trigger_to_exit(self):
        with TradeWorld() as w:
            w.write_setup(trigger_price=47100.0,
                          exit={"price": 46900.0, "timeframe": "30m"})
            w.run_monitor()
            self.stands(w, 0, "watching", [], "**WAIT:** BTC long")

            w.close_bar(47150.0)
            w.run_monitor()
            entry = ["OPEN BUY MARKET 0.02"]
            self.stands(w, 0.02, "in_trade", entry,
                        ["**LIVE:** BTC long", "Bitunix, 5x"])
            self.assertEqual(len(w.venue.tpsl), 2)

            w.close_bar(47200.0)
            w.run_monitor()
            self.stands(w, 0.02, "in_trade", entry, "Unrealized: +1.00")

            w.close_bar(46850.0)
            w.run_monitor()
            self.stands(w, 0, "closed_exit", entry + [
                CANCEL_TPSL, CANCEL_TPSL, "CLOSE BUY MARKET 0.02"],
                ["**EXIT:** BTC long", "Realized: -6.00 USDT"])
            self.assertTrue(w.archived())
            self.assertEqual(w.venue.tpsl, [])
            self.assertEqual(w.errors(), "")

    def test_short_trigger_to_exit(self):
        with TradeWorld() as w:
            w.write_setup(direction="short", trigger_price=46900.0,
                          target=46000.0, stop=48000.0,
                          exit={"price": 47100.0, "timeframe": "30m"})
            w.close_bar(46850.0)
            w.run_monitor()
            self.stands(w, 0.02, "in_trade", ["OPEN SELL MARKET 0.02"],
                        "**LIVE:** BTC short", side="SELL")
            w.close_bar(47150.0)
            w.run_monitor()
            self.stands(w, 0, "closed_exit", [
                "OPEN SELL MARKET 0.02", CANCEL_TPSL, CANCEL_TPSL,
                "CLOSE SELL MARKET 0.02"],
                ["**EXIT:** BTC short", "Realized: -6.00"], side="SELL")

    def test_limit_from_the_place_cli_to_its_target(self):
        with TradeWorld() as w:
            w.write_setup(limit_price=46500.0)
            code, out = w.place_cli()
            self.assertEqual((code, out["result"]), (0, "placed"))
            sent = ["OPEN BUY LIMIT 0.02 46500.0"]
            w.run_monitor()
            self.stands(w, 0, "watching", sent, "Limit: 46500")

            w.close_bar(46600.0, low=46450.0)
            w.run_monitor()
            self.stands(w, 0.02, "in_trade", sent, "Entry: 46500")

            w.close_bar(48050.0)
            w.run_monitor()
            self.stands(w, 0, "closed_tp", sent,
                        ["**EXIT:** BTC long (W", "Realized: +30.00"])
            self.assertEqual(w.file()["close_price"], 48000.0)

    def test_line_limit_from_the_place_cli_follows_its_line(self):
        with TradeWorld() as w:
            w.write_setup(
                line_limit=flat_line(slope=-0.001, buffer_pct=0.0),
                chart_feed="BITUNIX:BTCUSDT", anchor_check="ok")
            code, out = w.place_cli()
            self.assertEqual((code, out["result"]), (0, "placed"))
            first = out["price"]
            w.advance(5)
            w.run_monitor()
            self.stands(w, 0, "watching",
                        ["OPEN BUY LIMIT 0.02 %s" % first], "**WAIT:**")

            w.close_bar(47000.0)
            w.run_monitor()
            second = w.file()["line_limit_price"]
            self.assertLess(second, first)
            sent = ["OPEN BUY LIMIT 0.02 %s" % first,
                    "trade/cancel_orders",
                    "OPEN BUY LIMIT 0.02 %s" % second]
            self.stands(w, 0, "watching", sent, "**WAIT:**")

            w.close_bar(46850.0, low=46800.0)
            w.run_monitor()
            self.stands(w, 0.02, "in_trade", sent, "**LIVE:** BTC long")
            self.assertEqual(w.file()["entry_price"], second)

    def test_through_a_real_checker_process(self):
        # The other scenarios run the checker inside this process,
        # which would hide a broken import or a lost exit code.
        with TradeWorld(real_checker=True) as w:
            w.write_setup(trigger_price=47100.0,
                          exit={"price": 46900.0, "timeframe": "30m"})
            w.close_bar(47150.0)
            w.run_monitor()
            self.stands(w, 0.02, "in_trade", ["OPEN BUY MARKET 0.02"],
                        "**LIVE:** BTC long")
            w.close_bar(46850.0)
            w.run_monitor()
            self.stands(w, 0, "closed_exit", w.sent(), "**EXIT:** BTC long")
            self.assertGreaterEqual(w.real_checks, 2)


class BoundaryTests(WorldCase):
    """The fake must fail loudly, or a scenario proves nothing."""

    def test_nothing_else_leaves_the_process(self):
        for cmd in (["curl", "https://x"], ["ssh", "hobby-vm", "ls"]):
            with self.assertRaisesRegex(AssertionError, "unexpected process"):
                with TradeWorld():
                    subprocess.run(cmd)

    def test_a_swallowed_problem_still_fails_the_scenario(self):
        with self.assertRaisesRegex(AssertionError, "unknown endpoint"):
            with TradeWorld() as w:
                w.write_setup(trigger_price=47100.0)
                with self.assertRaises(RuntimeError):
                    monitor_client().bitunix_signer("GET", "/api/v1/nope")

    def test_too_much_exposure_fails_the_scenario(self):
        with self.assertRaisesRegex(AssertionError, "possible exposure"):
            with TradeWorld() as w:
                w.write_setup(trigger_price=47100.0)
                for n in range(2):
                    monitor_client().bitunix_signer(
                        "POST", "/api/v1/futures/trade/place_order",
                        data={"symbol": "BTCUSDT", "side": "BUY",
                              "tradeSide": "OPEN", "orderType": "MARKET",
                              "qty": "0.02", "clientId": "btc-x-%d" % n})


def monitor_client():
    import venue
    return venue.VenueClient()


if __name__ == "__main__":
    unittest.main()
