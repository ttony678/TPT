"""Broker abstraction tests (Dec 10, 2026).

Broker unit tests (lib/broker.py) on fake transports, and flow parity
tests (the monitor's entry/exit flows through a fake Broker on the
RunContext). No live network, no SSH, no orders: every transport is a
fake, and dry-run paths are asserted to return before any call.

Run from the goal dir: python3 tests/test_broker.py
"""

import datetime as dt
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _harness import (FakeBroker, RecordingSigner, bitunix_broker,  # noqa: E402
                      inject_broker, load_broker_module, load_monitor,
                      make_ctx)

monitor = load_monitor()
import position as position_mgr  # noqa: E402  (lib/position.py)
import placement  # noqa: E402  (lib/placement.py)
import setup as store  # noqa: E402  (lib/setup.py, the Store + Setup)
import entry  # noqa: E402  (Dec 10 Entry abstraction; lib/ on sys.path via monitor)
broker = load_broker_module()


def utc(*a):
    return dt.datetime(*a, tzinfo=dt.timezone.utc)


def bx_setup(**kw):
    s = {"id": "btc-long-line", "venue": "bitunix", "symbol": "BTCUSDT",
         "direction": "long", "timeframe": "4h", "status": "watching",
         "target": 50000, "stop": 46000, "size": 0.02,
         "category": "reps", "created": "2026-12-09T10:00:00-08:00",
         "line": {"kind": "ray", "scale": "log",
                  "anchor1": {"price": 47000.0,
                              "time_utc": "2026-12-09 00:00"},
                  "anchor2": {"price": 47000.0,
                              "time_utc": "2026-12-09 04:00"},
                  "log_slope_per_bar": 0.0},
         "exit": {"price": 46000, "timeframe": "1d"}}
    s.update(kw)
    return s


def ib_setup(**kw):
    s = {"id": "mes-long", "venue": "ibkr", "symbol": "MES",
         "direction": "long", "timeframe": "30m", "status": "watching",
         "target": 6100, "stop": 5950, "size": 1, "trigger_price": 6000,
         "category": "reps", "created": "2026-12-09T10:00:00-08:00"}
    s.update(kw)
    return s


class FakeGateway:
    """Fake IBKR gateway transport: canned responses by path fragment;
    records every call."""

    def __init__(self, responses=None):
        self.responses = responses or {}
        self.calls = []

    def __call__(self, method, path, data=None, timeout=30):
        self.calls.append((method, path, data))
        for frag, resp in self.responses.items():
            if frag in path:
                return resp(method, path) if callable(resp) else resp
        return {}

    def posts(self):
        return [c for c in self.calls if c[0] in ("POST", "DELETE")]


def ibkr_broker(gateway, post=None):
    return broker.IBKRBroker(store, gateway=gateway,
                             post_with_reply=post or (lambda p, d, timeout=30:
                                                      gateway("POST", p, d)),
                             sleep=lambda s: None)


# ------------------------------------------------------------- factory

class FactoryTest(unittest.TestCase):
    def test_broker_for_resolves_venue(self):
        self.assertIsInstance(broker.broker_for({"venue": "bitunix"}, ops=store),
                              broker.BitunixBroker)
        self.assertIsInstance(broker.broker_for({"venue": "ibkr"}, ops=store),
                              broker.IBKRBroker)

    def test_unknown_venue_raises_clearly(self):
        with self.assertRaises(ValueError) as cm:
            broker.broker_for({"venue": "kraken", "id": "x"}, ops=store)
        self.assertIn("kraken", str(cm.exception))

    def test_instrument_is_held_not_duplicated(self):
        sentinel = object()
        b = broker.broker_for({"venue": "bitunix"}, instrument=sentinel,
                              ops=store)
        self.assertIs(b.instrument, sentinel)

    def test_ctx_carries_brokers_and_injection_wins(self):
        ctx = make_ctx()
        fake = inject_broker(ctx, FakeBroker("bitunix"))
        self.assertIs(placement.broker_for_setup(ctx, bx_setup()), fake)
        real = placement.broker_for_setup(ctx, ib_setup())
        self.assertIsInstance(real, broker.IBKRBroker)
        self.assertIs(placement.broker_for_setup(ctx, ib_setup()), real)

    def test_required_interface_methods(self):
        for name in ("place_market", "place_limit", "cancel_order",
                     "cancel_tpsl", "close_market", "positions",
                     "find_position_for_entry", "order_detail",
                     "read_close_fill", "ensure_account", "account_id"):
            for cls in (broker.BitunixBroker, broker.IBKRBroker):
                self.assertTrue(callable(getattr(cls, name)), (cls, name))


# ------------------------------------------------------------- Bitunix

class BitunixBrokerTest(unittest.TestCase):
    def test_place_market_payload_and_id(self):
        signer = RecordingSigner(order_id="ord-9")
        ctx = make_ctx(dry_run=False)
        oid = bitunix_broker(signer).place_market(ctx, bx_setup())
        self.assertEqual(oid, "ord-9")
        (_m, _p, _params, data), = signer.posts("place_order")
        self.assertEqual(data, {
            "symbol": "BTCUSDT", "side": "BUY", "tradeSide": "OPEN",
            "orderType": "MARKET", "qty": "0.02",
            "tpPrice": "50000", "tpStopType": "LAST_PRICE",
            "tpOrderType": "MARKET", "slPrice": "46000",
            "slStopType": "MARK_PRICE", "slOrderType": "MARKET"})

    def test_place_limit_payload_requires_price(self):
        signer = RecordingSigner(order_id="ord-3")
        ctx = make_ctx(dry_run=False)
        b = bitunix_broker(signer)
        with self.assertRaises(TypeError):
            b.place_limit(ctx, bx_setup())
        self.assertEqual(b.place_limit(ctx, bx_setup(stop="none"), 47000.5),
                         "ord-3")
        data = signer.posts("place_order")[0][3]
        self.assertEqual(data["orderType"], "LIMIT")
        self.assertEqual(data["price"], "47000.5")
        self.assertEqual(data["effect"], "GTC")
        self.assertNotIn("slPrice", data)

    def test_place_without_order_id_raises(self):
        b = bitunix_broker(lambda *a, **k: {"code": 0, "data": {}})
        with self.assertRaises(RuntimeError):
            b.place_market(make_ctx(dry_run=False), bx_setup())

    def test_dry_run_placement_returns_early(self):
        signer = RecordingSigner()
        ctx = make_ctx(dry_run=True)
        b = bitunix_broker(signer)
        self.assertEqual(b.place_market(ctx, bx_setup()), "dry-run-order")
        self.assertEqual(b.place_limit(ctx, bx_setup(), 47000),
                         "dry-run-order")
        self.assertEqual(b.close_market(ctx, bx_setup(), "p1", "0.02"),
                         "dry-run-close")
        self.assertIsNone(b.cancel_order(ctx, bx_setup(), "o1", "why"))
        self.assertEqual(signer.calls, [])
        self.assertEqual(len(ctx.dry_run_actions), 4)

    def test_cancel_order_verifies(self):
        signer = RecordingSigner()
        ctx = make_ctx(dry_run=False)
        self.assertTrue(bitunix_broker(signer).cancel_order(
            ctx, bx_setup(), "o1", "test"))
        self.assertLess(signer.index_of("POST", "cancel_orders"),
                        signer.index_of("GET", "get_order_detail"))

    def test_cancel_tpsl_uses_id_field_and_tpsl_endpoint(self):
        # Real pending-TPSL row shape (verified live Dec 10 on XRPUSDT):
        # the id is in `id`, not `orderId`; the cancel goes to the TPSL
        # endpoint, never the trade cancel endpoint. Scoped by
        # positionId (Batch A item 1): the row bound to another
        # position (the opposite hedge leg, positionId p2) survives.
        calls = []
        pending = [
            {"id": "9141740667549212007", "positionId": "9141740667549212007",
             "symbol": "XRPUSDT", "base": "XRP", "quote": "USDT",
             "tpPrice": "0.767", "tpStopType": "LAST_PRICE",
             "tpOrderType": "MARKET", "tpQty": "64"},
            {"id": "sl1", "positionId": "p2", "symbol": "XRPUSDT",
             "base": "XRP", "quote": "USDT", "slPrice": "0.79",
             "slStopType": "MARK_PRICE", "slOrderType": "MARKET",
             "slQty": "64"},
            {}]

        def signer(method, path, params=None, data=None, timeout=30):
            calls.append((method, path, data))
            if "tpsl/get_pending_orders" in path:
                return {"code": 0, "data": list(pending)}
            if "tpsl/cancel_order" in path:
                pending[:] = [o for o in pending
                              if str(o.get("id") or "")
                              != str(data["orderId"])]
                return {"code": 0, "data": {"orderId": data["orderId"]}}
            return {"code": 0, "data": {}}

        bitunix_broker(signer).cancel_tpsl(
            make_ctx(dry_run=False),
            bx_setup(symbol="XRPUSDT", target=0.767,
                     position_id="9141740667549212007"))
        cancelled = [(c[0], c[1], c[2]) for c in calls if c[0] == "POST"]
        self.assertEqual(cancelled, [
            ("POST", "/api/v1/futures/tpsl/cancel_order",
             {"symbol": "XRPUSDT", "orderId": "9141740667549212007"})])
        self.assertEqual([c for c in calls if "trade/cancel_orders" in c[1]],
                         [])
        # The hedge leg's stop row and the empty row survive.
        self.assertEqual([o.get("id") for o in pending], ["sl1", None])

    def test_cancel_tpsl_hedge_leg_rows_survive_exit_cancel(self):
        # Batch A item 1: a long and a short hedge position on one
        # symbol, each with TP and SL rows, plus an unattributed
        # row. The long's exit cancel removes only the long's rows;
        # the short keeps its TP and stop.
        pending = [
            {"id": "long-tp", "positionId": "pos-long",
             "symbol": "BTCUSDT", "tpPrice": "50000"},
            {"id": "long-sl", "positionId": "pos-long",
             "symbol": "BTCUSDT", "slPrice": "46000"},
            {"id": "short-tp", "positionId": "pos-short",
             "symbol": "BTCUSDT", "tpPrice": "43000"},
            {"id": "short-sl", "positionId": "pos-short",
             "symbol": "BTCUSDT", "slPrice": "51000"},
            {"id": "orphan", "symbol": "BTCUSDT", "tpPrice": "99999"}]

        def signer(method, path, params=None, data=None, timeout=30):
            if "tpsl/get_pending_orders" in path:
                return {"code": 0, "data": list(pending)}
            if "tpsl/cancel_order" in path:
                pending[:] = [o for o in pending
                              if str(o.get("id") or "")
                              != str(data["orderId"])]
                return {"code": 0, "data": {"orderId": data["orderId"]}}
            return {"code": 0, "data": {}}

        bitunix_broker(signer).cancel_tpsl(
            make_ctx(dry_run=False),
            bx_setup(position_id="pos-long", status="in_trade"))
        self.assertEqual([o["id"] for o in pending],
                         ["short-tp", "short-sl", "orphan"])

    def test_cancel_tpsl_without_position_id_refuses(self):
        # No recorded position_id: the rows cannot be attributed, so
        # the cancel refuses (NEEDS AGENT) instead of cancelling
        # symbol-wide and stripping the hedge leg.
        calls = []

        def signer(method, path, params=None, data=None, timeout=30):
            calls.append((method, path, data))
            if "tpsl/get_pending_orders" in path:
                return {"code": 0, "data": [
                    {"id": "tp1", "positionId": "pos-1"}]}
            return {"code": 0, "data": {}}

        with self.assertRaises(store.SetupError) as cm:
            bitunix_broker(signer).cancel_tpsl(
                make_ctx(dry_run=False), bx_setup())
        self.assertIn("NEEDS AGENT", str(cm.exception))
        self.assertEqual([c for c in calls if c[0] == "POST"], [])

    def test_cancel_tpsl_orderId_fallback_shape(self):
        # Rows carrying only `orderId` (no `id`) still cancel, via the
        # TPSL endpoint.
        calls = []
        pending = [{"orderId": "tp1", "positionId": "pos-1"},
                   {"orderId": "sl1", "positionId": "pos-1"}]

        def signer(method, path, params=None, data=None, timeout=30):
            calls.append((method, path, data))
            if "tpsl/get_pending_orders" in path:
                return {"code": 0, "data": list(pending)}
            if "tpsl/cancel_order" in path:
                pending[:] = [o for o in pending
                              if str(o.get("orderId") or "")
                              != str(data["orderId"])]
                return {"code": 0, "data": {"orderId": data["orderId"]}}
            return {"code": 0, "data": {}}

        bitunix_broker(signer).cancel_tpsl(
            make_ctx(dry_run=False), bx_setup(position_id="pos-1"))
        cancelled = [c[2]["orderId"] for c in calls
                     if "tpsl/cancel_order" in c[1]]
        self.assertEqual(cancelled, ["tp1", "sl1"])
        self.assertEqual(pending, [])

    def test_cancel_tpsl_verify_raises_if_still_pending(self):
        # A successful cancel response does not guarantee the cancel took:
        # if the id is still pending on the re-read, raise.
        def signer(method, path, params=None, data=None, timeout=30):
            if "tpsl/get_pending_orders" in path:
                return {"code": 0, "data": [
                    {"id": "tp1", "positionId": "pos-1"}]}
            return {"code": 0, "data": {"orderId": "tp1"}}

        with self.assertRaises(RuntimeError) as cm:
            bitunix_broker(signer).cancel_tpsl(
                make_ctx(dry_run=False), bx_setup(position_id="pos-1"))
        self.assertIn("still pending", str(cm.exception))

    def test_cancel_tpsl_dry_run_records_would(self):
        # Dry-run: the pending read happens, no cancel is sent, one WOULD
        # action per pending row.
        calls = []

        def signer(method, path, params=None, data=None, timeout=30):
            calls.append((method, path, data))
            if "tpsl/get_pending_orders" in path:
                return {"code": 0, "data": [
                    {"id": "tp1", "positionId": "pos-1"},
                    {"id": "sl1", "positionId": "pos-1"}]}
            return {"code": 0, "data": {}}

        ctx = make_ctx(dry_run=True)
        bitunix_broker(signer).cancel_tpsl(
            ctx, bx_setup(position_id="pos-1"))
        self.assertEqual([c for c in calls if c[0] == "POST"], [])
        self.assertEqual([a["action"] for a in ctx.dry_run_actions],
                         ["cancel TP/SL order tp1 (TP/SL cancel on exit)",
                          "cancel TP/SL order sl1 (TP/SL cancel on exit)"])

    def test_exit_close_dry_run_cancels_tpsl_before_close(self):
        # The monitor's exit-close path through the real broker, dry-run:
        # cancel the pending TP/SL first, then the market close. Nothing
        # is sent; both actions are recorded as WOULD, cancel first.
        calls = []

        def signer(method, path, params=None, data=None, timeout=30):
            calls.append((method, path, data))
            if "tpsl/get_pending_orders" in path:
                return {"code": 0, "data": [
                    {"id": "9141740667549212007",
                     "positionId": "9141740667549212007",
                     "symbol": "XRPUSDT", "tpPrice": "0.767"}]}
            return {"code": 0, "data": {}}

        ctx = make_ctx(dry_run=True)
        inject_broker(ctx, bitunix_broker(signer))
        setup = bx_setup(symbol="XRPUSDT", direction="short",
                         status="in_trade", entry_price=0.79, size=64,
                         target=0.767,
                         position_id="9141740667549212007",
                         exit={"price": 0.80, "timeframe": "1d"})
        position = {"positionId": "9141740667549212007", "qty": "64",
                    "unrealizedPNL": "0.04"}
        checker_out = {"exit_hit": True, "exit_close": 0.782,
                       "close": 0.782}
        status = position_mgr.evaluate_exit_bitunix(ctx, setup, checker_out,
                                                   position)
        self.assertEqual(status, "closed_exit")
        self.assertEqual([c for c in calls if c[0] == "POST"], [])
        self.assertEqual([a["action"] for a in ctx.dry_run_actions], [
            "cancel TP/SL order 9141740667549212007 (TP/SL cancel on exit)",
            "close position: market close 64 XRPUSDT (position side SELL, "
            "positionId 9141740667549212007)"])

    def test_close_market_binds_position(self):
        signer = RecordingSigner(order_id="c1")
        oid = bitunix_broker(signer).close_market(
            make_ctx(dry_run=False), bx_setup(direction="short"), 77, "0.02")
        self.assertEqual(oid, "c1")
        data = signer.posts("place_order")[0][3]
        self.assertEqual(data, {"symbol": "BTCUSDT", "side": "SELL",
                                "tradeSide": "CLOSE", "orderType": "MARKET",
                                "qty": "0.02", "positionId": "77"})

    def _positions_signer(self, rows):
        return lambda m, p, params=None, data=None, timeout=30: (
            {"code": 0, "data": rows} if "get_pending_positions" in p
            else {"code": 0, "data": {}})

    def test_positions_are_unified_and_raw(self):
        # Live row shape (Dec 15, 2026): no markPrice field exists;
        # current_price is mark derived from unrealizedPNL:
        # short 47000 - 2.0/0.02 = 46900.
        rows = [{"positionId": 5, "symbol": "BTCUSDT", "side": "SELL",
                 "qty": "0.02", "avgOpenPrice": "47000",
                 "unrealizedPNL": "2.0", "leverage": 5, "marginMode": "CROSS"}]
        (p,) = bitunix_broker(self._positions_signer(rows)).positions("BTCUSDT")
        self.assertIsInstance(p, broker.Position)
        self.assertEqual((p.symbol, p.venue, p.side, p.qty, p.entry_price,
                          p.current_price, p.unrealized, p.leverage,
                          p.margin_mode, p.position_id),
                         ("BTCUSDT", "bitunix", "short", 0.02, 47000.0,
                          46900.0, 2.0, 5, "CROSS", "5"))
        # Raw keys read exactly as before (the flows read them).
        self.assertEqual(p.get("avgOpenPrice"), "47000")
        self.assertEqual(p["positionId"], 5)

    def test_derived_mark_live_shape_and_long(self):
        # Verbatim live values: short mark = 47011.4 -
        # 55.14288/0.0208 = 44360.3. Long mirror: 100 + 10/0.5 = 120.
        live = {"positionId": "1", "symbol": "BTCUSDT",
                "marginCoin": "USDT", "qty": "0.0208",
                "entryValue": "977.83712", "side": "SELL",
                "marginMode": "CROSS", "positionMode": "HEDGE",
                "leverage": 50, "fee": "0", "funding": "0",
                "realizedPNL": "0", "margin": "19.5567424",
                "unrealizedPNL": "55.14288", "liqPrice": "0",
                "avgOpenPrice": "47011.4", "marginRate": "0",
                "ctime": "0", "mtime": "0", "subAccountId": "0"}
        p = broker.Position.from_bitunix(live)
        self.assertAlmostEqual(p.current_price, 44360.3, places=9)
        long_row = dict(live, side="BUY", qty="0.5",
                        avgOpenPrice="100", unrealizedPNL="10")
        self.assertEqual(
            broker.Position.from_bitunix(long_row).current_price,
            120.0)
        # An invented markPrice field is ignored: derived is the
        # only code path.
        invented = dict(live, markPrice="1")
        self.assertAlmostEqual(
            broker.Position.from_bitunix(invented).current_price,
            44360.3, places=9)

    def test_derived_mark_guards(self):
        base = {"positionId": "1", "symbol": "BTCUSDT", "side": "BUY",
                "qty": "0.5", "avgOpenPrice": "100",
                "unrealizedPNL": "10"}
        cases = [
            dict(base, qty="0"), dict(base, qty="-0.5"),
            {k: v for k, v in base.items() if k != "qty"},
            {k: v for k, v in base.items() if k != "avgOpenPrice"},
            {k: v for k, v in base.items() if k != "unrealizedPNL"},
            dict(base, unrealizedPNL="n/a"),
            dict(base, unrealizedPNL="nan"),
            dict(base, unrealizedPNL="inf"),
            dict(base, avgOpenPrice="n/a"),
            dict(base, side="HOLD"),
            # Derived mark non-positive: long 100 - 150/1 < 0,
            # short 100 - 150/1 < 0.
            dict(base, qty="1", unrealizedPNL="-150"),
            dict(base, side="SELL", qty="1", unrealizedPNL="150"),
        ]
        for row in cases:
            with self.subTest(row=row):
                self.assertIsNone(
                    broker.Position.from_bitunix(row).current_price)

    def test_find_position_side_and_qty_not_positions_zero(self):
        rows = [{"positionId": "a", "symbol": "BTCUSDT", "side": "SELL", "qty": "0.02"},
                {"positionId": "b", "symbol": "BTCUSDT", "side": "BUY", "qty": "0.05"},
                {"positionId": "c", "symbol": "BTCUSDT", "side": "BUY", "qty": "0.02"}]
        b = bitunix_broker(self._positions_signer(rows))
        self.assertEqual(b.find_position_for_entry(bx_setup())["positionId"],
                         "c")
        # Ambiguous (two matches) -> None.
        b2 = bitunix_broker(self._positions_signer(rows + [dict(rows[2])]))
        self.assertIsNone(b2.find_position_for_entry(bx_setup()))

    def test_position_matches_fails_closed_without_side(self):
        # Audit item 14(a-c): a side-less row matches neither
        # direction; the correct side still matches; the wrong side
        # still does not.
        b = bitunix_broker(self._positions_signer([]))
        side_less = {"positionId": "x", "symbol": "BTCUSDT", "qty": "0.02"}
        self.assertFalse(b.position_matches(bx_setup(), side_less))
        self.assertFalse(b.position_matches(
            bx_setup(direction="short"), side_less))
        self.assertFalse(b.position_matches(
            bx_setup(), {"positionId": "x", "symbol": "BTCUSDT", "qty": "0.02", "side": ""}))
        self.assertTrue(b.position_matches(
            bx_setup(), {"positionId": "x", "symbol": "BTCUSDT",
                         "qty": "0.02", "side": "BUY"}))
        self.assertTrue(b.position_matches(
            bx_setup(direction="short"),
            {"positionId": "x", "symbol": "BTCUSDT",
             "qty": "0.02", "side": "SELL"}))
        self.assertFalse(b.position_matches(
            bx_setup(), {"positionId": "x", "symbol": "BTCUSDT",
                         "qty": "0.02", "side": "SELL"}))
        # And the entry lookup therefore finds nothing to attribute.
        b2 = bitunix_broker(self._positions_signer([side_less]))
        self.assertIsNone(b2.find_position_for_entry(bx_setup()))

    def test_order_detail(self):
        b = bitunix_broker(lambda *a, **k: {"code": 0,
                                            "data": {"status": "FILLED"}})
        self.assertEqual(b.order_detail("o1"), {"status": "FILLED"})
        bad = bitunix_broker(lambda *a, **k: {"code": 0, "data": []})
        with self.assertRaises(RuntimeError):
            bad.order_detail("o1")

    def test_read_close_fill_prefers_history(self):
        def signer(method, path, params=None, data=None, timeout=30):
            if "get_order_detail" in path:
                return {"code": 0, "data": {"status": "FILLED",
                                            "avgPrice": "46010"}}
            if "get_history_positions" in path:
                return {"code": 0, "data": {"positionList": [
                    {"positionId": "p1", "closePrice": "46000.5",
                     "realizedPNL": "-20.456"}]}}
            return {"code": 0, "data": {}}

        fill, realized = bitunix_broker(signer).read_close_fill(
            make_ctx(dry_run=False), bx_setup(position_id="p1"), "c1")
        self.assertEqual((fill, realized), (46000.5, -20.46))

    def test_read_close_fill_unavailable_raises(self):
        b = bitunix_broker(lambda *a, **k: {"code": 0,
                                            "data": {"status": "NEW_"}})
        with self.assertRaises(store.SetupError):
            b.read_close_fill(make_ctx(dry_run=False), bx_setup(), "c1")

    def test_ensure_account_default_5x_cross_enforced(self):
        signer = RecordingSigner({"marginMode": "ISOLATED", "leverage": 50})
        # Non-dry-run: the enforcement POSTs happen (Item 5: in
        # dry-run they must not).
        ctx = make_ctx(dry_run=False,
                       bitunix_defaults={"leverage": 5,
                                         "margin_mode": "CROSS"})
        bitunix_broker(signer).ensure_account(ctx, bx_setup())
        self.assertEqual(signer.posts("change_margin_mode")[0][3]["marginMode"],
                         "CROSS")
        self.assertEqual(signer.posts("change_leverage")[0][3]["leverage"], 5)

    def test_ensure_account_setup_level_wins(self):
        signer = RecordingSigner({"marginMode": "CROSS", "leverage": 5})
        ctx = make_ctx(dry_run=False,
                       bitunix_defaults={"leverage": 5,
                                         "margin_mode": "CROSS"})
        bitunix_broker(signer).ensure_account(ctx, bx_setup(leverage=10))
        self.assertEqual(signer.posts("change_margin_mode"), [])
        self.assertEqual(signer.posts("change_leverage")[0][3]["leverage"], 10)

    def test_ensure_account_dry_run_posts_nothing(self):
        # Item 5: dry-run must not mutate live leverage/margin mode.
        # The account differs (ISOLATED/50 vs the 5x Cross default),
        # so the changes are recorded as WOULD actions instead.
        signer = RecordingSigner({"marginMode": "ISOLATED", "leverage": 50})
        ctx = make_ctx(dry_run=True,
                       bitunix_defaults={"leverage": 5,
                                         "margin_mode": "CROSS"})
        bitunix_broker(signer).ensure_account(ctx, bx_setup())
        self.assertEqual(signer.posts("change_margin_mode"), [])
        self.assertEqual(signer.posts("change_leverage"), [])
        self.assertEqual([c for c in signer.calls if c[0] == "POST"], [])
        actions = [a["action"] for a in ctx.dry_run_actions]
        self.assertIn("set margin mode to CROSS", actions)
        self.assertIn("set leverage to 5", actions)

    def test_ensure_account_dry_run_noop_when_already_matching(self):
        # Dry-run with the account already at the wanted state: no
        # POSTs and no WOULD actions (nothing to do).
        signer = RecordingSigner({"marginMode": "CROSS", "leverage": 5})
        ctx = make_ctx(dry_run=True,
                       bitunix_defaults={"leverage": 5,
                                         "margin_mode": "CROSS"})
        bitunix_broker(signer).ensure_account(ctx, bx_setup())
        self.assertEqual([c for c in signer.calls if c[0] == "POST"], [])
        self.assertEqual(ctx.dry_run_actions, [])

    def test_account_id_is_none(self):
        signer = RecordingSigner()
        self.assertIsNone(bitunix_broker(signer).account_id(make_ctx()))
        self.assertEqual(signer.calls, [])


# ------------------------------------------------------------- IBKR

ACCOUNTS = {"accounts": ["DU123"], "isPaper": True}


class IBKRBrokerTest(unittest.TestCase):
    def test_account_id_resolved_once_and_cached(self):
        gw = FakeGateway({"/iserver/accounts": ACCOUNTS})
        ctx = make_ctx()
        b = ibkr_broker(gw)
        self.assertEqual(b.account_id(ctx), "DU123")
        self.assertEqual(b.account_id(ctx), "DU123")
        self.assertEqual(len(gw.calls), 1)
        self.assertEqual(ctx.account_id, "DU123")

    def test_ensure_account_is_paper_readiness_check(self):
        gw = FakeGateway({"/iserver/accounts": ACCOUNTS})
        ctx = make_ctx()
        ibkr_broker(gw).ensure_account(ctx, ib_setup())
        self.assertEqual(ctx.account_id, "DU123")
        self.assertEqual(gw.posts(), [])  # no leverage enforcement

    def test_order_detail_normalizes_status(self):
        gw = FakeGateway({"order/status": {"order_status": "Filled"}})
        self.assertEqual(ibkr_broker(gw).order_detail("1")["status"], "Filled")

    def test_read_close_fill_three_attempts(self):
        gw = FakeGateway({"order/status": {"order_status": "Submitted"}})
        with self.assertRaises(store.SetupError):
            ibkr_broker(gw).read_close_fill(make_ctx(), ib_setup(), "c1")
        self.assertEqual(len(gw.calls), 3)
        gw2 = FakeGateway({"order/status": {"status": "Filled",
                                            "average_price": "6010.25"}})
        self.assertEqual(ibkr_broker(gw2).read_close_fill(
            make_ctx(), ib_setup(), "c1"), (6010.25, None))

    def test_positions_scoped_not_ledger(self):
        # Batch G item 22: positions are scoped portfolio rows
        # (account/symbol/contract), never the venue-wide ledger
        # total. Other-account and other-symbol rows are not
        # claimed.
        gw = FakeGateway({"/iserver/accounts": ACCOUNTS,
                          "/positions/0": [
                              {"acctId": "DU123", "ticker": "MES",
                               "conid": 555, "position": 1,
                               "avgPrice": 6000, "mktPrice": 6010,
                               "unrealizedPnl": "12.5"},
                              {"acctId": "OTHER", "ticker": "MES",
                               "conid": 555, "position": 3,
                               "unrealizedPnl": "99"},
                              {"acctId": "DU123", "ticker": "MNQ",
                               "conid": 777, "position": 2,
                               "unrealizedPnl": "50"},
                          ]})
        (p,) = ibkr_broker(gw).positions("MES", ctx=make_ctx())
        self.assertEqual((p.venue, p.unrealized, p.qty, p.side),
                         ("ibkr", 12.5, 1.0, "long"))
        gw0 = FakeGateway({"/iserver/accounts": ACCOUNTS,
                           "/positions/0": []})
        self.assertEqual(ibkr_broker(gw0).positions(ctx=make_ctx()), [])
        self.assertIsNone(ibkr_broker(gw).find_position_for_entry(ib_setup()))

    def _conid_gw(self, post_resp):
        return FakeGateway({
            "/iserver/accounts": ACCOUNTS,
            "secdef/search": [{"symbol": "MES", "conid": 1, "sections": [
                {"secType": "FUT", "exchange": "CME", "months": "DEC26;MAR27"}]}],
            "secdef/info": [{"conid": 555, "multiplier": "5",
                              "maturityDate": "20991218"}],
            "/orders": post_resp,
            "order/status": {"status": "Cancelled"},
        })

    def test_place_market_and_limit_brackets(self):
        # Audit item 7: the stop child id is captured from the POST
        # response exactly like the TP child id.
        gw = self._conid_gw([{"order_id": "e1", "orderType": "MKT"},
                             {"order_id": "t1", "orderType": "LMT",
                              "parentId": "mes-long-e1"},
                             {"order_id": "s1", "orderType": "STP",
                              "parentId": "mes-long-e1"}])
        ctx = make_ctx(dry_run=False)
        b = ibkr_broker(gw)
        self.assertEqual(b.place_market(ctx, ib_setup()), ("e1", "t1", "s1"))
        orders = gw.posts()[-1][2]["orders"]
        self.assertEqual([o["orderType"] for o in orders], ["MKT", "LMT", "STP"])
        self.assertEqual(orders[0]["tif"], "DAY")
        with self.assertRaises(TypeError):
            b.place_limit(ctx, ib_setup())
        gw.responses["/orders"] = [{"order_id": "e2", "orderType": "LMT"}]
        self.assertEqual(b.place_limit(ctx, ib_setup(), 5990),
                         ("e2", None, None))
        entry = gw.posts()[-1][2]["orders"][0]
        self.assertEqual((entry["orderType"], entry["price"], entry["tif"]),
                         ("LMT", 5990, "GTC"))

    def test_bracket_reread_fallback_captures_stop(self):
        # Audit item 7: when the POST response carries no entry id,
        # the account-orders re-read identifies BOTH bracket children
        # by parentId (the read spells them Limit/Stop).
        gw = FakeGateway({
            "/iserver/account/orders": {"orders": [
                {"orderId": 101, "conid": 555, "orderType": "Market",
                 "side": "BUY", "status": "Submitted"},
                {"orderId": 102, "conid": 555, "orderType": "Limit",
                 "side": "SELL", "status": "Submitted", "parentId": 101},
                {"orderId": 103, "conid": 555, "orderType": "Stop",
                 "side": "SELL", "status": "Submitted", "parentId": 101},
            ]},
            "/iserver/accounts": ACCOUNTS,
            "secdef/search": [{"symbol": "MES", "conid": 1, "sections": [
                {"secType": "FUT", "exchange": "CME",
                 "months": "DEC26;MAR27"}]}],
            "secdef/info": [{"conid": 555, "multiplier": "5",
                              "maturityDate": "20991218"}],
            "/orders": [],
            "order/status": {"status": "Cancelled"},
        })
        b = ibkr_broker(gw)
        self.assertEqual(b.place_market(make_ctx(dry_run=False), ib_setup()),
                         ("101", "102", "103"))

    def test_bracket_without_stop_returns_none_stop(self):
        # Audit item 7: a bracket with no stop declared posts no STP
        # child and returns stop None (nothing breaks downstream).
        gw = self._conid_gw([{"order_id": "e1", "orderType": "MKT"},
                             {"order_id": "t1", "orderType": "LMT",
                              "parentId": "mes-long-e1"}])
        b = ibkr_broker(gw)
        self.assertEqual(
            b.place_market(make_ctx(dry_run=False), ib_setup(stop="none")),
            ("e1", "t1", None))
        orders = gw.posts()[-1][2]["orders"]
        self.assertEqual([o["orderType"] for o in orders], ["MKT", "LMT"])

    def test_cancel_close_and_cancel_tpsl(self):
        gw = self._conid_gw({"order_id": "c9"})
        ctx = make_ctx(dry_run=False)
        b = ibkr_broker(gw)
        self.assertTrue(b.cancel_order(ctx, ib_setup(), "o1", "test"))
        self.assertIn(("DELETE", "/iserver/account/DU123/order/o1", None),
                      gw.calls)
        # Declared legs with no recorded ids and none adoptable:
        # refuse, never close under a possible orphan (Batch G).
        with self.assertRaises(store.SetupError):
            b.cancel_tpsl(ctx, ib_setup())
        self.assertEqual(len([c for c in gw.calls if c[0] == "DELETE"]), 1)
        # Both bracket children are cancelled (audit item 7: the stop
        # id is recorded now, so it is not left resting past a close).
        b.cancel_tpsl(ctx, ib_setup(tp_order_id="tp7", stop_order_id="sl7"))
        self.assertIn(("DELETE", "/iserver/account/DU123/order/tp7", None),
                      gw.calls)
        self.assertIn(("DELETE", "/iserver/account/DU123/order/sl7", None),
                      gw.calls)
        self.assertEqual(b.close_market(ctx, ib_setup(), None, None), "c9")
        order = gw.posts()[-1][2]["orders"][0]
        self.assertEqual((order["orderType"], order["side"]), ("MKT", "SELL"))

    def test_dry_run_placement_returns_early(self):
        gw = self._conid_gw({})
        ctx = make_ctx(dry_run=True)
        b = ibkr_broker(gw)
        self.assertEqual(b.place_market(ctx, ib_setup()),
                         ("dry-run-entry", "dry-run-tp", "dry-run-stop"))
        self.assertIsNone(b.cancel_order(ctx, ib_setup(), "o1", "x"))
        self.assertEqual(gw.posts(), [])

    def test_paused_flag_refuses_placement(self):
        gw = self._conid_gw([{"order_id": "e1", "orderType": "MKT"}])
        for dry in (False, True):
            ctx = make_ctx(dry_run=dry, ibkr_paused=True)
            b = ibkr_broker(gw)
            with self.assertRaises(broker.BrokerPausedError):
                b.place_market(ctx, ib_setup())
            with self.assertRaises(broker.BrokerPausedError):
                b.place_limit(ctx, ib_setup(), 5990)
        self.assertEqual(gw.posts(), [])
        # The Broker never clears the flag.
        self.assertTrue(ctx.ibkr_paused)


# ------------------------------------------------------------- flows

def checker_out(close=48000.0, **kw):
    out = {"status": "no_trigger", "close": close, "now_price": close,
           "now_price_asof": dt.datetime.now(dt.timezone.utc).strftime(
                        "%Y-%m-%dT%H:%M:%SZ"),
           "timeframe": "4h",
           "watermark": {"exit": {"stored": None,
                                  "newest_open_utc": "2026-12-09T00:00:00Z"}},
           "exit_bar_utc": "2026-12-09 00:00"}
    out.update(kw)
    return out


class FlowParityTest(unittest.TestCase):
    """The flows through a FakeBroker on the RunContext."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def ctx_for(self, setup, fake, mock=None, dry_run=False):
        ctx = make_ctx(utc(2026, 12, 9, 18, 1), dry_run=dry_run)
        inject_broker(ctx, fake)
        path = os.path.join(self.tmp.name, setup["id"] + ".json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(setup, f)
        ctx.setup_paths = {setup["id"]: path}
        m = {setup["id"] + ":anchor-check": {"status": "anchor_ok"}}
        m.update(mock or {})
        # The run's checker mock, on the RunContext (Dec 10).
        ctx.checker_mock = m
        return ctx

    def assert_account_before_place(self, fake, place_name):
        names = fake.names()
        self.assertIn("ensure_account", names)
        self.assertIn(place_name, names)
        self.assertLess(names.index("ensure_account"), names.index(place_name))

    def test_do_entry_calls_ensure_account_before_place(self):
        setup = bx_setup()
        fake = FakeBroker("bitunix", place_result="ord-1", positions=[
            {"positionId": "p1", "symbol": "BTCUSDT",
             "side": "BUY", "qty": "0.02",
             "avgOpenPrice": "47950", "leverage": 5, "marginMode": "CROSS"}])
        ctx = self.ctx_for(setup, fake)
        status = entry.TriggerEntry().place(ctx, setup, checker_out())
        self.assertEqual(status, "in_trade")
        self.assert_account_before_place(fake, "place_market")
        self.assertEqual(setup["order_id"], "ord-1")
        self.assertEqual(setup["entry_price"], 47950.0)
        self.assertEqual(setup["position_id"], "p1")
        self.assertEqual(setup["position_leverage"], 5)

    def test_plain_limit_retry_calls_ensure_account_before_place(self):
        setup = bx_setup(id="btc-long-limit", limit_price=47000.0)
        setup.pop("line")
        fake = FakeBroker("bitunix", place_result="ord-2")
        ctx = self.ctx_for(setup, fake, {setup["id"]: checker_out()})
        self.assertEqual(entry.PlainLimitEntry().watch(ctx, setup), "watching")
        self.assert_account_before_place(fake, "place_limit")
        self.assertIn(("place_limit", setup["id"], 47000.0, None), fake.calls)
        self.assertEqual(setup["order_id"], "ord-2")

    def test_line_limit_retry_calls_ensure_account_before_place(self):
        setup = bx_setup(id="btc-long-ll", line_limit={"timeframe": "4h"})
        setup.pop("line")
        fake = FakeBroker("bitunix", place_result="ord-3")
        ctx = self.ctx_for(setup, fake, {
            setup["id"]: checker_out(line_limit_price=47123.4567)})
        self.assertEqual(entry.LineLimitEntry().watch(ctx, setup),
                         "watching")
        self.assert_account_before_place(fake, "place_limit")
        self.assertIn(("place_limit", setup["id"], 47123.4567, None), fake.calls)

    def test_line_limit_move_ensures_account_before_cancel(self):
        setup = bx_setup(id="btc-long-ll", line_limit={"timeframe": "4h"},
                         order_id="old", line_limit_price=47000.0)
        setup.pop("line")
        fake = FakeBroker("bitunix", place_result="new")
        ctx = self.ctx_for(setup, fake, {
            setup["id"]: checker_out(line_limit_price=47100.0)})
        entry.LineLimitEntry().watch(ctx, setup)
        names = fake.names()
        self.assertLess(names.index("ensure_account"),
                        names.index("cancel_order"))
        self.assertLess(names.index("cancel_order"), names.index("place_limit"))
        self.assertEqual(setup["order_id"], "new")

    def test_account_failure_places_nothing(self):
        setup = bx_setup()
        fake = FakeBroker("bitunix", account_error="could not read leverage")
        ctx = self.ctx_for(setup, fake)
        with self.assertRaises(store.SetupError):
            entry.TriggerEntry().place(ctx, setup, checker_out())
        self.assertNotIn("place_market", fake.names())

    def test_limit_reaching_market_path_stops_loudly(self):
        setup = bx_setup(id="btc-long-limit", limit_price=47000.0)
        setup.pop("line")
        fake = FakeBroker("bitunix")
        ctx = self.ctx_for(setup, fake)
        with self.assertRaises(store.SetupError) as cm:
            entry.TriggerEntry().place(ctx, setup, checker_out())
        self.assertIn("limit entries route to the limit flows",
                      str(cm.exception))
        self.assertNotIn("place_market", fake.names())
        self.assertNotIn("place_limit", fake.names())

    def test_placement_failure_parity(self):
        setup = bx_setup()
        fake = FakeBroker("bitunix", place_error="boom")
        ctx = self.ctx_for(setup, fake)
        self.assertEqual(entry.TriggerEntry().place(ctx, setup, checker_out()),
                         "trigger_retry")
        self.assertEqual(setup["entry_attempts"], 1)
        self.assertTrue(ctx.error_items[0]["reason"].startswith(
            "Entry failed (attempt 1 of 3): boom"))

    def test_ibkr_paused_do_entry_places_no_order(self):
        setup = ib_setup(line={"timeframe": "30m"})
        setup.pop("trigger_price")
        fake = FakeBroker("ibkr")
        ctx = self.ctx_for(setup, fake)
        ctx.ibkr_paused = True
        status = entry.TriggerEntry().place(ctx, setup, checker_out(6000.0))
        self.assertEqual(status, "trigger_retry")
        self.assertNotIn("order_id", setup)
        self.assertIn("IBKR is paused", setup["last_entry_error"])

    def test_exit_bitunix_uses_exchange_fill(self):
        setup = bx_setup(status="in_trade", position_id="p1",
                         entry_price=48000.0)
        fake = FakeBroker("bitunix", close_fill=(46005.0, -40.1), positions=[
            {"positionId": "p1", "symbol": "BTCUSDT",
             "side": "BUY", "qty": "0.02",
             "unrealizedPNL": "-30"}])
        ctx = self.ctx_for(setup, fake, {setup["id"]: checker_out(
            46100.0, exit_hit=True, exit_close=46100.0)})
        status = position_mgr.manage(ctx, setup)
        self.assertEqual(status, "closed_exit")
        names = fake.names()
        self.assertLess(names.index("cancel_tpsl"), names.index("close_market"))
        self.assertIn(("close_market", "p1", "0.02"), fake.calls)
        self.assertEqual(ctx.exits[0]["realized"], -40.1)

    def test_in_trade_live_block_from_broker_position(self):
        setup = bx_setup(status="in_trade", position_id="p1",
                         entry_price=48000.0)
        fake = FakeBroker("bitunix", positions=[
            {"positionId": "p1", "symbol": "BTCUSDT",
             "side": "BUY", "qty": "0.02",
             "unrealizedPNL": "12.5", "leverage": 5, "marginMode": "CROSS"}])
        ctx = self.ctx_for(setup, fake, {setup["id"]: checker_out()})
        self.assertEqual(position_mgr.manage(ctx, setup), "in_trade")
        live = ctx.live[0]
        self.assertEqual((live["unrealized"], live["leverage"],
                          live["margin_mode"]), (12.5, 5, "CROSS"))

    def test_position_gone_reconciles_from_history(self):
        setup = bx_setup(status="in_trade", position_id="p1",
                         entry_price=48000.0)
        fake = FakeBroker("bitunix", positions=[], history=[
            {"positionId": "p1", "closePrice": "50001", "realizedPNL": "39.9"}])
        ctx = self.ctx_for(setup, fake, {setup["id"]: checker_out(49000.0)})
        status = position_mgr.manage(ctx, setup)
        self.assertEqual(status, "closed_tp")
        self.assertEqual(ctx.exits[0]["realized"], 39.9)

    def test_max_wait_expiry_cancels_through_broker(self):
        setup = bx_setup(id="btc-long-limit", limit_price=47000.0,
                         order_id="o5", max_wait="1 day",
                         created="2026-12-01T00:00:00Z")
        setup.pop("line")
        fake = FakeBroker("bitunix")
        ctx = self.ctx_for(setup, fake)
        self.assertTrue(store.max_wait_expired(setup, ctx.now))
        self.assertEqual(monitor.process_setup(ctx, setup, "x.json"), "expired")
        self.assertIn(("cancel_order", "o5", "max_wait expiry"), fake.calls)

    def test_max_wait_expiry_with_partial_position_flags_not_archives(self):
        # Item 4: an expiring limit whose order is partially filled
        # must NOT be archived. The remainder is cancelled so it
        # cannot fill further, the partial fill is recorded, and the
        # setup stays watching with a NEEDS AGENT flag. The partial
        # position is NOT auto-closed.
        setup = bx_setup(id="btc-long-limit", limit_price=47000.0,
                         order_id="o5", max_wait="1 day",
                         created="2026-12-01T00:00:00Z")
        setup.pop("line")
        fake = FakeBroker("bitunix")
        fake.order_details["o5"] = {"status": "PART_FILLED",
                                    "qty": "0.02", "tradeQty": "0.01"}
        ctx = self.ctx_for(setup, fake)
        self.assertTrue(store.max_wait_expired(setup, ctx.now))
        self.assertEqual(monitor.process_setup(ctx, setup, "x.json"),
                         "watching")
        self.assertEqual(setup.get("filled_qty"), 0.01)
        self.assertIn(("cancel_order", "o5",
                       "max_wait expiry (partial fill; remainder)"),
                      fake.calls)
        self.assertEqual(len(ctx.errors), 1)
        self.assertEqual(ctx.errors[0]["setup_id"], "btc-long-limit")
        self.assertIn("NEEDS AGENT", ctx.errors[0]["detail"])
        self.assertEqual(len(ctx.error_items), 1)
        self.assertEqual(ctx.skipped, [])


if __name__ == "__main__":
    unittest.main()
