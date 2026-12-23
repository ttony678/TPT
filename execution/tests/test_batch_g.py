#!/usr/bin/env python3
"""Batch G tests (audit items 22-23, Dec 12, 2026).

Item 22 (IBKR/checker gaps): scoped IBKR position/leg attribution
(never the venue-wide ledger), above-1h close triggers refused at
load/monitor (ADR-0005; exit timeframes unrestricted), exit-walk
truncation flagged incomplete with the watermark held, incomplete
4h buckets never evaluated as closed, bracket legs adopted or
flagged, one conid/multiplier resolver, Bitunix bar contiguity,
now_price failure not gating exit, unified watermark defaults.

Item 23 (file-truth): duplicate setup ids neither place,
unreadable siblings block lockout and count cap, same-status
mutations persist, terminal archive self-heals without clobbering,
market entries place deterministically in the monitor.

All venue calls are faked; no live orders, no live state.
"""
import datetime as dt
import importlib.util
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _harness import (FakeBroker, load_checker, load_lib,  # noqa: E402
                      load_monitor, make_ctx, run_checker)

monitor = load_monitor()
store = load_lib("setup")
placement = load_lib("placement")
position_mgr = load_lib("position")
broker_mod = load_lib("broker")
instrument = load_lib("instrument")
BITUNIX = load_checker("bitunix")
IBKR = load_checker("ibkr")

NOW = dt.datetime(2026, 12, 9, 18, 1, tzinfo=dt.timezone.utc)
VENUE_MOCK = {
    "GET /api/v1/futures/account": {
        "code": 0, "data": {"marginCoin": "USDT",
                            "marginMode": "CROSS", "leverage": 5}},
    "GET /iserver/accounts": {
        "accounts": ["DUA190049"], "isPaper": True,
        "selectedAccount": "DUA190049"},
}


def utc(y, m, d, hh, mm=0):
    return dt.datetime(y, m, d, hh, mm, tzinfo=dt.timezone.utc)


def flat_line(price=47000.0):
    return {"kind": "ray", "scale": "log",
            "anchor1": {"price": price, "time_utc": "2026-12-09 00:00"},
            "anchor2": {"price": price, "time_utc": "2026-12-09 04:00"},
            "log_slope_per_bar": 0.0}


def bx_setup(**kw):
    s = {"id": "btc-long", "venue": "bitunix", "symbol": "BTCUSDT",
         "direction": "long", "timeframe": "1h", "status": "watching",
         "target": 50000, "stop": "none", "size": 0.02,
         "created": "2026-12-09T10:00:00-08:00", "max_wait": "2 days",
         "category": "reps", "chart_feed": "BITUNIX:BTCUSDT"}
    s.update(kw)
    return s


def ib_setup(**kw):
    s = {"id": "mes-long", "venue": "ibkr", "symbol": "MES",
         "direction": "long", "timeframe": "1h", "status": "watching",
         "target": 7400, "stop": "none", "size": 1,
         "created": "2026-12-09T10:00:00-08:00", "max_wait": "2 days",
         "category": "reps"}
    s.update(kw)
    return s


def checker_out(status="no_trigger", now_price=48000.0, **kw):
    out = {"status": status, "now_price": now_price,
           "now_price_asof": dt.datetime.now(dt.timezone.utc).strftime(
                        "%Y-%m-%dT%H:%M:%SZ"),
           "close": now_price,
           "watermark": {
               "trigger": {"stored": None,
                           "newest_open_utc": "2026-12-09T17:00:00Z"},
               "exit": {"stored": None,
                        "newest_open_utc": "2026-12-09T17:00:00Z"}},
           "exit_bar_utc": "2026-12-09 17:00"}
    out.update(kw)
    return out


def run_monitor(tmp, files, checker_mock=None, brokers=None,
                dry_run=False, now=NOW):
    """files: list of (venue, filename, dict-or-text)."""
    setup_dir = os.path.join(tmp, "setups")
    for venue in ("bitunix", "ibkr"):
        os.makedirs(os.path.join(setup_dir, venue, "setups"),
                    exist_ok=True)
    for venue, name, content in files:
        path = os.path.join(setup_dir, venue, "setups", name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            if isinstance(content, str):
                f.write(content)
            else:
                json.dump(content, f)
    old = monitor._BROKER_MOCK
    try:
        monitor._BROKER_MOCK = brokers or {"bitunix": FakeBroker()}
        return monitor.run(
            now, dry_run=dry_run, setup_dir=setup_dir,
            out_dir=os.path.join(tmp, "out"),
            ignore_ibkr_file=os.path.join(tmp, "no-flag"),
            bitunix_defaults_file=os.path.join(tmp, "no-defaults"),
            checker_mock=checker_mock or {},
            venue_mock=dict(VENUE_MOCK))
    finally:
        monitor._BROKER_MOCK = old


def read_json(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


# ---------------------------------------------------------- item 22

class Above1hTriggerTests(unittest.TestCase):
    def errors(self, setup):
        return store.validate_setup(setup)

    def test_ibkr_line_trigger_4h_invalid(self):
        errs = self.errors(ib_setup(timeframe="4h", line=flat_line(7200),
                                    line_timeframe="4h"))
        self.assertTrue(any(e["field"] == "timeframe" for e in errs),
                        errs)

    def test_ibkr_price_trigger_1d_1w_invalid(self):
        for tf in ("1d", "1w"):
            errs = self.errors(ib_setup(timeframe=tf,
                                        trigger_price=7250))
            self.assertTrue(
                any("ADR-0005" in e["error"] for e in errs), (tf, errs))

    def test_ibkr_1h_trigger_4h_line_and_1d_exit_valid(self):
        # ADR-0005 restricts the close-trigger timeframe only: a
        # 4h line with a 1h trigger, and a 1d exit, stay valid.
        errs = self.errors(ib_setup(
            timeframe="1h", line=flat_line(7200), line_timeframe="4h",
            chart_feed="CME_MINI:MES1!",
            exit={"price": 7150, "timeframe": "1d"}))
        self.assertEqual(errs, [])

    def test_ibkr_limit_and_market_timeframe_not_restricted(self):
        self.assertEqual(self.errors(ib_setup(
            timeframe="4h", limit_price=7180)), [])
        self.assertEqual(self.errors(ib_setup(timeframe="1d")), [])

    def test_bitunix_4h_trigger_valid(self):
        self.assertEqual(self.errors(bx_setup(
            timeframe="4h", trigger_price=47500)), [])

    def test_placement_guard_refuses_bypassing_validation(self):
        ctx = make_ctx(now=NOW, dry_run=False)
        ctx.brokers["ibkr"] = FakeBroker("ibkr")
        with self.assertRaises(store.SetupError):
            s = ib_setup(timeframe="4h", trigger_price=7250)
            placement.run_entry_guards(
                ctx, s, checker_out(now_price=7260.0),
                placement.Wanted(s, "market"))

    def test_monitor_flags_ibkr_4h_trigger_never_trades(self):
        with tempfile.TemporaryDirectory() as tmp:
            fb = FakeBroker("ibkr")
            handoff = run_monitor(
                tmp, [("ibkr", "mes-long.json",
                       ib_setup(timeframe="4h", trigger_price=7250))],
                checker_mock={"mes-long": checker_out(
                    "trigger", 7260.0)},
                brokers={"ibkr": fb, "bitunix": FakeBroker()})
            self.assertNotIn("place_market", fb.names())
            self.assertTrue(any(
                "ADR-0005" in e["detail"]
                for e in handoff["errors"]), handoff["errors"])


class WatermarkDefaultTests(unittest.TestCase):
    def test_exit_watermark_default_is_1h_not_30m(self):
        setup = {"id": "x", "exit": {"price": 1}}
        store.set_exit_watermark(setup, checker_out())
        self.assertEqual(list(setup["watermarks"]), ["1h"])

    def test_checker_reported_timeframe_wins(self):
        setup = {"id": "x", "timeframe": "30m",
                 "exit": {"price": 1, "timeframe": "30m"}}
        out = checker_out()
        out["watermark"]["exit"]["timeframe"] = "4h"
        store.set_exit_watermark(setup, out)
        self.assertEqual(list(setup["watermarks"]), ["4h"])


class FakeGateway:
    def __init__(self, responses):
        self.responses = responses
        self.calls = []

    def __call__(self, method, path, data=None, timeout=30):
        self.calls.append((method, path))
        for frag, resp in self.responses.items():
            if frag in path:
                return resp(method, path) if callable(resp) else resp
        return {}


ACCOUNTS = {"accounts": ["DU123"], "isPaper": True,
            "selectedAccount": "DU123"}


def ibkr_broker(gw):
    return broker_mod.IBKRBroker(
        store, gateway=gw,
        post_with_reply=lambda p, d, timeout=30: gw("POST", p, d),
        sleep=lambda s: None)


def conid_gateway(info_by_month):
    def info(method, path):
        for month, row in info_by_month.items():
            if "month=%s" % month in path:
                return [row]
        return []
    return FakeGateway({
        "/iserver/accounts": ACCOUNTS,
        "secdef/search": [{"symbol": "MES", "conid": 1, "sections": [
            {"secType": "FUT", "exchange": "CME",
             "months": "DEC26;MAR27"}]}],
        "secdef/info": info,
    })


class ConidResolverTests(unittest.TestCase):
    def test_broker_skips_expired_first_month(self):
        gw = conid_gateway({
            "DEC26": {"conid": 111, "multiplier": "5",
                      "maturityDate": "20200101"},
            "MAR27": {"conid": 222, "multiplier": "5",
                      "maturityDate": "20990319"}})
        ctx = make_ctx(now=NOW, dry_run=False)
        self.assertEqual(ibkr_broker(gw).resolve_conid(ctx, "MES"),
                         (222, 5.0))

    def test_missing_multiplier_refuses(self):
        gw = conid_gateway({
            "DEC26": {"conid": 111, "maturityDate": "20991218"}})
        ctx = make_ctx(now=NOW, dry_run=False)
        with self.assertRaises(RuntimeError):
            ibkr_broker(gw).resolve_conid(ctx, "MES")

    def test_missing_conid_refuses(self):
        gw = conid_gateway({
            "DEC26": {"multiplier": "5",
                      "maturityDate": "20991218"}})
        ctx = make_ctx(now=NOW, dry_run=False)
        with self.assertRaises(RuntimeError):
            ibkr_broker(gw).resolve_conid(ctx, "MES")


class BracketLegTests(unittest.TestCase):
    def orders_gw(self, orders):
        return FakeGateway({
            "/iserver/accounts": ACCOUNTS,
            "/iserver/account/orders": {"orders": orders},
            "secdef/search": [{"symbol": "MES", "conid": 1,
                               "sections": [{"secType": "FUT",
                                             "exchange": "CME",
                                             "months": "DEC26"}]}],
            "secdef/info": [{"conid": 555, "multiplier": "5",
                             "maturityDate": "20991218"}],
        })

    def test_reread_ambiguous_candidates_not_adopted(self):
        orders = [
            {"orderId": 1, "conid": 555, "orderType": "Market",
             "side": "BUY", "status": "Submitted", "cOID": "other-e1"},
            {"orderId": 2, "conid": 555, "orderType": "Market",
             "side": "BUY", "status": "Submitted", "cOID": "third-e1"},
        ]
        b = ibkr_broker(self.orders_gw(orders))
        self.assertEqual(
            b._reread_bracket(555, "MKT", "BUY", coid="mes-long-e1"),
            (None, None, None))

    def test_reread_coid_match_adopts_own_bracket(self):
        orders = [
            {"orderId": 1, "conid": 555, "orderType": "Market",
             "side": "BUY", "status": "Submitted", "cOID": "other-e1"},
            {"orderId": 2, "conid": 555, "orderType": "Market",
             "side": "BUY", "status": "Submitted",
             "cOID": "mes-long-e1"},
            {"orderId": 3, "conid": 555, "orderType": "Limit",
             "side": "SELL", "status": "Submitted", "parentId": 2},
            {"orderId": 4, "conid": 555, "orderType": "Stop",
             "side": "SELL", "status": "Submitted", "parentId": 2},
        ]
        b = ibkr_broker(self.orders_gw(orders))
        self.assertEqual(
            b._reread_bracket(555, "MKT", "BUY", coid="mes-long-e1"),
            ("2", "3", "4"))

    def test_adopt_unique_child_leg(self):
        orders = [{"orderId": 9, "conid": 555, "orderType": "Limit",
                   "side": "SELL", "status": "Submitted",
                   "parentId": "entry-1", "price": 7400,
                   "quantity": 1}]
        b = ibkr_broker(self.orders_gw(orders))
        setup = ib_setup(order_id="entry-1", status="in_trade")
        ctx = make_ctx(now=NOW, dry_run=False)
        self.assertTrue(b.adopt_bracket_legs(ctx, setup))
        self.assertEqual(setup["tp_order_id"], "9")

    def test_adopt_ambiguous_or_mismatched_leg_refused(self):
        orders = [
            {"orderId": 9, "conid": 555, "orderType": "Limit",
             "side": "SELL", "status": "Submitted",
             "parentId": "entry-1", "price": 7400, "quantity": 1},
            {"orderId": 10, "conid": 555, "orderType": "Limit",
             "side": "SELL", "status": "Submitted",
             "parentId": "entry-1", "price": 7400, "quantity": 1},
        ]
        b = ibkr_broker(self.orders_gw(orders))
        setup = ib_setup(order_id="entry-1", status="in_trade")
        ctx = make_ctx(now=NOW, dry_run=False)
        self.assertFalse(b.adopt_bracket_legs(ctx, setup))
        self.assertNotIn("tp_order_id", setup)
        self.assertEqual(setup["bracket_legs_missing"], ["tp"])

    def test_positions_unexpected_shape_raises(self):
        gw = FakeGateway({"/iserver/accounts": ACCOUNTS,
                          "/positions/0": {"not": "a list"}})
        with self.assertRaises(RuntimeError):
            ibkr_broker(gw).positions("MES",
                                      ctx=make_ctx(dry_run=False))


class IBKRPositionAttributionTests(unittest.TestCase):
    def ctx_for(self, setup, fb, out, tmp=None, siblings=()):
        ctx = make_ctx(now=NOW, dry_run=False)
        ctx.brokers["ibkr"] = fb
        path = "/cache/ibkr/setups/%s.json" % setup["id"]
        ctx.setup_paths = {setup["id"]: path}
        for sib in siblings:
            spath = os.path.join(tmp, sib["id"] + ".json")
            with open(spath, "w", encoding="utf-8") as f:
                json.dump(sib, f)
            ctx.setup_paths[sib["id"]] = spath
        ctx.checker_cache = {path: out}
        return ctx

    def in_trade(self, **kw):
        s = ib_setup(status="in_trade", entry_price=7200.0,
                     order_id="entry-1", tp_order_id="tp-1",
                     exit={"price": 7150, "timeframe": "1h"})
        s.update(kw)
        return s

    def test_tp_leg_filled_despite_nonzero_ledger(self):
        # Another position keeps the venue ledger non-zero; this
        # setup's own TP leg fill still closes it.
        fb = FakeBroker("ibkr", ledger={"unrealizedpnl": 999.0},
                        order_details={"tp-1": {
                            "status": "Filled",
                            "average_price": "7400.0"}})
        fb.resolve_conid = lambda ctx, sym: (555, 5)
        s = self.in_trade()
        ctx = self.ctx_for(s, fb, checker_out(exit_hit=False))
        self.assertEqual(position_mgr.manage(ctx, s), "closed_tp")

    def test_scoped_row_pnl_not_ledger_total(self):
        fb = FakeBroker(
            "ibkr", ledger={"unrealizedpnl": 999.0},
            positions=[{"ticker": "MES", "conid": 555, "position": 1,
                        "avgPrice": 7200, "unrealizedPnl": 12.5}])
        s = self.in_trade()
        ctx = self.ctx_for(s, fb, checker_out(exit_hit=False))
        self.assertEqual(position_mgr.manage(ctx, s), "in_trade")
        self.assertEqual(ctx.live[0]["unrealized"], 12.5)

    def test_multiple_in_trade_no_scoped_row_blocks_exit_close(self):
        with tempfile.TemporaryDirectory() as tmp:
            fb = FakeBroker("ibkr", ledger={"unrealizedpnl": 999.0})
            s = self.in_trade()
            sib = ib_setup(id="mes-other", status="in_trade",
                           order_id="entry-2", tp_order_id="tp-2")
            ctx = self.ctx_for(s, fb, checker_out(exit_hit=True),
                               tmp=tmp, siblings=[sib])
            with self.assertRaises(store.SetupError):
                position_mgr.manage(ctx, s)
            self.assertNotIn("close_market", fb.names())
            self.assertTrue(any(
                "attribution" in str(e) for e in ctx.errors),
                ctx.errors)

    def test_scoped_row_qty_mismatch_blocks_exit_close(self):
        fb = FakeBroker(
            "ibkr", ledger={"unrealizedpnl": 999.0},
            positions=[{"ticker": "MES", "conid": 555, "position": 3,
                        "unrealizedPnl": 12.5}])
        s = self.in_trade()
        ctx = self.ctx_for(s, fb, checker_out(exit_hit=True))
        with self.assertRaises(store.SetupError):
            position_mgr.manage(ctx, s)
        self.assertNotIn("close_market", fb.names())

    def test_incomplete_exit_walk_blocks_close_and_watermark(self):
        fb = FakeBroker("ibkr", ledger={"unrealizedpnl": 5.0})
        s = self.in_trade(watermarks={"1h": "2026-12-09T16:00:00Z"})
        out = checker_out(
            exit_hit=True,
            exit_evaluation_incomplete="incomplete (NEEDS AGENT)")
        ctx = self.ctx_for(s, fb, out)
        with self.assertRaises(store.SetupError):
            position_mgr.manage(ctx, s)
        self.assertEqual(s["watermarks"]["1h"],
                         "2026-12-09T16:00:00Z")
        self.assertNotIn("close_market", fb.names())


class BitunixCheckerTests(unittest.TestCase):
    def bars(self, closes, start_hour=17):
        return [{"open_utc": utc(2026, 12, 9, start_hour - i),
                 "open": c, "high": c, "low": c, "close": c}
                for i, c in enumerate(closes)]

    def test_gap_in_bars_refused(self):
        cfg = BITUNIX.validate(bx_setup(trigger_price=47500))
        bars = self.bars([48000.0, 47000.0, 46500.0])
        bars[1]["open_utc"] = utc(2026, 12, 9, 15)  # gap at 16:00
        with self.assertRaises(BITUNIX.CheckerError):
            BITUNIX.evaluate_entry(cfg, bars, 48050.0,
                                   utc(2026, 12, 9, 18, 1))

    def test_duplicate_bar_refused(self):
        cfg = BITUNIX.validate(bx_setup(trigger_price=47500))
        bars = self.bars([48000.0, 48000.0, 46500.0])
        bars[1]["open_utc"] = bars[0]["open_utc"]
        with self.assertRaises(BITUNIX.CheckerError):
            BITUNIX.evaluate_entry(cfg, bars, 48050.0,
                                   utc(2026, 12, 9, 18, 1))

    def test_forming_bar_never_evaluated_as_closed(self):
        cfg = BITUNIX.validate(bx_setup(trigger_price=47500))
        # Newest bar opens 18:00, now 18:01: still forming. Its
        # close would trigger; the last closed bar (17:00) does not.
        bars = [{"open_utc": utc(2026, 12, 9, 18), "open": 48000.0,
                 "high": 48000.0, "low": 48000.0, "close": 48000.0},
                {"open_utc": utc(2026, 12, 9, 17), "open": 47000.0,
                 "high": 47000.0, "low": 47000.0, "close": 47000.0},
                {"open_utc": utc(2026, 12, 9, 16), "open": 47000.0,
                 "high": 47000.0, "low": 47000.0, "close": 47000.0}]
        out, _ctx = BITUNIX.evaluate_entry(cfg, bars, 48050.0,
                                           utc(2026, 12, 9, 18, 1))
        self.assertEqual(out["status"], "no_trigger")
        self.assertEqual(out["closed_bar_utc"], "2026-12-09 17:00")

    def test_exit_watermark_ahead_is_incomplete(self):
        cfg = BITUNIX.validate(bx_setup(
            trigger_price=47500,
            exit={"price": 46000, "timeframe": "1h"},
            watermarks={"1h": "2026-12-10T00:00:00Z"}))
        bars = self.bars([47000.0, 47000.0, 47000.0])
        fields, _dt = BITUNIX.evaluate_exit(
            cfg, bars, utc(2026, 12, 9, 17), 47000.0,
            now=utc(2026, 12, 9, 18, 1))
        self.assertIn("exit_evaluation_incomplete", fields)

    def test_now_price_failure_still_evaluates_exit(self):
        setup = bx_setup(trigger_price=47500,
                         exit={"price": 46000, "timeframe": "1h"})

        def fetch(symbol, timeframe, source="spot", limit=10,
                  end_time_s=None):
            return self.bars([45500.0, 47000.0, 47000.0])

        def boom(symbol, source):
            raise RuntimeError("last price unreachable")

        out = run_checker(BITUNIX, setup, {
            "fetch_bars": fetch,
            "last_price_for_source": boom,
            "_utcnow": lambda: utc(2026, 12, 9, 18, 1)})
        self.assertIsNone(out["now_price"])
        self.assertIn("now_price_error", out)
        self.assertTrue(out["exit_hit"])


def ibkr_1h_bars(specs):
    """specs: list of (open_utc_dt, close), oldest first."""
    return [{"open_ts": int(o.timestamp()), "open": c, "high": c,
             "low": c, "close": c} for o, c in specs]


class IBKRCheckerTests(unittest.TestCase):
    def patches(self, bars_1h, bars_1d=None):
        return {
            "resolve_front_month": lambda symbol: (555, 5),
            "fetch_1h_bars": lambda conid, period="5d": (bars_1h,
                                                        7225.0),
            "fetch_30m_bars": lambda conid, period="1d": (bars_1h,
                                                          7225.0),
            "fetch_1d_bars": lambda conid, period="1y": (
                bars_1d or [], 7225.0, None),
        }

    def incomplete_4h_bars(self):
        # Complete 02:00 ET bucket (07-10 UTC), then a short
        # 06:00 ET bucket (11,12,13 UTC; 14 UTC missing), window
        # long elapsed at run time.
        specs = [(utc(2026, 12, 9, h), 7200.0)
                 for h in (7, 8, 9, 10, 11, 12, 13)]
        return ibkr_1h_bars(specs)

    def test_incomplete_4h_bucket_trigger_refused(self):
        setup = ib_setup(timeframe="4h", trigger_price=7250)
        out = run_checker(IBKR, setup, self.patches(
            self.incomplete_4h_bars()), expect_exit=1)
        self.assertEqual(out["status"], "error")
        self.assertIn("incomplete 4h bucket", out["reason"])

    def test_incomplete_4h_bucket_exit_incomplete(self):
        setup = ib_setup(
            trigger_price=7250,
            exit={"price": 7150, "timeframe": "4h"},
            watermarks={"4h": "2026-12-09T07:00:00Z"})
        out = run_checker(IBKR, setup, self.patches(
            self.incomplete_4h_bars()))
        self.assertIn("exit_evaluation_incomplete", out)

    def test_exit_watermark_before_history_incomplete(self):
        bars = ibkr_1h_bars([(utc(2026, 12, 9, h), 7200.0)
                             for h in (15, 16, 17)])
        setup = ib_setup(
            trigger_price=7250,
            exit={"price": 7150, "timeframe": "1h"},
            watermarks={"1h": "2026-12-01T00:00:00Z"})
        out = run_checker(IBKR, setup, self.patches(bars))
        self.assertIn("exit_evaluation_incomplete", out)

    def test_exit_1d_evaluates_missed_bars(self):
        bars_1h = ibkr_1h_bars([(utc(2026, 12, 9, h), 7200.0)
                                for h in (15, 16, 17)])
        daily = ibkr_1h_bars([
            (utc(2026, 12, 7, 23), 7200.0),
            (utc(2026, 12, 8, 23), 7140.0)])
        setup = ib_setup(
            trigger_price=7250,
            exit={"price": 7150, "timeframe": "1d"},
            watermarks={"1d": "2026-12-07T23:00:00Z"})
        out = run_checker(IBKR, setup, self.patches(bars_1h, daily))
        self.assertEqual(out["exit_timeframe"], "1d")
        self.assertTrue(out["exit_hit"])
        self.assertNotIn("exit_evaluation_incomplete", out)


# ---------------------------------------------------------- item 23

class DuplicateIdTests(unittest.TestCase):
    def test_duplicate_same_dir_neither_places(self):
        with tempfile.TemporaryDirectory() as tmp:
            fb = FakeBroker(place_result="ord-1")
            setup = bx_setup()
            handoff = run_monitor(
                tmp,
                [("bitunix", "btc-long.json", setup),
                 ("bitunix", "btc-long-copy.json", dict(setup))],
                checker_mock={"btc-long": checker_out()},
                brokers={"bitunix": fb})
            self.assertNotIn("place_market", fb.names())
            self.assertTrue(any(
                "duplicate setup id" in e["what"] + e["detail"]
                for e in handoff["errors"]), handoff["errors"])

    def test_duplicate_cross_venue_neither_places(self):
        with tempfile.TemporaryDirectory() as tmp:
            fb = FakeBroker(place_result="ord-1")
            handoff = run_monitor(
                tmp,
                [("bitunix", "same-id.json", bx_setup(id="same-id")),
                 ("ibkr", "same-id.json", ib_setup(id="same-id"))],
                checker_mock={"same-id": checker_out()},
                brokers={"bitunix": fb, "ibkr": FakeBroker("ibkr")})
            self.assertNotIn("place_market", fb.names())
            self.assertTrue(any(
                "duplicate setup id" in e["what"] + e["detail"]
                for e in handoff["errors"]), handoff["errors"])

    def test_active_id_already_archived_blocked(self):
        with tempfile.TemporaryDirectory() as tmp:
            fb = FakeBroker(place_result="ord-1")
            handoff = run_monitor(
                tmp,
                [("bitunix", "btc-long.json", bx_setup()),
                 ("bitunix", "completed/btc-long.json",
                  bx_setup(status="closed_exit"))],
                checker_mock={"btc-long": checker_out()},
                brokers={"bitunix": fb})
            self.assertNotIn("place_market", fb.names())
            self.assertTrue(any(
                "already archived" in e["detail"]
                for e in handoff["errors"]), handoff["errors"])


class ArchiveTests(unittest.TestCase):
    def test_move_to_completed_refuses_overwrite(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "x.json")
            os.makedirs(os.path.join(tmp, "completed"))
            dest = os.path.join(tmp, "completed", "x.json")
            with open(path, "w") as f:
                f.write("top")
            with open(dest, "w") as f:
                f.write("archived")
            with self.assertRaises(store.SetupError):
                store.move_to_completed(path, dry_run=False)
            with open(path) as f:
                self.assertEqual(f.read(), "top")
            with open(dest) as f:
                self.assertEqual(f.read(), "archived")

    def test_terminal_top_level_self_heals(self):
        with tempfile.TemporaryDirectory() as tmp:
            run_monitor(tmp, [("bitunix", "btc-long.json",
                               bx_setup(status="closed_exit"))])
            top = os.path.join(tmp, "setups", "bitunix", "setups",
                               "btc-long.json")
            done = os.path.join(tmp, "setups", "bitunix", "setups",
                                "completed", "btc-long.json")
            self.assertFalse(os.path.exists(top))
            self.assertEqual(read_json(done)["status"], "closed_exit")

    def test_half_archived_both_places_flags_leaves_both(self):
        with tempfile.TemporaryDirectory() as tmp:
            handoff = run_monitor(
                tmp,
                [("bitunix", "btc-long.json",
                  bx_setup(status="closed_exit")),
                 ("bitunix", "completed/btc-long.json",
                  bx_setup(status="closed_tp"))])
            top = os.path.join(tmp, "setups", "bitunix", "setups",
                               "btc-long.json")
            done = os.path.join(tmp, "setups", "bitunix", "setups",
                                "completed", "btc-long.json")
            self.assertEqual(read_json(top)["status"], "closed_exit")
            self.assertEqual(read_json(done)["status"], "closed_tp")
            self.assertTrue(any(
                "half-archived" in e["what"] + e["detail"]
                for e in handoff["errors"]), handoff["errors"])

    def test_image_archive_conflict_leaves_both(self):
        with tempfile.TemporaryDirectory() as tmp:
            os.makedirs(os.path.join(tmp, "completed"))
            src = os.path.join(tmp, "chart.png")
            dest = os.path.join(tmp, "completed", "chart.png")
            with open(src, "w") as f:
                f.write("new")
            with open(dest, "w") as f:
                f.write("old")
            ctx = make_ctx(now=NOW, dry_run=False)
            store.move_setup_images(
                os.path.join(tmp, "x.json"),
                {"images": [{"file": "chart.png"}]},
                False, ctx, "x")
            with open(src) as f:
                self.assertEqual(f.read(), "new")
            with open(dest) as f:
                self.assertEqual(f.read(), "old")
            self.assertTrue(ctx.errors)


class PersistenceAndMarketTests(unittest.TestCase):
    def test_same_status_limit_placement_persists_without_watermarks(self):
        with tempfile.TemporaryDirectory() as tmp:
            fb = FakeBroker(place_result="ord-1")
            setup = bx_setup(limit_price=47000.0)
            self.assertNotIn("watermarks", setup)
            run_monitor(
                tmp, [("bitunix", "btc-long.json", setup)],
                checker_mock={"btc-long": checker_out()},
                brokers={"bitunix": fb})
            saved = read_json(os.path.join(
                tmp, "setups", "bitunix", "setups", "btc-long.json"))
            self.assertEqual(saved["status"], "watching")
            self.assertEqual(saved["order_id"], "ord-1")

    def test_market_places_deterministically_in_monitor(self):
        with tempfile.TemporaryDirectory() as tmp:
            fb = FakeBroker(place_result="ord-m")
            run_monitor(
                tmp, [("bitunix", "btc-long.json", bx_setup())],
                checker_mock={"btc-long": checker_out()},
                brokers={"bitunix": fb})
            self.assertIn("place_market", fb.names())
            saved = read_json(os.path.join(
                tmp, "setups", "bitunix", "setups", "btc-long.json"))
            self.assertEqual(saved["status"], "in_trade")
            self.assertEqual(saved["order_id"], "ord-m")

    def test_market_past_target_closes_without_placing(self):
        with tempfile.TemporaryDirectory() as tmp:
            fb = FakeBroker(place_result="ord-m")
            run_monitor(
                tmp, [("bitunix", "btc-long.json", bx_setup())],
                checker_mock={"btc-long": checker_out(
                    now_price=50100.0)},
                brokers={"bitunix": fb})
            self.assertNotIn("place_market", fb.names())
            done = read_json(os.path.join(
                tmp, "setups", "bitunix", "setups", "completed",
                "btc-long.json"))
            self.assertEqual(done["status"], "closed_past_target")

    def test_market_expired_does_not_place(self):
        with tempfile.TemporaryDirectory() as tmp:
            fb = FakeBroker(place_result="ord-m")
            run_monitor(
                tmp, [("bitunix", "btc-long.json",
                       bx_setup(created="2026-12-01T09:00:00-08:00"))],
                checker_mock={"btc-long": checker_out()},
                brokers={"bitunix": fb})
            self.assertNotIn("place_market", fb.names())


class UnreadableSiblingTests(unittest.TestCase):
    def test_cap_counted_conservative_unknown_status(self):
        self.assertTrue(placement.cap_counted(
            {"status": "bogus", "order_id": "o1"}))
        self.assertTrue(placement.cap_counted(
            {"status": "watching", "filled_qty": 0.01}))
        self.assertFalse(placement.cap_counted(
            {"status": "closed_exit", "order_id": "o1"}))
        self.assertFalse(placement.cap_counted(
            {"status": "watching"}))

    def test_place_cap_counts_unreadable_sibling(self):
        spec = importlib.util.spec_from_file_location(
            "place_cli_batch_g",
            os.path.join(os.path.dirname(os.path.abspath(__file__)),
                         "..", "place.py"))
        place_cli = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(place_cli)
        with tempfile.TemporaryDirectory() as tmp:
            with open(os.path.join(tmp, "bad.json"), "w") as f:
                f.write("{not json")
            own = os.path.join(tmp, "own.json")
            with open(own, "w") as f:
                json.dump(bx_setup(limit_price=47000.0), f)
            self.assertEqual(place_cli._count_cap_slots(own), 1)


class PlacementLegAndRetryTests(unittest.TestCase):
    def test_missing_bracket_leg_recorded_and_flagged(self):
        # Entry placed, declared TP leg id missing and not
        # adoptable: entry id is recorded (no second bracket on
        # retry) and the missing leg flags NEEDS AGENT.
        with tempfile.TemporaryDirectory() as tmp:
            setup = ib_setup(limit_price=7180)
            path = os.path.join(tmp, "mes-long.json")
            with open(path, "w", encoding="utf-8") as f:
                json.dump(setup, f)
            fb = FakeBroker("ibkr", place_result=("e1", None, None))
            fb.bracket_legs = {}
            ctx = make_ctx(now=NOW, dry_run=False)
            ctx.brokers["ibkr"] = fb
            ctx.setup_paths = {"mes-long": path}
            res = placement.place(ctx, setup, checker_out(
                now_price=7200.0), price=7180)
            self.assertTrue(res.placed)
            self.assertEqual(setup["order_id"], "e1")
            self.assertEqual(setup["bracket_legs_missing"], ["tp"])
            self.assertTrue(any("NEEDS AGENT" in str(e)
                                for e in ctx.errors), ctx.errors)

    def test_market_lockout_refusal_stays_watching(self):
        with tempfile.TemporaryDirectory() as tmp:
            fb = FakeBroker(
                place_result="ord-m",
                positions=[{"positionId": "pos-1", "symbol": "BTCUSDT",
                            "qty": "0.02", "side": "BUY",
                            "avgOpenPrice": 47000.0,
                            "unrealizedPNL": 1.0, "leverage": 5,
                            "marginMode": "CROSS"}])
            live = bx_setup(status="in_trade", position_id="pos-1",
                            entry_price=47000.0)
            market = bx_setup(id="btc-market")
            run_monitor(
                tmp,
                [("bitunix", "btc-long.json", live),
                 ("bitunix", "btc-market.json", market)],
                checker_mock={"btc-long": checker_out(
                                  exit_hit=False),
                              "btc-market": checker_out()},
                brokers={"bitunix": fb})
            self.assertNotIn("place_market", fb.names())
            saved = read_json(os.path.join(
                tmp, "setups", "bitunix", "setups",
                "btc-market.json"))
            self.assertEqual(saved["status"], "watching")

    def test_place_cli_refuses_cross_venue_duplicate_id(self):
        spec = importlib.util.spec_from_file_location(
            "place_cli_batch_g2",
            os.path.join(os.path.dirname(os.path.abspath(__file__)),
                         "..", "place.py"))
        place_cli = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(place_cli)
        with tempfile.TemporaryDirectory() as tmp:
            bx_dir = os.path.join(tmp, "bitunix", "setups")
            ib_dir = os.path.join(tmp, "ibkr", "setups")
            os.makedirs(bx_dir)
            os.makedirs(ib_dir)
            setup = bx_setup(limit_price=47000.0)
            path = os.path.join(bx_dir, "btc-long.json")
            with open(path, "w", encoding="utf-8") as f:
                json.dump(setup, f)
            with open(os.path.join(ib_dir, "btc-long.json"), "w",
                      encoding="utf-8") as f:
                json.dump(ib_setup(id="btc-long"), f)
            fb = FakeBroker(place_result="ord-1")
            code, out = place_cli.place_setup(
                path, now=NOW,
                checker_mock={"btc-long": checker_out()},
                venue_mock=dict(VENUE_MOCK),
                ignore_ibkr_file=os.path.join(tmp, "no-flag"),
                bitunix_defaults_file=os.path.join(tmp, "no-def"),
                lock_dir=os.path.join(tmp, "state"),
                brokers={"bitunix": fb})
            self.assertEqual(code, 1)
            self.assertIn("duplicate setup id", out["reason"])
            self.assertNotIn("place_limit", fb.names())


if __name__ == "__main__":
    unittest.main(verbosity=2)
