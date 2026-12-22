#!/usr/bin/env python3
"""Order and partial-fill safety (ADR-0032, Dec 22, 2026).

Four paths could lose or mishandle a live order or position:
  1. a lost entry response was only looked for when the trigger
     fired again, so no_trigger forgot it and past_target or
     expiry could archive over a live position;
  2. order statuses were read differently in different places;
  3. a partial fill with no resting remainder read as a full entry
     (line limit), never re-placed (plain limit), or expired;
  4. a partial exit closed the quantity read before its remainder
     was cancelled.

Run from the repo root: python3 execution/tests/test_order_safety.py
"""
import contextlib
import datetime as dt
import io
import json
import os
import sys
import tempfile
import unittest
import unittest.mock as mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _harness import FakeBroker, bitunix_broker, load_monitor  # noqa: E402

monitor = load_monitor()
import broker as broker_mod  # noqa: E402
import entry  # noqa: E402
import placement  # noqa: E402
import position as position_mgr  # noqa: E402
import test_entry_refactor as ter  # noqa: E402
import test_placement as tp  # noqa: E402
from setup import SetupError  # noqa: E402

NOW = tp.NOW
CID = "intent-1"
EXPIRED = "2026-12-01T10:00:00-08:00"


def ms(when):
    return str(int(when.timestamp() * 1000))


def intent(kind, price=None, qty=0.02):
    return {"kind": kind, "client_id": CID, "price": price, "qty": qty}


def row(status, traded="0", qty="0.02", **over):
    r = {"orderId": "ord-1", "clientId": CID, "symbol": "BTCUSDT",
         "side": "BUY", "qty": qty, "tradeQty": traded, "status": status}
    r.update(over)
    return r


def pos(qty="0.02", pid="pos-1", avg=47010.0):
    return {"positionId": pid, "avgOpenPrice": avg, "qty": str(qty),
            "side": "BUY", "leverage": 5, "marginMode": "CROSS"}


def broker_with(order=None, positions=(), **kw):
    """A FakeBroker whose clientId lookup and order detail agree."""
    fb = FakeBroker(positions=list(positions), **kw)
    if order is not None:
        fb.client_orders[CID] = order
        fb.order_details.setdefault(order["orderId"], order)
    return fb


def process(s, fb, out=None, blind=False):
    ctx = tp.ctx_with(fb, setup=s, checker_mock={
        s["id"]: out or ter.checker_out("no_trigger", 47100.0,
                                        line_limit_price=47000.0)})
    path = ctx.setup_paths[s["id"]]
    return monitor.process_setup(ctx, s, path, blind=blind), ctx


class UnresolvedIntentGateTests(unittest.TestCase):
    """The intent resolves before expiry, repair, and entry."""

    def market(self, **over):
        s = ter.line_setup(placement_intent=intent("market"),
                           placement_seq=1)
        s.update(over)
        return s

    def test_lost_market_fill_found_without_a_new_trigger(self):
        for cstatus in ("no_trigger", "past_target"):
            for status in ("watching", "trigger_retry"):
                with self.subTest(checker=cstatus, status=status):
                    s = self.market(status=status)
                    fb = broker_with(row("FILLED", "0.02"), [pos()])
                    new, ctx = process(
                        s, fb, ter.checker_out(cstatus, 47100.0))
                    self.assertEqual(new, "in_trade")
                    self.assertEqual(s["order_id"], "ord-1")
                    self.assertEqual(s["position_id"], "pos-1")
                    self.assertEqual(s["entry_price"], 47010.0)
                    self.assertNotIn("placement_intent", s)
                    self.assertNotIn("place_market", fb.names())
                    self.assertEqual(ctx.in_trade_count["bitunix"], 1)

    def test_fill_keeps_the_fill_time_exit_marker(self):
        s = self.market(exit={"price": 46000, "timeframe": "30m"})
        filled_at = NOW - dt.timedelta(hours=3)
        fb = broker_with(row("FILLED", "0.02", ctime=ms(filled_at),
                             mtime=ms(filled_at)), [pos()])
        new, _ctx = process(s, fb)
        self.assertEqual(new, "in_trade")
        stamp = dt.datetime.fromisoformat(
            s["watermarks"]["30m"].replace("Z", "+00:00"))
        self.assertLessEqual(stamp + dt.timedelta(minutes=30), filled_at)
        self.assertGreater(stamp + dt.timedelta(minutes=60), filled_at)

    def test_unclear_reply_stops_and_never_archives(self):
        cases = {
            "no_trigger": ({}, False),
            "past_target": ({}, False),
            "expired": ({"created": EXPIRED}, False),
            "blind": ({}, True),
        }
        for name, (over, blind) in cases.items():
            with self.subTest(case=name):
                s = self.market(**over)
                fb = broker_with()

                def unclear(symbol, client_id):
                    raise RuntimeError("weird venue reply")

                fb.order_by_client_id = unclear
                out = ter.checker_out(
                    "past_target" if name == "past_target"
                    else "no_trigger", 47100.0)
                with self.assertRaisesRegex(SetupError, "NEEDS AGENT"):
                    process(s, fb, out, blind=blind)
                self.assertIn("placement_intent", s)

    def test_unclear_reply_leaves_the_file_active(self):
        s = self.market()
        with tempfile.TemporaryDirectory() as tmp:
            setups = os.path.join(tmp, "bitunix", "setups")
            os.makedirs(setups)
            path = os.path.join(setups, s["id"] + ".json")
            with open(path, "w") as f:
                json.dump(s, f)
            fb = broker_with()

            def unclear(symbol, client_id):
                raise RuntimeError("weird venue reply")

            fb.order_by_client_id = unclear
            vs = monitor.health.VenueStatus("Bitunix")
            with mock.patch.object(monitor, "_BROKER_MOCK",
                                   {"bitunix": fb}), \
                    mock.patch.object(
                        monitor.health, "check_connectivity",
                        return_value={"bitunix": vs}), \
                    contextlib.redirect_stdout(io.StringIO()):
                handoff = monitor.run(
                    NOW, setup_dir=tmp,
                    out_dir=os.path.join(tmp, "out"),
                    checker_mock={s["id"]: ter.checker_out(
                        "past_target", 50100.0)})
            self.assertTrue(os.path.exists(path))
            with open(path) as f:
                on_disk = json.load(f)
            self.assertEqual(on_disk["placement_intent"]["client_id"], CID)
            self.assertEqual(on_disk["status"], "watching")
            self.assertIn("NEEDS AGENT", json.dumps(handoff["errors"]))

    def test_market_order_not_filled_stops(self):
        for status, traded in (("NEW_", "0"), ("PART_FILLED", "0.01"),
                               ("MYSTERY", "0"), ("CANCELED", None)):
            with self.subTest(status=status):
                s = self.market()
                fb = broker_with(row(status, traded))
                with self.assertRaisesRegex(SetupError, "NEEDS AGENT"):
                    process(s, fb)
                self.assertIn("placement_intent", s)
                self.assertNotIn("order_id", s)

    def test_market_order_gone_unfilled_clears(self):
        for status in ("CANCELED", "REJECTED"):
            with self.subTest(status=status):
                s = self.market()
                new, _ctx = process(s, broker_with(row(status, "0")))
                self.assertEqual(new, "watching")
                self.assertNotIn("placement_intent", s)
                self.assertNotIn("order_id", s)

    def test_market_order_gone_partly_filled_is_a_position(self):
        s = self.market()
        fb = broker_with(row("CANCELED", "0.01"), [pos("0.01")])
        new, _ctx = process(s, fb)
        self.assertEqual(new, "in_trade")
        self.assertEqual(s["filled_qty"], 0.01)
        self.assertEqual(s["position_id"], "pos-1")
        # The same fill with no attributable position stops instead.
        s = self.market()
        with self.assertRaisesRegex(SetupError, "NEEDS AGENT"):
            process(s, broker_with(row("CANCELED", "0.01")))
        self.assertIn("placement_intent", s)

    def test_absent_order_clears_the_intent(self):
        s = self.market()
        new, _ctx = process(s, broker_with())
        self.assertEqual(new, "watching")
        self.assertNotIn("placement_intent", s)

    def test_blind_run_still_adopts_resting_limits(self):
        limit = ter.limit_setup(
            placement_intent=intent("limit", 47000.0))
        line = ter.ll_setup(
            placement_intent=intent("line_limit", 46900.0))
        for s, price in ((limit, "47000"), (line, "46900")):
            with self.subTest(id=s["id"]):
                fb = broker_with(row("NEW_", price=price))
                new, _ctx = process(s, fb, blind=True)
                self.assertEqual(new, "watching")
                self.assertEqual(s["order_id"], "ord-1")
                self.assertNotIn("placement_intent", s)
        self.assertEqual(line["line_limit_price"], 46900.0)

    def test_adopted_move_is_not_moved_again(self):
        s = ter.limit_setup(
            limit_price=47500.0, order_id="old-1",
            placement_intent=intent("move_limit", 47500.0),
            pending_op={"kind": "move_limit", "from": 47000.0,
                        "to": 47500.0})
        fb = broker_with(row("NEW_", price="47500"))
        fb.order_details["old-1"] = {"status": "CANCELED",
                                     "tradeQty": "0"}
        new, _ctx = process(s, fb)
        self.assertEqual(new, "watching")
        self.assertEqual(s["order_id"], "ord-1")
        self.assertNotIn("pending_op", s)
        self.assertNotIn("cancel_order", fb.names())
        self.assertNotIn("place_limit", fb.names())

    def test_adopted_line_replacement_keeps_its_price(self):
        # Without the stored price the next run sees a "moved" line
        # and cancels and re-places the order it just adopted.
        s = ter.ll_setup(
            placement_intent=intent("move_limit", 47000.0),
            pending_op={"kind": "replace_entry",
                        "from": {"target": 49000, "stop": "none"},
                        "to": {"target": 50000, "stop": "none"}})
        fb = broker_with(row("NEW_", price="47000"))
        for _run in range(2):
            new, _ctx = process(s, fb)
            self.assertEqual(new, "watching")
        self.assertEqual(s["line_limit_price"], 47000.0)
        self.assertNotIn("cancel_order", fb.names())
        self.assertNotIn("place_limit", fb.names())


class OrderStateTests(unittest.TestCase):
    """One classifier: REJECTED is gone, unknown stops loudly."""

    def test_classifier(self):
        cases = {
            ("bitunix", "NEW_"): "resting",
            ("bitunix", "PART_FILLED"): "partial",
            ("bitunix", "FILLED"): "filled",
            ("bitunix", "CANCELED"): "gone",
            ("bitunix", "CANCELLED"): "gone",
            ("bitunix", "REJECTED"): "gone",
            ("bitunix", "MYSTERY"): "unknown",
            ("bitunix", None): "unknown",
            ("ibkr", "Submitted"): "resting",
            ("ibkr", "PreSubmitted"): "resting",
            ("ibkr", "PartiallyFilled"): "partial",
            ("ibkr", "Filled"): "filled",
            ("ibkr", "Cancelled"): "gone",
            ("ibkr", "Rejected"): "gone",
            ("ibkr", "Inactive"): "unknown",
        }
        for (venue, status), want in cases.items():
            with self.subTest(venue=venue, status=status):
                self.assertEqual(broker_mod.order_state(
                    {"status": status}, venue), want)
        self.assertEqual(broker_mod.order_state(None, "bitunix"),
                         "unknown")

    def limit(self, detail, **over):
        s = ter.limit_setup(order_id="o-1", **over)
        fb = FakeBroker(order_details={"o-1": detail})
        return s, fb, tp.ctx_with(fb, setup=s)

    def test_rejected_order_is_not_resting(self):
        s, _fb, ctx = self.limit({"status": "REJECTED", "tradeQty": "0"})
        self.assertEqual(placement.check_order_fill(
            ctx, s, "o-1", "limit", {}), "trigger_failed")
        self.assertEqual(
            ctx.skipped[0]["reason"],
            "Limit order rejected on the exchange; no auto-retry")

    def test_rejected_order_expires_without_a_cancel(self):
        s, fb, ctx = self.limit({"status": "REJECTED", "tradeQty": "0"},
                                created=EXPIRED)
        self.assertEqual(position_mgr.expire(ctx, s), "expired")
        self.assertNotIn("cancel_order", fb.names())

    def test_rejected_after_a_partial_fill_is_in_trade(self):
        s, fb, ctx = self.limit(
            {"status": "REJECTED", "tradeQty": "0.01"}, created=EXPIRED)
        fb.positions_list = [pos("0.01")]
        self.assertEqual(position_mgr.expire(ctx, s), "in_trade")

    def test_unknown_status_stops_every_reader(self):
        readers = {
            "fill check": lambda c, s: placement.check_order_fill(
                c, s, "o-1", "limit", {}),
            "idempotency": placement.check_idempotency,
            "old order": lambda c, s: placement.old_order_state(
                c, s, "o-1"),
            "expiry": position_mgr.expire,
        }
        for name, read in readers.items():
            with self.subTest(reader=name):
                s, fb, ctx = self.limit({"status": "MYSTERY"})
                with self.assertRaisesRegex(SetupError, "NEEDS AGENT"):
                    read(ctx, s)
                self.assertNotIn("cancel_order", fb.names())

    def test_cancel_verification_uses_the_classifier(self):
        for status, ok in (("REJECTED", True), ("CANCELLED", True),
                           ("NEW_", False), ("MYSTERY", False)):
            with self.subTest(status=status):
                def signer(method, path, params=None, data=None,
                           timeout=30, status=status):
                    return {"code": 0, "data": {"status": status}}
                s = ter.limit_setup()
                ctx = tp.ctx_with(setup=s)
                brk = bitunix_broker(signer)
                if ok:
                    self.assertTrue(brk.cancel_order(ctx, s, "o", "t"))
                else:
                    with self.assertRaises(RuntimeError):
                        brk.cancel_order(ctx, s, "o", "t")


class PartialWithoutOrderTests(unittest.TestCase):
    """The cancel worked and the re-place was rejected: a partial is
    held, no order rests, and the setup has its position_id."""

    def setups(self, **over):
        held = dict(filled_qty=0.008, filled_qty_base=0.008,
                    position_id="pos-1", entry_price=47010.0)
        held.update(over)
        return [ter.limit_setup(**held), ter.ll_setup(**held)]

    def test_remainder_is_placed(self):
        for s in self.setups():
            with self.subTest(id=s["id"]):
                fb = FakeBroker(positions=[pos("0.008")],
                                place_result="o-2")
                new, _ctx = process(s, fb)
                self.assertEqual(new, "watching")
                placed = [c for c in fb.calls if c[0] == "place_limit"]
                self.assertEqual(len(placed), 1)
                self.assertAlmostEqual(placed[0][3], 0.012)
                self.assertEqual(s["order_id"], "o-2")

    def test_position_must_reconcile_before_placing(self):
        for positions in ([], [pos("0.02")], [pos("0.008", pid="other")]):
            for s in self.setups():
                with self.subTest(id=s["id"], positions=positions):
                    fb = FakeBroker(positions=positions)
                    with self.assertRaisesRegex(SetupError,
                                                "NEEDS AGENT"):
                        process(s, fb)
                    self.assertNotIn("place_limit", fb.names())

    def test_unrecorded_position_is_attributed_first(self):
        for s in self.setups(position_id=None):
            with self.subTest(id=s["id"]):
                fb = FakeBroker(positions=[pos("0.008")],
                                place_result="o-2")
                process(s, fb)
                self.assertEqual(s["position_id"], "pos-1")
                self.assertIn("place_limit", fb.names())

    def test_max_wait_never_archives_a_partial(self):
        for s in self.setups(created=EXPIRED):
            with self.subTest(id=s["id"]):
                fb = FakeBroker(positions=[pos("0.008")])
                new, ctx = process(s, fb)
                self.assertEqual(new, "watching")
                self.assertEqual(ctx.skipped, [])
                self.assertIn("NEEDS AGENT", ctx.errors[0]["detail"])
                self.assertNotIn("place_limit", fb.names())

    def test_no_entry_outcome_never_archives_a_recorded_fill(self):
        # The backstop, whatever path produced the outcome, and even
        # when the recorded fill equals or exceeds the size.
        for outcome in ("expired", "trigger_failed",
                        "closed_past_target"):
            for filled in (0.008, 0.02):
                with self.subTest(outcome=outcome, filled=filled):
                    s = ter.limit_setup(filled_qty=filled)
                    with mock.patch.object(monitor, "_process_setup",
                                           return_value=outcome), \
                            self.assertRaisesRegex(SetupError,
                                                   "NEEDS AGENT"):
                        process(s, FakeBroker())

    def test_exit_still_runs_on_a_partial_past_max_wait(self):
        s = self.setups(created=EXPIRED)[0]
        out = ter.checker_out("no_trigger", 45900.0)
        out.update(exit_hit=True, exit_close=45900.0)
        fb = FakeBroker(positions=[pos("0.008")],
                        close_fill=(45900.0, -1.0))
        new, _ctx = process(s, fb, out)
        self.assertEqual(new, "closed_exit")
        self.assertIn(("close_market", "pos-1", "0.008"), fb.calls)

    def test_partial_past_max_wait_follows_the_exit_feed(self):
        # ADR-0032 with ADR-0033: only stale EXIT bars stop the exit;
        # a stale trigger feed does not.
        for trigger_stale, exit_stale, want in (
                (True, False, "closed_exit"), (False, True, "watching")):
            with self.subTest(trigger=trigger_stale, exit=exit_stale):
                s = self.setups(created=EXPIRED,
                                exit={"price": 46000,
                                      "timeframe": "30m"})[1]
                fb = FakeBroker(positions=[pos("0.008")],
                                close_fill=(45900.0, -1.0))
                out = ter.checker_out("no_trigger", 45900.0)
                out.update(exit_hit=True, exit_close=45900.0)
                ctx = tp.ctx_with(fb, setup=s,
                                  checker_mock={s["id"]: out})
                new = monitor.process_setup(
                    ctx, s, ctx.setup_paths[s["id"]],
                    blind=trigger_stale, exit_blind=exit_stale)
                self.assertEqual(new, want)
                self.assertEqual("close_market" in fb.names(),
                                 want == "closed_exit")

    def test_target_guard_never_archives_a_partial(self):
        limit, line = self.setups(target=46500.0)
        for s in (limit, line):
            with self.subTest(id=s["id"]):
                fb = FakeBroker(positions=[pos("0.008")])
                with self.assertRaisesRegex(SetupError, "NEEDS AGENT"):
                    process(s, fb)
                self.assertNotIn("place_limit", fb.names())

    def test_fill_during_the_expiry_cancel_is_in_trade(self):
        s = ter.limit_setup(order_id="o-1", created=EXPIRED)
        fb = FakeBroker(positions=[pos("0.01")], order_details={
            "o-1": {"status": "NEW_", "tradeQty": "0"}})

        def cancel(ctx, setup, oid, reason):
            fb.calls.append(("cancel_order", oid, reason))
            fb.order_details[oid] = {"status": "CANCELED",
                                     "tradeQty": "0.01"}

        fb.cancel_order = cancel
        new, _ctx = process(s, fb)
        self.assertEqual(new, "in_trade")
        self.assertEqual(s["filled_qty"], 0.01)

    def test_fill_during_the_past_target_cancel_is_in_trade(self):
        s = ter.ll_setup(order_id="o-1", line_limit_price=47000.0)
        fb = FakeBroker(positions=[pos("0.01")], order_details={
            "o-1": {"status": "NEW_", "qty": "0.02", "tradeQty": "0"}})

        def cancel(ctx, setup, oid, reason):
            fb.order_details[oid] = {"status": "CANCELED",
                                     "tradeQty": "0.01"}

        fb.cancel_order = cancel
        ctx = tp.ctx_with(fb, setup=s)
        res = placement.move_limit(ctx, s, 50100.0, checker_out={})
        self.assertEqual(res.status, "in_trade")
        self.assertEqual(ctx.skipped, [])


class PartialExitTests(unittest.TestCase):
    """Cancel the remainder, re-read the position, close that."""

    def scenario(self, after_cancel, detail=None, cancel_error=None,
                 first="PART_FILLED"):
        s = ter.limit_setup(order_id="o-1", filled_qty=0.008,
                            position_id="pos-1", entry_price=47010.0)
        fb = FakeBroker(
            positions=[pos("0.008")], close_fill=(45900.0, -1.0),
            order_details={"o-1": {"status": first, "qty": "0.02",
                                   "tradeQty": "0.008"}})

        def cancel(ctx, setup, oid, reason):
            fb.calls.append(("cancel_order", oid, reason))
            fb.positions_list = after_cancel
            fb.order_details[oid] = detail or {
                "status": "CANCELED", "tradeQty": "0.012"}
            if cancel_error:
                raise RuntimeError(cancel_error)

        fb.cancel_order = cancel
        out = ter.checker_out("no_trigger", 45900.0)
        out.update(exit_hit=True, exit_close=45900.0)
        ctx = tp.ctx_with(fb, setup=s, checker_mock={s["id"]: out})
        return s, fb, ctx

    def closed(self, fb):
        return [c for c in fb.calls if c[0] == "close_market"]

    def test_closes_the_quantity_read_after_the_cancel(self):
        s, fb, ctx = self.scenario([pos("0.012")])
        self.assertEqual(position_mgr.manage_partial(ctx, s),
                         "closed_exit")
        self.assertEqual(self.closed(fb),
                         [("close_market", "pos-1", "0.012")])

    def test_order_that_filled_under_the_cancel_still_closes(self):
        s, fb, ctx = self.scenario(
            [pos("0.02")], detail={"status": "FILLED", "tradeQty": "0.02"},
            cancel_error="cancel did not take")
        self.assertEqual(position_mgr.manage_partial(ctx, s),
                         "closed_exit")
        self.assertEqual(self.closed(fb),
                         [("close_market", "pos-1", "0.02")])

    def test_remainder_still_live_stops_before_tpsl(self):
        for status in ("PART_FILLED", "MYSTERY"):
            with self.subTest(status=status):
                s, fb, ctx = self.scenario(
                    [pos("0.008")], detail={"status": status},
                    cancel_error="cancel did not take")
                with self.assertRaisesRegex(SetupError, "NEEDS AGENT"):
                    position_mgr.manage_partial(ctx, s)
                self.assertNotIn("cancel_tpsl", fb.names())
                self.assertEqual(self.closed(fb), [])

    def test_unknown_remainder_status_stops_before_tpsl(self):
        s, fb, ctx = self.scenario([pos("0.008")], first="MYSTERY")
        with self.assertRaisesRegex(SetupError, "NEEDS AGENT"):
            position_mgr.manage_partial(ctx, s)
        self.assertNotIn("cancel_tpsl", fb.names())

    def test_position_gone_or_unreadable_after_cancel_stops(self):
        for after in ([], [pos("abc")], [pos("0")]):
            with self.subTest(after=after):
                s, fb, ctx = self.scenario(after)
                with self.assertRaisesRegex(SetupError, "NEEDS AGENT"):
                    position_mgr.manage_partial(ctx, s)
                self.assertNotIn("cancel_tpsl", fb.names())
                self.assertEqual(self.closed(fb), [])


if __name__ == "__main__":
    unittest.main()
