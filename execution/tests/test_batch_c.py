#!/usr/bin/env python3
"""Batch C tests (Dec 12, 2026 audit): unblock protection paths.

Item 7: unalignable pending_op flags NEEDS AGENT but exit evaluation
and close reconciliation still run; filled-first repair persists the
fill before raising.
Item 8: exit/trigger edits seed watermarks so the new level applies
only to bars closing after the edit.
Item 10: blindness skips bar evaluation only; expiry and fill
detection still run on the reachable order API.
Item 9: resting orders count against the position cap, exactly once.
Item 11: IBKR paper account enforced fail-closed; account "None"
fallback removed.

All venue/checker contact is faked; no network.
"""
import datetime as dt
import json
import os
import sys
import tempfile
import unittest
import unittest.mock as mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(HERE))  # execution/

from _harness import (FakeBroker, load_checker, load_lib,  # noqa: E402
                      load_monitor, make_ctx, run_checker)
import test_entry_refactor as ter  # noqa: E402
from test_edit_cli import StatefulBroker, position, tp_row  # noqa: E402

monitor = load_monitor()
edit_ops = load_lib("edit")
health = load_lib("health")
placement = load_lib("placement")
store = load_lib("setup")
broker_mod = load_lib("broker")
import edit_setup  # noqa: E402

BITUNIX = load_checker("bitunix")
NOW = ter.utc(2026, 12, 11, 22, 0)


def ctx_for(setup, broker, path="x.json", dry_run=False):
    ctx = make_ctx(now=NOW, dry_run=dry_run)
    ctx.brokers[setup["venue"]] = broker
    ctx.setup_paths = {setup["id"]: path}
    ctx.checker_cache = {}
    return ctx


def pending_tpsl_setup(**kw):
    s = ter.limit_setup(status="in_trade", position_id="pos-1",
                        order_id="ord-1", entry_price=100.0,
                        target=110.0, **kw)
    s["pending_op"] = {"kind": "tpsl", "from": {"target": 110.0},
                       "to": {"target": 120.0},
                       "recorded_at": "2026-12-11T22:00:00-08:00"}
    return s


class Item7RepairDoesNotBlockProtectionTests(unittest.TestCase):
    def test_unalignable_pending_op_exit_still_closes(self):
        s = pending_tpsl_setup(exit={"price": 90.0, "timeframe": "1d"})
        broker = StatefulBroker()
        broker.positions_list = [position()]
        # Two TP rows for one position: unalignable intent.
        broker.tpsl_rows = [tp_row(110.0), tp_row(120.0, rid="tp-2")]
        ctx = ctx_for(s, broker)
        out = ter.checker_out("no_trigger", 89.0)
        out["exit_hit"] = True
        out["exit_close"] = 89.0
        ctx.checker_cache["x.json"] = out
        status = monitor.process_setup(ctx, s, "x.json")
        self.assertEqual(status, "closed_exit")
        self.assertIn("close_market", broker.names())
        self.assertTrue(any("NEEDS AGENT" in line
                            for line in ctx.log_lines))
        self.assertEqual(len(ctx.errors), 1)
        self.assertNotIn("pending_op", s)

    def test_unalignable_pending_op_close_reconciliation_runs(self):
        s = pending_tpsl_setup()
        s["pending_op"] = {"kind": "bogus"}
        broker = StatefulBroker()
        broker.positions_list = []  # position gone: closed on venue
        broker.tpsl_rows = []
        broker.history = [{"positionId": "pos-1", "closePrice": 110.0,
                           "realizedPNL": 0.2}]
        ctx = ctx_for(s, broker)
        out = ter.checker_out("no_trigger", 110.0)
        out["exit_hit"] = False
        ctx.checker_cache["x.json"] = out
        status = monitor.process_setup(ctx, s, "x.json")
        self.assertEqual(status, "closed_tp")
        self.assertTrue(any("NEEDS AGENT" in line
                            for line in ctx.log_lines))

    def test_filled_first_repair_persists_fill_before_raising(self):
        s = ter.limit_setup(order_id="ord-1", limit_price=97.0,
                            target=120.0,
                            created="2026-12-11T09:00:00-08:00")
        s["pending_op"] = {"kind": "move_limit", "from": 99.0,
                           "to": 97.0,
                           "recorded_at": "2026-12-11T22:00:00-08:00"}
        broker = StatefulBroker(
            order_details={"ord-1": {"status": "FILLED"}})
        broker.positions_list = [position()]
        # TP/SL convergence is unalignable (two TP rows).
        broker.tpsl_rows = [tp_row(110.0), tp_row(120.0, rid="tp-2")]
        ctx = ctx_for(s, broker)
        out = ter.checker_out("no_trigger", 97.0)
        out["exit_hit"] = False
        ctx.checker_cache["x.json"] = out
        status = monitor.process_setup(ctx, s, "x.json")
        # The fill is recorded and the position managed this run,
        # not re-detected as a watching fill next run.
        self.assertEqual(status, "in_trade")
        self.assertEqual(s["status"], "in_trade")
        self.assertIn("entry_price", s)
        self.assertIn("pending_op", s)
        self.assertTrue(any("NEEDS AGENT" in line
                            for line in ctx.log_lines))


def bar(open_hour, open_minute, close):
    open_utc = dt.datetime(2026, 12, 11, open_hour, open_minute,
                           tzinfo=dt.timezone.utc)
    return {"open_utc": open_utc, "open": close, "high": close,
            "low": close, "close": close}


def run_bitunix(setup, bars, now_price=95.0):
    return run_checker(BITUNIX, setup, {
        "spot_bars": lambda symbol, timeframe, limit=10,
        end_time_s=None: bars,
        "spot_last_price": lambda symbol: now_price,
    })


class Item8EditWatermarkTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="tpt-batchc-test-")
        self.lock_dir = os.path.join(self.dir, "state")
        os.makedirs(self.lock_dir)
        self.path = os.path.join(self.dir, "s.json")
        self.broker = StatefulBroker()

    def write(self, setup):
        with open(self.path, "w") as f:
            json.dump(setup, f, indent=2)

    def read(self):
        with open(self.path) as f:
            return json.load(f)

    def edit(self, sets, now):
        return edit_setup.edit_setup(
            self.path, list(sets), [], now=now,
            brokers={"bitunix": self.broker, "ibkr": self.broker},
            lock_dir=self.lock_dir, lock_timeout=0.2)

    def test_added_exit_does_not_fire_on_pre_edit_bar(self):
        # Long in trade; last closed 30m bar (09:00) closed 95.
        # Mid-bar (09:45) an exit at 96 is added, above that close:
        # it must not close on the pre-edit bar, and must close on
        # a later bar closing beyond it.
        s = ter.limit_setup(status="in_trade", position_id="pos-1",
                            order_id="ord-1", entry_price=100.0,
                            timeframe="30m", exit=None, target=None)
        self.write(s)
        edit_now = dt.datetime(2026, 12, 11, 9, 45,
                               tzinfo=dt.timezone.utc)
        code, out = self.edit(
            [("exit", {"price": 96.0, "timeframe": "30m"})], edit_now)
        self.assertEqual(code, 0, out)
        edited = self.read()
        self.assertEqual(edited["watermarks"]["30m"],
                         "2026-12-11T09:00:00Z")
        bars = [bar(9, 0, 95.0), bar(8, 30, 97.0)]
        result = run_bitunix(edited, bars)
        self.assertFalse(result["exit_hit"])
        # A later bar closing beyond the level does close.
        bars = [bar(9, 30, 94.0), bar(9, 0, 95.0), bar(8, 30, 97.0)]
        result = run_bitunix(edited, bars, now_price=94.0)
        self.assertTrue(result["exit_hit"])

    def test_exit_timeframe_change_advances_stale_watermark(self):
        s = ter.limit_setup(
            status="in_trade", position_id="pos-1", order_id="ord-1",
            entry_price=100.0, timeframe="30m", target=None,
            exit={"price": 90.0, "timeframe": "1d"},
            watermarks={"30m": "2026-12-01T00:00:00Z",
                        "1d": "2026-12-10T00:00:00Z"})
        new = dict(s, exit={"price": 96.0, "timeframe": "30m"})
        edit_now = dt.datetime(2026, 12, 11, 9, 45,
                               tzinfo=dt.timezone.utc)
        notes = edit_ops.seed_edit_watermarks(
            s, new, {"exit"}, edit_now)
        self.assertEqual(new["watermarks"]["30m"],
                         "2026-12-11T09:00:00Z")
        self.assertTrue(any("exit watermark seeded" in n
                            for n in notes))

    def test_trigger_edit_does_not_fire_on_pre_edit_bar(self):
        # Watching long trigger; last closed bar closed 95. Mid-bar
        # the trigger is edited down to 94, below that close: the
        # pre-edit bar must not trigger; the next close above 94
        # does.
        s = ter.line_setup(timeframe="30m", line_timeframe="30m",
                           target=None, exit=None)
        s.pop("line")
        s["trigger_price"] = 99.0
        self.write(s)
        edit_now = dt.datetime(2026, 12, 11, 9, 45,
                               tzinfo=dt.timezone.utc)
        code, out = self.edit([("trigger_price", 94.0)], edit_now)
        self.assertEqual(code, 0, out)
        edited = self.read()
        self.assertEqual(edited["watermarks"]["30m"],
                         "2026-12-11T09:00:00Z")
        bars = [bar(9, 0, 95.0), bar(8, 30, 93.0)]
        self.assertEqual(run_bitunix(edited, bars)["status"],
                         "no_trigger")
        bars = [bar(9, 30, 96.0), bar(9, 0, 95.0), bar(8, 30, 93.0)]
        self.assertEqual(
            run_bitunix(edited, bars, now_price=96.0)["status"],
            "trigger")


def health_checker_out(timeframe, closed_bar_utc, now_price=100.0,
                       **kw):
    out = {
        "status": "no_trigger",
        "now_price": now_price,
        "close": now_price,
        "timeframe": timeframe,
        "closed_bar_utc": closed_bar_utc,
        "watermark": {
            "trigger": {"stored": None,
                        "newest_open_utc": "2026-12-11T02:00:00Z"},
            "exit": {"stored": None,
                     "newest_open_utc": "2026-12-11T02:00:00Z"}},
        "report_bar": {"timeframe": timeframe,
                       "window": "6:00 PM - 7:00 PM"},
    }
    out.update(kw)
    return out


class Item10BlindLifecycleTests(unittest.TestCase):
    NOW = dt.datetime(2026, 12, 11, 3, 1, tzinfo=dt.timezone.utc)

    def run_monitor(self, setups, checker_mock, broker):
        """setups: {sid: setup dict}. Returns (handoff, read_setup)."""
        tmp = tempfile.mkdtemp(prefix="tpt-batchc-blind-")
        setup_dir = os.path.join(tmp, "setups")
        bitunix_dir = os.path.join(setup_dir, "bitunix", "setups")
        ibkr_dir = os.path.join(setup_dir, "ibkr", "setups")
        os.makedirs(bitunix_dir)
        os.makedirs(ibkr_dir)
        for sid, setup in setups.items():
            with open(os.path.join(bitunix_dir, sid + ".json"),
                      "w") as f:
                json.dump(setup, f)
        flag = os.path.join(tmp, "ignore-ibkr")
        with open(flag, "w") as f:
            f.write("")
        hidden = os.path.join(tmp, "hidden")
        os.makedirs(hidden)
        old = monitor._BROKER_MOCK
        monitor._BROKER_MOCK = {"bitunix": broker}
        try:
            with mock.patch.object(health, "DEFAULT_HIDDEN", hidden):
                handoff = monitor.run(
                    self.NOW, dry_run=False, setup_dir=setup_dir,
                    out_dir=os.path.join(tmp, "out"),
                    ignore_ibkr_file=flag,
                    bitunix_defaults_file=os.path.join(tmp, "no-def"),
                    checker_mock=checker_mock,
                    venue_mock={
                        "GET /api/v1/futures/account": {
                            "code": 0,
                            "data": {"marginCoin": "USDT"}}})
        finally:
            monitor._BROKER_MOCK = old

        def read(sid):
            for base in (bitunix_dir,
                         os.path.join(bitunix_dir, "completed")):
                path = os.path.join(base, sid + ".json")
                if os.path.exists(path):
                    with open(path) as f:
                        return json.load(f)
            return None

        return handoff, read

    def base_setup(self, sid, **kw):
        s = {
            "id": sid, "venue": "bitunix", "symbol": "BTCUSDT",
            "direction": "long", "timeframe": "30m",
            "status": "watching", "target": 99000.0, "stop": "none",
            "exit": None, "size": 0.01, "size_unit": "BTC",
            "created": "2026-12-10T09:00:00-08:00",
            "max_wait": "2 days", "category": "reps",
            "limit_price": 95000.0,
        }
        s.update(kw)
        return s

    def test_blind_limit_past_max_wait_expires_and_cancels(self):
        s = self.base_setup(
            "a-blind-expire", order_id="ord-1",
            created="2026-12-01T09:00:00-08:00", max_wait="2 days")
        broker = FakeBroker(
            "bitunix", order_details={"ord-1": {"status": "NEW_"}})
        checker_mock = {"a-blind-expire": health_checker_out(
            "30m", "2026-12-11 01:30", now_price=96000.0)}
        handoff, read = self.run_monitor(
            {"a-blind-expire": s}, checker_mock, broker)
        self.assertEqual(handoff["venue_status"]["bitunix"]["status"],
                         "blind")
        self.assertIn("cancel_order", broker.names())
        self.assertEqual(read("a-blind-expire")["status"], "expired")
        self.assertIn("stale", handoff["report"])

    def test_blind_filled_limit_detected_into_in_trade(self):
        s = self.base_setup("a-blind-fill", order_id="ord-1")
        broker = FakeBroker(
            "bitunix",
            order_details={"ord-1": {"status": "FILLED"}},
            positions=[{"positionId": "pos-1", "side": "BUY",
                        "qty": "0.01", "avgOpenPrice": 95000.0,
                        "leverage": 5, "marginMode": "CROSS",
                        "unrealizedPNL": "0"}])
        checker_mock = {"a-blind-fill": health_checker_out(
            "30m", "2026-12-11 01:30", now_price=96000.0)}
        handoff, read = self.run_monitor(
            {"a-blind-fill": s}, checker_mock, broker)
        self.assertEqual(read("a-blind-fill")["status"], "in_trade")
        self.assertIn("**LIVE:** BTC long", handoff["report"])

    def test_blind_trigger_not_evaluated(self):
        s = self.base_setup("a-blind-trigger")
        s.pop("limit_price")
        s["trigger_price"] = 95000.0
        broker = FakeBroker("bitunix")
        # Even a checker saying "trigger" on stale bars must not
        # place: bar evaluation is skipped blind.
        checker_mock = {"a-blind-trigger": health_checker_out(
            "30m", "2026-12-11 01:30", now_price=96000.0,
            status="trigger")}
        handoff, read = self.run_monitor(
            {"a-blind-trigger": s}, checker_mock, broker)
        self.assertEqual(read("a-blind-trigger")["status"], "watching")
        self.assertNotIn("place_market", broker.names())
        self.assertNotIn("BTCUSDT long @95000", handoff["report"])


class Item9CapCountsRestingTests(unittest.TestCase):
    def test_cap_counted_predicate(self):
        self.assertTrue(placement.cap_counted(
            {"status": "in_trade"}))
        self.assertTrue(placement.cap_counted(
            {"status": "watching", "order_id": "o-1"}))
        self.assertTrue(placement.cap_counted(
            {"status": "watching", "filled_qty": 0.5}))
        self.assertFalse(placement.cap_counted(
            {"status": "watching"}))
        self.assertFalse(placement.cap_counted(
            {"status": "expired", "order_id": "o-1"}))

    def test_nine_in_trade_plus_resting_refuses_new_trigger(self):
        # Baseline through a full monitor run: 9 in trade + 1
        # resting limit = cap 10, so the new trigger is refused
        # with the existing SKIP reason and places nothing.
        setups = {}
        checker_mock = {}
        positions = []
        for i in range(9):
            sid = "a-live-%d" % i
            setups[sid] = {
                "id": sid, "venue": "bitunix", "symbol": "BTCUSDT",
                "direction": "long", "timeframe": "1h",
                "status": "in_trade", "position_id": "pos-%d" % i,
                "entry_price": 100.0, "target": 99000.0,
                "stop": "none", "exit": None, "size": 0.01,
                "size_unit": "BTC",
                "created": "2026-12-10T09:00:00-08:00",
                "max_wait": "2 days", "category": "reps",
                "limit_price": 95000.0,
            }
            checker_mock[sid] = health_checker_out(
                "1h", "2026-12-11 02:00", now_price=96000.0,
                exit_hit=False)
            positions.append({
                "positionId": "pos-%d" % i, "side": "BUY",
                "qty": "0.01", "avgOpenPrice": 95000.0,
                "leverage": 5, "marginMode": "CROSS",
                "unrealizedPNL": "1"})
        setups["b-resting"] = {
            "id": "b-resting", "venue": "bitunix", "symbol": "ETHUSDT",
            "direction": "long", "timeframe": "1h",
            "status": "watching", "order_id": "ord-resting",
            "target": 4000.0, "stop": "none", "exit": None,
            "size": 1.0, "size_unit": "ETH",
            "created": "2026-12-10T09:00:00-08:00",
            "max_wait": "2 days", "category": "reps",
            "limit_price": 3000.0,
        }
        checker_mock["b-resting"] = health_checker_out(
            "1h", "2026-12-11 02:00", now_price=3100.0)
        setups["c-trigger"] = {
            "id": "c-trigger", "venue": "bitunix", "symbol": "SOLUSDT",
            "direction": "long", "timeframe": "1h",
            "status": "watching", "trigger_price": 100.0,
            "target": 200.0, "stop": "none", "exit": None,
            "size": 1.0, "size_unit": "SOL",
            "created": "2026-12-10T09:00:00-08:00",
            "max_wait": "2 days", "category": "reps",
        }
        checker_mock["c-trigger"] = health_checker_out(
            "1h", "2026-12-11 02:00", now_price=110.0,
            status="trigger")
        broker = FakeBroker(
            "bitunix", positions=positions,
            order_details={"ord-resting": {"status": "NEW_"}})
        case = Item10BlindLifecycleTests()
        handoff, read = case.run_monitor(setups, checker_mock, broker)
        self.assertNotIn("place_market", broker.names())
        self.assertEqual(read("c-trigger")["status"], "watching")
        self.assertIn("At cap (10/10)", handoff["report"])

    def test_resting_fill_counts_once(self):
        s = ter.limit_setup(order_id="ord-1",
                            created="2026-12-11T09:00:00-08:00")
        broker = FakeBroker(
            order_details={"ord-1": {"status": "FILLED"}},
            positions=[position(qty="0.02")])
        ctx = ctx_for(s, broker)
        ctx.in_trade_count["bitunix"] = 10
        ctx.cap_counted_setup_ids = {("bitunix", s["id"])}
        out = ter.checker_out("no_trigger", 47000.0)
        ctx.checker_cache["x.json"] = out
        status = monitor.process_setup(ctx, s, "x.json")
        self.assertEqual(status, "in_trade")
        self.assertEqual(ctx.in_trade_count["bitunix"], 10)

    def test_resting_expiry_frees_slot(self):
        s = ter.limit_setup(order_id="ord-1",
                            created="2026-12-01T09:00:00-08:00",
                            max_wait="2 days")
        broker = FakeBroker(
            order_details={"ord-1": {"status": "NEW_"}})
        ctx = ctx_for(s, broker)
        ctx.in_trade_count["bitunix"] = 10
        ctx.cap_counted_setup_ids = {("bitunix", s["id"])}
        status = monitor.process_setup(ctx, s, "x.json")
        self.assertEqual(status, "expired")
        self.assertIn("cancel_order", broker.names())
        self.assertEqual(ctx.in_trade_count["bitunix"], 9)


class Item11IbkrPaperTests(unittest.TestCase):
    def ibkr_broker(self, accounts):
        return broker_mod.IBKRBroker(
            store, gateway=lambda method, path, data=None,
            timeout=30: accounts)

    def test_non_paper_refused_fail_closed(self):
        brk = self.ibkr_broker(
            {"accounts": ["U123"], "isPaper": False})
        ctx = make_ctx()
        with self.assertRaises(store.SetupError) as cm:
            brk.ensure_account(ctx, {"id": "x", "venue": "ibkr"})
        self.assertIn("NEEDS AGENT", str(cm.exception))
        self.assertIn("not a paper account", str(cm.exception))

    def test_missing_paper_flag_refused(self):
        brk = self.ibkr_broker({"accounts": ["U123"]})
        with self.assertRaises(store.SetupError):
            brk.ensure_account(make_ctx(), {"id": "x", "venue": "ibkr"})

    def test_paper_proceeds(self):
        brk = self.ibkr_broker(
            {"accounts": ["DU123"], "isPaper": True})
        ctx = make_ctx()
        brk.ensure_account(ctx, {"id": "x", "venue": "ibkr"})
        self.assertEqual(ctx.account_id, "DU123")
        self.assertIs(ctx.account_is_paper, True)

    def test_health_surfaces_non_paper_loudly(self):
        class Client:
            def ibkr_gateway(self, method, path, data=None,
                             timeout=30):
                return {"accounts": ["U123"], "isPaper": False}

            def bitunix_signer(self, method, path, params=None,
                               data=None, timeout=30):
                return {"code": 0, "data": {}}

        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(health, "DEFAULT_HIDDEN", tmp):
                venues = health.check_connectivity(
                    NOW, {"ibkr": [], "bitunix": []},
                    ibkr_paused=False, venue_client=Client())
        vs = venues["ibkr"]
        self.assertEqual(vs.status, "offline")
        self.assertIn("NOT a paper account", vs.detail)
        self.assertIn("NEEDS AGENT", vs.detail)

    def test_list_form_missing_id_raises_not_none_string(self):
        with self.assertRaises(RuntimeError):
            store.ibkr_account_from_response([{"isPaper": True}])
        acct, paper = store.ibkr_account_from_response(
            [{"id": "DU123", "isPaper": True}])
        self.assertEqual((acct, paper), ("DU123", True))


if __name__ == "__main__":
    unittest.main(verbosity=2)
