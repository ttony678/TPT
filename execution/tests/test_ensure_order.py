#!/usr/bin/env python3
"""Every way to an entry order, against every situation (ADR-0040).

place, move, replace and an edit's repair each had their own guards and
their own cancel -> re-read -> submit. The snapshots in
fixtures/ensure_order.json were recorded at 4d60ae6, while they still
did, through the entry points production uses: a monitor run on one
setup, and place.py. A passing comparison means the one path decides,
records and sends exactly what the four did.

An intended behavior change re-records the fixture and shows up as a
readable diff in it:
    TPT_RECORD_ENSURE_ORDER=1 python3 execution/tests/test_ensure_order.py

Run from the repo root: python3 execution/tests/test_ensure_order.py
"""
import copy
import json
import os
import re
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _harness import (FakeBroker, bitunix_broker, load_monitor,  # noqa: E402
                      make_ctx)

monitor = load_monitor()
import place as place_cli  # noqa: E402
import placement  # noqa: E402
import test_batch_d as tbd  # noqa: E402
import test_entry_refactor as ter  # noqa: E402
import test_lost_orders as tlo  # noqa: E402
from setup import SetupError, TERMINAL_STATUSES  # noqa: E402

FIXTURE = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                       "fixtures", "ensure_order.json")
OLD, PRICE = 46900.0, 47000.0        # where the order rests, and is wanted
LIVE = ("NEW_", "PART_FILLED")


class Died(BaseException):
    """The run was killed: nothing after this point executed."""


class Venue(tlo.LostVenue):
    """The simulated venue, with something armed to happen at a call.
    `at_read` counts the reads of the old order; the hooks run just
    before or after its cancel, or the send of a new one."""

    def __init__(self):
        super().__init__()
        self.old = None
        self.reads = 0
        self.at_read = {}          # n -> action before the nth read
        self.on_cancel = None      # before the cancel takes
        self.after_cancel = None
        self.on_send = None        # before the venue sees the order
        self.after_send = None
        self.account_down = False

    def fill(self, qty):
        """The old order has now filled `qty` in all."""
        done = float(qty) - float(self.old["tradeQty"])
        self.old.update(tradeQty=str(qty), status="FILLED"
                        if float(qty) >= float(self.old["qty"])
                        else "PART_FILLED")
        self.held(done, price=OLD)

    def __call__(self, method, path, params=None, data=None, timeout=30):
        if self.account_down and "get_leverage_margin_mode" in path:
            raise RuntimeError("ssh to signer failed: timeout")
        if self.old and "get_order_detail" in path \
                and (params or {}).get("orderId") == self.old["orderId"]:
            self.reads += 1
            self.at_read.pop(self.reads, lambda: None)()
        hooks = ((self.on_cancel, self.after_cancel)
                 if path.endswith("/trade/cancel_orders") else
                 (self.on_send, self.after_send)
                 if path.endswith("/trade/place_order") else (None, None))
        if hooks[0]:
            hooks[0]()
        traded = self.old and self.old["tradeQty"]
        answer = super().__call__(method, path, params, data, timeout)
        if path.endswith("/trade/cancel_orders") and self.old \
                and float(traded) >= float(self.old["qty"]):
            self.old["status"] = "FILLED"   # nothing left to cancel
        if hooks[1]:
            hooks[1]()
        return answer


# --- The ways in ------------------------------------------------------------

def edit(kind):
    return {"pending_op": (
        {"kind": "move_limit", "from": OLD, "to": PRICE}
        if kind == "move_limit" else
        {"kind": "replace_entry", "from": {"target": 49000},
         "to": {"target": 50000}})}


def market_setup(**over):
    s = ter.line_setup(id="btc-long-market", **over)
    for field in ("line", "line_timeframe"):
        s.pop(field)
    return s


# name -> (setup builder, an old order rests, fields, how it is run)
CALLERS = {
    "trigger": (ter.line_setup, False, {}, "monitor"),
    "market": (market_setup, False, {}, "monitor"),
    "place.py, limit": (ter.limit_setup, False, {}, "place.py"),
    "place.py, line limit": (ter.ll_setup, False, {}, "place.py"),
    "monitor, limit": (ter.limit_setup, False, {}, "monitor"),
    "monitor, line limit": (ter.ll_setup, False, {}, "monitor"),
    "monitor, line moved": (
        ter.ll_setup, True, {"line_limit_price": OLD}, "monitor"),
    "edit, price": (ter.limit_setup, True, edit("move_limit"), "monitor"),
    "edit, TP/SL": (ter.limit_setup, True, edit("replace_entry"), "monitor"),
    "edit, line limit TP/SL": (
        ter.ll_setup, True, dict(edit("replace_entry"),
                                 line_limit_price=OLD), "monitor"),
    "edit, no order": (ter.limit_setup, False, edit("move_limit"),
                       "monitor"),
    "edit, line limit, no order": (
        ter.ll_setup, False, edit("replace_entry"), "monitor"),
}
MOVES = [c for c in CALLERS if CALLERS[c][1]]


# --- The situations ---------------------------------------------------------

class Case:
    """One caller about to run, for a situation to change."""

    def __init__(self, caller):
        build, moved, over, self.how = CALLERS[caller]
        self.caller, self.venue, self.dry = caller, Venue(), False
        self.setup = build(**dict({"created": tbd.NOW.isoformat()},
                                  **copy.deepcopy(over)))
        self.checker = ter.checker_out(
            "trigger" if caller == "trigger" else "no_trigger", 47500.0,
            line_limit_price=PRICE)
        self.siblings, self.pairing = [], "anchor_ok"
        if moved:
            self.venue.old = self.venue.add_order(client_id="older",
                                                  price=OLD)
            self.setup["order_id"] = self.venue.old["orderId"]

    def sibling(self, sid, **over):
        self.siblings.append(ter.limit_setup(**dict(
            {"id": sid, "status": "in_trade", "position_id": sid,
             "entry_price": 1.0}, **over)))

    def intent(self):
        s = self.setup
        s["placement_seq"] = 1
        s["placement_intent"] = {
            "kind": "market" if self.caller in ("trigger", "market") else
            "move_limit" if self.venue.old else
            "line_limit" if "line_limit" in s else "limit",
            "client_id": placement.make_client_id(s["id"], 1),
            "price": None if self.caller in ("trigger", "market") else PRICE,
            "qty": s["size"], "submitted_at": tlo.SENT_AT}
        if self.venue.old:
            self.venue.old["status"] = "CANCELED"


def nothing(case):
    pass


def set_(**fields):
    def arm(case):
        case.setup.update(fields)
    return arm


def aim(target):
    """Set the target, in a TP/SL edit still to be applied too."""
    def arm(case):
        case.setup["target"] = target
        op = case.setup.get("pending_op")
        if op and op["kind"] == "replace_entry":
            op["to"]["target"] = target
    return arm


def venue(**fields):
    def arm(case):
        for k, v in fields.items():
            setattr(case.venue, k, v)
    return arm


def raising(text):
    def boom():
        raise RuntimeError(text)
    return boom


def rests_at_wanted(case):
    case.venue.old["price"] = str(PRICE)
    if "line_limit_price" in case.setup:
        case.setup["line_limit_price"] = PRICE


def old_is(status, traded="0"):
    def arm(case):
        if float(traded):
            case.venue.fill(traded)
        case.venue.old["status"] = status
    return arm


def at_read(n, act):
    def arm(case):
        case.venue.at_read[n] = lambda: act(case.venue)
    return arm


def fills(qty):
    return lambda v: v.fill(qty)


def goes(status):
    return lambda v: v.old.update(status=status)


def unreadable(v):
    v.unreadable.add(v.old["orderId"])


def under_cancel(act, target=50000):
    def arm(case):
        aim(target)(case)
        case.venue.on_cancel = lambda: act(case.venue)
    return arm


def no_quantity_after(target=50000):
    def arm(case):
        aim(target)(case)
        case.venue.after_cancel = lambda: case.venue.old.update(tradeQty=None)
    return arm


def cancel_fails(target=50000, attempts=0):
    def arm(case):
        aim(target)(case)
        case.setup["entry_attempts"] = attempts
        case.venue.on_cancel = raising("ssh to signer failed: timeout")
    return arm


def cap_full(case):
    for n in range(10):
        case.sibling("eth-%d" % n, symbol="ETHUSDT")


def same_direction(case):
    case.sibling("btc-other")


def pairing_refused(case):
    case.pairing = "anchor_refused"


def lost(code):
    def arm(case):
        case.intent()
        case.venue.by_client = code
    return arm


def lost_fill(case):
    case.intent()
    tlo.lost("FILLED", "all")(
        case.venue, case.setup["placement_intent"]["client_id"], None)


def lost_resting(case):
    case.intent()
    tlo.lost()(case.venue, case.setup["placement_intent"]["client_id"], None)


def fill_on_file(case):
    case.venue.held(0.008)
    case.setup.update(filled_qty=0.008, position_id="pos-1",
                      entry_price=PRICE)
    if case.venue.old:
        case.venue.old.update(status="PART_FILLED", tradeQty="0.008")


def closed_part_on_file(case):
    """0.008 filled and its position has closed: no more entries."""
    fill_on_file(case)
    case.venue.positions = []


def market_closed(case):
    case.checker["market_close_trigger"] = True


def stale_price(case):
    case.checker["now_price_asof"] = "2026-12-01T00:00:00Z"


def lose_reply(case):
    case.venue.on_send = lambda: setattr(case.venue, "lose_next_response",
                                         True)


def dies(hook):
    def arm(case):
        def die():
            raise Died()
        setattr(case.venue, hook, die)
    return arm


def dry(case):
    case.dry = True


SITUATIONS = {
    "nothing in the way": nothing,
    "dry run": dry,
    "past target": aim(46950),
    "cap full": cap_full,
    "same direction live": same_direction,
    "pairing refused": pairing_refused,
    "account unreadable": venue(account_down=True),
    "expired": set_(created="2026-12-01T10:00:00-08:00"),
    "a fill is on file": fill_on_file,
    "a fill is on file, closed": closed_part_on_file,
    "rejected": venue(reject_code=20003),
    "rejected, third": lambda c: (set_(entry_attempts=2)(c),
                                  venue(reject_code=20003)(c)),
    "reply lost": lose_reply,
    "duplicate reply, resting": venue(duplicate_signal=True),
    "duplicate reply, none found": venue(duplicate=True),
    "died before the send": dies("on_send"),
    "died after the send": dies("after_send"),
    "lost order: absent": lost(None),
    "lost order: 20007": lost('bitunix error: {"code": 20007}'),
    "lost order: filled": lost_fill,
    "lost order: resting": lost_resting,
}
TRIGGER_SITUATIONS = {
    "market closed": market_closed,
    "current price stale": stale_price,
}
MOVE_SITUATIONS = {
    "rests at the wanted price": rests_at_wanted,
    "old order partly filled": old_is("PART_FILLED", "0.008"),
    "old order filled": old_is("FILLED", "0.02"),
    "old order cancelled": old_is("CANCELED"),
    "old order cancelled, partly filled": old_is("CANCELED", "0.008"),
    "old order rejected": old_is("REJECTED"),
    "old order status unknown": old_is("MYSTERY"),
    "old order unreadable": lambda c: unreadable(c.venue),
    "filled after the fill check": at_read(2, fills("0.02")),
    "partly filled after the fill check": at_read(2, fills("0.008")),
    "cancelled after the fill check": at_read(2, goes("CANCELED")),
    "unreadable after the fill check": at_read(2, unreadable),
    "filled before the cancel": at_read(3, fills("0.02")),
    "partly filled before the cancel": at_read(3, fills("0.008")),
    "partly filled, quantity unreadable": at_read(3, lambda v: v.old.update(
        status="PART_FILLED", tradeQty=None)),
    "filled under the cancel": under_cancel(fills("0.02")),
    "partly filled under the cancel": under_cancel(fills("0.008")),
    "fill unreadable after the cancel": no_quantity_after(),
    "order unreadable after the cancel": at_read(5, unreadable),
    "cancel fails": cancel_fails(),
    "cancel fails, third": cancel_fails(attempts=2),
    "past target, cancel fails": cancel_fails(46950),
    "past target, cancel fails, third": cancel_fails(46950, 2),
    "past target, filled under the cancel":
        under_cancel(fills("0.02"), 46950),
    "past target, partly filled under the cancel":
        under_cancel(fills("0.008"), 46950),
    "past target, fill unreadable after the cancel":
        no_quantity_after(46950),
    "past target, old order cancelled": lambda c: (
        aim(46950)(c), at_read(2, goes("CANCELED"))(c)),
    "died before the cancel": dies("on_cancel"),
    "died after the cancel": dies("after_cancel"),
}


def situations_for(caller):
    return dict(SITUATIONS,
                **(TRIGGER_SITUATIONS if caller in ("trigger", "market")
                   else {}),
                **(MOVE_SITUATIONS if caller in MOVES else {}))


# --- One run ----------------------------------------------------------------

def one_run(case, folder, path):
    """(result, setup, everything the run said). A monitor run on this
    one setup, saved as the run loop saves it, or place.py."""
    with open(path, encoding="utf-8") as f:
        s = json.load(f)
    brokers = {"bitunix": bitunix_broker(case.venue)}
    mock = {s["id"]: case.checker,
            s["id"] + ":anchor-check": {"status": case.pairing}}
    if case.how == "place.py":
        code, out = place_cli.place_setup(
            path, now=tbd.NOW, dry_run=case.dry, checker_mock=mock,
            brokers=brokers, lock_dir=folder, lock_timeout=0,
            ignore_ibkr_file=os.path.join(folder, "absent"),
            bitunix_defaults_file=os.path.join(folder, "absent"))
        said = {k: v for k, v in out.items() if k != "path"}
        with open(path, encoding="utf-8") as f:
            return code, json.load(f), said
    ctx = make_ctx(now=tbd.NOW, dry_run=case.dry)
    ctx.brokers.update(brokers)
    ctx.checker_mock = mock
    ctx.setup_paths = {s["id"]: path}
    # The cap baseline, as the run loop takes it from the files.
    ctx.in_trade_count["bitunix"] = place_cli._count_cap_slots(path)
    if placement.cap_counted(s):
        ctx.cap_counted_setup_ids.add(placement._cap_key(s))
    try:
        ended = monitor.process_setup(ctx, s, path)
        s["status"] = ended
        monitor.store.save_setup(path, s, case.dry)
    except (SetupError, RuntimeError) as e:
        ended = {"raised": "%s: %s" % (type(e).__name__, e)}
    return ended, s, {
        "cap": ctx.in_trade_count["bitunix"],
        "claims": sorted(c[-1] for c in ctx.placed_claims),
        "notes": ctx.main_notes,
        "skipped": [[i["reason"], i.get("current")] for i in ctx.skipped],
        "report errors": [[i["reason"], i.get("current")]
                          for i in ctx.error_items],
        "errors": [e["detail"] for e in ctx.errors],
        "would": [a["action"] for a in ctx.dry_run_actions],
        "log": ctx.log_lines}


def run(caller, situation):
    """The case after its run, what it left, and a next run when the
    first one died."""
    case = Case(caller)
    situations_for(caller)[situation](case)
    with tempfile.TemporaryDirectory(prefix="ensure-order-") as tmp:
        folder = os.path.join(tmp, "setups")
        os.makedirs(folder)
        for s in case.siblings + [case.setup]:
            path = os.path.join(folder, s["id"] + ".json")
            with open(path, "w", encoding="utf-8") as f:
                json.dump(s, f)
        died = None
        try:
            ended, after, said = one_run(case, tmp, path)
        except Died:
            # What the old code left on disk is part of the recording,
            # so the next run below is a run on an old file.
            with open(path, encoding="utf-8") as f:
                died = json.load(f)
            v = case.venue
            v.on_cancel = v.after_cancel = v.on_send = v.after_send = None
            case.how = "monitor"
            ended, after, said = one_run(case, tmp, path)
        with open(path, encoding="utf-8") as f:
            case.file = json.load(f)
    case.ended, case.after, case.said, case.died = ended, after, said, died
    return case


def snapshot(caller, situation):
    case = run(caller, situation)
    shot = {"result": case.ended,
            "setup": tlo.changes(case.setup, case.after),
            "file": tlo.changes(case.setup, case.file),
            "file when it died": case.died and tlo.changes(case.setup,
                                                           case.died),
            "calls": [c for c in map(tlo.short, case.venue.calls) if c],
            "said": {k: v for k, v in case.said.items()
                     if v not in ([], {}, None, 0)}}
    if shot["file"] == shot["setup"]:
        shot["file"] = "as setup"
    text = json.dumps({k: v for k, v in shot.items()
                       if v not in ([], {}, None)})
    # A stale price's age is measured on the wall clock.
    return json.loads(re.sub(r"\(\d+s old", "(Ns old", text))


# --- IBKR: no intent, bracket legs, market and plain limits only ------------

def ibkr(build, **over):
    return build(**dict({"venue": "ibkr", "symbol": "MES", "size": 2,
                         "limit_price": 7180.0, "target": 7400.0,
                         "stop": 7000.0, "timeframe": "1h",
                         "exit": {"price": 7050.0, "timeframe": "1h"},
                         "created": tbd.NOW.isoformat()}, **over))


def ibkr_trigger(**over):
    s = ter.limit_setup(**dict(over, id="mes-long-price",
                               trigger_price=7190.0))
    s.pop("limit_price")
    return s


IBKR_CALLERS = {
    "ibkr, trigger": (lambda: ibkr(ibkr_trigger),
                      lambda c, s, p: monitor.process_setup(c, s, p)),
    "ibkr, limit": (lambda: ibkr(ter.limit_setup),
                    lambda c, s, p: monitor.process_setup(c, s, p)),
    "ibkr, first limit": (
        lambda: ibkr(ter.limit_setup),
        lambda c, s, p: placement.place(
            c, s, c.checker_mock[s["id"]], price=s["limit_price"])),
    "ibkr, move": (
        lambda: ibkr(ter.limit_setup, target=None, stop="none",
                     order_id="e-0"),
        lambda c, s, p: placement.move_limit(c, s, 7190.0)),
    "ibkr, move with legs": (
        lambda: ibkr(ter.limit_setup, order_id="e-0"),
        lambda c, s, p: placement.move_limit(c, s, 7190.0)),
    "ibkr, edit": (
        lambda: ibkr(ter.limit_setup, order_id="e-0", pending_op={
            "kind": "move_limit", "from": 7170.0, "to": 7180.0}),
        lambda c, s, p: monitor.process_setup(c, s, p)),
}
IBKR_SITUATIONS = {
    "nothing in the way": {},
    "no legs returned": {"place_result": "e-1"},
    "past target": {"target": 7100.0},
    "cap full": {"held": 10},
    "account refused": {"account_error": "not a paper account"},
    "send fails": {"place_error": "gateway timeout"},
    "send fails, third": {"place_error": "gateway timeout",
                          "entry_attempts": 2},
    "paused": {"paused": True},
    "dry run": {"dry": True},
    "market closed": {"market_close_trigger": True},
    "old order filled": {"detail": {"status": "Filled", "filled": "2",
                                    "average_price": 7181.0}},
    "old order partly filled": {"detail": {"status": "PartiallyFilled",
                                           "filled": "1"}},
    "old order cancelled": {"detail": {"status": "Cancelled",
                                       "filled": "0"}},
}


def ibkr_snapshot(caller, situation):
    build, call = IBKR_CALLERS[caller]
    arm = dict(IBKR_SITUATIONS[situation])
    s = build()
    for field in ("target", "entry_attempts"):
        if field in arm:
            s[field] = arm[field]
    fb = FakeBroker("ibkr", place_result=arm.get(
        "place_result", ("e-1", "tp-1", "sl-1")),
        order_details={"e-0": arm.get(
            "detail", {"status": "Submitted", "filled": "0"})},
        place_error=arm.get("place_error"),
        account_error=arm.get("account_error"))
    out = ter.checker_out("trigger", 7200.0)
    if "market_close_trigger" in arm:
        out["market_close_trigger"] = True
    ctx = make_ctx(now=tbd.NOW, dry_run=bool(arm.get("dry")))
    ctx.brokers["ibkr"] = fb
    ctx.ibkr_paused = bool(arm.get("paused"))
    ctx.in_trade_count["ibkr"] = arm.get("held", 0)
    ctx.checker_mock = {s["id"]: out}
    before = json.loads(json.dumps(s))
    with tempfile.TemporaryDirectory(prefix="ensure-order-") as tmp:
        path = os.path.join(tmp, s["id"] + ".json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(s, f)
        ctx.setup_paths = {s["id"]: path}
        try:
            ended = call(ctx, s, path)
            if isinstance(ended, placement.PlacementResult):
                ended = ended.as_dict()
        except (SetupError, RuntimeError) as e:
            ended = {"raised": "%s: %s" % (type(e).__name__, e)}
    return json.loads(json.dumps({k: v for k, v in {
        "result": ended, "setup": tlo.changes(before, s),
        "calls": [list(c) for c in fb.calls],
        "cap": ctx.in_trade_count["ibkr"],
        "notes": ctx.main_notes,
        "skipped": [[i["reason"], i.get("current")] for i in ctx.skipped],
        "report errors": [[i["reason"], i.get("current")]
                          for i in ctx.error_items],
        "errors": [e["detail"] for e in ctx.errors],
        "log": ctx.log_lines}.items() if v not in ([], {}, 0)}))


def record():
    data = {c: {s: snapshot(c, s) for s in situations_for(c)}
            for c in CALLERS}
    data.update({c: {s: ibkr_snapshot(c, s) for s in IBKR_SITUATIONS}
                 for c in IBKR_CALLERS})
    return data


# --- The rules --------------------------------------------------------------

def sent(case):
    return [c[3] for c in case.venue.calls
            if c[1].endswith("/trade/place_order")
            and c[3].get("tradeSide") != "CLOSE"]


class SnapshotTests(unittest.TestCase):
    maxDiff = None

    def test_every_caller_and_situation_matches_the_recording(self):
        with open(FIXTURE, encoding="utf-8") as f:
            recorded = json.load(f)
        self.assertEqual(sorted(recorded),
                         sorted(list(CALLERS) + list(IBKR_CALLERS)))
        for caller, wanted in recorded.items():
            take = ibkr_snapshot if caller in IBKR_CALLERS else snapshot
            self.assertEqual(sorted(wanted), sorted(
                IBKR_SITUATIONS if caller in IBKR_CALLERS
                else situations_for(caller)))
            for situation, want in wanted.items():
                with self.subTest(caller=caller, situation=situation):
                    self.assertEqual(take(caller, situation), want)


class RuleTests(unittest.TestCase):
    """What must hold for every caller, whatever happens to it."""

    def each(self, check, *situations):
        for caller in CALLERS:
            for name in situations or situations_for(caller):
                if name in situations_for(caller):
                    with self.subTest(caller=caller, situation=name):
                        check(caller, name, run(caller, name))

    def resting(self, case):
        return [o for o in case.venue.orders.values() if o["status"] in LIVE]

    def test_never_two_orders_and_never_more_than_the_size(self):
        def check(_caller, name, case):
            resting = self.resting(case)
            self.assertLessEqual(len(resting), 1)
            # A closed part counts as ordered (0.008 of the 0.02).
            held = 0.008 if name == "a fill is on file, closed" else sum(
                float(p["qty"]) for p in case.venue.positions)
            still = sum(float(o["qty"]) - float(o["tradeQty"] or 0)
                        for o in resting)
            self.assertLessEqual(still + held, case.setup["size"] + 1e-9)
            for order in sent(case):
                self.assertEqual(float(order["qty"]), case.setup["size"])
        self.each(check)

    def test_never_archived_over_a_position_or_a_resting_order(self):
        def check(_caller, _name, case):
            if case.file["status"] in TERMINAL_STATUSES:
                self.assertEqual(case.venue.positions, [])
                self.assertEqual(self.resting(case), [])
        self.each(check)

    def test_unclear_sends_nothing_and_archives_nothing(self):
        def check(caller, name, case):
            self.assertEqual(sent(case), [])
            self.assertEqual(case.file["status"] in TERMINAL_STATUSES,
                             caller in KNOWN_GAPS.get(name, ()))
        self.each(
            check, "lost order: 20007", "old order unreadable",
            "old order status unknown", "unreadable after the fill check",
            "partly filled, quantity unreadable",
            "fill unreadable after the cancel",
            "order unreadable after the cancel", "cancel fails",
            "cancel fails, third", "past target, cancel fails",
            "past target, cancel fails, third",
            "past target, fill unreadable after the cancel")

    def test_a_fill_is_the_trade_and_nothing_more_is_sent(self):
        def check(caller, name, case):
            self.assertEqual(sent(case), [])
            self.assertNotIn(case.file["status"], TERMINAL_STATUSES)
            # Filled in full under the cancel, the cancel reads as failed
            # and the next run finds the fill. An edit cannot put a plain
            # limit past its target, so there nothing was cancelled.
            if case.how == "monitor" and "filled under" not in name:
                self.assertEqual(case.after["status"], "in_trade")
        self.each(
            check, "a fill is on file", "old order partly filled",
            "old order filled", "old order cancelled, partly filled",
            "filled after the fill check",
            "partly filled after the fill check", "filled before the cancel",
            "partly filled before the cancel", "filled under the cancel",
            "partly filled under the cancel",
            "past target, filled under the cancel",
            "past target, partly filled under the cancel",
            "lost order: filled")

    def test_nothing_is_sent_once_a_part_has_closed(self):
        self.each(lambda _caller, _name, case: self.assertEqual(
            sent(case), []), "a fill is on file, closed")

    def test_a_refusal_sends_nothing(self):
        def check(caller, name, case):
            self.assertEqual(bool(sent(case)),
                             caller in NOT_REFUSED.get(name, ()))
        self.each(check, "past target", "pairing refused", "cap full",
                  "account unreadable", "same direction live", "expired",
                  "market closed", "current price stale", "dry run")

    def test_the_wanted_order_rests_after_a_run_with_nothing_wrong(self):
        def check(caller, _name, case):
            if caller in ("trigger", "market"):
                self.assertEqual(case.file["status"], "in_trade")
                return
            self.assertEqual([(o["orderId"], float(o["price"]))
                              for o in self.resting(case)],
                             [(case.file["order_id"], PRICE)])
        self.each(check, "nothing in the way", "died before the send",
                  "died after the send")


class DirectionClaimTests(unittest.TestCase):
    def test_a_move_needs_no_claim_to_lock_its_direction(self):
        # Only a first order or a re-place records the same-run claim. A
        # move, sent or found, has its order on file when the next setup
        # runs, and the file locks the direction by itself.
        for found in (False, True):
            with self.subTest(found_by_client_id=found):
                case = Case("monitor, line moved")
                if found:
                    lost_resting(case)
                s = case.setup
                ctx = tbd.ctx_with(case.venue, s)
                self.assertEqual(
                    placement.move_limit(ctx, s, PRICE).status, "watching")
                placement.persist_setup(ctx, s)
                self.assertEqual(ctx.placed_claims, set())
                other = ter.limit_setup(id="btc-later")
                path = os.path.join(os.path.dirname(ctx._setup_path),
                                    "btc-later.json")
                with open(path, "w", encoding="utf-8") as f:
                    json.dump(other, f)
                ctx.setup_paths["btc-later"] = path
                self.assertEqual(
                    placement.find_duplicate_setup(ctx, other), s["id"])
                ctx._tmpdir.cleanup()


NO_LINE = ("market", "place.py, limit", "monitor, limit", "edit, price",
           "edit, TP/SL", "edit, no order")
# The refusals that do not stop a caller, on purpose except the last.
NOT_REFUSED = {
    "pairing refused": NO_LINE,             # nothing to pair
    "expired": ("place.py, limit", "place.py, line limit"),
    # A move holds its slot and its direction already. The line limit
    # with no order holds neither: known gap, kept (ADR-0040).
    "cap full": MOVES + ["edit, line limit, no order"],
    "same direction live": MOVES + ["edit, line limit, no order"],
}
# An unreadable fill read as none: archived. Kept as found (ADR-0040);
# whoever fixes one removes it here.
KNOWN_GAPS = {
    "fill unreadable after the cancel": (
        "edit, price", "edit, TP/SL", "edit, line limit TP/SL"),
    "past target, fill unreadable after the cancel": (
        "monitor, line moved", "edit, line limit TP/SL"),
}


if __name__ == "__main__":
    if os.environ.get("TPT_RECORD_ENSURE_ORDER"):
        with open(FIXTURE, "w", encoding="utf-8") as f:
            json.dump(record(), f, indent=1, sort_keys=True)
            f.write("\n")
    else:
        unittest.main()
