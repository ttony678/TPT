"""Edit CLI + pending_op repair tests (Dec 11, 2026).

Field classification (each refused class refused with the file
byte-unchanged, editable fields apply old->new), the run lock, the
Bitunix TP/SL move with write-ahead intent (move/add/remove, verify
failure, position gone), waiting-state semantics (resting entry
re-place intent, move-my-limit intent), IBKR refusal, and monitor
repair of every pending_op kind (crash after cancel, already moved,
position gone, unalignable NEEDS AGENT, filled before the move).
All venue contact is a stateful FakeBroker; no network.
"""

import copy
import json
import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(os.path.dirname(HERE)))  # execution/

from _harness import FakeBroker, load_monitor, make_ctx  # noqa: E402
import test_entry_refactor as ter  # noqa: E402

monitor = load_monitor()
import edit as edit_ops  # noqa: E402
import edit_setup  # noqa: E402
import runlock  # noqa: E402
import setup as store  # noqa: E402

NOW = ter.utc(2026, 12, 11, 22, 0)


class StatefulBroker(FakeBroker):
    """FakeBroker with stateful pending TP/SL rows, so cancel/place/
    verify behaves like the venue: place_tpsl appends rows,
    cancel_tpsl_order removes them, pending_tpsl reads them back."""

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.tpsl_rows = []
        self.verify_fail = False     # place_tpsl rests nothing
        self.place_tpsl_error = None
        self.placed_with = []        # (price, target, stop) per place_limit

    def pending_tpsl(self, symbol):
        self.calls.append(("pending_tpsl", symbol))
        return copy.deepcopy(self.tpsl_rows)

    def cancel_tpsl_order(self, ctx, setup, order_id):
        self.calls.append(("cancel_tpsl_order", order_id))
        if ctx.dry_run:
            ctx.would(setup["id"], "cancel TP/SL order %s" % order_id)
            return True
        self.tpsl_rows = [r for r in self.tpsl_rows
                          if str(r.get("id")) != str(order_id)]
        return True

    def place_tpsl(self, ctx, setup, target, stop, qty):
        self.calls.append(("place_tpsl", target, stop, qty))
        if ctx.dry_run:
            ctx.would(setup["id"], "place TP/SL")
            return None
        if self.place_tpsl_error:
            raise self.place_tpsl_error
        if not self.verify_fail:
            if target is not None:
                self.tpsl_rows.append(
                    {"id": "tp-new", "positionId": setup["position_id"],
                     "tpPrice": str(target), "tpQty": str(qty),
                     "tpStopType": "LAST_PRICE"})
            if stop is not None:
                self.tpsl_rows.append(
                    {"id": "sl-new", "positionId": setup["position_id"],
                     "slPrice": str(stop), "slQty": str(qty),
                     "slStopType": "MARK_PRICE"})
        return "tpsl-1"

    def place_limit(self, ctx, setup, price=None, qty=None,
                    client_id=None):
        self.placed_with.append((price, setup.get("target"),
                                 setup.get("stop")))
        return super().place_limit(ctx, setup, price=price, qty=qty,
                                   client_id=client_id)


def tp_row(price, pid="pos-1", rid="tp-1"):
    return {"id": rid, "positionId": pid, "tpPrice": str(price),
            "tpQty": "0.02", "tpStopType": "LAST_PRICE"}


def sl_row(price, pid="pos-1", rid="sl-1"):
    return {"id": rid, "positionId": pid, "slPrice": str(price),
            "slQty": "0.02", "slStopType": "MARK_PRICE"}


def position(pid="pos-1", qty="0.02", mark="105", side="BUY",
             entry="47000"):
    # Live get_pending_positions shape (Dec 15, 2026): no markPrice
    # field exists on the venue row. Mark is derived from
    # unrealizedPNL/avgOpenPrice/qty/side, so the fake encodes the
    # wanted mark into unrealizedPNL exactly as the venue would.
    mark_f, entry_f, qty_f = float(mark), float(entry), float(qty)
    if side == "BUY":
        unreal = (mark_f - entry_f) * qty_f
    else:
        unreal = (entry_f - mark_f) * qty_f
    return {"positionId": pid, "symbol": "BTCUSDT",
            "marginCoin": "USDT", "side": side, "qty": qty,
            "entryValue": str(entry_f * qty_f),
            "avgOpenPrice": entry, "leverage": 5,
            "marginMode": "CROSS", "positionMode": "HEDGE",
            "fee": "0", "funding": "0", "realizedPNL": "0",
            "margin": "0", "unrealizedPNL": repr(unreal),
            "liqPrice": "0", "marginRate": "0",
            "ctime": "0", "mtime": "0", "subAccountId": "0"}


class EditCliCase(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="tpt-edit-test-")
        self.lock_dir = os.path.join(self.dir, "state")
        os.makedirs(self.lock_dir)
        self.path = os.path.join(self.dir, "s.json")
        self.broker = StatefulBroker()

    def write(self, setup):
        with open(self.path, "w") as f:
            json.dump(setup, f, indent=2)
        with open(self.path, "rb") as f:
            return f.read()

    def read(self):
        with open(self.path) as f:
            return json.load(f)

    def bytes(self):
        with open(self.path, "rb") as f:
            return f.read()

    def edit(self, sets=(), unsets=(), dry_run=False, lock_timeout=0.2):
        return edit_setup.edit_setup(
            self.path, list(sets), list(unsets), now=NOW,
            dry_run=dry_run, brokers={"bitunix": self.broker,
                                      "ibkr": self.broker},
            lock_dir=self.lock_dir, lock_timeout=lock_timeout)

    def ctx(self, setup, dry_run=False):
        ctx = make_ctx(now=NOW, dry_run=dry_run)
        ctx.brokers["bitunix"] = self.broker
        ctx.brokers["ibkr"] = self.broker
        ctx.setup_paths = {setup["id"]: self.path}
        ctx.checker_cache = {}
        return ctx


class TestClassification(EditCliCase):
    def test_monitor_owned_fields_refused_nothing_applied(self):
        for field in ("status", "order_id", "tp_order_id",
                      "stop_order_id", "watermarks", "entry_attempts",
                      "checker_error_streak", "filled_qty",
                      "entry_price", "close_price", "pending_op",
                      "line_limit_price", "position_id"):
            with self.subTest(field=field):
                before = self.write(ter.limit_setup())
                code, out = self.edit([("note", "x"), (field, "y")])
                self.assertEqual(code, 1)
                self.assertEqual(out["result"], "refused")
                self.assertIn(field, out["reason"])
                self.assertEqual(self.bytes(), before)

    def test_identity_fields_refused(self):
        for field in ("id", "symbol", "venue", "direction",
                      "timeframe", "created", "chart_feed",
                      "instrument_class"):
            with self.subTest(field=field):
                before = self.write(ter.limit_setup())
                code, out = self.edit([(field, "zzz")])
                self.assertEqual(code, 1)
                self.assertIn(field, out["reason"])
                self.assertEqual(self.bytes(), before)

    def test_unknown_field_refused(self):
        before = self.write(ter.limit_setup())
        code, out = self.edit([("bogus_field", 1)])
        self.assertEqual(code, 1)
        self.assertIn("bogus_field", out["reason"])
        self.assertEqual(self.bytes(), before)

    def test_entry_type_switching_refused(self):
        self.write(ter.line_setup())
        code, out = self.edit([("limit_price", 90.0)])
        self.assertEqual(code, 1)
        self.assertIn("entry type", out["reason"])
        self.write(ter.limit_setup())
        code, out = self.edit([], ["limit_price"])
        self.assertEqual(code, 1)
        self.assertIn("entry type", out["reason"])

    def test_editable_fields_apply_old_to_new(self):
        s = ter.limit_setup(limit_price=100.0, target=110.0, category="thesis")
        self.write(s)
        code, out = self.edit([("target", 115.0), ("category", "reps"),
                               ("note", "moved up")])
        self.assertEqual(code, 0, out)
        self.assertEqual(out["result"], "edited")
        changes = {c["field"]: (c["old"], c["new"])
                   for c in out["changes"]}
        self.assertEqual(changes["target"], (110.0, 115.0))
        self.assertEqual(changes["category"], ("thesis", "reps"))
        got = self.read()
        self.assertEqual(got["target"], 115.0)
        self.assertEqual(got["note"], "moved up")
        # Waiting with no order: file-only, no venue calls at all.
        self.assertEqual(self.broker.calls, [])

    def test_nested_exit_both_forms(self):
        s = ter.limit_setup(exit={"price": 90.0, "timeframe": "1d"})
        self.write(s)
        code, out = self.edit([("exit.price", 88.0)])
        self.assertEqual(code, 0, out)
        self.assertEqual(self.read()["exit"],
                         {"price": 88.0, "timeframe": "1d"})
        code, out = self.edit(
            [("exit", {"price": 85.0, "timeframe": "4h"})])
        self.assertEqual(code, 0, out)
        self.assertEqual(self.read()["exit"],
                         {"price": 85.0, "timeframe": "4h"})

    def test_shape_refusals(self):
        cases = [
            [("category", "yolo")],
            [("target", -5)],
            [("exit", {"price": 90, "line": {}, "timeframe": "1d"})],
            [("exit", {"timeframe": "1d"})],
            [("max_wait", "soon")],
            [("images", [{"file": "a/b.png", "role": "creation"}])],
        ]
        for sets in cases:
            with self.subTest(sets=sets):
                before = self.write(ter.limit_setup())
                code, out = self.edit(sets)
                self.assertEqual(code, 1, out)
                self.assertEqual(self.bytes(), before)

    def test_line_scale_must_stay_log(self):
        s = ter.line_setup()
        line = copy.deepcopy(s["line"])
        line["scale"] = "linear"
        self.write(s)
        code, out = self.edit([("line", line)])
        self.assertEqual(code, 1)
        self.assertIn("log", out["reason"])

    def test_terminal_review_only(self):
        s = ter.limit_setup(status="closed_other")
        self.write(s)
        code, out = self.edit([("target", 120.0)])
        self.assertEqual(code, 1)
        code, out = self.edit(
            [("review", {"direction": "right", "exit": "right"})])
        self.assertEqual(code, 0, out)
        self.assertEqual(self.read()["review"]["direction"], "right")

    def test_review_refused_while_live(self):
        self.write(ter.limit_setup())
        code, out = self.edit([("review.direction", "right")])
        self.assertEqual(code, 1)

    def test_size_refused_once_order_rests(self):
        self.write(ter.limit_setup(order_id="ord-1"))
        code, out = self.edit([("size", 1.0)])
        self.assertEqual(code, 1)
        self.write(ter.limit_setup())
        code, out = self.edit([("size", 1.0)])
        self.assertEqual(code, 0, out)

    def test_limit_price_refused_in_trade(self):
        self.write(ter.limit_setup(status="in_trade",
                                   position_id="pos-1",
                                   entry_price=100.0))
        code, out = self.edit([("limit_price", 95.0)])
        self.assertEqual(code, 1)
        self.assertIn("in_trade", out["reason"])


class TestLock(EditCliCase):
    def test_held_lock_refuses_and_touches_nothing(self):
        before = self.write(ter.limit_setup())
        fd = runlock.acquire(self.lock_dir, timeout=1)
        try:
            code, out = self.edit([("note", "x")], lock_timeout=0.2)
        finally:
            runlock.release(fd)
        self.assertEqual(code, 1)
        self.assertIn("monitor lock", out["reason"])
        self.assertEqual(self.bytes(), before)
        self.assertEqual(self.broker.calls, [])

    def test_dry_run_takes_lock_and_writes_nothing(self):
        before = self.write(ter.limit_setup(limit_price=100.0, target=110.0))
        code, out = self.edit([("target", 115.0)], dry_run=True)
        self.assertEqual(code, 0, out)
        self.assertEqual(self.bytes(), before)
        self.assertEqual(self.broker.calls, [])
        # Batch F item 21: dry-run edit takes the dry lock.
        fd = runlock.acquire(self.lock_dir, timeout=1,
                             filename=runlock.DRY_LOCK_FILENAME)
        try:
            code, out = self.edit([("target", 115.0)], dry_run=True,
                                  lock_timeout=0.2)
        finally:
            runlock.release(fd)
        self.assertEqual(code, 1)


class TestTpslMove(EditCliCase):
    def in_trade(self, **kw):
        s = ter.limit_setup(status="in_trade", position_id="pos-1",
                            order_id="ord-1", entry_price=100.0,
                            target=110.0, **kw)
        self.broker.positions_list = [position()]
        self.broker.tpsl_rows = [tp_row(110.0)]
        return s

    def test_move_target_and_add_stop(self):
        self.write(self.in_trade())
        code, out = self.edit([("target", 120.0), ("stop", 95.0)])
        self.assertEqual(code, 0, out)
        got = self.read()
        self.assertEqual(got["target"], 120.0)
        self.assertEqual(got["stop"], 95.0)
        self.assertNotIn("pending_op", got)
        levels = {(r.get("tpPrice"), r.get("slPrice"))
                  for r in self.broker.tpsl_rows}
        self.assertIn(("120.0", None), levels)
        self.assertIn((None, "95.0"), levels)
        kinds = [c[0] for c in self.broker.calls]
        self.assertIn("cancel_tpsl_order", kinds)
        self.assertIn("place_tpsl", kinds)

    def test_remove_target(self):
        self.write(self.in_trade())
        code, out = self.edit([], ["target"])
        self.assertEqual(code, 0, out)
        self.assertNotIn("target", self.read())
        self.assertEqual(self.broker.tpsl_rows, [])

    def test_verify_failure_leaves_pending_op_and_old_file(self):
        self.write(self.in_trade())
        self.broker.verify_fail = True
        code, out = self.edit([("target", 120.0)])
        self.assertEqual(code, 2)
        got = self.read()
        self.assertEqual(got["target"], 110.0)  # not applied
        self.assertEqual(got["pending_op"]["kind"], "tpsl")
        self.assertEqual(got["pending_op"]["to"],
                         {"target": 120.0, "stop": "none"})

    def test_position_gone_refuses_and_clears(self):
        self.write(self.in_trade())
        self.broker.positions_list = []
        code, out = self.edit([("target", 120.0)])
        self.assertEqual(code, 1)
        got = self.read()
        self.assertEqual(got["target"], 110.0)
        self.assertNotIn("pending_op", got)
        self.assertIn("position is gone", out["reason"])

    def test_other_hedge_leg_rows_untouched(self):
        s = self.in_trade()
        self.broker.tpsl_rows.append(tp_row(50.0, pid="pos-2",
                                            rid="tp-hedge"))
        self.write(s)
        code, out = self.edit([("target", 120.0)])
        self.assertEqual(code, 0, out)
        self.assertIn("tp-hedge",
                      {r["id"] for r in self.broker.tpsl_rows})

    def test_ibkr_in_trade_target_refused(self):
        s = ter.limit_setup(venue="ibkr", status="in_trade",
                            position_id="pos-1", entry_price=100.0,
                            target=110.0)
        self.write(s)
        code, out = self.edit([("target", 120.0)])
        self.assertEqual(code, 1)
        self.assertIn("IBKR", out["reason"])
        # Other fields still edit on IBKR.
        code, out = self.edit([("note", "watching")])
        self.assertEqual(code, 0, out)

    def test_ibkr_resting_order_target_refused(self):
        self.write(ter.limit_setup(venue="ibkr", order_id="ord-1",
                                   target=110.0))
        code, out = self.edit([("target", 120.0)])
        self.assertEqual(code, 1)
        self.assertIn("IBKR", out["reason"])

    def test_waiting_resting_entry_records_replace_intent(self):
        self.write(ter.limit_setup(order_id="ord-1", limit_price=100.0,
                                   target=110.0))
        code, out = self.edit([("target", 120.0)])
        self.assertEqual(code, 0, out)
        got = self.read()
        self.assertEqual(got["target"], 120.0)
        self.assertEqual(got["pending_op"]["kind"], "replace_entry")
        self.assertEqual(self.broker.calls, [])  # monitor executes

    def test_limit_price_edit_records_move_intent(self):
        self.write(ter.limit_setup(order_id="ord-1", limit_price=99.0,
                                   target=110.0))
        code, out = self.edit([("limit_price", 97.0)])
        self.assertEqual(code, 0, out)
        got = self.read()
        self.assertEqual(got["limit_price"], 97.0)
        self.assertEqual(got["pending_op"]["kind"], "move_limit")
        self.assertEqual(got["pending_op"]["to"], 97.0)


class TestInTradeStopVsCurrent(EditCliCase):
    """Dec 15, 2026: in-trade stop validates against current
    price, not entry. A profit-locking stop sits between them."""

    def short_in_profit(self):
        s = ter.limit_setup(
            direction="short", status="in_trade", position_id="pos-1",
            order_id="ord-1", entry_price=47011.4, target=43250,
            exit={"price": 50900, "timeframe": "1d"})
        row = position(mark="44338", side="SELL", entry="47011.4")
        self.broker.positions_list = [row]
        self.broker.tpsl_rows = [tp_row(43250)]
        return s

    def test_short_profit_lock_stop_accepted_and_placed(self):
        self.write(self.short_in_profit())
        code, out = self.edit([("stop", 46750)])
        self.assertEqual(code, 0, out)
        self.assertEqual(self.read()["stop"], 46750)
        self.assertIn(("place_tpsl", 43250, 46750, "0.02"),
                      self.broker.calls)
        self.assertIn({"id": "sl-new", "positionId": "pos-1",
                       "slPrice": "46750.0", "slQty": "0.02",
                       "slStopType": "MARK_PRICE"},
                      self.broker.tpsl_rows)

    def test_short_stop_at_or_below_current_refused(self):
        for stop in (44338, 44000):
            with self.subTest(stop=stop):
                before = self.write(self.short_in_profit())
                code, out = self.edit([("stop", stop)])
                self.assertEqual(code, 1, out)
                self.assertIn("above current price", out["reason"])
                self.assertEqual(self.bytes(), before)

    def long_in_profit(self):
        s = ter.limit_setup(status="in_trade", position_id="pos-1",
                            order_id="ord-1", entry_price=100.0,
                            target=130.0)
        self.broker.positions_list = [position(mark="120")]
        self.broker.tpsl_rows = [tp_row(130.0)]
        return s

    def test_long_profit_lock_stop_accepted_and_placed(self):
        self.write(self.long_in_profit())
        code, out = self.edit([("stop", 110.0)])
        self.assertEqual(code, 0, out)
        self.assertEqual(self.read()["stop"], 110.0)
        self.assertIn(("place_tpsl", 130.0, 110.0, "0.02"),
                      self.broker.calls)

    def test_long_stop_at_or_above_current_refused(self):
        for stop in (120.0, 125.0):
            with self.subTest(stop=stop):
                before = self.write(self.long_in_profit())
                code, out = self.edit([("stop", stop)])
                self.assertEqual(code, 1, out)
                self.assertIn("below current price", out["reason"])
                self.assertEqual(self.bytes(), before)

    def test_live_shape_row_profit_lock_accepted(self):
        # Verbatim live payload values (Dec 15, 2026): no markPrice
        # field; derived mark = 47011.4 - 55.14288/0.0208 = 44360.3.
        s = self.short_in_profit()
        row = {"positionId": "pos-1", "symbol": "BTCUSDT",
               "marginCoin": "USDT", "qty": "0.0208",
               "entryValue": "977.83712", "side": "SELL",
               "marginMode": "CROSS", "positionMode": "HEDGE",
               "leverage": 50, "fee": "0", "funding": "0",
               "realizedPNL": "0", "margin": "19.5567424",
               "unrealizedPNL": "55.14288", "liqPrice": "0",
               "avgOpenPrice": "47011.4", "marginRate": "0",
               "ctime": "0", "mtime": "0", "subAccountId": "0"}
        self.assertNotIn("markPrice", row)
        self.broker.positions_list = [row]
        self.write(s)
        code, out = self.edit([("stop", 46750)])
        self.assertEqual(code, 0, out)
        self.assertEqual(self.read()["stop"], 46750)

    def test_unusable_position_row_refuses_no_fallback(self):
        # Derived mark guards: any unusable input refuses loudly
        # rather than comparing against entry.
        for mutate in (
                lambda r: r.update(unrealizedPNL="n/a"),
                lambda r: r.update(qty="0"),
                lambda r: r.pop("avgOpenPrice"),
                lambda r: r.pop("unrealizedPNL")):
            with self.subTest(mutate=mutate):
                s = self.short_in_profit()
                mutate(self.broker.positions_list[0])
                before = self.write(s)
                code, out = self.edit([("stop", 46750)])
                self.assertEqual(code, 1, out)
                self.assertIn("current price unavailable",
                              out["reason"])
                self.assertEqual(self.bytes(), before)

    def test_current_price_unavailable_refuses_no_fallback(self):
        before = self.write(self.short_in_profit())
        self.broker.positions_list = []
        code, out = self.edit([("stop", 46750)])
        self.assertEqual(code, 1, out)
        self.assertIn("current price unavailable", out["reason"])
        self.assertEqual(self.bytes(), before)

    def test_watching_stop_validation_unchanged(self):
        # Watching short: stop must sit above the entry reference,
        # exactly as before; no venue fetch happens.
        s = ter.limit_setup(direction="short", limit_price=47000.0,
                            target=44000,
                            exit={"price": 50900, "timeframe": "1d"})
        before = self.write(s)
        code, out = self.edit([("stop", 46750)])
        self.assertEqual(code, 1, out)
        self.assertIn("wrong side", out["reason"])
        self.assertEqual(self.bytes(), before)
        self.assertEqual(self.broker.calls, [])


class TestRepair(EditCliCase):
    def pending_tpsl(self, **kw):
        s = ter.limit_setup(status="in_trade", position_id="pos-1",
                            order_id="ord-1", entry_price=100.0,
                            target=110.0, **kw)
        s["pending_op"] = {"kind": "tpsl", "from": {"target": 110.0},
                           "to": {"target": 120.0},
                           "recorded_at": "2026-12-11T22:00:00-08:00"}
        self.broker.positions_list = [position()]
        return s

    def test_crash_after_cancel_places_and_clears(self):
        s = self.pending_tpsl()
        self.broker.tpsl_rows = []  # cancelled, crash before place
        ctx = self.ctx(s)
        self.assertIsNone(edit_ops.repair_pending_op(ctx, s))
        self.assertNotIn("pending_op", s)
        self.assertEqual(s["target"], 120.0)
        self.assertEqual([r["tpPrice"] for r in self.broker.tpsl_rows],
                         ["120.0"])
        self.assertTrue(any("TP/SL edit confirmed" in n
                            for n in ctx.main_notes))

    def test_already_moved_clears_without_duplicating(self):
        s = self.pending_tpsl()
        self.broker.tpsl_rows = [tp_row(120.0)]
        ctx = self.ctx(s)
        self.assertIsNone(edit_ops.repair_pending_op(ctx, s))
        self.assertNotIn("pending_op", s)
        kinds = [c[0] for c in self.broker.calls]
        self.assertNotIn("place_tpsl", kinds)
        self.assertNotIn("cancel_tpsl_order", kinds)

    def test_position_gone_clears(self):
        s = self.pending_tpsl()
        self.broker.positions_list = []
        ctx = self.ctx(s)
        self.assertIsNone(edit_ops.repair_pending_op(ctx, s))
        self.assertNotIn("pending_op", s)
        # Intended levels not applied: close classification reads the
        # levels that were resting when the position closed.
        self.assertEqual(s["target"], 110.0)

    def test_unalignable_flags_needs_agent_and_stays(self):
        s = self.pending_tpsl()
        self.broker.tpsl_rows = [tp_row(110.0)]
        self.broker.verify_fail = True
        ctx = self.ctx(s)
        with self.assertRaises(store.SetupError) as cm:
            edit_ops.repair_pending_op(ctx, s)
        self.assertIn("NEEDS AGENT", str(cm.exception))
        self.assertIn("pending_op", s)

    def test_unknown_pending_op_kind_flags(self):
        s = self.pending_tpsl()
        s["pending_op"] = {"kind": "mystery"}
        with self.assertRaises(store.SetupError):
            edit_ops.repair_pending_op(self.ctx(s), s)
        self.assertIn("pending_op", s)

    def test_move_limit_repair_moves_resting_order(self):
        s = ter.limit_setup(order_id="ord-1", limit_price=97.0,
                            target=110.0)
        s["pending_op"] = {"kind": "move_limit", "from": 99.0,
                           "to": 97.0,
                           "recorded_at": "2026-12-11T22:00:00-08:00"}
        self.broker.place_result = "ord-2"
        ctx = self.ctx(s)
        self.assertEqual(edit_ops.repair_pending_op(ctx, s), "watching")
        self.assertNotIn("pending_op", s)
        self.assertEqual(s["order_id"], "ord-2")
        self.assertEqual(self.broker.placed_with[-1][0], 97.0)

    def test_replace_entry_repair_replaces_with_new_tpsl(self):
        s = ter.limit_setup(order_id="ord-1", limit_price=99.0,
                            target=120.0)
        s["pending_op"] = {"kind": "replace_entry",
                           "from": {"target": 110.0},
                           "to": {"target": 120.0},
                           "recorded_at": "2026-12-11T22:00:00-08:00"}
        self.broker.place_result = "ord-2"
        ctx = self.ctx(s)
        self.assertEqual(edit_ops.repair_pending_op(ctx, s), "watching")
        self.assertNotIn("pending_op", s)
        # Re-placed at the same entry price carrying the new target.
        self.assertEqual(self.broker.placed_with[-1], (99.0, 120.0, 'none'))

    def test_entry_filled_before_move_reconciles_tpsl(self):
        s = ter.limit_setup(order_id="ord-1", limit_price=97.0,
                            target=120.0)
        s["pending_op"] = {"kind": "move_limit", "from": 99.0,
                           "to": 97.0,
                           "recorded_at": "2026-12-11T22:00:00-08:00"}
        self.broker.order_details = {"ord-1": {"status": "FILLED"}}
        self.broker.positions_list = [position()]
        self.broker.tpsl_rows = [tp_row(110.0)]  # old attached TP
        ctx = self.ctx(s)
        ctx.checker_cache[self.path] = ter.checker_out("no_trigger", 97.0)
        self.assertEqual(edit_ops.repair_pending_op(ctx, s), "in_trade")
        self.assertNotIn("pending_op", s)
        self.assertEqual([r["tpPrice"] for r in self.broker.tpsl_rows],
                         ["120.0"])

    def test_monitor_process_setup_repairs_before_manage(self):
        s = self.pending_tpsl()
        s["exit"] = {"price": 90.0, "timeframe": "1d"}
        self.broker.tpsl_rows = [tp_row(120.0)]  # already aligned
        ctx = self.ctx(s)
        out = ter.checker_out("no_trigger", 105.0)
        out["exit_hit"] = False
        ctx.checker_cache[self.path] = out
        status = monitor.process_setup(ctx, s, self.path)
        self.assertEqual(status, "in_trade")
        self.assertNotIn("pending_op", s)
        self.assertEqual(s["target"], 120.0)


class TestCliSubprocess(EditCliCase):
    def live_path(self):
        # Batch F item 18: the CLI only edits under
        # data/setups/<venue>/; subprocess tests use that layout
        # under a temp repo root.
        d = os.path.join(self.dir, "data", "setups", "bitunix")
        os.makedirs(d, exist_ok=True)
        self.path = os.path.join(d, "s.json")
        return self.path

    def test_cli_json_result_and_exit_code(self):
        self.live_path()
        self.write(ter.limit_setup(target=110.0,
                                   exit={"price": 90.0,
                                         "timeframe": "1d"}))
        proc = subprocess.run(
            [sys.executable,
             os.path.join(os.path.dirname(HERE), "edit_setup.py"),
             self.path, "--set", "exit.price=88",
             "--set", "category=reps", "--repo-root", self.dir,
             "--lock-dir", self.lock_dir, "--lock-timeout", "5"],
            capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        out = json.loads(proc.stdout)
        self.assertEqual(out["result"], "edited")
        self.assertEqual(self.read()["exit"]["price"], 88)
        self.assertEqual(self.read()["category"], "reps")

    def test_cli_refusal_exit_code(self):
        self.live_path()
        self.write(ter.limit_setup())
        proc = subprocess.run(
            [sys.executable,
             os.path.join(os.path.dirname(HERE), "edit_setup.py"),
             self.path, "--set", "status=in_trade",
             "--repo-root", self.dir,
             "--lock-dir", self.lock_dir, "--lock-timeout", "5"],
            capture_output=True, text=True)
        self.assertEqual(proc.returncode, 1, proc.stderr)
        out = json.loads(proc.stdout)
        self.assertEqual(out["result"], "refused")
        self.assertIn("status", out["reason"])


if __name__ == "__main__":
    unittest.main()
