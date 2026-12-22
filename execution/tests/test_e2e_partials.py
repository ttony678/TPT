#!/usr/bin/env python3
"""Never archive while anything of ours is open or resting, and keep
the filled quantity right (simplification backlog items 1 and 2,
ADR-0037).

Whole runs through the real code; see _tradeworld.py. Each scenario
failed on main at d42fa3b except where a test says it is a pin.

Run from the repo root: python3 execution/tests/test_e2e_partials.py
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _tradeworld import LOST, TradeWorld, WorldCase, flat_line  # noqa: E402

EXIT = {"price": 46900.0, "timeframe": "30m"}
PLAIN = "OPEN BUY LIMIT 0.02 46950.0"
LINE = "OPEN BUY LIMIT 0.02 46906.1"     # the line at its first bar
CANCEL = "trade/cancel_orders"
CANCEL_TPSL = "tpsl/cancel_order"
MARKET = "OPEN BUY MARKET 0.02"


def plain(w, **fields):
    w.write_setup(limit_price=46950.0, **fields)


def line(w, **fields):
    w.write_setup(line_limit=flat_line(slope=-0.001, buffer_pct=0.0),
                  chart_feed="BITUNIX:BTCUSDT", anchor_check="ok",
                  **fields)


def partial_seen(w, build, **fields):
    """0.008 of a 0.02 limit fills and a run in the same bar records
    it (a line limit has not moved yet)."""
    build(w, **fields)
    w.place_cli()
    w.venue.fill(w.venue.orders[0], 0.008)
    w.advance(5)
    w.run_monitor()
    assert w.file()["filled_qty"] == 0.008, w.file()
    assert w.file()["status"] == "watching"


def target_hit(w):
    """The TP closes the filled 0.008; the remainder is not reached."""
    w.close_bar(48050.0)


def needs_agent(case, w):
    case.assertIn("NEEDS AGENT", w.errors())
    case.assertFalse(w.archived(), "archived: %s" % w.file())


class RemainderAfterTargetTests(WorldCase):
    """Item 1: the TP closes the filled part while the rest rests."""

    def closes_and_archives(self, build, opened, **fields):
        with TradeWorld() as w:
            partial_seen(w, build, **fields)
            target_hit(w)
            w.run_monitor()
            self.stands(w, 0, "closed_tp", [opened, CANCEL],
                        "**EXIT:** BTC long")
            self.assertTrue(w.archived())
            self.assertEqual(w.venue.resting(), [])
            self.assertEqual(w.file()["filled_qty"], 0.008)

    def test_plain_limit_cancels_the_remainder_then_archives(self):
        self.closes_and_archives(plain, PLAIN, exit=EXIT)

    def test_plain_limit_without_a_candle_exit(self):
        # Before: watched silently with the 0.012 still resting.
        self.closes_and_archives(plain, PLAIN)

    def test_line_limit_cancels_the_remainder_then_archives(self):
        self.closes_and_archives(line, LINE, exit=EXIT)

    def test_line_limit_without_a_candle_exit(self):
        self.closes_and_archives(line, LINE)

    def test_line_limit_after_its_remainder_moved(self):
        # The remainder is a second order by now; what filled is the
        # recorded base plus that order's fill.
        with TradeWorld() as w:
            partial_seen(w, line)
            w.close_bar(47000.0)
            w.run_monitor()
            moved = w.sent()
            self.assertEqual(moved[2].split()[3], "0.012")
            target_hit(w)
            w.run_monitor()
            self.stands(w, 0, "closed_tp", moved + [CANCEL])
            self.assertEqual(w.venue.resting(), [])

    def remainder_fills_unseen(self, build, opened, **fields):
        """The TP closes 0.008, then the 0.012 fills as a new position,
        all between two runs. The monitor must never archive it as
        if the trade were over, nor send anything more."""
        with TradeWorld() as w:
            partial_seen(w, build, **fields)
            target_hit(w)
            w.close_bar(46850.0, low=46800.0)
            self.assertEqual(w.venue.held(), 0.012)
            for _ in range(3):
                w.run_monitor()
                needs_agent(self, w)
                self.assertEqual(w.venue.held(), 0.012)
                self.assertEqual(w.sent(), [opened])
                w.close_bar(46950.0)

    def test_plain_remainder_filled_after_target_is_not_archived(self):
        self.remainder_fills_unseen(plain, PLAIN, exit=EXIT)

    def test_plain_remainder_filled_after_target_no_exit(self):
        self.remainder_fills_unseen(plain, PLAIN)

    def test_line_remainder_filled_after_target_is_not_archived(self):
        self.remainder_fills_unseen(line, LINE, exit=EXIT)

    def test_line_remainder_filled_after_target_no_exit(self):
        self.remainder_fills_unseen(line, LINE)

    def test_no_entry_order_once_part_has_closed(self):
        # History lags, so the close cannot be settled yet: the
        # remainder comes off, nothing is archived, and no run places
        # another entry until history shows the close.
        with TradeWorld() as w:
            partial_seen(w, line, exit=EXIT)
            w.venue.history_lag = 70
            target_hit(w)
            for _ in range(2):
                w.run_monitor()
                needs_agent(self, w)
                self.assertEqual(w.sent(), [LINE, CANCEL])
                self.assertEqual(w.venue.resting(), [])
                w.close_bar(47000.0)
            w.close_bar(47000.0)
            w.run_monitor()
            self.stands(w, 0, "closed_tp", [LINE, CANCEL])
            self.assertTrue(w.archived())

    def test_remainder_merged_before_the_close_archives(self):
        # More of the remainder filled into the same position before
        # the TP closed it: what filled equals what closed.
        with TradeWorld() as w:
            partial_seen(w, plain)
            w.venue.fill(w.venue.orders[0], 0.004)
            target_hit(w)
            w.run_monitor()
            self.stands(w, 0, "closed_tp", [PLAIN, CANCEL])
            self.assertEqual(w.file()["filled_qty"], 0.012)

    def test_unreadable_order_is_no_archive_and_no_entry(self):
        with TradeWorld() as w:
            partial_seen(w, plain, exit=EXIT)
            target_hit(w)
            w.venue.fault("trade/get_order_detail", LOST, times=3)
            w.run_monitor()
            needs_agent(self, w)
            self.assertEqual(w.sent(), [PLAIN])
            self.assertEqual(w.file()["status"], "watching")

    def test_cancel_that_does_not_take_is_no_archive(self):
        with TradeWorld() as w:
            partial_seen(w, plain)
            target_hit(w)
            order = w.venue.orders[0]
            w.venue.fault(CANCEL, when="after",
                          do=lambda: order.update(status="PART_FILLED"))
            w.run_monitor()
            needs_agent(self, w)
            self.assertEqual(len(w.venue.resting()), 1)

    def test_in_trade_with_our_order_still_resting_is_not_archived(self):
        # Reached when a run records a partial position as in trade
        # while its order still rests: the remainder comes off first.
        with TradeWorld() as w:
            partial_seen(w, plain)
            s = w.file()
            s["status"] = "in_trade"
            w.write_setup(**s)
            target_hit(w)
            w.run_monitor()
            self.stands(w, 0, "closed_tp", [PLAIN, CANCEL])
            self.assertEqual(w.venue.resting(), [])


class KnownPositionTests(WorldCase):
    """I7: trouble on the entry side never stops the exit check on a
    position we know is open. Pins: these passed before the fix."""

    def test_exit_still_runs_when_the_entry_order_is_unreadable(self):
        with TradeWorld() as w:
            w.write_setup(trigger_price=47100.0, exit=EXIT)
            w.close_bar(47150.0)
            w.run_monitor()
            w.venue.fault("trade/get_order_detail", LOST, times=5)
            w.close_bar(46850.0)
            w.run_monitor()
            self.stands(w, 0, "closed_exit", [
                MARKET, CANCEL_TPSL, CANCEL_TPSL,
                "CLOSE BUY MARKET 0.02"], "**EXIT:** BTC long")

    def test_partial_exit_still_runs_beside_a_resting_remainder(self):
        with TradeWorld() as w:
            partial_seen(w, plain, exit=EXIT)
            w.venue.orders[0]["price"] = "1"
            w.close_bar(46850.0)
            w.run_monitor()
            self.stands(w, 0, "closed_exit", [
                PLAIN, CANCEL, CANCEL_TPSL, CANCEL_TPSL,
                "CLOSE BUY MARKET 0.008"], "**EXIT:** BTC long")


class ShortCloseTests(WorldCase):
    """Item 1, brief workflow 3: a close that fills short."""

    def enter(self, w):
        w.write_setup(trigger_price=47100.0, exit=EXIT)
        w.close_bar(47150.0)
        w.run_monitor()

    def short_close(self, history_row):
        with TradeWorld() as w:
            self.enter(w)
            w.venue.close_fraction = 0.5
            w.venue.history_on_partial_close = history_row
            w.close_bar(46850.0)
            w.run_monitor()
            self.assertEqual(w.venue.held(), 0.01)
            self.assertEqual(w.file()["status"], "in_trade")
            needs_agent(self, w)
            # The next run sees the exit bar again and closes the rest.
            w.close_bar(46840.0)
            w.run_monitor()
            self.stands(w, 0, "closed_exit", [
                MARKET, CANCEL_TPSL, CANCEL_TPSL,
                "CLOSE BUY MARKET 0.02", "CLOSE BUY MARKET 0.01"],
                "**EXIT:** BTC long")

    def test_short_close_listed_in_history_is_not_archived(self):
        # Before: archived on the history row with 0.01 still open.
        self.short_close(history_row=True)

    def test_short_close_without_a_history_row_is_retried(self):
        # Pin: already held before the fix.
        self.short_close(history_row=False)


class FilledQuantityTests(WorldCase):
    """Item 2: a partial that later fills completely."""

    def test_completed_partial_records_full_size_and_closes_by_cli(self):
        with TradeWorld() as w:
            partial_seen(w, plain)
            w.venue.fill(w.venue.orders[0])
            w.close_bar(47000.0)
            w.run_monitor()
            self.stands(w, 0.02, "in_trade", [PLAIN], "**LIVE:** BTC long")
            self.assertEqual(w.file()["filled_qty"], 0.02)
            code, out = w.close_cli("--reason", "test")
            self.assertEqual((code, out["result"]), (0, "closed"),
                             out.get("why"))
            self.stands(w, 0, "closed_manual", [
                PLAIN, CANCEL_TPSL, CANCEL_TPSL, "CLOSE BUY MARKET 0.02"])

    def test_completed_line_partial_records_full_size(self):
        with TradeWorld() as w:
            partial_seen(w, line)
            w.venue.fill(w.venue.orders[0])
            w.advance(5)
            w.run_monitor()
            self.stands(w, 0.02, "in_trade", [LINE])
            self.assertEqual(w.file()["filled_qty"], 0.02)

    def test_one_go_fill_records_no_filled_qty(self):
        # Pin: unchanged from before.
        with TradeWorld() as w:
            plain(w)
            w.place_cli()
            w.close_bar(46940.0, low=46900.0)
            w.run_monitor()
            self.stands(w, 0.02, "in_trade", [PLAIN])
            self.assertNotIn("filled_qty", w.file())
            code, out = w.close_cli()
            self.assertEqual((code, out["result"]), (0, "closed"))


if __name__ == "__main__":
    unittest.main()
