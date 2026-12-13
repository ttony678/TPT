#!/usr/bin/env python3
"""orderList parser fix tests (Dec 13, 2026 LTC live test).

Step 2 of the LTC verification proved query-by-clientId at the
venue: rows under data.orderList, data.total as a string, clientId
echoed. The broker parsed only guessed shapes (data.list /
data.orders / bare list) and raised on the real response, so
adoption by clientId could never succeed. These tests pin the
proven shape with the verbatim live row, keep fail-loud on every
other shape, and cover the sibling list endpoints audited with it
(positions and pending TP/SL bare lists are live-proven and stay
strict; history positionList is live-proven and its total check
now parses the venue's string totals).

Run: python3 execution/tests/test_orderlist_parser.py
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

CLIENT_ID = "ltc-long-30m-20261213-1"

# Verbatim row from the live Dec 13 response (our own resting
# order; see the steps 1-2 report).
LIVE_ROW = {
    "orderId": "2132062079497940992", "marginCoin": None,
    "symbol": "LTCUSDT", "qty": "0.62", "tradeQty": "0",
    "positionMode": "HEDGE", "marginMode": "CROSS", "leverage": 5,
    "price": "40.39", "avgPrice": "0", "side": "BUY",
    "orderType": "LIMIT", "effect": "GTC", "clientId": CLIENT_ID,
    "reduceOnly": False, "status": "NEW_", "fee": "0",
    "realizedPNL": "0", "tpPrice": "40.79",
    "tpStopType": "MARK_PRICE", "tpOrderType": "MARKET",
    "tpOrderPrice": None, "slPrice": "39.99",
    "slStopType": "MARK_PRICE", "slOrderType": "MARKET",
    "slOrderPrice": None, "ctime": "1797158186000",
    "mtime": "1797158186000", "subAccountId": None,
}


def pending_signer(payload, detail=None):
    def signer(method, path, params=None, data=None, timeout=30):
        if "trade/get_pending_orders" in path:
            return payload
        if "get_order_detail" in path:
            if detail is None:
                raise RuntimeError(
                    'bitunix error: {"code": 404, '
                    '"msg": "order not found"}')
            return detail
        return {"code": 0, "data": {}}
    return signer


def live_payload(rows=None, total="1"):
    return {"code": 0, "msg": "Success",
            "data": {"total": total,
                     "orderList": [copy.deepcopy(LIVE_ROW)]
                     if rows is None else rows}}


class OrderByClientIdShapeTests(unittest.TestCase):
    def test_live_orderlist_shape_adopts(self):
        brk = bitunix_broker(pending_signer(live_payload()))
        row = brk.order_by_client_id("LTCUSDT", CLIENT_ID)
        self.assertEqual(row["orderId"], "2132062079497940992")
        self.assertEqual(row["clientId"], CLIENT_ID)

    def test_empty_orderlist_falls_through_to_detail_not_found(self):
        brk = bitunix_broker(pending_signer(
            live_payload(rows=[], total="0")))
        self.assertIsNone(brk.order_by_client_id("LTCUSDT", CLIENT_ID))

    def test_guessed_shapes_now_raise(self):
        # data.list / data.orders / bare list were guesses with no
        # live evidence; accepting them would mask a venue change.
        for payload in (
                {"code": 0, "data": {"list": [LIVE_ROW]}},
                {"code": 0, "data": {"orders": [LIVE_ROW]}},
                {"code": 0, "data": [LIVE_ROW]},
                {"code": 0, "data": {"orderList": {"orderId": "1"}}},
                {"code": 0, "data": {"orderList": ["nope"]}},
                {"code": 0, "data": None},
                {"code": 0}):
            brk = bitunix_broker(pending_signer(payload))
            with self.assertRaises(RuntimeError, msg=repr(payload)):
                brk.order_by_client_id("LTCUSDT", CLIENT_ID)

    def test_total_mismatch_raises(self):
        for total in ("2", "0", 2, "one", True, 1.5):
            brk = bitunix_broker(pending_signer(
                live_payload(total=total)))
            with self.assertRaises(RuntimeError, msg=repr(total)):
                brk.order_by_client_id("LTCUSDT", CLIENT_ID)

    def test_total_int_and_absent_accepted(self):
        for payload in (live_payload(total=1),
                        {"code": 0, "data": {
                            "orderList": [copy.deepcopy(LIVE_ROW)]}}):
            brk = bitunix_broker(pending_signer(payload))
            self.assertEqual(
                brk.order_by_client_id("LTCUSDT", CLIENT_ID)["orderId"],
                "2132062079497940992")

    def test_row_clientid_mismatch_or_missing_raises(self):
        for cid in ("someone-else-1", None):
            row = copy.deepcopy(LIVE_ROW)
            if cid is None:
                del row["clientId"]
            else:
                row["clientId"] = cid
            brk = bitunix_broker(pending_signer(
                live_payload(rows=[row])))
            with self.assertRaises(RuntimeError, msg=repr(cid)):
                brk.order_by_client_id("LTCUSDT", CLIENT_ID)

    def test_row_without_order_id_raises(self):
        row = copy.deepcopy(LIVE_ROW)
        del row["orderId"]
        brk = bitunix_broker(pending_signer(live_payload(rows=[row])))
        with self.assertRaises(RuntimeError):
            brk.order_by_client_id("LTCUSDT", CLIENT_ID)

    def test_detail_fallback_clientid_mismatch_raises(self):
        detail = {"code": 0, "data": dict(LIVE_ROW,
                                          clientId="someone-else-1")}
        brk = bitunix_broker(pending_signer(
            live_payload(rows=[], total="0"), detail=detail))
        with self.assertRaises(RuntimeError):
            brk.order_by_client_id("LTCUSDT", CLIENT_ID)

    def test_adoption_end_to_end_with_live_shape(self):
        # A leftover placement intent reconciles against the real
        # response shape: order adopted, intent cleared, nothing
        # placed. This is the path that wedged before the fix.
        setup = {"id": "ltc-long-30m-20261213", "venue": "bitunix",
                 "symbol": "LTCUSDT", "direction": "long",
                 "timeframe": "30m", "status": "watching",
                 "limit_price": 40.39, "target": 40.79, "stop": 39.99,
                 "size": 0.62, "category": "reps",
                 "placement_seq": 1,
                 "placement_intent": {"kind": "limit",
                                      "client_id": CLIENT_ID,
                                      "price": 40.39, "qty": 0.62}}
        ctx = make_ctx(dry_run=False)
        inject_broker(ctx, bitunix_broker(
            pending_signer(live_payload())))
        adopted = placement.reconcile_placement_intent(ctx, setup)
        self.assertEqual(adopted, "2132062079497940992")
        self.assertEqual(setup["order_id"], "2132062079497940992")
        self.assertNotIn("placement_intent", setup)

    def test_adoption_failure_keeps_intent(self):
        setup = {"id": "ltc-long-30m-20261213", "venue": "bitunix",
                 "symbol": "LTCUSDT", "direction": "long",
                 "timeframe": "30m", "status": "watching",
                 "limit_price": 40.39, "size": 0.62,
                 "category": "reps", "placement_seq": 1,
                 "placement_intent": {"kind": "limit",
                                      "client_id": CLIENT_ID,
                                      "price": 40.39, "qty": 0.62}}
        ctx = make_ctx(dry_run=False)
        inject_broker(ctx, bitunix_broker(pending_signer(
            {"code": 0, "data": {"list": [LIVE_ROW]}})))
        with self.assertRaises(SetupError):
            placement.reconcile_placement_intent(ctx, setup)
        self.assertIn("placement_intent", setup)
        self.assertNotIn("order_id", setup)


class SiblingEndpointTests(unittest.TestCase):
    """Sibling list endpoints audited with the fix. Positions and
    pending TP/SL return bare lists (live-proven: positions read
    daily by the monitor; TP/SL row shape verified live Dec 10),
    so their strict parsing is unchanged and a dict envelope
    still raises. History returns data.positionList (live-proven
    by close reconciliation); its total check now parses string
    totals instead of silently passing them."""

    def signer_for(self, path_fragment, payload):
        def signer(method, path, params=None, data=None, timeout=30):
            if path_fragment in path:
                return payload
            return {"code": 0, "data": {}}
        return signer

    def test_positions_bare_list_ok_dict_envelope_raises(self):
        rows = [{"positionId": "p1", "symbol": "BTCUSDT",
                 "side": "SELL", "qty": "0.02"}]
        brk = bitunix_broker(self.signer_for(
            "get_pending_positions", {"code": 0, "data": rows}))
        self.assertEqual(len(brk.positions("BTCUSDT")), 1)
        brk = bitunix_broker(self.signer_for(
            "get_pending_positions",
            {"code": 0, "data": {"total": "1", "positionList": rows}}))
        with self.assertRaises(RuntimeError):
            brk.positions("BTCUSDT")

    def test_pending_tpsl_bare_list_ok_dict_envelope_raises(self):
        rows = [{"id": "tp1", "positionId": "p1", "symbol": "BTCUSDT",
                 "tpPrice": "50000"}]
        brk = bitunix_broker(self.signer_for(
            "tpsl/get_pending_orders", {"code": 0, "data": rows}))
        self.assertEqual(brk.pending_tpsl("BTCUSDT"), rows)
        brk = bitunix_broker(self.signer_for(
            "tpsl/get_pending_orders",
            {"code": 0, "data": {"total": "1", "orderList": rows}}))
        with self.assertRaises(RuntimeError):
            brk.pending_tpsl("BTCUSDT")

    def test_history_string_total_mismatch_raises(self):
        rows = [{"positionId": "p1", "closePrice": "47000",
                 "realizedPNL": "1"}]
        for extra in ({"total": "500"}, {"total": "0"},
                      {"count": "2"}, {"total": "many"}):
            data = {"positionList": rows}
            data.update(extra)
            brk = bitunix_broker(self.signer_for(
                "get_history_positions", {"code": 0, "data": data}))
            with self.assertRaises(RuntimeError, msg=repr(extra)):
                brk.history_positions("BTCUSDT")

    def test_history_string_total_match_and_absent_ok(self):
        rows = [{"positionId": "p1", "closePrice": "47000",
                 "realizedPNL": "1"}]
        for extra in ({"total": "1"}, {"total": 1}, {}):
            data = {"positionList": rows}
            data.update(extra)
            brk = bitunix_broker(self.signer_for(
                "get_history_positions", {"code": 0, "data": data}))
            self.assertEqual(brk.history_positions("BTCUSDT"), rows)


if __name__ == "__main__":
    unittest.main()
