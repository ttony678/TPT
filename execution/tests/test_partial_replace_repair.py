"""Partial-fill replace_entry repair (Dec 13, 2026 audit follow-up).

The bug: replace_entry repair on a partially filled setup whose
partial position is VISIBLE returned in_trade and cleared
pending_op without cancelling/re-placing the resting remainder or
moving the filled part's TP/SL, so the edited levels were silently
lost and the remainder rested under the old TP/SL. Cause:
placement.old_order_state returned "filled" whenever a recorded
position existed, without distinguishing partial (remainder still
resting) from fully filled.

These tests pin the visible-position shape (the older partial
repair tests hid the position during the move), the ambiguous
quantity wedge, fully-filled/gone behavior, the expiry caller of
old_order_state, IBKR fail-closed, and a combined edit CLI edit on
a partial. All venue contact is the stateful FakeBroker from
test_edit_cli; no network.
"""

import json
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(os.path.dirname(HERE)))  # execution/

from _harness import load_lib, load_monitor  # noqa: E402
import test_edit_cli as tec  # noqa: E402
import test_entry_refactor as ter  # noqa: E402
from test_mutation_edit import RepairCase, position, tpsl_rows  # noqa: E402

monitor = load_monitor()
import edit as edit_ops  # noqa: E402
import edit_setup  # noqa: E402

store = load_lib("setup")
position_mgr = load_lib("position")

REPLACE_OP = {"kind": "replace_entry",
              "from": {"target": 110.0, "stop": 95.0},
              "to": {"target": 120.0, "stop": 90.0}}


class PartialReplaceRepairTests(RepairCase):
    def partial_setup(self, detail, filled_qty=0.01, **overrides):
        """Size 0.02, 0.01 filled and VISIBLE as a position carrying
        the old TP/SL (110/95), remainder resting as ord-1, file
        already carrying the edited levels (120/90)."""
        self.broker.place_result = "ord-2"
        self.broker.positions_list = [position(qty="0.01", avg="99")]
        self.broker.order_details = {"ord-1": detail}
        self.broker.tpsl_rows = tpsl_rows(110.0, 95.0, qty="0.01")
        fields = dict(order_id="ord-1", limit_price=99.0,
                      target=120.0, stop=90.0,
                      filled_qty=filled_qty, position_id="pos-1",
                      pending_op=dict(REPLACE_OP))
        fields.update(overrides)
        return ter.limit_setup(**fields)

    def place_limit_calls(self):
        return [c for c in self.broker.calls if c[0] == "place_limit"]

    def test_visible_partial_replaces_remainder_and_moves_tpsl(self):
        s = self.partial_setup({"status": "PART_FILLED", "qty": "0.02",
                                "tradeQty": "0.01"})
        self.assertEqual(edit_ops.repair_pending_op(self.ctx(s), s),
                         "watching")
        self.assertNotIn("pending_op", s)
        self.assertEqual(s["order_id"], "ord-2")
        # Remainder cancelled, then re-placed at the remainder qty
        # only, carrying the edited levels.
        names = [c[0] for c in self.broker.calls]
        self.assertLess(names.index("cancel_order"),
                        names.index("place_limit"))
        self.assertEqual(self.place_limit_calls(),
                         [("place_limit", s["id"], 99.0, 0.01)])
        self.assertEqual(self.broker.placed_with, [(99.0, 120.0, 90.0)])
        # Filled part's resting TP/SL converged to the edited
        # levels at the filled quantity.
        self.assertEqual(self.place_tpsl_calls(),
                         [("place_tpsl", 120.0, 90.0, "0.01")])
        self.assertEqual(self.resting_levels(),
                         [("120.0", None), (None, "90.0")])
        self.assertEqual(s["filled_qty"], 0.01)
        self.assertEqual(s["filled_qty_base"], 0.01)

    def test_visible_partial_remainder_order_unfilled_moves(self):
        # Prior partial (base 0.01), remainder order resting
        # unfilled (NEW_, tradeQty 0), position visible: still a
        # partial, the remainder moves at 0.01, never in_trade.
        s = self.partial_setup({"status": "NEW_", "qty": "0.01",
                                "tradeQty": "0"},
                               filled_qty_base=0.01)
        self.assertEqual(edit_ops.repair_pending_op(self.ctx(s), s),
                         "watching")
        self.assertNotIn("pending_op", s)
        self.assertEqual(s["order_id"], "ord-2")
        self.assertEqual(self.place_limit_calls(),
                         [("place_limit", s["id"], 99.0, 0.01)])
        self.assertEqual(self.place_tpsl_calls(),
                         [("place_tpsl", 120.0, 90.0, "0.01")])
        self.assertEqual(self.resting_levels(),
                         [("120.0", None), (None, "90.0")])

    def test_visible_partial_unknown_remainder_wedges(self):
        # PART_FILLED with no tradeQty: the remainder quantity
        # cannot be determined, so repair fails loudly, pending_op
        # stays, and nothing is cancelled or placed.
        s = self.partial_setup({"status": "PART_FILLED", "qty": "0.02"})
        with self.assertRaises(store.SetupError) as cm:
            edit_ops.repair_pending_op(self.ctx(s), s)
        self.assertIn("NEEDS AGENT", str(cm.exception))
        self.assertIn("pending_op", s)
        self.assertEqual(s["order_id"], "ord-1")
        names = [c[0] for c in self.broker.calls]
        self.assertNotIn("cancel_order", names)
        self.assertNotIn("place_limit", names)
        self.assertEqual(self.place_tpsl_calls(), [])

    def test_visible_position_but_nothing_filled_wedges(self):
        # Contradiction: a position exists for this setup but the
        # order accounting says nothing filled (NEW_, tradeQty 0,
        # no base). Guessing full-size placement would double the
        # exposure; wedge with pending_op retained.
        s = self.partial_setup({"status": "NEW_", "qty": "0.02",
                                "tradeQty": "0"}, filled_qty=None)
        s.pop("filled_qty")
        with self.assertRaises(store.SetupError) as cm:
            edit_ops.repair_pending_op(self.ctx(s), s)
        self.assertIn("NEEDS AGENT", str(cm.exception))
        self.assertIn("pending_op", s)
        names = [c[0] for c in self.broker.calls]
        self.assertNotIn("cancel_order", names)
        self.assertNotIn("place_limit", names)

    def test_pending_cleared_only_after_tpsl_verifies(self):
        # Remainder re-places, but the filled part's TP/SL move
        # fails verification: pending_op stays for the next run.
        s = self.partial_setup({"status": "PART_FILLED", "qty": "0.02",
                                "tradeQty": "0.01"})
        self.broker.verify_fail = True
        with self.assertRaises(store.SetupError):
            edit_ops.repair_pending_op(self.ctx(s), s)
        self.assertIn("pending_op", s)
        self.assertEqual(s["order_id"], "ord-2")

    def test_fully_filled_unchanged_reconciles_and_clears(self):
        # Order FILLED, full position visible: in_trade, no cancel
        # or re-place, TP/SL converged to the edited levels.
        s = self.partial_setup({"status": "FILLED", "qty": "0.02",
                                "tradeQty": "0.02"}, filled_qty=None)
        s.pop("filled_qty")
        self.broker.positions_list = [position(qty="0.02", avg="99")]
        self.broker.tpsl_rows = tpsl_rows(110.0, 95.0, qty="0.02")
        ctx = self.ctx(s, checker=ter.checker_out("no_trigger", 99.0))
        self.assertEqual(edit_ops.repair_pending_op(ctx, s), "in_trade")
        self.assertNotIn("pending_op", s)
        names = [c[0] for c in self.broker.calls]
        self.assertNotIn("cancel_order", names)
        self.assertNotIn("place_limit", names)
        self.assertEqual(self.place_tpsl_calls(),
                         [("place_tpsl", 120.0, 90.0, "0.02")])
        self.assertEqual(self.resting_levels(),
                         [("120.0", None), (None, "90.0")])

    def test_fully_filled_across_orders_reconciles_and_clears(self):
        # Remainder order's tradeQty completes the size while its
        # status still reads PART_FILLED: adopt in_trade, place
        # nothing, but the edited levels still converge.
        s = self.partial_setup({"status": "PART_FILLED", "qty": "0.02",
                                "tradeQty": "0.02"})
        self.broker.positions_list = [position(qty="0.02", avg="99")]
        self.broker.tpsl_rows = tpsl_rows(110.0, 95.0, qty="0.02")
        self.assertEqual(edit_ops.repair_pending_op(self.ctx(s), s),
                         "in_trade")
        self.assertNotIn("pending_op", s)
        self.assertEqual(self.place_limit_calls(), [])
        self.assertEqual(self.place_tpsl_calls(),
                         [("place_tpsl", 120.0, 90.0, "0.02")])
        self.assertEqual(self.resting_levels(),
                         [("120.0", None), (None, "90.0")])

    def test_gone_no_fill_unchanged(self):
        # Cancelled with nothing filled and no position:
        # trigger_failed, pending_op cleared, nothing placed.
        s = self.partial_setup({"status": "CANCELED", "qty": "0.02",
                                "tradeQty": "0"}, filled_qty=None)
        s.pop("filled_qty")
        s.pop("position_id")
        self.broker.positions_list = []
        self.broker.tpsl_rows = []
        self.assertEqual(edit_ops.repair_pending_op(self.ctx(s), s),
                         "trigger_failed")
        self.assertNotIn("pending_op", s)
        self.assertEqual(self.place_limit_calls(), [])

    def test_gone_cancelled_partial_unchanged(self):
        # Cancelled after a partial fill, position visible: the
        # filled part goes in_trade with edited TP/SL; the
        # cancelled remainder is not re-placed.
        s = self.partial_setup({"status": "CANCELED", "qty": "0.02",
                                "tradeQty": "0.01"})
        ctx = self.ctx(s, checker=ter.checker_out("no_trigger", 99.0))
        self.assertEqual(edit_ops.repair_pending_op(ctx, s), "in_trade")
        self.assertNotIn("pending_op", s)
        self.assertEqual(self.place_limit_calls(), [])
        self.assertEqual(self.place_tpsl_calls(),
                         [("place_tpsl", 120.0, 90.0, "0.01")])

    def test_ibkr_replace_entry_fails_closed(self):
        # IBKR bracket-leg moves are unproven: repair refuses,
        # pending_op stays, no venue move is attempted.
        s = ter.limit_setup(venue="ibkr", symbol="MES",
                            order_id="ord-1", limit_price=99.0,
                            target=120.0, stop=90.0,
                            pending_op=dict(REPLACE_OP))
        with self.assertRaises(store.SetupError) as cm:
            edit_ops.repair_pending_op(self.ctx(s), s)
        self.assertIn("NEEDS AGENT", str(cm.exception))
        self.assertIn("pending_op", s)
        names = [c[0] for c in self.broker.calls]
        self.assertNotIn("cancel_order", names)
        self.assertNotIn("place_limit", names)

    def test_expiry_visible_partial_cancels_remainder(self):
        # The other old_order_state caller: expiry of a resting
        # partial must cancel the remainder even when the partial
        # position is visible, flag NEEDS AGENT, stay watching.
        s = self.partial_setup({"status": "PART_FILLED", "qty": "0.02",
                                "tradeQty": "0.01"})
        s.pop("pending_op")
        ctx = self.ctx(s)
        self.assertEqual(position_mgr.expire(ctx, s), "watching")
        cancels = [c for c in self.broker.calls
                   if c[0] == "cancel_order"]
        self.assertEqual(len(cancels), 1)
        self.assertEqual(cancels[0][1], "ord-1")
        self.assertTrue(any("NEEDS AGENT" in e["detail"]
                            for e in ctx.errors))

    def test_edit_cli_combined_edit_on_visible_partial(self):
        # Combined target+note edit on a partially filled setup
        # with a resting remainder records replace_entry; repair
        # then converges remainder + filled TP/SL and the note
        # survives.
        s = ter.limit_setup(order_id="ord-1", limit_price=99.0,
                            target=110.0, stop=95.0,
                            filled_qty=0.01, position_id="pos-1")
        with open(self.path, "w") as f:
            json.dump(s, f)
        code, out = edit_setup.edit_setup(
            self.path, [("target", 120.0), ("note", "moved up")], [],
            now=tec.NOW,
            brokers={"bitunix": self.broker, "ibkr": self.broker},
            lock_dir=self.dir, lock_timeout=0.2)
        self.assertEqual(code, 0, out)
        with open(self.path) as f:
            got = json.load(f)
        self.assertEqual(got["target"], 120.0)
        self.assertEqual(got["note"], "moved up")
        self.assertEqual(got["pending_op"]["kind"], "replace_entry")
        # Monitor repair with the partial position visible.
        self.broker.place_result = "ord-2"
        self.broker.positions_list = [position(qty="0.01", avg="99")]
        self.broker.order_details = {
            "ord-1": {"status": "PART_FILLED", "qty": "0.02",
                      "tradeQty": "0.01"}}
        self.broker.tpsl_rows = tpsl_rows(110.0, 95.0, qty="0.01")
        self.assertEqual(
            edit_ops.repair_pending_op(self.ctx(got), got), "watching")
        self.assertNotIn("pending_op", got)
        self.assertEqual(got["note"], "moved up")
        self.assertEqual(got["order_id"], "ord-2")
        self.assertEqual(self.place_limit_calls(),
                         [("place_limit", got["id"], 99.0, 0.01)])
        self.assertEqual(self.broker.placed_with, [(99.0, 120.0, 95.0)])
        self.assertEqual(self.place_tpsl_calls(),
                         [("place_tpsl", 120.0, 95.0, "0.01")])
        self.assertEqual(self.resting_levels(),
                         [("120.0", None), (None, "95.0")])


if __name__ == "__main__":
    unittest.main()
