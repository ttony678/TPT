#!/usr/bin/env python3
"""The order-submit path, characterized (Dec 22, 2026).

place(), move_limit() and replace_limit() each saved a placement
intent, called the venue, and settled the reply. These snapshots
were recorded from the three separate copies, before any of them
moved to one shared submit, so each move is proven to change nothing
it does not say it changes.

Every caller meets every venue reply through the real Bitunix broker
over a simulated venue. A snapshot holds the result, the setup
afterwards, the setup FILE as it was when the order was sent (what a
crash would leave behind), the venue calls, notes, report items,
errors and run log.

An intended behavior change re-records the fixture and shows up as a
readable diff in it:
    TPT_RECORD_SUBMIT_PATH=1 python3 execution/tests/test_submit_path.py

Run from the repo root: python3 execution/tests/test_submit_path.py
"""
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _harness import FakeBroker, load_monitor  # noqa: E402

monitor = load_monitor()
import placement  # noqa: E402
import test_batch_d as tbd  # noqa: E402
import test_entry_refactor as ter  # noqa: E402
import test_placement as tp  # noqa: E402
from setup import SetupError  # noqa: E402

FIXTURE = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                       "fixtures", "submit_path.json")


class SubmitVenue(tbd.VenueSigner):
    """The simulated venue with one armed reply to the next order."""

    def __init__(self, reply="accepted"):
        super().__init__()
        self.reply = reply
        self.path = None
        self.file_at_send = None

    def __call__(self, method, path, params=None, data=None, timeout=30):
        if not path.endswith("/trade/place_order"):
            return super().__call__(method, path, params, data, timeout)
        if self.path:
            with open(self.path, encoding="utf-8") as f:
                self.file_at_send = json.load(f)
        if self.reply == "rejected":
            self.reject_code = 20003
        elif self.reply == "lost":
            self.lose_next_response = True
        elif self.reply == "duplicate, order missing":
            self.calls.append((method, path, params, data))
            raise RuntimeError(
                'bitunix error: {"code": 30042, "msg": "duplicate"}')
        elif self.reply.startswith("duplicate"):
            self.duplicate_signal = True
        try:
            return super().__call__(method, path, params, data, timeout)
        finally:
            order = self.orders.get(str(self.next_id))
            if order and order["status"] == "FILLED":
                order["tradeQty"] = order["qty"]
            elif self.reply == "duplicate, order filled":
                self._fill(order)

    def _fill(self, order):
        order.update(status="FILLED", tradeQty=order["qty"])
        held = sum(float(p["qty"]) for p in self.positions)
        self.positions[:] = [position(round(held + float(order["qty"]), 9))]


def position(qty):
    return {"positionId": "pos-1", "symbol": "BTCUSDT", "side": "BUY",
            "qty": str(qty), "avgOpenPrice": 47000.0, "leverage": 5,
            "marginMode": "CROSS"}


HELD = dict(filled_qty=0.008, filled_qty_base=0.008, position_id="pos-1",
            entry_price=47000.0)


def out(status="no_trigger"):
    return ter.checker_out(status, 47500.0)


def _place(maker, price, status="no_trigger"):
    def build(venue, held):
        return maker(**(HELD if held else {})), lambda ctx, s: \
            placement.place(ctx, s, out(status), price=price)
    return build


def _move(maker, **kw):
    def build(venue, held):
        old = venue.add_order(client_id="older", price=46900.0)
        over = {"order_id": old["orderId"]}
        if "stored_price_field" not in kw:
            over["line_limit_price"] = 46900.0
        if held:
            old.update(status="PART_FILLED", tradeQty="0.008")
            over.update(filled_qty=0.008, position_id="pos-1",
                        entry_price=46900.0)
        return maker(**over), lambda ctx, s: \
            placement.move_limit(ctx, s, 47000.0, **kw)
    return build


CALLERS = {
    "market": _place(ter.line_setup, None, "trigger"),
    "limit": _place(ter.limit_setup, 47000.0),
    "line limit": _place(ter.ll_setup, 47000.0),
    "line move": _move(ter.ll_setup),
    "plain move": _move(ter.limit_setup, label="limit",
                        stored_price_field=None),
    "replace": lambda venue, held: (
        ter.limit_setup(**(HELD if held else {})),
        lambda ctx, s: placement.replace_limit(ctx, s, None)),
}

# name -> (venue reply, setup fields, partial held, dry run)
SCENARIOS = {
    "accepted": ("accepted", {}, False, False),
    "accepted, partial held": ("accepted", {}, True, False),
    "duplicate, order resting": (
        "duplicate, order resting", {"entry_attempts": 1}, False, False),
    "duplicate, order filled": (
        "duplicate, order filled", {"entry_attempts": 1}, False, False),
    "duplicate, order missing": (
        "duplicate, order missing", {"entry_attempts": 1}, False, False),
    "rejected": ("rejected", {}, False, False),
    "rejected, third": ("rejected", {"entry_attempts": 2}, False, False),
    "rejected, third, partial held": (
        "rejected", {"entry_attempts": 2}, True, False),
    "lost": ("lost", {}, False, False),
    "lost, third": ("lost", {"entry_attempts": 2}, False, False),
    "dry run": ("accepted", {}, False, True),
}


def call_line(call):
    method, path, params, data = call
    return "%s %s %s" % (method, path.rsplit("/", 2)[-2] + "/"
                         + path.rsplit("/", 1)[-1],
                         json.dumps(data or params or {}, sort_keys=True))


def snapshot(caller, scenario):
    reply, over, held, dry_run = SCENARIOS[scenario]
    venue = SubmitVenue(reply)
    if held:
        venue.positions.append(position(0.008))
    setup, run = CALLERS[caller](venue, held)
    setup.update(over)
    ctx = tbd.ctx_with(venue, setup, dry_run=dry_run)
    venue.path = ctx._setup_path
    before = json.loads(json.dumps(setup))
    try:
        result = run(ctx, setup)
        ended = dict(result.as_dict(), adopted=result.adopted)
    except (SetupError, RuntimeError) as e:
        ended = {"raised": "%s: %s" % (type(e).__name__, e)}
    ctx._tmpdir.cleanup()
    return json.loads(json.dumps({
        "result": ended,
        "setup": changes(before, setup),
        "file at send": (None if venue.file_at_send is None
                         else changes(before, venue.file_at_send)),
        "calls": [call_line(c) for c in venue.calls],
        "cap": ctx.in_trade_count["bitunix"],
        "notes": ctx.main_notes,
        "skipped": [i["reason"] for i in ctx.skipped],
        "report errors": [i["reason"] for i in ctx.error_items],
        "errors": [e["detail"] for e in ctx.errors],
        "log": ctx.log_lines,
    }))


def changes(before, after):
    """Fields that differ from the starting setup; None = removed."""
    return {k: after.get(k) for k in sorted(set(before) | set(after))
            if before.get(k) != after.get(k) or (k in before) != (k in after)}


def record():
    data = {c: {n: snapshot(c, n) for n in SCENARIOS
                if not (c == "market" and SCENARIOS[n][2])}
            for c in CALLERS}
    with open(FIXTURE, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=1, sort_keys=True)
        f.write("\n")


class SubmitPathSnapshotTests(unittest.TestCase):
    maxDiff = None

    def test_every_caller_and_reply_matches_the_recording(self):
        with open(FIXTURE, encoding="utf-8") as f:
            recorded = json.load(f)
        self.assertEqual(sorted(recorded), sorted(CALLERS))
        for caller in CALLERS:
            for name, want in recorded[caller].items():
                with self.subTest(caller=caller, reply=name):
                    self.assertEqual(snapshot(caller, name), want)


class SubmitPathRuleTests(unittest.TestCase):
    """The rules the snapshots must keep, stated once per caller."""

    def each(self, scenario):
        for caller in CALLERS:
            if caller == "market" and SCENARIOS[scenario][2]:
                continue
            with self.subTest(caller=caller, reply=scenario):
                yield caller, snapshot(caller, scenario)

    def test_intent_is_on_disk_before_the_order_is_sent(self):
        for _caller, snap in self.each("accepted"):
            self.assertIn("client_id",
                          snap["file at send"]["placement_intent"])
            self.assertNotIn("placement_intent", snap["setup"])

    def test_duplicate_reply_never_sends_a_second_order(self):
        for scenario in ("duplicate, order resting",
                         "duplicate, order filled",
                         "duplicate, order missing"):
            for _caller, snap in self.each(scenario):
                self.assertEqual(sum("trade/place_order" in c
                                     for c in snap["calls"]), 1)

    def test_duplicate_with_no_order_stops_and_keeps_the_intent(self):
        for _caller, snap in self.each("duplicate, order missing"):
            self.assertIn("NEEDS AGENT", snap["result"]["raised"])
            self.assertIn("placement_intent", snap["setup"])

    def test_rejection_clears_the_intent_and_third_one_ends_it(self):
        for scenario in ("rejected", "rejected, third"):
            for _caller, snap in self.each(scenario):
                self.assertNotIn("placement_intent", snap["setup"])
        for _caller, snap in self.each("rejected, third"):
            self.assertEqual(snap["result"]["status"], "trigger_failed")

    def test_lost_reply_keeps_the_intent_and_never_archives(self):
        for scenario in ("lost", "lost, third"):
            for _caller, snap in self.each(scenario):
                self.assertIn("placement_intent", snap["setup"])
                self.assertIn(snap["result"]["status"],
                              ("watching", "trigger_retry"))

    def test_partial_held_sends_only_the_remainder(self):
        for _caller, snap in self.each("accepted, partial held"):
            sent = [c for c in snap["calls"] if "trade/place_order" in c]
            self.assertEqual(len(sent), 1)
            self.assertIn('"qty": "0.012"', sent[0])
        for _caller, snap in self.each("rejected, third, partial held"):
            self.assertEqual(snap["result"]["status"], "watching")
            self.assertEqual(snap["skipped"], [])

    def test_ibkr_has_no_intent_and_records_its_bracket_legs(self):
        for caller, run in (
                ("place", lambda c, s: placement.place(
                    c, s, ter.checker_out("no_trigger", 7200.0),
                    price=7180.0)),
                ("replace", lambda c, s: placement.replace_limit(
                    c, s, None))):
            with self.subTest(caller=caller):
                s = ter.limit_setup(venue="ibkr", symbol="MES", size=2,
                                    limit_price=7180.0, target=7400.0,
                                    stop=7000.0)
                fb = FakeBroker("ibkr", place_result=("e-1", "tp-1",
                                                      "sl-1"))
                result = run(tp.ctx_with(fb, setup=s), s)
                self.assertEqual(
                    (result.order_id, result.tp_order_id,
                     result.stop_order_id), ("e-1", "tp-1", "sl-1"))
                self.assertEqual(
                    (s["order_id"], s["tp_order_id"], s["stop_order_id"]),
                    ("e-1", "tp-1", "sl-1"))
                self.assertEqual(fb.client_ids, [None])
                self.assertNotIn("placement_seq", s)


class Died(BaseException):
    """The run was killed: nothing after this point executed."""


class MoveCrashTests(unittest.TestCase):
    """A run that dies around a move's send leaves only the file.
    The next run must end with one order for the unfilled part."""

    def crash_then_run(self, held, accepted):
        venue = SubmitVenue()
        if held:
            venue.positions.append(position(0.008))
        s, move = CALLERS["line move"](venue, held)
        s["created"] = tbd.NOW.isoformat()
        ctx = tbd.ctx_with(venue, s)
        send = venue.__call__

        class Dying:
            def __call__(self, method, path, **kw):
                if path.endswith("/trade/place_order"):
                    if accepted:
                        send(method, path, **kw)
                    raise Died()
                return send(method, path, **kw)

        ctx.broker_for(s).signer = Dying()
        with self.assertRaises(Died):
            move(ctx, s)
        left = tbd.read_file(ctx)
        ctx = tbd.ctx_with(venue, left)
        ctx.checker_mock[left["id"]] = ter.checker_out(
            "no_trigger", 47500.0, line_limit_price=47000.0)
        status = monitor.process_setup(ctx, left, ctx._setup_path)
        live = [o for o in venue.orders.values()
                if o["status"] in ("NEW_", "PART_FILLED")]
        return status, left, live

    def test_next_run_ends_with_one_order_for_the_rest(self):
        for held in (False, True):
            for accepted in (False, True):
                with self.subTest(partial=held, venue_accepted=accepted):
                    status, s, live = self.crash_then_run(held, accepted)
                    self.assertEqual(status, "watching")
                    self.assertEqual([o["orderId"] for o in live],
                                     [s["order_id"]])
                    self.assertAlmostEqual(float(live[0]["qty"]),
                                           0.012 if held else 0.02)
                    self.assertEqual(s.get("filled_qty_base", 0),
                                     0.008 if held else 0)
                    self.assertNotIn("placement_intent", s)


class FillUnderMoveCancelTests(unittest.TestCase):
    """The old order fills between the move's read and its cancel.
    The replacement must cover only what is still unfilled."""

    def run_move(self, caller, before, after, position_qty="same",
                 **over):
        venue = SubmitVenue()
        s, move = CALLERS[caller](venue, before > 0)
        s["order_checked_at"] = tbd.NOW.isoformat()  # the fill check ran
        s.update(over)
        old = venue.orders[s["order_id"]]
        if before:
            venue.positions.append(position(before))

        def at_cancel(method, path, **kw):
            if path.endswith("/trade/cancel_orders"):
                old["tradeQty"] = after
                held = after if position_qty == "same" else position_qty
                venue.positions[:] = [position(held)] if held else []
            return venue(method, path, **kw)

        ctx = tbd.ctx_with(venue, s)
        ctx.broker_for(s).signer = at_cancel
        self.ctx, self.setup, self.venue = ctx, s, venue
        return move(ctx, s)

    def sent(self):
        return [c[3] for c in self.venue.calls
                if c[1].endswith("/trade/place_order")]

    def test_replacement_is_sized_after_the_cancel(self):
        for caller in ("line move", "plain move"):
            for before, after, rest in ((0, "0.005", 0.015),
                                        (0.008, "0.015", 0.005)):
                with self.subTest(caller=caller, before=before):
                    result = self.run_move(caller, before, after)
                    self.assertEqual(result.status, "watching")
                    self.assertEqual(self.sent()[0]["qty"], str(rest))
                    s = self.setup
                    self.assertEqual(s["filled_qty"], float(after))
                    self.assertEqual(s["filled_qty_base"], float(after))
                    # A live position from here on: attributed, with
                    # its exit walk seeded.
                    self.assertEqual(s["position_id"], "pos-1")
                    self.assertIn("entry_price", s)
                    self.assertIn("1d", s["watermarks"])

    def test_intent_on_disk_carries_the_final_quantity(self):
        venue = SubmitVenue("lost")
        s, move = CALLERS["line move"](venue, False)
        old = venue.orders[s["order_id"]]
        ctx = tbd.ctx_with(venue, s)
        venue.path = ctx._setup_path

        def at_cancel(method, path, **kw):
            if path.endswith("/trade/cancel_orders"):
                old["tradeQty"] = "0.005"
                venue.positions[:] = [position("0.005")]
            return venue(method, path, **kw)

        ctx.broker_for(s).signer = at_cancel
        move(ctx, s)
        self.assertAlmostEqual(
            venue.file_at_send["placement_intent"]["qty"], 0.015)
        # The reply was lost; the next run adopts that same order.
        adopted = placement.reconcile_placement_intent(
            tbd.ctx_with(venue, s), s)
        self.assertEqual(s["order_id"], str(adopted))
        self.assertEqual(venue.place_calls, 1)

    def test_complete_fill_places_nothing(self):
        result = self.run_move("line move", 0, "0.02")
        self.assertEqual(result.status, "in_trade")
        self.assertEqual(self.sent(), [])
        self.assertEqual(self.setup["position_id"], "pos-1")
        self.assertNotIn("placement_intent", self.setup)
        self.assertEqual(self.ctx.in_trade_count["bitunix"], 1)

    def test_unsizable_remainder_stops_before_sending(self):
        # The fill unreadable after the cancel, or the position not
        # what the fills say: nothing is sent, and the intent that
        # was never sent does not stay on disk.
        for after, held in ((None, None), ("0.005", None),
                            ("0.005", "0.011")):
            with self.subTest(fill=after, position=held):
                with self.assertRaisesRegex(SetupError, "NEEDS AGENT"):
                    self.run_move("line move", 0, after,
                                  position_qty=held)
                self.assertEqual(self.sent(), [])
                on_disk = tbd.read_file(self.ctx)
                self.assertNotIn("placement_intent", on_disk)
                self.assertIn("order_id", on_disk)

    def test_next_run_after_a_stop_manages_the_partial(self):
        with self.assertRaises(SetupError):
            self.run_move("line move", 0, "0.005", position_qty=None,
                          created=tbd.NOW.isoformat())
        self.venue.positions[:] = [position("0.005")]
        left = tbd.read_file(self.ctx)
        ctx = tbd.ctx_with(self.venue, left)
        ctx.checker_mock[left["id"]] = ter.checker_out(
            "no_trigger", 47500.0, line_limit_price=47000.0)
        self.assertEqual(
            monitor.process_setup(ctx, left, ctx._setup_path), "in_trade")
        self.assertEqual(left["filled_qty"], 0.005)
        self.assertEqual(self.sent(), [])


if __name__ == "__main__":
    if os.environ.get("TPT_RECORD_SUBMIT_PATH"):
        record()
    else:
        unittest.main()
