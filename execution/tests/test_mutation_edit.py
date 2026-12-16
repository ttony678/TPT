"""Mutation-killing tests for lib/edit.py (audit survivors).

Each test pins a boundary, membership, index, or formula whose
mutation survived the existing suite: line-slope reconciliation
(recompute formula, bar count, venue branch, explicit-slope
membership, exit.line root), pending_op entry-move repair
(placement-intent kind membership, replace_entry kind check,
desired[0]/desired[1] TP/SL order, status returns), and value
validation (margin_mode membership, short target/stop equality,
positive boundary). All venue contact is the stateful FakeBroker
from test_edit_cli; no network.
"""

import json
import math
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(os.path.dirname(HERE)))  # execution/

from _harness import load_monitor, make_ctx  # noqa: E402
import test_edit_cli as tec  # noqa: E402
import test_entry_refactor as ter  # noqa: E402

monitor = load_monitor()
import edit as edit_ops  # noqa: E402

NOW = tec.NOW
# Anchors 47000 -> 51700 over 2026-12-09 00:00 to 2026-12-10 00:00:
# 6 bars on 4h, 2 bars on 1d (Dec 9 to Dec 11). log(51700/47000)
# is log(1.1), nonzero and bars != 1, so division-vs-multiplication
# mutations in both the bar count and the slope formula show.
SLOPE_6_BARS = math.log(51700.0 / 47000.0) / 6.0


def line_cfg(p2=51700.0, t2="2026-12-10 00:00", slope=0.0):
    return {"kind": "ray", "scale": "log",
            "anchor1": {"price": 47000.0, "time_utc": "2026-12-09 00:00"},
            "anchor2": {"price": p2, "time_utc": t2},
            "log_slope_per_bar": slope}


def position(qty="0.02", avg="97"):
    return {"positionId": "pos-1", "side": "BUY", "qty": qty,
            "avgOpenPrice": avg, "leverage": 5, "marginMode": "CROSS",
            "unrealizedPNL": "0", "symbol": "BTCUSDT"}


def tpsl_rows(tp=110.0, sl=95.0, qty="0.02"):
    return [{"id": "tp-1", "positionId": "pos-1",
             "tpPrice": str(tp), "tpQty": qty,
             "tpStopType": "LAST_PRICE"},
            {"id": "sl-1", "positionId": "pos-1",
             "slPrice": str(sl), "slQty": qty,
             "slStopType": "MARK_PRICE"}]


class RepairCase(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="tpt-mut-edit-")
        self.path = os.path.join(self.dir, "s.json")
        self.broker = tec.StatefulBroker()

    def ctx(self, setup, dry_run=False, checker=None):
        ctx = make_ctx(now=NOW, dry_run=dry_run)
        ctx.brokers["bitunix"] = self.broker
        ctx.brokers["ibkr"] = self.broker
        ctx.setup_paths = {setup["id"]: self.path}
        with open(self.path, "w") as f:
            json.dump(setup, f)
        # Pairing (anchor check) passes; the checker output the
        # repair itself reads comes from checker_cache below.
        ctx.checker_mock = {setup["id"] + ":anchor-check":
                            {"status": "anchor_ok"}}
        ctx.checker_cache = {}
        if checker is not None:
            ctx.checker_cache[self.path] = checker
        return ctx

    def place_tpsl_calls(self):
        return [c for c in self.broker.calls if c[0] == "place_tpsl"]

    def resting_levels(self):
        return sorted(((r.get("tpPrice"), r.get("slPrice"))
                       for r in self.broker.tpsl_rows), key=repr)


class TestLineSlopeReconcile(unittest.TestCase):
    def test_bitunix_anchor_edit_recomputes_slope_exactly(self):
        s = ter.line_setup()  # flat 47000 anchors, slope 0, 4h
        new, changes = edit_ops.apply_edits(s, [
            ("line.anchor2.price", 51700.0),
            ("line.anchor2.time_utc", "2026-12-10 00:00")], [])
        self.assertAlmostEqual(new["line"]["log_slope_per_bar"],
                               SLOPE_6_BARS, places=15)
        slope_changes = [c for c in changes
                         if c["field"] == "line.log_slope_per_bar"]
        self.assertEqual(len(slope_changes), 1)
        self.assertEqual(slope_changes[0]["old"], 0.0)
        self.assertAlmostEqual(slope_changes[0]["new"], SLOPE_6_BARS,
                               places=15)
        # Original setup untouched (apply_edits is pure).
        self.assertEqual(s["line"]["log_slope_per_bar"], 0.0)

    def test_bitunix_anchor_edit_downward_slope_negative(self):
        # p2 < p1: sign of the log ratio must survive.
        s = ter.line_setup()
        new, _ = edit_ops.apply_edits(s, [
            ("line.anchor2.price", 47000.0 / 1.1),
            ("line.anchor2.time_utc", "2026-12-10 00:00")], [])
        self.assertAlmostEqual(new["line"]["log_slope_per_bar"],
                               -SLOPE_6_BARS, places=15)

    def test_bitunix_nested_explicit_disagreeing_slope_refused(self):
        s = ter.line_setup()
        with self.assertRaises(edit_ops.EditRefused) as cm:
            edit_ops.apply_edits(s, [
                ("line.anchor2.price", 51700.0),
                ("line.anchor2.time_utc", "2026-12-10 00:00"),
                ("line.log_slope_per_bar", 0.5)], [])
        self.assertIn("disagrees", str(cm.exception))

    def test_bitunix_nested_explicit_agreeing_slope_accepted(self):
        s = ter.line_setup()
        new, _ = edit_ops.apply_edits(s, [
            ("line.anchor2.price", 51700.0),
            ("line.anchor2.time_utc", "2026-12-10 00:00"),
            ("line.log_slope_per_bar", SLOPE_6_BARS)], [])
        self.assertAlmostEqual(new["line"]["log_slope_per_bar"],
                               SLOPE_6_BARS, places=15)

    def test_bitunix_whole_line_disagreeing_slope_refused(self):
        # Whole-line replacement: the slope inside the object is
        # explicit and must agree with its own anchors.
        s = ter.line_setup()
        with self.assertRaises(edit_ops.EditRefused) as cm:
            edit_ops.apply_edits(s, [("line", line_cfg(slope=0.0))], [])
        self.assertIn("disagrees", str(cm.exception))
        new, _ = edit_ops.apply_edits(
            s, [("line", line_cfg(slope=SLOPE_6_BARS))], [])
        self.assertAlmostEqual(new["line"]["log_slope_per_bar"],
                               SLOPE_6_BARS, places=15)

    def test_bitunix_slope_only_edit_checked_against_anchors(self):
        # No anchor change, but an explicit slope edit still
        # reconciles: a stale slope cannot be written directly.
        s = ter.line_setup()  # flat anchors, true slope 0
        with self.assertRaises(edit_ops.EditRefused):
            edit_ops.apply_edits(
                s, [("line.log_slope_per_bar", 0.01)], [])
        new, _ = edit_ops.apply_edits(
            s, [("line.log_slope_per_bar", 0.0)], [])
        self.assertEqual(new["line"]["log_slope_per_bar"], 0.0)

    def test_bitunix_non_anchor_line_edit_leaves_slope(self):
        s = ter.line_setup()
        new, changes = edit_ops.apply_edits(
            s, [("line.kind", "trendline")], [])
        self.assertEqual(new["line"]["kind"], "trendline")
        self.assertEqual(new["line"]["log_slope_per_bar"], 0.0)
        self.assertEqual([c["field"] for c in changes], ["line.kind"])

    def test_exit_line_anchor_edit_recomputes_slope(self):
        # field is "exit.line": the root is exit, not line. A
        # root-index mutation skips this reconciliation entirely.
        s = ter.limit_setup(exit={"line": line_cfg(
            p2=47000.0, t2="2026-12-11 00:00"), "timeframe": "1d"})
        new, changes = edit_ops.apply_edits(
            s, [("exit.line.anchor2.price", 51700.0)], [])
        # 2 bars on 1d: log(1.1) / 2.
        self.assertAlmostEqual(
            new["exit"]["line"]["log_slope_per_bar"],
            math.log(51700.0 / 47000.0) / 2.0, places=15)
        self.assertIn("exit.line.log_slope_per_bar",
                      [c["field"] for c in changes])

    def test_line_limit_anchor_edit_recomputes_slope(self):
        s = ter.ll_setup()
        new, _ = edit_ops.apply_edits(s, [
            ("line_limit.anchor2.price", 51700.0),
            ("line_limit.anchor2.time_utc", "2026-12-10 00:00")], [])
        self.assertAlmostEqual(
            new["line_limit"]["log_slope_per_bar"],
            SLOPE_6_BARS, places=15)

    def test_unrelated_edit_does_not_reconcile_line(self):
        # A stale slope already in the file is not this edit's
        # business when no line root is edited.
        s = ter.line_setup()
        s["line"] = line_cfg(slope=0.5)
        new, _ = edit_ops.apply_edits(s, [("note", "hi")], [])
        self.assertEqual(new["line"]["log_slope_per_bar"], 0.5)

    def test_ibkr_anchor_edit_without_slope_refused(self):
        s = ter.line_setup(venue="ibkr")
        with self.assertRaises(edit_ops.EditRefused) as cm:
            edit_ops.apply_edits(s, [
                ("line.anchor2.price", 51700.0),
                ("line.anchor2.time_utc", "2026-12-10 00:00")], [])
        self.assertIn("without log_slope_per_bar", str(cm.exception))

    def test_ibkr_anchor_edit_with_supplied_slope_kept_verbatim(self):
        # CME bars skip halts: the supplied slope is trusted as
        # recomputed from bars, even when wall-time division
        # would give a different number.
        s = ter.line_setup(venue="ibkr")
        new, _ = edit_ops.apply_edits(s, [
            ("line.anchor2.price", 51700.0),
            ("line.anchor2.time_utc", "2026-12-10 00:00"),
            ("line.log_slope_per_bar", 0.5)], [])
        self.assertEqual(new["line"]["log_slope_per_bar"], 0.5)
        self.assertEqual(new["line"]["anchor2"]["price"], 51700.0)

    def test_ibkr_whole_line_with_slope_accepted(self):
        s = ter.line_setup(venue="ibkr")
        new, _ = edit_ops.apply_edits(
            s, [("line", line_cfg(slope=0.5))], [])
        self.assertEqual(new["line"]["log_slope_per_bar"], 0.5)

    def test_ibkr_slope_only_and_kind_only_edits_accepted(self):
        s = ter.line_setup(venue="ibkr")
        new, _ = edit_ops.apply_edits(
            s, [("line.log_slope_per_bar", 0.01)], [])
        self.assertEqual(new["line"]["log_slope_per_bar"], 0.01)
        new, _ = edit_ops.apply_edits(
            s, [("line.kind", "trendline")], [])
        self.assertEqual(new["line"]["kind"], "trendline")
        self.assertEqual(new["line"]["log_slope_per_bar"], 0.0)


class TestValueValidationBoundaries(unittest.TestCase):
    def test_margin_mode_membership_both_directions(self):
        s = ter.limit_setup()
        for good in ("CROSS", "ISOLATED", None):
            with self.subTest(good=good):
                new, _ = edit_ops.apply_edits(
                    s, [("margin_mode", good)], [])
                self.assertEqual(new["margin_mode"], good)
        for bad in ("PORTFOLIO", "cross", "isolated", "", 5):
            with self.subTest(bad=bad):
                with self.assertRaises(edit_ops.EditRefused) as cm:
                    edit_ops.apply_edits(s, [("margin_mode", bad)], [])
                self.assertIn("margin_mode", str(cm.exception))

    def test_positive_boundary_zero_refused(self):
        # size has no target/stop side check to mask a zero.
        s = ter.limit_setup()
        for bad in (0, 0.0, -1, "0.02", True, None):
            with self.subTest(bad=bad):
                with self.assertRaises(edit_ops.EditRefused):
                    edit_ops.apply_edits(s, [("size", bad)], [])
        new, _ = edit_ops.apply_edits(s, [("size", 0.001)], [])
        self.assertEqual(new["size"], 0.001)

    def test_short_target_equal_stop_refused_no_reference(self):
        # Line entry carries no reference price, so the
        # target-vs-stop ordering is the only check: equality
        # is wrong-side for a short (target must be below stop).
        s = ter.line_setup(direction="short", target=45000.0)
        with self.assertRaises(edit_ops.EditRefused):
            edit_ops.apply_edits(
                s, [("target", 45000.0), ("stop", 45000.0)], [])
        with self.assertRaises(edit_ops.EditRefused):
            edit_ops.apply_edits(
                s, [("target", 46000.0), ("stop", 45000.0)], [])
        new, _ = edit_ops.apply_edits(
            s, [("target", 44999.0), ("stop", 45000.0)], [])
        self.assertEqual(new["target"], 44999.0)
        self.assertEqual(new["stop"], 45000.0)

    def test_long_target_equal_stop_refused_no_reference(self):
        s = ter.line_setup(direction="long", target=50000.0)
        with self.assertRaises(edit_ops.EditRefused):
            edit_ops.apply_edits(
                s, [("target", 45000.0), ("stop", 45000.0)], [])
        new, _ = edit_ops.apply_edits(
            s, [("target", 45001.0), ("stop", 45000.0)], [])
        self.assertEqual(new["target"], 45001.0)


class TestRepairEntryMove(RepairCase):
    def test_in_trade_pending_move_replaces_tpsl_exact_levels(self):
        # desired[0] is target, desired[1] is stop: distinct
        # values on both sides so an index swap cannot verify.
        self.broker.positions_list = [position(avg="100")]
        self.broker.tpsl_rows = tpsl_rows(110.0, 95.0)
        s = ter.limit_setup(
            status="in_trade", order_id="ord-1", position_id="pos-1",
            entry_price=100.0, limit_price=97.0, target=120.0,
            stop=90.0,
            pending_op={"kind": "move_limit", "from": 99.0, "to": 97.0})
        self.assertIsNone(edit_ops.repair_pending_op(self.ctx(s), s))
        self.assertNotIn("pending_op", s)
        self.assertEqual(self.place_tpsl_calls(),
                         [("place_tpsl", 120.0, 90.0, "0.02")])
        self.assertEqual(self.resting_levels(),
                         [("120.0", None), (None, "90.0")])

    def test_dry_run_repair_returns_watching_and_keeps_pending(self):
        s = ter.limit_setup(
            order_id="ord-1", limit_price=97.0, target=120.0, stop=90.0,
            pending_op={"kind": "move_limit", "from": 99.0, "to": 97.0})
        ctx = self.ctx(s, dry_run=True)
        self.assertEqual(edit_ops.repair_pending_op(ctx, s), "watching")
        self.assertIn("pending_op", s)
        self.assertEqual(self.broker.calls, [])
        self.assertEqual(len(ctx.dry_run_actions), 1)
        self.assertIn("move_limit", ctx.dry_run_actions[0]["action"])

    def test_terminal_setup_pending_cleared_status_returned(self):
        s = ter.limit_setup(
            status="closed_other", order_id="ord-1", limit_price=97.0,
            target=120.0, stop=90.0,
            pending_op={"kind": "move_limit", "from": 99.0, "to": 97.0})
        self.assertEqual(edit_ops.repair_pending_op(self.ctx(s), s),
                         "closed_other")
        self.assertNotIn("pending_op", s)
        self.assertEqual(self.broker.calls, [])

    def _adopted_setup(self, intent_kind, row_status):
        row = {"orderId": "ord-2", "status": row_status,
               "symbol": "BTCUSDT", "side": "BUY",
               "qty": "0.02", "price": "97"}
        if row_status == "FILLED":
            row["tradeQty"] = "0.02"
        self.broker.client_orders = {"cid-1": row}
        self.broker.order_details = {
            "ord-1": {"status": "CANCELED"},
            "ord-2": {"status": row_status,
                      "tradeQty": row.get("tradeQty", "0")}}
        return ter.limit_setup(
            order_id="ord-1", limit_price=97.0, target=120.0, stop=90.0,
            pending_op={"kind": "move_limit", "from": 99.0, "to": 97.0},
            placement_intent={"kind": intent_kind,
                              "client_id": "cid-1",
                              "price": 97.0, "qty": 0.02},
            placement_seq=1)

    def test_adopted_replacement_intent_satisfies_pending_move(self):
        # move_limit / replace_limit intents are the replacement
        # itself: adopted resting, the pending move is done with
        # no cancel and no second placement.
        for kind in ("move_limit", "replace_limit"):
            with self.subTest(kind=kind):
                self.setUp()
                self.broker.place_result = "ord-3"
                s = self._adopted_setup(kind, "NEW_")
                self.assertEqual(
                    edit_ops.repair_pending_op(self.ctx(s), s),
                    "watching")
                self.assertEqual(s["order_id"], "ord-2")
                self.assertNotIn("pending_op", s)
                self.assertNotIn("placement_intent", s)
                names = [c[0] for c in self.broker.calls]
                self.assertNotIn("place_limit", names)
                self.assertNotIn("cancel_order", names)

    def test_adopted_entry_intent_does_not_satisfy_pending_move(self):
        # A plain entry intent is the resting order, not the
        # replacement: repair proceeds and re-places it at the
        # pending move's price.
        self.broker.place_result = "ord-3"
        s = self._adopted_setup("limit", "NEW_")
        self.assertEqual(edit_ops.repair_pending_op(self.ctx(s), s),
                         "watching")
        self.assertEqual(s["order_id"], "ord-3")
        self.assertNotIn("pending_op", s)
        self.assertEqual(self.broker.placed_with, [(97.0, 120.0, 90.0)])

    def test_adopted_filled_replacement_in_trade_tpsl_exact(self):
        # The replacement filled before repair: transition
        # in_trade and converge TP/SL to the file's target/stop
        # exactly (desired[0]/desired[1], distinct values).
        self.broker.positions_list = [position(avg="97")]
        self.broker.tpsl_rows = tpsl_rows(110.0, 95.0)
        s = self._adopted_setup("move_limit", "FILLED")
        ctx = self.ctx(s, checker=ter.checker_out("no_trigger", 97.0))
        self.assertEqual(edit_ops.repair_pending_op(ctx, s), "in_trade")
        self.assertNotIn("pending_op", s)
        self.assertEqual(s["order_id"], "ord-2")
        self.assertEqual(s["position_id"], "pos-1")
        self.assertEqual(self.place_tpsl_calls(),
                         [("place_tpsl", 120.0, 90.0, "0.02")])
        self.assertEqual(self.resting_levels(),
                         [("120.0", None), (None, "90.0")])

    def test_adopted_cancelled_replacement_returns_trigger_failed(self):
        s = self._adopted_setup("move_limit", "CANCELED")
        self.assertEqual(edit_ops.repair_pending_op(self.ctx(s), s),
                         "trigger_failed")
        self.assertNotIn("pending_op", s)
        self.assertEqual(self.place_tpsl_calls(), [])

    def _partial_repair(self, op):
        # Partial fill recorded, remainder resting. The partial
        # position read lags the re-place (not visible to the
        # move's old-order check, visible right after), which is
        # the convergence window the post-move reconcile covers.
        broker = self.broker
        real_place = broker.place_limit

        def place_then_position_visible(ctx, setup, price=None,
                                        qty=None, client_id=None):
            result = real_place(ctx, setup, price=price, qty=qty,
                                client_id=client_id)
            broker.positions_list = [position(qty="0.01", avg="99")]
            return result

        broker.place_limit = place_then_position_visible
        broker.place_result = "ord-2"
        broker.positions_list = []
        broker.order_details = {
            "ord-1": {"status": "PART_FILLED", "tradeQty": "0.01"}}
        broker.tpsl_rows = tpsl_rows(110.0, 95.0, qty="0.01")
        return ter.limit_setup(
            order_id="ord-1", limit_price=99.0, target=120.0, stop=90.0,
            filled_qty=0.01, position_id="pos-1", pending_op=op)

    def test_replace_entry_partial_reconciles_filled_part_tpsl(self):
        s = self._partial_repair(
            {"kind": "replace_entry",
             "from": {"target": 110.0, "stop": 95.0},
             "to": {"target": 120.0, "stop": 90.0}})
        self.assertEqual(edit_ops.repair_pending_op(self.ctx(s), s),
                         "watching")
        self.assertEqual(s["order_id"], "ord-2")
        self.assertNotIn("pending_op", s)
        # Remainder re-placed carrying the new levels, and the
        # filled part's resting TP/SL converged to them too.
        self.assertEqual(self.broker.placed_with, [(99.0, 120.0, 90.0)])
        self.assertEqual(self.place_tpsl_calls(),
                         [("place_tpsl", 120.0, 90.0, "0.01")])
        self.assertEqual(self.resting_levels(),
                         [("120.0", None), (None, "90.0")])

    def test_move_limit_partial_does_not_touch_filled_part_tpsl(self):
        # A price move changes no TP/SL: the filled part's
        # resting levels are already the file's and stay put.
        s = self._partial_repair(
            {"kind": "move_limit", "from": 101.0, "to": 99.0})
        self.assertEqual(edit_ops.repair_pending_op(self.ctx(s), s),
                         "watching")
        self.assertEqual(s["order_id"], "ord-2")
        self.assertNotIn("pending_op", s)
        self.assertEqual(self.broker.placed_with, [(99.0, 120.0, 90.0)])
        self.assertEqual(self.place_tpsl_calls(), [])
        self.assertEqual(self.resting_levels(),
                         [("110.0", None), (None, "95.0")])

    def test_result_terminal_clears_pending_returns_status(self):
        # Line-limit re-place priced past the target closes the
        # setup: pending_op clears, terminal status returns.
        s = ter.ll_setup(
            target=120.0, stop=90.0, line_limit_price=99.0,
            pending_op={"kind": "replace_entry",
                        "from": {"target": 110.0, "stop": 95.0},
                        "to": {"target": 120.0, "stop": 90.0}})
        ctx = self.ctx(s, checker=ter.checker_out(
            "no_trigger", 105.0, line_limit_price=130.0))
        self.assertEqual(edit_ops.repair_pending_op(ctx, s),
                         "closed_past_target")
        self.assertNotIn("pending_op", s)
        self.assertEqual(self.broker.placed_with, [])

    def test_result_in_trade_clears_pending_returns_status(self):
        # Remainder already fully filled across orders: the move
        # adopts in_trade instead of re-placing.
        self.broker.positions_list = [position(qty="0.02", avg="99")]
        s = ter.ll_setup(
            target=120.0, stop=90.0, line_limit_price=99.0,
            filled_qty=0.02, position_id="pos-1",
            pending_op={"kind": "replace_entry",
                        "from": {"target": 110.0, "stop": 95.0},
                        "to": {"target": 120.0, "stop": 90.0}})
        ctx = self.ctx(s, checker=ter.checker_out(
            "no_trigger", 105.0, line_limit_price=99.0))
        self.assertEqual(edit_ops.repair_pending_op(ctx, s), "in_trade")
        self.assertNotIn("pending_op", s)
        self.assertEqual(self.broker.placed_with, [])

    def test_retryable_result_keeps_pending_returns_watching(self):
        # Cancel took, re-place failed ambiguously: pending_op
        # stays for the next run, status stays watching.
        self.broker.place_error = "venue timeout"
        s = ter.limit_setup(
            order_id="ord-1", limit_price=97.0, target=120.0, stop=90.0,
            pending_op={"kind": "move_limit", "from": 99.0, "to": 97.0})
        self.assertEqual(edit_ops.repair_pending_op(self.ctx(s), s),
                         "watching")
        self.assertIn("pending_op", s)
        self.assertNotIn("order_id", s)


if __name__ == "__main__":
    unittest.main()
