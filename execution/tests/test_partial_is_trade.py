#!/usr/bin/env python3
"""The first partial fill becomes the whole trade (ADR-0038).

The run that first sees any of an entry filled cancels the rest,
reads the order again, and goes in trade with what filled. Whole runs
through the real code; see _tradeworld.py. Every scenario failed on
main at c7f1482 except where a test says it is a pin.

Run from the repo root: python3 execution/tests/test_partial_is_trade.py
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _tradeworld import Died, LOST, TradeWorld, WorldCase  # noqa: E402
from _partials import (  # noqa: E402
    CANCEL, CANCEL_TPSL, EXIT, LINE, MARKET, PLACE_TPSL, PLAIN, line,
    old_moved_partial, old_partial, old_partial_without_order, part_fills,
    plain)

# Two days, the 30m default, run out at 12:20 on the first day.
AGED = {"created": "2026-12-13T12:20:00+00:00"}
BOTH = ((plain, PLAIN), (line, LINE))
DETAIL = "trade/get_order_detail"
POSITIONS = "position/get_pending_positions"


class PartialCase(WorldCase):
    def in_trade(self, w, qty, sent):
        self.stands(w, qty, "in_trade", sent)
        self.assertEqual(w.report().count("**LIVE:** BTC long"), 1,
                         w.report())
        self.assertEqual(w.file()["filled_qty"], qty)
        self.assertEqual(w.file()["position_id"],
                         w.venue.positions[0]["positionId"])
        self.assertEqual(w.venue.resting(), [])

    def stopped(self, w, sent):
        """NEEDS AGENT: not archived, nothing entered."""
        self.assertIn("NEEDS AGENT", w.errors())
        self.assertFalse(w.archived(), w.file())
        self.assertEqual(w.sent(), sent)


class FirstLookTests(PartialCase):
    def each(self, check, **fields):
        for build, opened in BOTH:
            with self.subTest(entry=build.__name__), TradeWorld() as w:
                part_fills(w, build, **fields)
                check(w, opened)

    def test_same_run_in_trade_with_the_remainder_cancelled(self):
        for fields in ({"exit": EXIT}, {}):
            def check(w, opened):
                w.run_monitor()
                self.in_trade(w, 0.008, [opened, CANCEL])
                self.assertEqual(w.errors(), "")
                self.assertNotIn("filled_qty_base", w.file())
                self.assertEqual(
                    w.result["setups_changed"][0]["new_status"], "in_trade")

            self.each(check, **fields)

    def test_normal_candle_exit_closes_what_filled(self):
        def check(w, opened):
            w.run_monitor()
            w.close_bar(46850.0)
            w.run_monitor()
            self.stands(w, 0, "closed_exit", [
                opened, CANCEL, CANCEL_TPSL, CANCEL_TPSL,
                "CLOSE BUY MARKET 0.008"], "**EXIT:** BTC long")
            self.assertTrue(w.archived())

        self.each(check, exit=EXIT)

    def test_exit_bar_closed_since_the_fill_is_not_skipped(self):
        # The run that first sees the fill comes after a bar that
        # closed beyond the exit: the next run still exits on it.
        with TradeWorld() as w:
            part_fills(w, plain, exit=EXIT)
            w.venue.orders[0]["price"] = "1"
            w.close_bar(46850.0)
            w.run_monitor()
            self.in_trade(w, 0.008, [PLAIN, CANCEL])
            w.close_bar(46990.0)
            w.run_monitor()
            self.assertEqual(w.file()["status"], "closed_exit", w.errors())

    def test_fill_during_the_cancel_is_counted(self):
        def check(w, opened):
            order = w.venue.orders[0]
            w.venue.fault(CANCEL, do=lambda: w.venue.fill(order, 0.004))
            w.run_monitor()
            self.in_trade(w, 0.012, [opened, CANCEL])

        self.each(check, exit=EXIT)

    def test_order_that_completes_during_the_cancel(self):
        def check(w, opened):
            order = w.venue.orders[0]
            w.venue.fault(CANCEL, do=lambda: w.venue.fill(order))
            w.run_monitor()
            self.in_trade(w, 0.02, [opened, CANCEL])

        self.each(check)

    def test_line_limit_first_filled_during_its_move(self):
        # Nothing had filled when the move began; what filled under
        # its cancel is the trade and no replacement is sent.
        with TradeWorld() as w:
            line(w, exit=EXIT)
            w.place_cli()
            w.close_bar(47000.0)
            order = w.venue.orders[0]
            w.venue.fault(CANCEL, do=lambda: w.venue.fill(order, 0.005))
            w.run_monitor()
            self.in_trade(w, 0.005, [LINE, CANCEL])
            self.assertNotIn("placement_intent", w.file())

    def test_partial_first_seen_at_max_wait(self):
        def check(w, opened):
            w.advance(60)
            w.run_monitor()
            self.in_trade(w, 0.008, [opened, CANCEL])
            self.assertEqual(w.errors(), "")

        self.each(check, exit=EXIT, **AGED)

    def test_market_order_still_working_is_cut_short(self):
        with TradeWorld() as w:
            w.write_setup(trigger_price=47100.0, exit=EXIT)
            w.venue.fill_fraction = 0.4
            w.venue.fault(
                "trade/place_order", when="after",
                do=lambda: w.venue.orders[0].update(status="PART_FILLED"))
            w.close_bar(47150.0)
            w.run_monitor()
            self.in_trade(w, 0.008, [MARKET, CANCEL])

    def test_lost_market_reply_still_working_is_cut_short(self):
        with TradeWorld() as w:
            w.write_setup(trigger_price=47100.0, exit=EXIT)
            w.venue.fill_fraction = 0.4
            w.venue.fault(
                "trade/place_order", LOST, when="after",
                do=lambda: w.venue.orders[0].update(status="PART_FILLED"))
            w.close_bar(47150.0)
            w.run_monitor()
            w.close_bar(47150.0)
            w.run_monitor()
            self.in_trade(w, 0.008, [MARKET, CANCEL])

    def test_killed_around_the_cancel_the_next_run_finishes(self):
        for when in ("before", "after"):
            for build, opened in BOTH:
                with self.subTest(entry=build.__name__, killed=when), \
                        TradeWorld() as w:
                    part_fills(w, build, exit=EXIT)
                    w.venue.die_at = (2, when)  # after place.py's order
                    with self.assertRaises(Died):
                        w.run_monitor()
                    self.assertEqual(w.file()["filled_qty"], 0.008)
                    w.venue.die_at = None
                    w.close_bar(47000.0)
                    w.run_monitor()
                    self.in_trade(w, 0.008, w.sent())
                    self.assertLessEqual(w.sent().count(CANCEL), 2)
                    self.assertEqual(
                        [x for x in w.sent() if x.startswith("OPEN")],
                        [opened])

    def test_dry_run_changes_nothing(self):
        def check(w, opened):
            before = w.file()
            w.run_monitor(dry_run=True)
            self.assertEqual(w.sent(), [opened])
            self.assertEqual(w.file(), before)
            self.assertIn("cancel order", str(w.result["dry_run_actions"]))

        self.each(check, exit=EXIT)


class UnconfirmedTests(PartialCase):
    """What filled cannot be confirmed: NEEDS AGENT, no archive, no new
    entry; the next clear run settles it."""

    def stops_then_settles(self, arm, sent, settled):
        for build, opened in BOTH:
            with self.subTest(entry=build.__name__), TradeWorld() as w:
                part_fills(w, build, exit=EXIT)
                arm(w)
                w.run_monitor()
                self.stopped(w, [opened] + sent)
                self.assertEqual(w.file()["status"], "watching")
                # What had filled is on file before the cancel goes.
                self.assertEqual(w.file()["filled_qty"], 0.008)
                w.venue.faults.clear()
                w.close_bar(47000.0)
                w.run_monitor()
                self.in_trade(w, 0.008, [opened] + settled)

    def test_cancel_that_does_not_take(self):
        self.stops_then_settles(
            lambda w: w.venue.fault(
                CANCEL, when="after",
                do=lambda: w.venue.orders[0].update(status="PART_FILLED")),
            [CANCEL], [CANCEL, CANCEL])

    def test_order_unreadable_after_the_cancel(self):
        self.stops_then_settles(
            lambda w: w.venue.fault(CANCEL, when="after", do=lambda: (
                w.venue.fault(DETAIL, LOST, times=6))),
            [CANCEL], [CANCEL])

    def test_unknown_status_after_the_cancel(self):
        def arm(w):
            order = w.venue.orders[0]
            w.venue.fault(CANCEL, when="after",
                          do=lambda: order.update(status="MYSTERY"))
            clear.append(order)
        clear = []
        for build, opened in BOTH:
            with self.subTest(entry=build.__name__), TradeWorld() as w:
                part_fills(w, build, exit=EXIT)
                arm(w)
                for _ in range(2):
                    w.run_monitor()
                    self.stopped(w, [opened, CANCEL])
                    w.close_bar(47000.0)
                clear[-1]["status"] = "CANCELED"
                w.run_monitor()
                self.in_trade(w, 0.008, [opened, CANCEL])

    def test_positions_unreadable_after_the_cancel(self):
        self.stops_then_settles(
            lambda w: w.venue.fault(CANCEL, when="after", do=lambda: (
                w.venue.fault(POSITIONS, LOST, times=6))),
            [CANCEL], [CANCEL])

    def test_fill_the_cancelled_order_no_longer_reports(self):
        for build, opened in BOTH:
            with self.subTest(entry=build.__name__), TradeWorld() as w:
                part_fills(w, build)
                order = w.venue.orders[0]
                w.venue.fault(CANCEL, when="after",
                              do=lambda: order.pop("tradeQty"))
                w.run_monitor()
                self.stopped(w, [opened, CANCEL])
                # Its position is known and open: the next run guards
                # it as a trade, flagged, and sends no new entry.
                w.close_bar(47000.0)
                w.run_monitor()
                self.stopped(w, [opened, CANCEL])
                self.assertEqual(w.file()["status"], "in_trade")
                self.assertEqual(w.file()["filled_qty"], 0.008)

    def test_position_that_does_not_match_the_fill(self):
        # Someone else's long merged in before any run looked.
        for build, opened in BOTH:
            with self.subTest(entry=build.__name__), TradeWorld() as w:
                part_fills(w, build)
                w.venue.open_position("BUY", 0.005)
                for _ in range(2):
                    w.run_monitor()
                    self.stopped(w, [opened, CANCEL])
                    self.assertEqual(w.file()["status"], "watching")
                    w.close_bar(47000.0)


class OpenedAndClosedTests(PartialCase):
    """Part filled and its TP closed it between two runs."""

    def test_remainder_off_then_archived(self):
        for build, opened in BOTH:
            for fields in ({"exit": EXIT}, {}):
                with self.subTest(entry=build.__name__, **fields), \
                        TradeWorld() as w:
                    part_fills(w, build, **fields)
                    w.close_bar(48050.0)
                    w.run_monitor()
                    self.stands(w, 0, "closed_tp", [opened, CANCEL],
                                "**EXIT:** BTC long")
                    self.assertTrue(w.archived())
                    self.assertEqual(w.venue.resting(), [])
                    self.assertEqual(w.file()["filled_qty"], 0.008)
                    self.assertEqual(w.errors(), "")

    def test_filled_in_two_parts_before_the_close(self):
        with TradeWorld() as w:
            part_fills(w, plain)
            w.advance(10)
            w.venue.fill(w.venue.orders[0], 0.004)
            w.close_bar(48050.0)
            w.run_monitor()
            self.stands(w, 0, "closed_tp", [PLAIN, CANCEL])
            self.assertEqual(w.file()["filled_qty"], 0.012)

    def test_late_history_waits_and_never_enters_again(self):
        for build, opened in BOTH:
            with self.subTest(entry=build.__name__), TradeWorld() as w:
                part_fills(w, build, exit=EXIT)
                w.venue.history_lag = 70
                w.close_bar(48050.0)
                for _ in range(2):
                    w.run_monitor()
                    self.stopped(w, [opened, CANCEL])
                    self.assertEqual(w.venue.resting(), [])
                    w.close_bar(47000.0)
                w.close_bar(47000.0)
                w.run_monitor()
                self.stands(w, 0, "closed_tp", [opened, CANCEL])
                self.assertTrue(w.archived())

    def test_remainder_refilled_under_the_cancel_is_not_archived(self):
        # The TP closed 0.008; 0.012 opens as a new position while the
        # cancel is in flight. Filled is not closed: never archived.
        for build, opened in BOTH:
            with self.subTest(entry=build.__name__), TradeWorld() as w:
                part_fills(w, build)
                w.close_bar(48050.0)
                order = w.venue.orders[0]
                w.venue.fault(CANCEL, do=lambda: w.venue.fill(order))
                for _ in range(2):
                    w.run_monitor()
                    self.stopped(w, [opened, CANCEL])
                    w.close_bar(47000.0)


class SizeTests(PartialCase):
    """TP/SL, the close command, and P&L follow what filled."""

    def test_tpsl_sized_to_the_order_is_cut_to_the_trade(self):
        for build, opened in BOTH:
            with self.subTest(entry=build.__name__), TradeWorld() as w:
                w.venue.tpsl_covers_order = True
                part_fills(w, build)
                w.run_monitor()
                self.in_trade(w, 0.008, [opened, CANCEL, CANCEL_TPSL,
                                         CANCEL_TPSL, PLACE_TPSL])
                self.assertEqual(
                    sorted(r.get("tpQty") or r.get("slQty")
                           for r in w.venue.tpsl), ["0.008", "0.008"])

    def test_missing_leg_is_flagged_and_the_trade_goes_on(self):
        with TradeWorld() as w:
            part_fills(w, plain, exit=EXIT)
            w.venue.tpsl[:] = [r for r in w.venue.tpsl if "tpPrice" in r]
            w.run_monitor()
            self.in_trade(w, 0.008, [PLAIN, CANCEL])
            self.assertIn("NEEDS AGENT", w.errors())
            self.assertIn("stop", w.errors())

    def test_edited_target_reaches_a_partial_filled_since(self):
        with TradeWorld() as w:
            plain(w)
            w.place_cli()
            code, out = w.edit_cli("--set", "target=48500")
            self.assertEqual(code, 0, out)
            w.venue.fill(w.venue.orders[0], 0.008)
            w.advance(5)
            w.run_monitor()
            self.in_trade(w, 0.008, [PLAIN, CANCEL, CANCEL_TPSL,
                                     CANCEL_TPSL, PLACE_TPSL])
            self.assertNotIn("pending_op", w.file())
            self.assertIn(("48500.0", "0.008"), [
                (r.get("tpPrice"), r.get("tpQty")) for r in w.venue.tpsl])

    def test_close_cli_closes_a_trade_smaller_than_the_setup(self):
        for build, opened in BOTH:
            with self.subTest(entry=build.__name__), TradeWorld() as w:
                part_fills(w, build)
                w.run_monitor()
                code, out = w.close_cli("--reason", "test")
                self.assertEqual((code, out["result"]), (0, "closed"), out)
                self.assertEqual(out["qty"], 0.008)
                self.stands(w, 0, "closed_manual", [
                    opened, CANCEL, CANCEL_TPSL, CANCEL_TPSL,
                    "CLOSE BUY MARKET 0.008"])

    def refused(self, w, sent):
        code, out = w.close_cli()
        self.assertEqual((code, out["result"]), (1, "refused"), out)
        self.assertEqual(w.sent(), sent)
        self.assertGreater(w.venue.held(), 0)
        return out["reason"]

    def test_close_cli_refuses_while_the_entry_still_rests(self):
        # Refused before too, for any partial at all.
        with TradeWorld() as w:
            old_partial(w, plain)
            w.patch_file(status="in_trade")
            self.assertIn("entry order", self.refused(w, [PLAIN]))

    def test_close_cli_refuses_a_quantity_that_does_not_match(self):
        # Pins: more than the setup, or not what the entry filled.
        for qty, held in ((0.03, 0.022), (0.013, 0.005)):
            with self.subTest(qty=qty), TradeWorld() as w:
                part_fills(w, plain)
                w.run_monitor()
                sent = w.sent()
                w.venue.open_position("BUY", held)
                self.refused(w, sent)          # venue holds more
                w.patch_file(filled_qty=qty)
                self.refused(w, sent)          # the file agrees with it


class OldFileTests(PartialCase):
    """Files the previous code left `watching` with a partial. The
    ones whose position is already gone are in test_e2e_partials.py."""

    def test_resting_remainder(self):
        for build, opened in BOTH:
            for fields in ({"exit": EXIT}, {}):
                with self.subTest(entry=build.__name__, **fields), \
                        TradeWorld() as w:
                    old_partial(w, build, **fields)
                    w.close_bar(47000.0)
                    w.run_monitor()
                    self.in_trade(w, 0.008, [opened, CANCEL])
                    self.assertEqual(w.errors(), "")

    def test_moved_remainder(self):
        with TradeWorld() as w:
            old_moved_partial(w, exit=EXIT)
            w.venue.fill(w.venue.orders[1], 0.002)
            w.close_bar(47000.0)
            w.run_monitor()
            self.in_trade(w, 0.01, [LINE, CANCEL])

    def test_no_order_left(self):
        for build, opened in BOTH:
            for held in ("recorded", "unrecorded"):
                with self.subTest(entry=build.__name__, position=held), \
                        TradeWorld() as w:
                    old_partial_without_order(w, build, exit=EXIT)
                    if held == "unrecorded":
                        w.patch_file(position_id=None)
                    w.close_bar(47000.0)
                    w.run_monitor()
                    self.in_trade(w, 0.008, [opened])

    def test_past_max_wait(self):
        for state in (old_partial, old_partial_without_order):
            with self.subTest(state=state.__name__), TradeWorld() as w:
                state(w, plain, exit=EXIT, **AGED)
                w.close_bar(47000.0)
                w.close_bar(47000.0)
                w.run_monitor()
                self.assertEqual(w.file()["status"], "in_trade")
                self.assertEqual(w.errors(), "")

    def test_exit_bar_is_acted_on_in_the_same_run(self):
        # Pin: the old partial exit closed here too.
        with TradeWorld() as w:
            old_partial(w, plain, exit=EXIT)
            w.venue.orders[0]["price"] = "1"
            w.close_bar(46850.0)
            w.run_monitor()
            self.stands(w, 0, "closed_exit", [
                PLAIN, CANCEL, CANCEL_TPSL, CANCEL_TPSL,
                "CLOSE BUY MARKET 0.008"], "**EXIT:** BTC long")

    def test_dry_run_sends_and_writes_nothing(self):
        # Pin: with an exit bar due, only the would-do actions show.
        with TradeWorld() as w:
            old_partial(w, plain, exit=EXIT)
            w.venue.orders[0]["price"] = "1"
            w.close_bar(46850.0)
            before = w.file()
            w.run_monitor(dry_run=True)
            self.assertEqual(w.sent(), [PLAIN])
            self.assertEqual(w.file(), before)
            would = str(w.result["dry_run_actions"])
            self.assertIn("cancel order", would)
            self.assertIn("closed_exit", would)

    def test_reduced_by_hand_is_flagged_but_still_exits(self):
        with TradeWorld() as w:
            old_partial(w, plain, exit=EXIT)
            w.venue.reduce_position(w.file()["position_id"], 0.003)
            w.venue.orders[0]["price"] = "1"
            w.close_bar(46850.0)
            w.run_monitor()
            self.assertIn("NEEDS AGENT", w.errors())
            self.assertEqual(w.venue.held(), 0)
            self.assertIn("CLOSE BUY MARKET 0.005", w.sent())

    def test_fill_unreadable_still_exits_but_is_not_archived(self):
        with TradeWorld() as w:
            old_partial(w, plain, exit=EXIT)
            order = w.venue.orders[0]
            order["price"] = "1"
            w.venue.fault(CANCEL, when="after",
                          do=lambda: order.pop("tradeQty"))
            w.close_bar(46850.0)
            w.run_monitor()
            self.assertEqual(w.venue.held(), 0)
            self.assertIn("NEEDS AGENT", w.errors())
            self.assertFalse(w.archived())

    def test_unsettled_entry_never_stops_the_exit(self):
        # The entry order cannot be read, or its cancel does not take:
        # NEEDS AGENT and not in trade yet, but the open position's
        # exit bar still closes it. Archived once the entry is clear.
        def unreadable(w):
            w.venue.fault(DETAIL, LOST, times=9)

        def sticks(w):
            order = w.venue.orders[0]
            w.venue.fault(CANCEL, when="after", times=9,
                          do=lambda: order.update(status="PART_FILLED"))

        for trouble in (unreadable, sticks):
            with self.subTest(trouble=trouble.__name__), \
                    TradeWorld() as w:
                old_partial(w, plain, exit=EXIT)
                w.venue.orders[0]["price"] = "1"
                trouble(w)
                w.close_bar(47000.0)
                w.run_monitor()
                self.assertEqual(w.file()["status"], "watching")
                self.assertIn("NEEDS AGENT", w.errors())
                self.assertEqual(w.venue.held(), 0.008)
                self.assertIn("**LIVE:** BTC long", w.report())
                w.close_bar(46850.0)
                w.run_monitor()
                self.assertEqual(w.venue.held(), 0)
                self.assertIn("NEEDS AGENT", w.errors())
                self.assertFalse(w.archived())
                w.venue.faults.clear()
                w.close_bar(46850.0)
                w.run_monitor()
                self.assertEqual(w.file()["status"], "closed_exit",
                                 w.errors())
                self.assertTrue(w.archived())
                self.assertEqual(w.venue.resting(), [])
                self.assertEqual(w.sent().count("CLOSE BUY MARKET 0.008"),
                                 1)

    def test_unresolved_move_intent_never_stops_the_exit(self):
        # Whether the move's order exists cannot be read: the exit bar
        # still closes the position, but a rest may still be live, so
        # it is archived only once that is known and cancelled.
        with TradeWorld() as w:
            old_moved_partial(w, exit=EXIT)
            order = w.venue.orders[1]
            order["price"] = "1"
            w.patch_file(order_id=None, placement_intent={
                "kind": "move_limit", "client_id": "btc-x-2",
                "price": 46859.2, "qty": 0.012})
            for path in (DETAIL, "trade/get_pending_orders",
                         "trade/get_history_orders"):
                w.venue.fault(path, LOST, times=9)
            w.close_bar(46850.0)
            w.run_monitor()
            self.assertEqual(w.venue.held(), 0)
            self.assertIn("NEEDS AGENT", w.errors())
            self.assertFalse(w.archived())
            w.venue.faults.clear()
            order["price"] = "46859.2"
            w.run_monitor()
            self.assertEqual(w.file()["status"], "closed_exit", w.errors())
            self.assertEqual(w.venue.resting(), [])

    def test_pending_edit_moves_tpsl_not_the_remainder(self):
        with TradeWorld() as w:
            old_partial(w, plain)
            code, out = w.edit_cli("--set", "target=48500")
            self.assertEqual(code, 0, out)
            w.close_bar(47000.0)
            w.run_monitor()
            self.in_trade(w, 0.008, [PLAIN, CANCEL, CANCEL_TPSL,
                                     CANCEL_TPSL, PLACE_TPSL])
            self.assertNotIn("pending_op", w.file())

    def test_pending_limit_move_is_dropped(self):
        for state, sent in ((old_partial, [PLAIN, CANCEL]),
                            (old_partial_without_order, [PLAIN])):
            with self.subTest(state=state.__name__), TradeWorld() as w:
                state(w, plain)
                w.patch_file(limit_price=46900.0, pending_op={
                    "kind": "move_limit", "from": 46950.0, "to": 46900.0})
                w.close_bar(47000.0)
                w.run_monitor()
                self.in_trade(w, 0.008, sent)
                self.assertNotIn("pending_op", w.file())

    def test_move_that_died_before_recording_its_replacement(self):
        # The 0.012 rests under an order only the intent knows.
        with TradeWorld() as w:
            old_moved_partial(w, exit=EXIT)
            w.patch_file(order_id=None, placement_intent={
                "kind": "move_limit", "client_id": "btc-x-2",
                "price": 46859.2, "qty": 0.012})
            w.run_monitor()
            self.in_trade(w, 0.008, [LINE, CANCEL])
            self.assertNotIn("placement_intent", w.file())


if __name__ == "__main__":
    unittest.main()
