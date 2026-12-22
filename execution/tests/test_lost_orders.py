#!/usr/bin/env python3
"""Lost orders: every caller against every venue answer (ADR-0039).

A placement intent on file means an entry order was sent, or was about
to be, and its fate is unknown. Eight places can meet one. The snapshots
in fixtures/lost_orders.json were recorded at 3b85a91, while each place
still handled the answer with its own copy, and before any of them
changed: a passing comparison means the shared settlement decides,
records and sends exactly what the copies did.

An intended behavior change re-records the fixture and shows up as a
readable diff in it:
    TPT_RECORD_LOST_ORDERS=1 python3 execution/tests/test_lost_orders.py

Run from the repo root: python3 execution/tests/test_lost_orders.py
"""
import ast
import glob
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _harness import ROOT, load_monitor  # noqa: E402

monitor = load_monitor()
import edit as edit_ops  # noqa: E402
import placement  # noqa: E402
import test_batch_d as tbd  # noqa: E402
import test_entry_refactor as ter  # noqa: E402
from setup import SetupError, TERMINAL_STATUSES  # noqa: E402

FIXTURE = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                       "fixtures", "lost_orders.json")
PRICE = 47000.0
SENT_AT = "2026-12-12T12:31:00+00:00"


class LostVenue(tbd.VenueSigner):
    """The simulated venue, with one answer armed for the clientId."""

    def __init__(self):
        super().__init__()
        self.by_client = None      # error raised by a clientId lookup
        self.empty = False         # success with nothing in it
        self.unreadable = set()    # order ids whose detail cannot be read
        self.duplicate = False     # the next order is refused, 30042
        self.qty = "0.02"          # of the lost order
        self.tpsl, self.tpsl_down = [], False

    def __call__(self, method, path, params=None, data=None, timeout=30):
        params = params or {}
        if "get_order_detail" in path:
            answer = (self.by_client or self.empty) \
                if params.get("clientId") else \
                params.get("orderId") in self.unreadable
            if answer:
                self.calls.append((method, path, params, data))
                if answer is True and self.empty:
                    return {"code": 0, "data": {}}
                raise RuntimeError(self.by_client or "ssh: timed out")
        if "/tpsl/" in path:
            self.calls.append((method, path, params, data))
            if self.tpsl_down:
                raise RuntimeError("ssh to signer failed: timeout")
            if path.endswith("/place_order"):
                self.tpsl += [
                    {"id": "tpsl-" + leg, "symbol": "BTCUSDT",
                     "positionId": data["positionId"],
                     **{leg + k: data[leg + k]
                        for k in ("Price", "Qty", "StopType")}}
                    for leg in ("tp", "sl") if data.get(leg + "Price")]
            return {"code": 0, "data": list(self.tpsl)}
        if self.duplicate and path.endswith("/trade/place_order"):
            self.calls.append((method, path, params, data))
            raise RuntimeError(
                'bitunix error: {"code": 30042, "msg": "duplicate"}')
        return super().__call__(method, path, params, data, timeout)

    def held(self, qty, pid="pos-1", price=PRICE):
        """A fill: it joins the position with this id, if there is one."""
        for p in self.positions:
            if p["positionId"] == pid:
                p["qty"] = str(round(float(p["qty"]) + float(qty), 9))
                return
        self.positions.append({
            "positionId": pid, "symbol": "BTCUSDT", "side": "BUY",
            "qty": str(qty), "avgOpenPrice": price, "leverage": 5,
            "marginMode": "CROSS"})


def lost(status="NEW_", traded="0", **over):
    """The lost order exists: this is its row, and what it filled."""
    def arm(venue, cid, old):
        done = venue.qty if traded == "all" else traded
        venue.add_order(client_id=cid, price=PRICE, qty=venue.qty).update(
            status=status, tradeQty=done, **over)
        if float(done):
            venue.held(done)
    return arm


def error(text):
    def arm(venue, cid, old):
        venue.by_client = text
    return arm


def absent(*positions):
    def arm(venue, cid, old):
        for n, price in enumerate(positions):
            venue.held(venue.qty, "new-%d" % (n + 1), price)
    return arm


def empty(venue, cid, old):
    venue.empty = True


def old_order(status, traded="0", readable=True):
    """The order the lost one was to replace. It is cancelled first, so
    one that filled or still rests proves nothing was sent."""
    def arm(venue, cid, old):
        old.update(status=status, tradeQty=traded)
        venue.by_client = 'bitunix error: {"code": 20007, "msg": "later"}'
        if float(traded):
            venue.held(traded)
        if not readable:
            venue.unreadable.add(old["orderId"])
    return arm


ANSWERS = {
    "resting": lost(),
    "filled": lost("FILLED", "all"),
    "partly filled, resting": lost("PART_FILLED", "0.008"),
    "partly filled, gone": lost("CANCELED", "0.008"),
    "gone unfilled": lost("CANCELED"),
    "absent": absent(),
    "absent, its position is open": absent(PRICE),
    "absent, two positions fit": absent(PRICE, PRICE),
    "20007": error('bitunix error: {"code": 20007, "msg": "Order not '
                   'found, please try it later"}'),
    "unreadable": error("ssh to signer failed: timeout"),
    "empty reply": empty,
    "unknown status": lost("MYSTERY"),
    "another quantity": lost(qty="0.05"),
    "another price": lost(price="46000.0"),
    "another side": lost(side="SELL"),
}
OLD_ORDER_ANSWERS = {
    "old order filled": old_order("FILLED", "0.02"),
    "old order still rests": old_order("NEW_"),
    "old order unreadable": old_order("NEW_", readable=False),
}
UNCLEAR = ("absent, two positions fit", "20007", "unreadable",
           "empty reply", "unknown status", "another quantity",
           "another side", "old order unreadable")


def out(price=PRICE):
    return ter.checker_out("no_trigger", 47500.0, line_limit_price=price)


def process(ctx, s, blind=False):
    return monitor.process_setup(ctx, s, ctx._setup_path, blind=blind)


def place(ctx, s):
    market = s.get("line") is not None
    return placement.place(ctx, s, out(), price=None if market else PRICE)


# name -> (setup builder, intent kind, has an old order, fields, call)
CALLERS = {
    "monitor, market": (ter.line_setup, "market", False, {}, process),
    "monitor, limit": (ter.limit_setup, "limit", False, {}, process),
    "monitor, line limit": (ter.ll_setup, "line_limit", False, {}, process),
    "monitor, line move": (ter.ll_setup, "move_limit", True,
                           {"line_limit_price": 46900.0}, process),
    "monitor, bars stale": (
        ter.limit_setup, "limit", False, {},
        lambda c, s: process(c, s, blind=True)),
    "monitor, expired": (ter.limit_setup, "limit", False,
                         {"created": "2026-12-01T10:00:00-08:00"}, process),
    "monitor, expired line move": (
        ter.ll_setup, "move_limit", True,
        {"created": "2026-12-01T10:00:00-08:00",
         "line_limit_price": 46900.0}, process),
    "place, limit": (ter.limit_setup, "limit", False, {}, place),
    "place, line limit": (ter.ll_setup, "line_limit", False, {}, place),
    "place, market": (ter.line_setup, "market", False, {}, place),
    "move, line": (
        ter.ll_setup, "move_limit", True, {"line_limit_price": 46900.0},
        lambda c, s: placement.move_limit(c, s, PRICE)),
    "move, plain": (
        ter.limit_setup, "move_limit", True, {},
        lambda c, s: placement.move_limit(
            c, s, PRICE)),
    "move, the entry was lost": (
        ter.limit_setup, "limit", False, {},
        lambda c, s: placement.move_limit(
            c, s, 47100.0)),
    "replace": (ter.limit_setup, "replace_limit", False, {},
                lambda c, s: placement.replace_limit(c, s, None)),
    "fill check": (
        ter.ll_setup, "move_limit", True, {"line_limit_price": 46900.0},
        lambda c, s: placement.check_order_fill(
            c, s, s["order_id"], "line-limit", out())),
    "edit repair, move": (
        ter.limit_setup, "move_limit", True,
        {"pending_op": {"kind": "move_limit", "from": 46900.0,
                        "to": PRICE}}, edit_ops.repair_pending_op),
    "edit repair, entry was lost": (
        ter.limit_setup, "limit", False,
        {"pending_op": {"kind": "replace_entry", "from": {"target": 49000},
                        "to": {"target": 50000}}},
        edit_ops.repair_pending_op),
    "edit repair, line limit": (
        ter.ll_setup, "move_limit", True,
        {"line_limit_price": 46900.0,
         "pending_op": {"kind": "replace_entry", "from": {"target": 49000},
                        "to": {"target": 50000}}},
        edit_ops.repair_pending_op),
    "monitor, edit repair": (
        ter.limit_setup, "move_limit", True,
        {"pending_op": {"kind": "move_limit", "from": 46900.0,
                        "to": PRICE}}, process),
    "monitor, edit repair, TP/SL down": (
        ter.limit_setup, "move_limit", True,
        {"pending_op": {"kind": "move_limit", "from": 46900.0,
                        "to": PRICE}}, process),
    # A file from before a partial became the whole trade (ADR-0038):
    # 0.008 is held, and the order for the other 0.012 is the lost one.
    "monitor, old partial": (
        ter.limit_setup, "move_limit", False,
        {"filled_qty": 0.008, "filled_qty_base": 0.008,
         "position_id": "pos-1", "entry_price": PRICE}, process),
    # The venue says "duplicate" to the order just sent.
    "duplicate reply": (ter.limit_setup, None, False, {}, place),
}


def answers_for(caller):
    return dict(ANSWERS, **(OLD_ORDER_ANSWERS if CALLERS[caller][2] else {}))


def short(call):
    method, path, params, data = call
    params = params or {}
    if "account" in path:
        return None
    text = path.rsplit("/futures/", 1)[-1]
    if text == "trade/place_order":
        text += " %s %s %s" % (data["orderType"], data["qty"],
                               data.get("price"))
        return text + " " + str(data.get("clientId"))
    for key in ("clientId", "orderId"):
        if params.get(key):
            return "%s %s %s" % (text, key, params[key])
    if data:
        text += " " + json.dumps(data, sort_keys=True)
    return text


def run(caller, answer):
    """(venue, setup, setup at the start, context, how it ended)."""
    build, kind, moved, over, call = CALLERS[caller]
    venue = LostVenue()
    s = build(**dict({"created": tbd.NOW.isoformat(),
                      "entry_attempts": 1}, **over))
    cid, old = placement.make_client_id(s["id"], 1), None
    if s.get("position_id"):
        venue.qty = "0.012"
        venue.held(0.008)
    venue.tpsl_down = "TP/SL down" in caller
    if moved:
        old = venue.add_order(client_id="older", price=46900.0,
                              status="CANCELED")
        s["order_id"] = old["orderId"]
    if kind is None:
        venue.duplicate = True
    else:
        # The shape begin_placement_intent writes today.
        s["placement_seq"] = 1
        s["placement_intent"] = {
            "kind": kind, "client_id": cid,
            "price": None if kind == "market" else PRICE,
            "qty": float(venue.qty), "submitted_at": SENT_AT}
    answers_for(caller)[answer](venue, cid, old)
    ctx = tbd.ctx_with(venue, s)
    ctx.checker_mock[s["id"]] = out()
    before = json.loads(json.dumps(s))
    try:
        ended = call(ctx, s)
        if isinstance(ended, placement.PlacementResult):
            ended = {k: v for k, v in dict(
                ended.as_dict(), adopted=ended.adopted).items()
                if v is not None}
    except (SetupError, RuntimeError) as e:
        ended = {"raised": "%s: %s" % (type(e).__name__, e)}
    ctx.on_disk = tbd.read_file(ctx)
    ctx._tmpdir.cleanup()
    return venue, s, before, ctx, ended


def changes(before, after):
    """Fields that differ from the starting setup; None = removed."""
    return {k: after.get(k) for k in sorted(set(before) | set(after))
            if (k in before, before.get(k)) != (k in after, after.get(k))}


def snapshot(caller, answer):
    venue, s, before, ctx, ended = run(caller, answer)
    shot = {
        "result": ended,
        "setup": changes(before, s),
        "file": changes(before, ctx.on_disk),
        "calls": [c for c in map(short, venue.calls) if c],
        "cap": ctx.in_trade_count["bitunix"],
        "claims": sorted(c[-1] for c in ctx.placed_claims),
        "notes": ctx.main_notes,
        "skipped": [i["reason"] for i in ctx.skipped],
        "report errors": [i["reason"] for i in ctx.error_items],
        "errors": [e["detail"] for e in ctx.errors],
        "log": ctx.log_lines,
    }
    return json.loads(json.dumps(
        {k: v for k, v in shot.items() if v not in ([], {}, 0)}))


def sent(venue):
    return [c[3] for c in venue.calls
            if c[1].endswith("/trade/place_order")]


class LostOrderMatrixTests(unittest.TestCase):
    maxDiff = None

    def test_every_caller_and_answer_matches_the_recording(self):
        with open(FIXTURE, encoding="utf-8") as f:
            recorded = json.load(f)
        self.assertEqual(sorted(recorded), sorted(CALLERS))
        for caller in CALLERS:
            self.assertEqual(sorted(recorded[caller]),
                             sorted(answers_for(caller)))
            for answer, want in recorded[caller].items():
                with self.subTest(caller=caller, answer=answer):
                    self.assertEqual(snapshot(caller, answer), want)


class LostOrderRuleTests(unittest.TestCase):
    """The rules the snapshots must keep, stated once for every caller."""

    def each(self, check, answers=None, skip=()):
        for caller in CALLERS:
            for answer in answers_for(caller):
                if caller not in skip and answer in (answers or [answer]):
                    with self.subTest(caller=caller, answer=answer):
                        check(caller, *run(caller, answer))

    def test_unclear_sends_nothing_and_archives_nothing(self):
        def check(caller, venue, s, _before, ctx, ended):
            # The duplicate reply answers the one order just sent.
            self.assertEqual(len(sent(venue)),
                             1 if caller == "duplicate reply" else 0)
            self.assertIn("placement_intent", s)
            self.assertIn("placement_intent", ctx.on_disk)
            self.assertNotIn(s["status"], TERMINAL_STATUSES)
            if isinstance(ended, dict):
                self.assertIn("raised", ended)
            else:
                # An open partial's exit is still checked (ADR-0038).
                self.assertEqual((caller, ended),
                                 ("monitor, old partial", "watching"))
                self.assertIn("NEEDS AGENT", ctx.errors[0]["detail"])
        self.each(check, answers=UNCLEAR)

    def test_the_order_is_looked_up_before_anything_is_sent(self):
        def check(_caller, venue, *_rest):
            calls = [short(c) or "" for c in venue.calls]
            sends = [i for i, c in enumerate(calls)
                     if c.startswith("trade/place_order")]
            looks = [i for i, c in enumerate(calls)
                     if "get_order_detail orderId" in c
                     or "get_pending_orders clientId" in c]
            self.assertTrue(looks)
            self.assertLess(looks[0], (sends or [len(calls)])[0])
        # Here the order is what was just sent; there was none before.
        self.each(check, skip=("duplicate reply",))

    def test_never_more_than_the_setup_size(self):
        def check(_caller, venue, s, *_rest):
            if not sent(venue):
                return
            resting = sum(float(o["qty"]) - float(o["tradeQty"])
                          for o in venue.orders.values()
                          if o["status"] in ("NEW_", "PART_FILLED"))
            held = sum(float(p["qty"]) for p in venue.positions)
            self.assertLessEqual(resting + held, s["size"] + 1e-9)
        # The venue refuses that one's order, so it adds nothing.
        self.each(check, skip=("duplicate reply",))


class OneSettlementTests(unittest.TestCase):
    """A ninth place that settles a lost order by itself fails here."""

    def callers_of(self, *names):
        found = set()
        for path in glob.glob(os.path.join(ROOT, "lib", "*.py")) \
                + glob.glob(os.path.join(ROOT, "execution", "*.py")):
            with open(path, encoding="utf-8") as f:
                tree = ast.parse(f.read())
            for fn in ast.walk(tree):
                if not isinstance(fn, ast.FunctionDef):
                    continue
                for node in ast.walk(fn):
                    # A name, an attribute, or a getattr() string.
                    used = getattr(node, "attr", None) \
                        or getattr(node, "id", None) \
                        or getattr(node, "value", None)
                    if isinstance(used, str) and used in names:
                        found.add(fn.name)
        return found

    def test_one_function_looks_a_lost_order_up(self):
        self.assertEqual(self.callers_of("order_by_client_id"),
                         {"reconcile_placement_intent"})

    def test_the_callers_are_the_ones_the_matrix_covers(self):
        self.assertEqual(self.callers_of("reconcile_placement_intent"), {
            "resolve_placement_intent", "ensure_order",
            "check_order_fill", "submit_order",
            "_repair_entry_move"})
        self.assertEqual(self.callers_of("resolve_placement_intent"), {
            "_process_setup", "take_recorded_partial", "expire"})

    def test_one_function_sends_entry_orders(self):
        self.assertEqual(self.callers_of("place_market", "place_limit"),
                         {"submit_order"})

    def test_one_path_leads_to_it(self):
        # ADR-0040: a new kind of entry order is a row in GUARDS.
        self.assertEqual(self.callers_of("submit_order"), {"ensure_order"})
        self.assertEqual(self.callers_of("run_entry_guards"),
                         {"ensure_order"})
        self.assertEqual(self.callers_of("ensure_order"),
                         {"place", "move_limit", "replace_limit"})


if __name__ == "__main__":
    if os.environ.get("TPT_RECORD_LOST_ORDERS"):
        with open(FIXTURE, "w", encoding="utf-8") as f:
            json.dump({c: {a: snapshot(c, a) for a in answers_for(c)}
                       for c in CALLERS}, f, indent=1, sort_keys=True)
            f.write("\n")
    else:
        unittest.main()
