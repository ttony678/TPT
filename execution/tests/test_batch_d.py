#!/usr/bin/env python3
"""Batch D tests: ambiguous-placement idempotency via Bitunix
clientId (Dec 12, 2026 audit item 2).

A venue-simulating fake signer stands in for Bitunix: it stores
orders by clientId, answers get_pending_orders / get_order_detail
by clientId, and can lose a placement response after accepting
the order. The real BitunixBroker and placement paths run
against it. All exchange calls are faked; nothing leaves the
process, no live state is touched. clientId acceptance and
query-by-clientId (rows under data.orderList, data.total a
string) are live-verified Dec 13, 2026. Duplicate clientId is
NOT rejected: live Dec 13, 2026, re-placing the same clientId
post-fill created a real second order, so this fake accepts
duplicates the same way (resting-duplicate case untested live;
the fake must not be more protective than the venue). The 30042
duplicate_signal mode is a hypothetical defense-in-depth signal
only, never venue behavior. Detail-by-clientId not-found shape
is unverified; the fake raises an explicit not-found error
without inventing a venue error code.

Run: python3 execution/tests/test_batch_d.py
"""
import json
import os
import re
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _harness import (bitunix_broker, inject_broker, load_monitor,  # noqa: E402
                      make_ctx)
import test_entry_refactor as ter  # noqa: E402

monitor = load_monitor()
import edit as edit_ops  # noqa: E402
import placement  # noqa: E402
import position as position_mgr  # noqa: E402
from setup import SetupError  # noqa: E402

NOW = ter.utc(2026, 12, 12, 13, 0)


class VenueSigner:
    """Simulated Bitunix futures API for placement idempotency."""

    def __init__(self):
        self.orders = {}          # orderId -> row
        self.positions = []
        self.calls = []
        self.place_calls = 0
        self.next_id = 1000
        # Failure modes, armed by tests:
        self.lose_next_response = False   # accept, then timeout
        self.duplicate_signal = False     # hypothetical: accept, then signal 30042
        self.reject_code = None           # definitive venue rejection
        self.query_fails = False          # pending-orders query dies

    def add_order(self, client_id=None, price=47000.0, qty="0.02",
                  status="NEW_", side="BUY", symbol="BTCUSDT"):
        self.next_id += 1
        oid = str(self.next_id)
        row = {"orderId": oid, "clientId": client_id, "symbol": symbol,
               "side": side, "price": str(price), "qty": str(qty),
               "status": status, "tradeQty": "0"}
        self.orders[oid] = row
        return row

    def __call__(self, method, path, params=None, data=None, timeout=30):
        self.calls.append((method, path, params, data))
        if "get_leverage_margin_mode" in path:
            return {"code": 0, "data": {"marginMode": "CROSS",
                                        "leverage": 5}}
        if "get_pending_positions" in path:
            return {"code": 0, "data": list(self.positions)}
        if "get_pending_orders" in path and "/trade/" in path:
            if self.query_fails:
                raise RuntimeError("ssh to signer failed: timeout")
            rows = [r for r in self.orders.values()
                    if r["status"] in ("NEW_", "PART_FILLED")]
            cid = (params or {}).get("clientId")
            if cid:
                rows = [r for r in rows if r.get("clientId") == cid]
            # Live shape (Dec 13, LTC test): rows under
            # data.orderList, data.total as a string.
            return {"code": 0, "data": {"total": str(len(rows)),
                                        "orderList": rows}}
        if "get_order_detail" in path:
            params = params or {}
            row = None
            if params.get("orderId"):
                row = self.orders.get(str(params["orderId"]))
            elif params.get("clientId"):
                for r in self.orders.values():
                    if r.get("clientId") == params["clientId"]:
                        row = r
            if row is None:
                # Explicit not-found, no invented venue code: the
                # live not-found shape is unverified (Dec 13).
                raise RuntimeError(
                    'bitunix error: {"msg": "order not found"}')
            return {"code": 0, "data": dict(row)}
        if "cancel_orders" in path:
            for item in (data or {}).get("orderList") or []:
                oid = str(item.get("orderId"))
                if oid in self.orders:
                    self.orders[oid]["status"] = "CANCELED"
            return {"code": 0, "data": {}}
        if "place_order" in path and "/trade/" in path:
            self.place_calls += 1
            data = data or {}
            cid = data.get("clientId")
            # No duplicate-clientId rejection: the venue accepted
            # a second order with the same clientId live Dec 13,
            # 2026 (post-fill). Query-before-retry is the guard.
            if self.reject_code is not None:
                raise RuntimeError(
                    'bitunix error: {"code": %d, "msg": "rejected"}'
                    % self.reject_code)
            row = self.add_order(
                client_id=cid,
                price=data.get("price") or 47100.0,
                qty=data.get("qty") or "0.02",
                status="FILLED" if data.get("orderType") == "MARKET"
                else "NEW_",
                side=data.get("side") or "BUY",
                symbol=data.get("symbol") or "BTCUSDT")
            if data.get("orderType") == "MARKET":
                self.positions.append({
                    "positionId": "pos-1", "symbol": row["symbol"],
                    "side": row["side"], "qty": row["qty"],
                    "avgOpenPrice": 47100.0, "leverage": 5,
                    "marginMode": "CROSS"})
            if self.lose_next_response:
                self.lose_next_response = False
                raise RuntimeError("ssh to signer failed: timeout")
            if self.duplicate_signal:
                self.duplicate_signal = False
                raise RuntimeError(
                    'bitunix error: {"code": 30042, '
                    '"msg": "Client ID duplicate"}')
            return {"code": 0, "data": {"orderId": row["orderId"],
                                        "clientId": cid}}
        return {"code": 0, "data": {}}


def ctx_with(signer, setup, dry_run=False):
    ctx = make_ctx(now=NOW, dry_run=dry_run)
    inject_broker(ctx, bitunix_broker(signer))
    ctx.checker_mock = {setup["id"] + ":anchor-check":
                        {"status": "anchor_ok"}}
    ctx._tmpdir = tempfile.TemporaryDirectory(prefix="batch-d-test-")
    path = os.path.join(ctx._tmpdir.name, "%s.json" % setup["id"])
    with open(path, "w", encoding="utf-8") as f:
        json.dump(setup, f)
    ctx.setup_paths[setup["id"]] = path
    ctx._setup_path = path
    return ctx


def read_file(ctx):
    with open(ctx._setup_path, encoding="utf-8") as f:
        return json.load(f)


class ClientIdTests(unittest.TestCase):
    def test_format_and_length(self):
        cid = placement.make_client_id("btc-short-4h-20261207", 3)
        self.assertEqual(cid, "btc-short-4h-20261207-3")
        long_id = "x" * 100 + "_under_score"
        cid = placement.make_client_id(long_id, 42)
        self.assertLessEqual(len(cid), 64)
        self.assertTrue(cid.endswith("-42"))
        self.assertRegex(cid, r"^[A-Za-z0-9-]+$")
        cid = placement.make_client_id("a_b.c/d", 1)
        self.assertRegex(cid, r"^[A-Za-z0-9-]+$")

    def test_seq_never_reuses(self):
        s = ter.limit_setup()
        ctx = ctx_with(VenueSigner(), s)
        first = placement.begin_placement_intent(
            ctx, s, "limit", price=47000.0)
        placement._clear_placement_intent(s)
        second = placement.begin_placement_intent(
            ctx, s, "limit", price=47000.0)
        self.assertNotEqual(first["client_id"], second["client_id"])
        self.assertEqual(s["placement_seq"], 2)


class PlacementIntentTests(unittest.TestCase):
    def test_intent_persisted_before_call_and_cleared_on_success(self):
        signer = VenueSigner()
        s = ter.limit_setup()
        seen = {}
        real_place = signer.__call__

        def spy(method, path, params=None, data=None, timeout=30):
            if "place_order" in path:
                seen["file"] = read_file(ctx)
                seen["data"] = data
            return real_place(method, path, params=params, data=data,
                              timeout=timeout)
        ctx = ctx_with(signer, s)
        inject_broker(ctx, bitunix_broker(spy))
        res = placement.place(ctx, s, ter.checker_out("no_trigger", 47500.0),
                              price=47000.0)
        self.assertTrue(res.placed)
        intent = seen["file"]["placement_intent"]
        self.assertEqual(intent["kind"], "limit")
        self.assertEqual(intent["price"], 47000.0)
        self.assertEqual(seen["data"]["clientId"], intent["client_id"])
        self.assertNotIn("placement_intent", s)
        self.assertEqual(s["order_id"], res.order_id)

    def test_lost_response_then_retry_adopts_without_second_place(self):
        signer = VenueSigner()
        signer.lose_next_response = True
        s = ter.line_setup()
        ctx = ctx_with(signer, s)
        res = placement.place(ctx, s, ter.checker_out("trigger", 47100.0))
        self.assertFalse(res.placed)
        self.assertEqual(res.status, "trigger_retry")
        self.assertIn("placement_intent", s)
        self.assertIn("placement_intent", read_file(ctx))
        self.assertEqual(signer.place_calls, 1)
        # Next run: reconcile by clientId adopts; no second order,
        # no doubled hedge exposure.
        ctx2 = ctx_with(signer, s)
        res2 = placement.place(ctx2, s, ter.checker_out("trigger", 47100.0))
        self.assertTrue(res2.placed)
        self.assertEqual(res2.status, "in_trade")
        self.assertEqual(signer.place_calls, 1)
        self.assertEqual(len(signer.orders), 1)
        self.assertNotIn("placement_intent", s)
        self.assertEqual(s["position_id"], "pos-1")

    def test_duplicate_30042_adopts_same_run(self):
        signer = VenueSigner()
        signer.duplicate_signal = True
        s = ter.limit_setup()
        ctx = ctx_with(signer, s)
        res = placement.place(ctx, s, ter.checker_out("no_trigger", 47500.0),
                              price=47000.0)
        self.assertTrue(res.placed)
        self.assertEqual(res.status, "watching")
        self.assertEqual(len(signer.orders), 1)
        self.assertEqual(s["order_id"], res.order_id)
        self.assertNotIn("placement_intent", s)

    def test_duplicate_on_market_entry_does_not_double(self):
        signer = VenueSigner()
        signer.duplicate_signal = True
        s = ter.line_setup()
        ctx = ctx_with(signer, s)
        res = placement.place(ctx, s, ter.checker_out("trigger", 47100.0))
        self.assertTrue(res.placed)
        self.assertEqual(res.status, "in_trade")
        self.assertEqual(len(signer.orders), 1)
        self.assertEqual(len(signer.positions), 1)

    def test_query_failure_flags_needs_agent_no_placement(self):
        signer = VenueSigner()
        signer.query_fails = True
        s = ter.limit_setup(placement_intent={
            "kind": "limit", "client_id": "btc-long-limit-1",
            "price": 47000.0, "qty": 0.02}, placement_seq=1)
        ctx = ctx_with(signer, s)
        with self.assertRaises(SetupError) as cm:
            placement.place(ctx, s, ter.checker_out("no_trigger", 47500.0),
                            price=47000.0)
        self.assertIn("NEEDS AGENT", str(cm.exception))
        self.assertEqual(signer.place_calls, 0)
        self.assertIn("placement_intent", s)

    def test_not_found_places_with_same_client_id(self):
        signer = VenueSigner()
        s = ter.limit_setup(placement_intent={
            "kind": "limit", "client_id": "btc-long-limit-1",
            "price": 47000.0, "qty": 0.02}, placement_seq=1)
        ctx = ctx_with(signer, s)
        res = placement.place(ctx, s, ter.checker_out("no_trigger", 47500.0),
                              price=47000.0)
        self.assertTrue(res.placed)
        rows = list(signer.orders.values())
        self.assertEqual(rows[0]["clientId"], "btc-long-limit-1")
        self.assertEqual(s["placement_seq"], 1)

    def test_definitive_rejection_clears_intent_and_exhausts(self):
        signer = VenueSigner()
        signer.reject_code = 20003
        s = ter.limit_setup(entry_attempts=2)
        ctx = ctx_with(signer, s)
        res = placement.place(ctx, s, ter.checker_out("no_trigger", 47500.0),
                              price=47000.0)
        self.assertEqual(res.status, "trigger_failed")
        self.assertNotIn("placement_intent", s)

    def test_ambiguous_exhaustion_never_archives(self):
        signer = VenueSigner()
        signer.lose_next_response = True
        s = ter.limit_setup(entry_attempts=2)
        ctx = ctx_with(signer, s)
        res = placement.place(ctx, s, ter.checker_out("no_trigger", 47500.0),
                              price=47000.0)
        self.assertEqual(res.status, "watching")
        self.assertIn("placement_intent", s)
        self.assertTrue(any("NEEDS AGENT" in e["reason"]
                            for e in ctx.error_items))

    def test_dry_run_persists_nothing_sends_nothing(self):
        signer = VenueSigner()
        s = ter.limit_setup()
        ctx = ctx_with(signer, s, dry_run=True)
        res = placement.place(ctx, s, ter.checker_out("no_trigger", 47500.0),
                              price=47000.0)
        self.assertTrue(res.placed)
        self.assertNotIn("placement_intent", s)
        self.assertNotIn("placement_seq", s)
        self.assertNotIn("placement_intent", read_file(ctx))
        self.assertEqual(signer.place_calls, 0)


class ReplacementIntentTests(unittest.TestCase):
    def test_crash_after_replacement_placed_move_adopts(self):
        signer = VenueSigner()
        old = signer.add_order(price=47000.0)
        s = ter.ll_setup(order_id=old["orderId"],
                         line_limit_price=47000.0)
        signer.lose_next_response = True
        ctx = ctx_with(signer, s)
        res = placement.move_limit(ctx, s, 47100.0)
        self.assertFalse(res.placed)
        self.assertNotIn("order_id", s)
        self.assertIn("placement_intent", s)
        self.assertIn("placement_intent", read_file(ctx))
        self.assertEqual(signer.orders[old["orderId"]]["status"],
                         "CANCELED")
        # Next run's move reconciles and adopts the live
        # replacement instead of placing a second one.
        ctx2 = ctx_with(signer, s)
        res2 = placement.move_limit(ctx2, s, 47100.0)
        self.assertTrue(res2.placed)
        self.assertEqual(res2.status, "watching")
        self.assertEqual(signer.place_calls, 1)
        self.assertEqual(s["line_limit_price"], 47100.0)
        self.assertNotIn("placement_intent", s)

    def test_repair_adopts_live_replacement_not_archive(self):
        signer = VenueSigner()
        old = signer.add_order(price=47000.0, status="CANCELED")
        replacement = signer.add_order(
            client_id="btc-long-limit-1", price=47100.0)
        s = ter.limit_setup(
            order_id=old["orderId"], limit_price=47100.0,
            pending_op={"kind": "move_limit", "to": 47100.0},
            placement_intent={"kind": "move_limit",
                              "client_id": "btc-long-limit-1",
                              "price": 47100.0, "qty": 0.02},
            placement_seq=1)
        ctx = ctx_with(signer, s)
        status = edit_ops.repair_pending_op(ctx, s)
        self.assertEqual(status, "watching")
        self.assertEqual(s["order_id"], replacement["orderId"])
        self.assertNotIn("pending_op", s)
        self.assertNotIn("placement_intent", s)
        self.assertEqual(signer.place_calls, 0)

    def test_cancelled_recorded_order_reconciles_before_terminal(self):
        signer = VenueSigner()
        old = signer.add_order(price=47000.0, status="CANCELED")
        replacement = signer.add_order(
            client_id="btc-long-ll-1", price=47100.0)
        s = ter.ll_setup(
            order_id=old["orderId"], line_limit_price=47000.0,
            placement_intent={"kind": "move_limit",
                              "client_id": "btc-long-ll-1",
                              "price": 47100.0, "qty": 0.02},
            placement_seq=1)
        ctx = ctx_with(signer, s)
        status = placement.check_order_fill(
            ctx, s, old["orderId"], "line-limit",
            ter.checker_out("no_trigger", 47500.0))
        self.assertEqual(status, "watching")
        self.assertEqual(s["order_id"], replacement["orderId"])

    def test_expiry_adopts_replacement_then_cancels_it(self):
        signer = VenueSigner()
        replacement = signer.add_order(
            client_id="btc-long-ll-1", price=47100.0)
        s = ter.ll_setup(
            line_limit_price=47100.0,
            placement_intent={"kind": "move_limit",
                              "client_id": "btc-long-ll-1",
                              "price": 47100.0, "qty": 0.02},
            placement_seq=1)
        ctx = ctx_with(signer, s)
        status = position_mgr.expire(ctx, s)
        self.assertEqual(status, "expired")
        self.assertEqual(
            signer.orders[replacement["orderId"]]["status"],
            "CANCELED")

    def test_edit_cli_refuses_intent_fields(self):
        self.assertIn("placement_intent",
                      edit_ops.MONITOR_OWNED_FIELDS)
        self.assertIn("placement_seq", edit_ops.MONITOR_OWNED_FIELDS)


class BrokerClientIdTests(unittest.TestCase):
    def test_order_by_client_id_pending_detail_not_found(self):
        signer = VenueSigner()
        resting = signer.add_order(client_id="cid-1", price=47000.0)
        filled = signer.add_order(client_id="cid-2", price=47100.0,
                                  status="FILLED")
        brk = bitunix_broker(signer)
        self.assertEqual(
            brk.order_by_client_id("BTCUSDT", "cid-1")["orderId"],
            resting["orderId"])
        self.assertEqual(
            brk.order_by_client_id("BTCUSDT", "cid-2")["orderId"],
            filled["orderId"])
        self.assertIsNone(brk.order_by_client_id("BTCUSDT", "cid-9"))

    def test_duplicate_client_id_accepted_second_order(self):
        # Live Dec 13, 2026: same clientId re-placed post-fill
        # created a real second order. The fake matches: no
        # 30042 rejection, two orders carry the clientId.
        signer = VenueSigner()
        first = signer.add_order(client_id="cid-dup", status="FILLED")
        brk = bitunix_broker(signer)
        s = ter.limit_setup()
        ctx = ctx_with(signer, s)
        oid = brk.place_limit(ctx, s, price=47000.0,
                              client_id="cid-dup")
        self.assertNotEqual(oid, first["orderId"])
        dups = [r for r in signer.orders.values()
                if r.get("clientId") == "cid-dup"]
        self.assertEqual(len(dups), 2)

    def test_venue_error_code_classification(self):
        import broker as broker_mod
        self.assertEqual(broker_mod.venue_error_code(
            RuntimeError('bitunix error: {"code": 30042}')), 30042)
        self.assertIsNone(broker_mod.venue_error_code(
            RuntimeError("ssh to signer failed: timeout")))


if __name__ == "__main__":
    unittest.main()
