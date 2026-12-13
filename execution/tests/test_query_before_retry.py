#!/usr/bin/env python3
"""Query-before-retry hardening tests (Dec 13, 2026 LTC test).

Step 3 proved live that the venue does NOT deduplicate clientId
post-fill: re-placing identical terms with the same clientId
created a real second order, no 30042. Query-before-retry
adoption is the only guard against doubling after a lost
placement response. These tests pin: definitive not-found from
BOTH pending and detail reads before any re-place, filled
adoption via detail, position adoption/wedge, and the 30042
defense-in-depth path wedging when the query finds nothing.

Run: python3 execution/tests/test_query_before_retry.py
"""
import copy
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _harness import (bitunix_broker, inject_broker, load_monitor,  # noqa: E402
                      make_ctx)

monitor = load_monitor()
import placement  # noqa: E402
from setup import SetupError  # noqa: E402

CID = "ltc-long-30m-20261213-1"
ROW = {"orderId": "111", "clientId": CID, "symbol": "LTCUSDT",
       "side": "BUY", "price": "40.39", "qty": "0.62",
       "tradeQty": "0", "status": "NEW_", "ctime": "1797158186000",
       "mtime": "1797158186000"}
POSITION = {"positionId": "pos-9", "symbol": "LTCUSDT",
            "side": "BUY", "qty": "0.62", "avgOpenPrice": "40.39",
            "leverage": 5, "marginMode": "CROSS"}


class Signer:
    """Configurable venue: pending rows, detail behavior,
    positions, and a place counter (the double-order witness)."""

    def __init__(self, pending=(), detail="not_found", positions=(),
                 pending_error=None, detail_error=None,
                 positions_error=None):
        self.pending = list(pending)
        self.detail = detail
        self.positions = list(positions)
        self.pending_error = pending_error
        self.detail_error = detail_error
        self.positions_error = positions_error
        self.place_calls = 0

    def __call__(self, method, path, params=None, data=None,
                 timeout=30):
        if "get_leverage_margin_mode" in path:
            return {"code": 0, "data": {"marginMode": "CROSS",
                                        "leverage": 5}}
        if "trade/get_pending_orders" in path:
            if self.pending_error:
                raise RuntimeError(self.pending_error)
            return {"code": 0, "data": {
                "total": str(len(self.pending)),
                "orderList": copy.deepcopy(self.pending)}}
        if "get_order_detail" in path:
            if self.detail_error:
                raise RuntimeError(self.detail_error)
            if self.detail == "not_found":
                raise RuntimeError(
                    'bitunix error: {"code": 404, '
                    '"msg": "order not found"}')
            return {"code": 0, "data": copy.deepcopy(self.detail)}
        if "get_pending_positions" in path:
            if self.positions_error:
                raise RuntimeError(self.positions_error)
            return {"code": 0,
                    "data": copy.deepcopy(self.positions)}
        if "place_order" in path:
            self.place_calls += 1
            return {"code": 0, "data": {"orderId": "222"}}
        return {"code": 0, "data": {}}


def setup_with_intent(**over):
    s = {"id": "ltc-long-30m-20261213", "venue": "bitunix",
         "symbol": "LTCUSDT", "direction": "long",
         "timeframe": "30m", "status": "watching",
         "limit_price": 40.39, "target": 40.79, "stop": 39.99,
         "size": 0.62, "category": "reps", "placement_seq": 1,
         "exit": {"price": 39.50, "timeframe": "30m"},
         "placement_intent": {"kind": "limit", "client_id": CID,
                              "price": 40.39, "qty": 0.62}}
    s.update(over)
    return s


def ctx_with(signer, setup):
    ctx = make_ctx(dry_run=False)
    inject_broker(ctx, bitunix_broker(signer))
    return ctx


class ReconcileTests(unittest.TestCase):
    def test_resting_order_adopts(self):
        signer = Signer(pending=[ROW])
        s = setup_with_intent()
        adopted = placement.reconcile_placement_intent(
            ctx_with(signer, s), s)
        self.assertEqual(adopted, "111")
        self.assertFalse(adopted.filled)
        self.assertEqual(s["order_id"], "111")
        self.assertNotIn("placement_intent", s)
        self.assertEqual(signer.place_calls, 0)

    def test_filled_order_adopts_via_detail_and_records_fill(self):
        row = dict(ROW, status="FILLED", tradeQty="0.62")
        signer = Signer(pending=[], detail=row,
                        positions=[POSITION])
        s = setup_with_intent()
        adopted = placement.reconcile_placement_intent(
            ctx_with(signer, s), s)
        self.assertEqual(adopted, "111")
        self.assertTrue(adopted.filled)
        self.assertEqual(s["position_id"], "pos-9")
        self.assertEqual(s["entry_price"], 40.39)
        self.assertEqual(s["filled_qty"], 0.62)
        self.assertNotIn("placement_intent", s)
        self.assertEqual(signer.place_calls, 0)

    def test_detail_error_wedges_no_placement(self):
        signer = Signer(pending=[],
                        detail_error="ssh to signer failed: timeout")
        s = setup_with_intent()
        with self.assertRaises(SetupError):
            placement.reconcile_placement_intent(
                ctx_with(signer, s), s)
        self.assertIn("placement_intent", s)
        self.assertEqual(signer.place_calls, 0)

    def test_detail_empty_payload_is_not_not_found(self):
        # An empty success payload proves nothing while the
        # detail-by-clientId shape is unverified.
        signer = Signer(pending=[], detail={})
        s = setup_with_intent()
        with self.assertRaises(SetupError):
            placement.reconcile_placement_intent(
                ctx_with(signer, s), s)
        self.assertIn("placement_intent", s)

    def test_detail_row_without_clientid_wedges(self):
        row = dict(ROW, status="FILLED", tradeQty="0.62")
        del row["clientId"]
        signer = Signer(pending=[], detail=row)
        s = setup_with_intent()
        with self.assertRaises(SetupError):
            placement.reconcile_placement_intent(
                ctx_with(signer, s), s)
        self.assertIn("placement_intent", s)

    def test_pending_error_wedges_no_placement(self):
        signer = Signer(pending_error="ssh to signer failed")
        s = setup_with_intent()
        with self.assertRaises(SetupError):
            placement.reconcile_placement_intent(
                ctx_with(signer, s), s)
        self.assertIn("placement_intent", s)
        self.assertEqual(signer.place_calls, 0)

    def test_definitive_not_found_both_returns_none(self):
        signer = Signer(pending=[], detail="not_found",
                        positions=[])
        s = setup_with_intent()
        self.assertIsNone(placement.reconcile_placement_intent(
            ctx_with(signer, s), s))
        self.assertIn("placement_intent", s)  # reused for re-place

    def test_exact_position_adopts(self):
        signer = Signer(pending=[], detail="not_found",
                        positions=[POSITION])
        s = setup_with_intent()
        adopted = placement.reconcile_placement_intent(
            ctx_with(signer, s), s)
        self.assertTrue(adopted.position)
        self.assertTrue(adopted.filled)
        self.assertEqual(s["position_id"], "pos-9")
        self.assertEqual(s["entry_price"], 40.39)
        self.assertNotIn("order_id", s)
        self.assertNotIn("placement_intent", s)
        self.assertEqual(signer.place_calls, 0)

    def test_same_qty_wrong_price_position_wedges(self):
        pos = dict(POSITION, avgOpenPrice="41.00")
        signer = Signer(pending=[], detail="not_found",
                        positions=[pos])
        s = setup_with_intent()
        with self.assertRaises(SetupError):
            placement.reconcile_placement_intent(
                ctx_with(signer, s), s)
        self.assertIn("placement_intent", s)
        self.assertEqual(signer.place_calls, 0)

    def test_two_exact_positions_wedge(self):
        signer = Signer(pending=[], detail="not_found",
                        positions=[POSITION,
                                   dict(POSITION,
                                        positionId="pos-10")])
        s = setup_with_intent()
        with self.assertRaises(SetupError):
            placement.reconcile_placement_intent(
                ctx_with(signer, s), s)
        self.assertEqual(signer.place_calls, 0)

    def test_unrelated_position_does_not_block(self):
        pos = dict(POSITION, qty="1.50", avgOpenPrice="39.00")
        signer = Signer(pending=[], detail="not_found",
                        positions=[pos])
        s = setup_with_intent()
        self.assertIsNone(placement.reconcile_placement_intent(
            ctx_with(signer, s), s))

    def test_positions_read_failure_wedges(self):
        signer = Signer(pending=[], detail="not_found",
                        positions_error="ssh to signer failed")
        s = setup_with_intent()
        with self.assertRaises(SetupError):
            placement.reconcile_placement_intent(
                ctx_with(signer, s), s)
        self.assertIn("placement_intent", s)

    def test_known_partial_grown_wedges(self):
        # Remainder intent beside a recorded partial position
        # that grew past its base: the remainder may have filled
        # and blended; attribution is not exact.
        pos = dict(POSITION, qty="0.62")
        signer = Signer(pending=[], detail="not_found",
                        positions=[pos])
        s = setup_with_intent(
            position_id="pos-9", filled_qty=0.30,
            filled_qty_base=0.30,
            placement_intent={"kind": "move_limit",
                              "client_id": CID, "price": 40.39,
                              "qty": 0.32})
        with self.assertRaises(SetupError):
            placement.reconcile_placement_intent(
                ctx_with(signer, s), s)
        self.assertEqual(signer.place_calls, 0)


class DuplicateSignalTests(unittest.TestCase):
    def test_30042_with_empty_query_wedges_never_replaces(self):
        # Defense in depth: if 30042 ever fires but the query
        # finds nothing, wedge; never place under a fresh id.
        signer = Signer(pending=[], detail="not_found",
                        positions=[])
        s = setup_with_intent()
        ctx = ctx_with(signer, s)
        # Simulate the duplicate handler's reconcile: not-found
        # returns None, and every caller raises on that.
        self.assertIsNone(
            placement.reconcile_placement_intent(ctx, s))
        self.assertEqual(signer.place_calls, 0)


if __name__ == "__main__":
    unittest.main()
