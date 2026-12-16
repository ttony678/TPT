#!/usr/bin/env python3
"""Batch F tests (Dec 12 audit items 18-21): edit divergences,
fail-open venue reads, leverage/margin fail-closed, concurrency and
publishing windows. Fake transports only; no live orders.

Run: python3 tests/test_batch_f.py (from /tmp so residue stays out
of the worktree).
"""
import copy
import datetime as dt
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(ROOT, "execution"))
sys.path.insert(0, ROOT)

from _harness import (FakeBroker, RecordingSigner, bitunix_broker,  # noqa: E402
                      ctx_for, load_lib, load_monitor, make_ctx)

monitor = load_monitor()
broker_mod = load_lib("broker")
edit_ops = load_lib("edit")
placement = load_lib("placement")
position_mgr = load_lib("position")
store = load_lib("setup")
venue_mod = load_lib("venue")
import deploy_pull  # noqa: E402
import edit_setup  # noqa: E402
from outbox import db as outbox_db  # noqa: E402
from outbox import publishers, watcher, worker  # noqa: E402

NOW = dt.datetime(2026, 12, 12, 22, 0, tzinfo=dt.timezone.utc)


def bx(**kw):
    s = {"id": "btc-long-limit", "venue": "bitunix", "symbol": "BTCUSDT",
         "direction": "long", "timeframe": "4h", "limit_price": 47000.0,
         "status": "watching", "target": 50000, "stop": "none",
         "size": 0.02, "category": "thesis",
         "created": "2026-12-11T00:00:00Z"}
    s.update(kw)
    return s


def pos_row(pid="pos-1", qty="0.02", side="BUY"):
    return {"positionId": pid, "symbol": "BTCUSDT", "side": side,
            "qty": qty, "avgOpenPrice": "47000", "leverage": 5,
            "marginMode": "CROSS", "unrealizedPNL": "0"}


class TpslBroker(FakeBroker):
    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.tpsl_rows = []
        self.placed_tpsl = []

    def pending_tpsl(self, symbol):
        self.calls.append(("pending_tpsl", symbol))
        return copy.deepcopy(self.tpsl_rows)

    def cancel_tpsl_order(self, ctx, setup, order_id):
        self.calls.append(("cancel_tpsl_order", order_id))
        self.tpsl_rows = [r for r in self.tpsl_rows
                          if str(r.get("id")) != str(order_id)]
        return True

    def place_tpsl(self, ctx, setup, target, stop, qty):
        self.calls.append(("place_tpsl", target, stop, qty))
        self.placed_tpsl.append((target, stop, qty))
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


def in_trade_broker(rows):
    fake = TpslBroker(positions=[pos_row()])
    fake.tpsl_rows = rows
    return fake


class Item18EditTests(unittest.TestCase):
    def reconcile(self, rows, target, stop):
        setup = bx(status="in_trade", position_id="pos-1",
                   entry_price=47000.0)
        fake = in_trade_broker(rows)
        ctx = ctx_for(setup, fake, NOW)
        return edit_ops.reconcile_tpsl(ctx, setup, target, stop), fake

    def test_unattributed_row_blocks_aligned(self):
        rows = [{"id": "tp-1", "positionId": "pos-1",
                 "tpPrice": "50000", "tpQty": "0.02"},
                {"id": "tp-x", "tpPrice": "50000", "tpQty": "0.02"}]
        with self.assertRaises(store.SetupError):
            self.reconcile(rows, 50000, None)

    def test_unattributed_row_blocks_remove_all(self):
        rows = [{"id": "tp-x", "tpPrice": "50000", "tpQty": "0.02"}]
        with self.assertRaises(store.SetupError):
            self.reconcile(rows, None, None)

    def test_qty_mismatch_is_not_aligned_and_replaces(self):
        rows = [{"id": "tp-1", "positionId": "pos-1",
                 "tpPrice": "50000", "tpQty": "0.01"}]
        result, fake = self.reconcile(rows, 50000, None)
        self.assertEqual(result, "aligned")
        self.assertEqual(fake.placed_tpsl, [(50000, None, "0.02")])
        self.assertEqual(fake.tpsl_rows[0]["tpQty"], "0.02")

    def test_stale_tp_trigger_type_is_drift_and_replaces(self):
        # Dec 15, 2026 TP-last/SL-mark: right level, stale MARK_PRICE
        # TP type is NOT aligned; a same-value reconcile re-places.
        rows = [{"id": "tp-1", "positionId": "pos-1",
                 "tpPrice": "50000", "tpQty": "0.02",
                 "tpStopType": "MARK_PRICE"},
                {"id": "sl-1", "positionId": "pos-1",
                 "slPrice": "46000", "slQty": "0.02",
                 "slStopType": "MARK_PRICE"}]
        result, fake = self.reconcile(rows, 50000, 46000)
        self.assertEqual(result, "aligned")
        self.assertEqual(fake.placed_tpsl, [(50000, 46000, "0.02")])
        types = {r.get("tpStopType") or r.get("slStopType")
                 for r in fake.tpsl_rows}
        self.assertEqual(types, {"LAST_PRICE", "MARK_PRICE"})

    def test_current_trigger_types_are_aligned_no_replace(self):
        rows = [{"id": "tp-1", "positionId": "pos-1",
                 "tpPrice": "50000", "tpQty": "0.02",
                 "tpStopType": "LAST_PRICE"},
                {"id": "sl-1", "positionId": "pos-1",
                 "slPrice": "46000", "slQty": "0.02",
                 "slStopType": "MARK_PRICE"}]
        result, fake = self.reconcile(rows, 50000, 46000)
        self.assertEqual(result, "aligned")
        self.assertEqual(fake.placed_tpsl, [])

    def test_place_tpsl_payloads(self):
        # First unit coverage of place_tpsl (live payload still
        # unverified): exact field set per leg combination.
        for target, stop, want_keys in (
                (50000, 46000, {"tpPrice", "tpStopType", "tpOrderType",
                                "tpQty", "slPrice", "slStopType",
                                "slOrderType", "slQty"}),
                (50000, None, {"tpPrice", "tpStopType", "tpOrderType",
                               "tpQty"}),
                (None, 46000, {"slPrice", "slStopType", "slOrderType",
                               "slQty"})):
            signer = RecordingSigner()
            setup = bx(status="in_trade", position_id="pos-1")
            ctx = make_ctx(now=NOW, dry_run=False)
            bitunix_broker(signer).place_tpsl(
                ctx, setup, target, stop, "0.02")
            posts = signer.posts("tpsl/place_order")
            self.assertEqual(len(posts), 1)
            data = posts[0][3]
            self.assertEqual(set(data),
                             {"symbol", "positionId"} | want_keys)
            self.assertEqual(data["positionId"], "pos-1")
            if target is not None:
                self.assertEqual(data["tpPrice"], str(target))
                self.assertEqual(data["tpStopType"], "LAST_PRICE")
                self.assertEqual(data["tpQty"], "0.02")
            if stop is not None:
                self.assertEqual(data["slPrice"], str(stop))
                self.assertEqual(data["slStopType"], "MARK_PRICE")
                self.assertEqual(data["slQty"], "0.02")
        # Dry-run sends nothing.
        signer = RecordingSigner()
        ctx = make_ctx(now=NOW, dry_run=True)
        bitunix_broker(signer).place_tpsl(
            ctx, bx(status="in_trade", position_id="pos-1"),
            50000, None, "0.02")
        self.assertEqual(signer.calls, [])

    def test_wrong_side_target_stop_refused(self):
        with self.assertRaises(edit_ops.EditRefused):
            edit_ops.apply_edits(bx(), [("target", 46000)], [])
        with self.assertRaises(edit_ops.EditRefused):
            edit_ops.apply_edits(bx(), [("stop", 48000)], [])
        short = bx(direction="short", target=44000)
        with self.assertRaises(edit_ops.EditRefused):
            edit_ops.apply_edits(short, [("target", 48000)], [])
        # Right side applies.
        new, _ = edit_ops.apply_edits(bx(), [("target", 51000),
                                             ("stop", 46000)], [])
        self.assertEqual((new["target"], new["stop"]), (51000, 46000))

    def test_partial_fill_locks_size_and_leverage(self):
        setup = bx(filled_qty=0.01, filled_qty_base=0.01,
                   position_id="pos-1")
        for field, value in (("size", 0.03), ("leverage", 10),
                             ("margin_mode", "ISOLATED")):
            with self.assertRaises(edit_ops.EditRefused):
                edit_ops.apply_edits(setup, [(field, value)], [])

    def test_ibkr_resting_limit_price_edit_refused(self):
        setup = bx(venue="ibkr", order_id="ord-1")
        with self.assertRaises(edit_ops.EditRefused) as cm:
            edit_ops.apply_edits(setup, [("limit_price", 46000)], [])
        self.assertIn("IBKR", str(cm.exception))

    def test_combined_edit_survives_tpsl_failure_via_repair(self):
        tmp = tempfile.mkdtemp(prefix="tpt-batch-f-")
        path = os.path.join(tmp, "s.json")
        setup = bx(status="in_trade", position_id="pos-1",
                   order_id="ord-1", entry_price=47000.0)
        with open(path, "w") as f:
            json.dump(setup, f)
        fake = in_trade_broker(
            [{"id": "tp-1", "positionId": "pos-1",
              "tpPrice": "50000", "tpQty": "0.02"}])
        fake.place_tpsl = lambda *a, **k: (_ for _ in ()).throw(
            RuntimeError("venue down"))
        code, out = edit_setup.edit_setup(
            path, [("target", 51000), ("note", "moved up")], [],
            now=NOW, brokers={"bitunix": fake},
            lock_dir=tmp, lock_timeout=1)
        self.assertEqual(code, 2, out)
        with open(path) as f:
            got = json.load(f)
        self.assertEqual(got["target"], 50000)  # not applied yet
        self.assertEqual(got["pending_op"]["also"]["note"], "moved up")
        # Repair with a working broker applies both.
        fake2 = in_trade_broker(
            [{"id": "tp-1", "positionId": "pos-1",
              "tpPrice": "50000", "tpQty": "0.02"}])
        ctx = ctx_for(got, fake2, NOW, path=path)
        self.assertIsNone(edit_ops.repair_pending_op(ctx, got))
        self.assertEqual(got["target"], 51000)
        self.assertEqual(got["note"], "moved up")
        self.assertNotIn("pending_op", got)

    def test_line_limit_replace_entry_fresh_price_no_order(self):
        setup = bx(id="btc-ll", line_limit={"timeframe": "4h"},
                   line_limit_price=46000.0)
        setup.pop("limit_price")
        setup["pending_op"] = {"kind": "replace_entry",
                               "from": {"target": 49000},
                               "to": {"target": 50000}}
        fake = FakeBroker(place_result="ord-new")
        tmp = tempfile.mkdtemp(prefix="tpt-batch-f-")
        path = os.path.join(tmp, "btc-ll.json")
        with open(path, "w") as f:
            json.dump(setup, f)
        ctx = ctx_for(setup, fake, NOW, path=path)
        ctx.checker_cache = {path: {"line_limit_price": 47100.0}}
        ctx.checker_mock = {"btc-ll:anchor-check":
                            {"status": "anchor_ok"}}
        self.assertEqual(edit_ops.repair_pending_op(ctx, setup),
                         "watching")
        placed = [c for c in fake.calls if c[0] == "place_limit"]
        self.assertEqual(placed[0][2], 47100.0)  # fresh, not stale
        self.assertEqual(setup["line_limit_price"], 47100.0)
        self.assertNotIn("pending_op", setup)

    def test_replace_limit_without_limit_price_is_setup_error(self):
        setup = bx(line_limit={"timeframe": "4h"})
        setup.pop("limit_price")
        ctx = ctx_for(setup, FakeBroker(), NOW)
        with self.assertRaises(store.SetupError):
            placement.replace_limit(ctx, setup, None)

    def test_cli_refuses_path_outside_setup_dirs(self):
        tmp = tempfile.mkdtemp(prefix="tpt-batch-f-")
        path = os.path.join(tmp, "backup.json")
        with open(path, "w") as f:
            json.dump(bx(), f)
        code = edit_setup.main([path, "--set", "note=x",
                                "--lock-dir", tmp])
        self.assertEqual(code, 1)


class Item19FailOpenTests(unittest.TestCase):
    def client(self, body):
        return venue_mod.VenueClient(remote=lambda cmd, timeout=30: body)

    def test_signer_no_code_is_ambiguous_failure(self):
        for body in ('{}', '{"data": {"orderId": "1"}}', '[]', '"ok"'):
            with self.assertRaises(RuntimeError) as cm:
                self.client(body).bitunix_signer(
                    "POST", "/api/v1/futures/trade/place_order", data={})
            # No venue code: Batch D classification stays ambiguous.
            self.assertIsNone(broker_mod.venue_error_code(cm.exception))
        # Coded error stays definitive.
        with self.assertRaises(RuntimeError) as cm:
            self.client('{"code": 20003, "msg": "no"}').bitunix_signer(
                "POST", "/x", data={})
        self.assertEqual(broker_mod.venue_error_code(cm.exception), 20003)
        self.assertEqual(
            self.client('{"code": 0, "data": {}}').bitunix_signer(
                "GET", "/x"), {"code": 0, "data": {}})

    def test_broker_reads_raise_on_unexpected_shape(self):
        bad = bitunix_broker(lambda *a, **k: {"code": 0, "data": {}})
        for read in (lambda: bad.positions("BTCUSDT"),
                     lambda: bad.pending_tpsl("BTCUSDT"),
                     lambda: bad.history_positions("BTCUSDT")):
            with self.assertRaises(RuntimeError):
                read()
        ok = bitunix_broker(lambda m, p, params=None, data=None,
                            timeout=30: {"code": 0, "data": (
                                {"positionList": []}
                                if "history" in p else [])})
        self.assertEqual(ok.positions("BTCUSDT"), [])
        self.assertEqual(ok.pending_tpsl("BTCUSDT"), [])
        self.assertEqual(ok.history_positions("BTCUSDT"), [])

    def test_ibkr_http_status_checked(self):
        for body in ('{}\n401', '[]\n500', '401'):
            with self.assertRaises(RuntimeError) as cm:
                self.client(body).ibkr_gateway("GET", "/iserver/accounts")
            self.assertIn("HTTP", str(cm.exception))
        self.assertEqual(
            self.client('{"ok": true}\n200').ibkr_gateway("GET", "/x"),
            {"ok": True})
        with self.assertRaises(RuntimeError):
            self.client('{"ok": true}').ibkr_gateway("GET", "/x")

    def test_position_matches_requires_symbol_qty_pid(self):
        b = bitunix_broker(RecordingSigner())
        setup = bx()
        self.assertTrue(b.position_matches(setup, pos_row()))
        for row in (dict(pos_row(), symbol="ETHUSDT"),
                    {k: v for k, v in pos_row().items() if k != "symbol"},
                    {k: v for k, v in pos_row().items() if k != "qty"},
                    {k: v for k, v in pos_row().items()
                     if k != "positionId"},
                    dict(pos_row(), qty="junk")):
            self.assertFalse(b.position_matches(setup, row), row)
        recorded = bx(position_id="pos-9")
        self.assertFalse(b.position_matches(recorded, pos_row()))

    def test_find_by_position_id_none_never_matches(self):
        rows = [{"qty": "0.02"}, {"positionId": None},
                {"positionId": "pos-1"}]
        self.assertIsNone(store.find_by_position_id(rows, None))
        self.assertIsNone(store.find_by_position_id(rows, ""))
        self.assertEqual(
            store.find_by_position_id(rows, "pos-1")["positionId"],
            "pos-1")

    def test_close_reconcile_scoped_tp_check(self):
        setup = bx(status="in_trade", position_id="pos-1",
                   entry_price=47000.0)
        # Other leg's TP at the same price: not ambiguity.
        fake = TpslBroker(history=[{"positionId": "pos-1",
                                    "closePrice": "50000",
                                    "realizedPNL": "10"}])
        fake.tpsl_rows = [{"id": "tp-2", "positionId": "pos-2",
                           "tpPrice": "50000", "tpQty": "0.02"}]
        ctx = ctx_for(setup, fake, NOW)
        status = position_mgr.reconcile_bitunix_close(
            ctx, setup, fake, {})
        self.assertEqual(status, "closed_tp")
        # Unattributed TP at target: ambiguous, flags.
        setup2 = bx(status="in_trade", position_id="pos-1",
                    entry_price=47000.0)
        fake.tpsl_rows = [{"id": "tp-x", "tpPrice": "50000"}]
        ctx2 = ctx_for(setup2, fake, NOW)
        with self.assertRaises(store.SetupError):
            position_mgr.reconcile_bitunix_close(ctx2, setup2, fake, {})


class Item20LeverageTests(unittest.TestCase):
    def ensure(self, signer, setup=None, defaults=None):
        ctx = make_ctx(now=NOW, dry_run=False,
                       bitunix_defaults=defaults or
                       {"leverage": 5, "margin_mode": "CROSS"})
        bitunix_broker(signer).ensure_account(ctx, setup or bx())
        return ctx

    def test_set_failure_fails_closed(self):
        class Signer(RecordingSigner):
            def __call__(self, method, path, params=None, data=None,
                         timeout=30):
                if "change_leverage" in path:
                    raise RuntimeError("position open")
                return super().__call__(method, path, params, data,
                                        timeout)
        signer = Signer({"marginMode": "CROSS", "leverage": 50})
        with self.assertRaises(store.SetupError):
            self.ensure(signer)

    def test_verify_by_reread_mismatch_fails(self):
        class Signer(RecordingSigner):
            def __call__(self, method, path, params=None, data=None,
                         timeout=30):
                if "change_leverage" in path:
                    self.calls.append((method, path, params, data))
                    return {"code": 0, "data": {}}  # silently not applied
                return super().__call__(method, path, params, data,
                                        timeout)
        signer = Signer({"marginMode": "CROSS", "leverage": 50})
        with self.assertRaises(store.SetupError) as cm:
            self.ensure(signer)
        self.assertIn("did not verify", str(cm.exception))

    def test_live_position_blocks_change_no_post(self):
        signer = RecordingSigner({"marginMode": "CROSS", "leverage": 50})
        signer.positions = [pos_row()]
        with self.assertRaises(store.SetupError):
            self.ensure(signer)
        self.assertEqual(signer.posts("change_leverage"), [])

    def test_string_leverage_matches_numeric(self):
        signer = RecordingSigner({"marginMode": "CROSS",
                                  "leverage": "5"})
        self.ensure(signer)
        self.assertEqual(signer.posts("change_leverage"), [])


class Item21ConcurrencyTests(unittest.TestCase):
    def deploy(self, runner):
        tmp = tempfile.mkdtemp(prefix="tpt-batch-f-")
        return deploy_pull.deploy_pull(
            repo_root=tmp, lock_dir=tmp, lock_timeout=1,
            runner=runner, git_timeout=7)

    def git_runner(self, branch="main", dirty="", pull_rc=0,
                   timeout_on=None):
        calls = []

        def run(cmd, **kw):
            calls.append((cmd, kw))
            if timeout_on and timeout_on in cmd:
                raise subprocess.TimeoutExpired(cmd, kw.get("timeout"))
            if "rev-parse" in cmd:
                return subprocess.CompletedProcess(
                    cmd, 0, stdout=branch + "\n")
            if "status" in cmd:
                return subprocess.CompletedProcess(cmd, 0, stdout=dirty)
            return subprocess.CompletedProcess(cmd, pull_rc)
        run.calls = calls
        return run

    def test_deploy_refuses_branch_and_dirty(self):
        self.assertEqual(self.deploy(self.git_runner(branch="feat")), 2)
        runner = self.git_runner(dirty=" M lib/edit.py\n")
        self.assertEqual(self.deploy(runner), 2)
        self.assertFalse(any("pull" in c for c, _ in runner.calls))

    def test_deploy_git_bounded_and_prompt_off(self):
        runner = self.git_runner()
        self.assertEqual(self.deploy(runner), 0)
        for _cmd, kw in runner.calls:
            self.assertEqual(kw["timeout"], 7)
            self.assertEqual(kw["env"]["GIT_TERMINAL_PROMPT"], "0")
        self.assertEqual(
            self.deploy(self.git_runner(timeout_on="pull")), 2)

    def test_monitor_waits_for_lock_then_runs(self):
        tmp = tempfile.mkdtemp(prefix="tpt-batch-f-")
        runlock = load_lib("runlock")
        fd = runlock.acquire(tmp, timeout=0)
        timer = threading.Timer(0.4, runlock.release, args=(fd,))
        timer.start()
        try:
            handoff = monitor.run(
                NOW, dry_run=True, setup_dir=tmp, out_dir=tmp,
                lock_timeout=5)
        finally:
            timer.join()
        self.assertNotIn("skipped", handoff)

    def test_watcher_queue_lossless(self):
        tmp = tempfile.mkdtemp(prefix="tpt-batch-f-")
        setups = os.path.join(tmp, "setups")
        os.makedirs(os.path.join(setups, "completed"))
        for sid in ("a-long", "b-long"):
            with open(os.path.join(setups, sid + ".json"), "w") as f:
                json.dump({"id": sid, "symbol": "BTCUSDT",
                           "direction": "long", "venue": "bitunix",
                           "status": "in_trade", "entry_price": 47000,
                           "target": 50000, "size": 0.02,
                           "category": "thesis"}, f)
        state = os.path.join(tmp, "state")
        queue = os.path.join(state, "handoffs")
        os.makedirs(queue)
        # Two runs queued; last-run.json holds only the second.
        for name, sid in (("run-1.json", "a-long"),
                          ("run-2.json", "b-long")):
            with open(os.path.join(queue, name), "w") as f:
                json.dump({"run_time": "2026-12-12T00:00:00-08:00",
                           "setups_changed": [
                               {"setup_id": sid,
                                "old_status": "watching",
                                "new_status": "in_trade"}]}, f)
        with open(os.path.join(state, "last-run.json"), "w") as f:
            json.dump({"run_time": "2026-12-12T00:30:00-08:00",
                       "setups_changed": []}, f)
        outbox = os.path.join(tmp, "outbox.db")
        inserted, _skipped = watcher.run(
            os.path.join(state, "last-run.json"), outbox, setups,
            channels=["discord"])
        self.assertEqual(inserted, 2)
        self.assertEqual(os.listdir(queue), [])
        # Re-run inserts nothing new (dedup).
        inserted, _ = watcher.run(
            os.path.join(state, "last-run.json"), outbox, setups,
            channels=["discord"])
        self.assertEqual(inserted, 0)

    def test_worker_claim_ownership_and_ambiguous(self):
        tmp = tempfile.mkdtemp(prefix="tpt-batch-f-")
        path = os.path.join(tmp, "outbox.db")
        conn = outbox_db.connect(path)
        outbox_db.insert_message(
            conn, kind="entry", setup_id="x", ticker="BTC",
            direction="long", venue="bitunix", entry_price=1,
            close_price=None, realized_pnl=None,
            created_at="2026-12-12T00:00:00-08:00", reason="r",
            body="body", channels=["discord"])
        delivery = outbox_db.pending_deliveries(conn)[0]["delivery_id"]
        self.assertTrue(outbox_db.claim_delivery(conn, delivery, 100.0))
        # A stale owner cannot settle; the real owner can.
        self.assertFalse(outbox_db.mark_sent(
            conn, delivery, "t", claimed_at=99.0))
        self.assertTrue(outbox_db.mark_sent(
            conn, delivery, "t", claimed_at=100.0))
        # Ambiguous send exception settles failed, never resends.
        outbox_db.insert_message(
            conn, kind="exit", setup_id="x", ticker="BTC",
            direction="long", venue="bitunix", entry_price=1,
            close_price=2, realized_pnl=1,
            created_at="2026-12-12T01:00:00-08:00", reason="r",
            body="body2", channels=["discord"])
        conn.close()

        class Boom:
            def send(self, body):
                raise ValueError("socket died mid-post")

        orig = publishers.configured_publishers
        publishers.configured_publishers = lambda: {"discord": Boom()}
        try:
            sent, failed = worker.run(path, now=1000.0)
        finally:
            publishers.configured_publishers = orig
        self.assertEqual((sent, failed), (0, 1))
        conn = outbox_db.connect(path)
        self.assertEqual(outbox_db.pending_deliveries(conn), [])
        rows = conn.execute(
            "SELECT status, error FROM deliveries ORDER BY id").fetchall()
        self.assertEqual(rows[1]["status"], "failed")
        self.assertIn("ambiguous", rows[1]["error"])


if __name__ == "__main__":
    unittest.main()
