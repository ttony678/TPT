#!/usr/bin/env python3
"""Batch H tests (P2 sweep, Dec 12, 2026 audit).

Fixed PST offset to ZoneInfo, report rendering defaults, zero/
negative close fill refusal, history pagination truncation and
venue-reported realized, digest dedup NULL handling, sync
locking, atomic-write long basename, edit dry-run preview,
pending_op payload validation, checker-error streak persistence
on the exception path, exit-close naked-state wording.

All venue calls are faked; no live orders, no live state.
"""
import datetime as dt
import json
import math
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(os.path.dirname(HERE)))  # execution/
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, ROOT)

from _harness import (FakeBroker, bitunix_broker, load_lib,  # noqa: E402
                      load_monitor, make_ctx)

monitor = load_monitor()
store = load_lib("setup")
report = load_lib("report")
position_mgr = load_lib("position")
edit_ops = load_lib("edit")
atomic = load_lib("atomic")
runlock = load_lib("runlock")
import edit_setup  # noqa: E402
from outbox import db as outbox_db  # noqa: E402
from outbox import sync as outbox_sync  # noqa: E402

NOW = dt.datetime(2026, 12, 11, 4, 1, tzinfo=dt.timezone.utc)


def bx_setup(**kw):
    s = {"id": "btc-long", "venue": "bitunix", "symbol": "BTCUSDT",
         "direction": "long", "timeframe": "1h", "status": "in_trade",
         "target": 50000, "stop": "none", "size": 0.02,
         "entry_price": 47000.0, "position_id": "p1",
         "created": "2026-12-09T10:00:00-08:00", "max_wait": "2 days",
         "category": "reps"}
    s.update(kw)
    return s


def history_signer(rows, extra=None, avg="46010"):
    def signer(method, path, params=None, data=None, timeout=30):
        if "get_order_detail" in path:
            return {"code": 0, "data": {"status": "FILLED",
                                        "avgPrice": avg}}
        if "get_history_positions" in path:
            data_out = {"positionList": rows}
            data_out.update(extra or {})
            return {"code": 0, "data": data_out}
        if "tpsl/get_pending_orders" in path:
            return {"code": 0, "data": []}
        if "trade/get_pending_orders" in path:
            return {"code": 0, "data": {"total": "0", "orderList": []}}
        return {"code": 0, "data": {}}
    return signer


class TestPacificTime(unittest.TestCase):
    def test_heartbeat_fires_2001_pdt_not_2101(self):
        # 2026-07-01 03:01 UTC is 2026-06-30 20:01 PDT.
        ctx = make_ctx(now=dt.datetime(2026, 7, 1, 3, 1,
                                       tzinfo=dt.timezone.utc))
        ctx.watching_count = 0
        ctx.in_trade_total = 0
        self.assertIsNotNone(report.heartbeat_line(ctx))
        # 04:01 UTC is 21:01 PDT: not the heartbeat run.
        ctx.now = dt.datetime(2026, 7, 1, 4, 1,
                              tzinfo=dt.timezone.utc)
        self.assertIsNone(report.heartbeat_line(ctx))

    def test_winter_unchanged(self):
        ctx = make_ctx(now=NOW)  # Dec 10 20:01 PST
        ctx.watching_count = 1
        ctx.in_trade_total = 2
        self.assertIn("20:01", "20:01")
        self.assertIsNotNone(report.heartbeat_line(ctx))
        self.assertEqual(store.fmt_pt_time(NOW), "8:01 PM")

    def test_bar_window_pdt(self):
        open_utc = dt.datetime(2026, 7, 1, 2, 0,
                               tzinfo=dt.timezone.utc)
        close_utc = dt.datetime(2026, 7, 1, 3, 0,
                                tzinfo=dt.timezone.utc)
        self.assertEqual(
            report.format_bar_window(open_utc, close_utc, "1h"),
            "7:00 PM - 8:00 PM")

    def test_naive_timestamp_parsed_as_pacific(self):
        summer = store.parse_iso("2026-07-01T20:01:00")
        self.assertEqual(summer.utcoffset(), dt.timedelta(hours=-7))
        winter = store.parse_iso("2026-12-01T20:01:00")
        self.assertEqual(winter.utcoffset(), dt.timedelta(hours=-8))


class TestReportDefaults(unittest.TestCase):
    def test_direction_missing_or_null_renders_question(self):
        for direction in (None, "buy", ""):
            ctx = make_ctx(now=NOW)
            setup = bx_setup(direction=direction)
            report.collect_live(ctx, setup, "bitunix",
                                {"now_price": 1.0}, 0.0)
            self.assertEqual(ctx.live[0]["direction"], "?")
            ctx2 = make_ctx(now=NOW)
            report.collect_error(
                ctx2, bx_setup(direction=direction,
                               trigger_price=48000.0), "boom")
            self.assertEqual(ctx2.error_items[0]["direction"], "?")
            self.assertEqual(ctx2.error_items[0]["trigger"], "?")

    def test_wait_missing_limit_renders_at_question(self):
        ctx = make_ctx(now=NOW)
        ctx.waiting = [{"ticker": "XRP", "direction": "LONG",
                        "venue": "Bitunix", "setup_id": "x",
                        "limit": None, "tp": None, "exit": None,
                        "now_price": None}]
        ctx.live = []
        ctx.exits = []
        ctx.skipped = []
        ctx.error_items = []
        text = report.render_report(ctx)
        self.assertIn("@?", text)
        self.assertNotIn("@None", text)

    def test_sub_cent_distance_not_zero(self):
        self.assertEqual(report.fmt_distance(0.004), "+0.004")
        self.assertEqual(report.fmt_distance(-0.004), "-0.004")
        # Golden-pinned scale unchanged.
        self.assertEqual(report.fmt_distance(-0.2201), "-0.2")
        self.assertEqual(report.fmt_distance(8500.0), "+8500.0")

    def test_exit_timeframe_defaults_to_setup_timeframe(self):
        setup = bx_setup(timeframe="4h",
                         exit={"price": 46000.0})
        self.assertEqual(report.exit_text(setup),
                         "4h close below 46000.0")
        setup["exit"] = {"price": 46000.0, "timeframe": "1d"}
        self.assertEqual(report.exit_text(setup),
                         "1d close below 46000.0")


class TestCloseFillGuards(unittest.TestCase):
    def test_history_zero_overriding_good_avg_raises(self):
        for bad in ("0", "-5", "nan", "inf"):
            signer = history_signer(
                [{"positionId": "p1", "closePrice": bad,
                  "realizedPNL": "1.0"}])
            with self.assertRaises(store.SetupError):
                bitunix_broker(signer).read_close_fill(
                    make_ctx(dry_run=False), bx_setup(), "c1")

    def test_history_realized_nonfinite_raises(self):
        signer = history_signer(
            [{"positionId": "p1", "closePrice": "46000",
              "realizedPNL": "inf"}])
        with self.assertRaises(store.SetupError):
            bitunix_broker(signer).read_close_fill(
                make_ctx(dry_run=False), bx_setup(), "c1")

    def test_history_miss_with_position_id_raises_no_gross(self):
        signer = history_signer([])
        with self.assertRaises(store.SetupError) as cm:
            bitunix_broker(signer).read_close_fill(
                make_ctx(dry_run=False), bx_setup(), "c1")
        self.assertIn("not in history", str(cm.exception))

    def test_no_position_id_avg_fallback_kept(self):
        signer = history_signer([])
        fill, realized = bitunix_broker(signer).read_close_fill(
            make_ctx(dry_run=False),
            bx_setup(position_id=None), "c1")
        self.assertEqual((fill, realized), (46010.0, None))

    def test_avg_zero_no_position_id_raises(self):
        signer = history_signer([], avg="0")
        with self.assertRaises(store.SetupError):
            bitunix_broker(signer).read_close_fill(
                make_ctx(dry_run=False),
                bx_setup(position_id=None), "c1")

    def test_valid_sub_cent_fill_passes(self):
        signer = history_signer(
            [{"positionId": "p1", "closePrice": "0.75",
              "realizedPNL": "0.01"}], avg="0.74")
        fill, realized = bitunix_broker(signer).read_close_fill(
            make_ctx(dry_run=False), bx_setup(), "c1")
        self.assertEqual((fill, realized), (0.75, 0.01))

    def test_reconcile_zero_close_raises_stays_unrecorded(self):
        signer = history_signer(
            [{"positionId": "p1", "closePrice": "0",
              "realizedPNL": "-940"}])
        ctx = make_ctx(now=NOW, dry_run=False)
        ctx.brokers["bitunix"] = bitunix_broker(signer)
        setup = bx_setup()
        with self.assertRaises(store.SetupError):
            position_mgr.reconcile_bitunix_close(
                ctx, setup, ctx.brokers["bitunix"], {})
        self.assertNotIn("close_price", setup)

    def test_close_funnel_refuses_bad_fill_and_nan_realized(self):
        ctx = make_ctx(now=NOW, dry_run=False)
        for price, realized in ((0, 1.0), (-5, 1.0), (None, 1.0),
                                (46000.0, math.nan),
                                (46000.0, math.inf)):
            setup = bx_setup()
            with self.assertRaises(store.SetupError):
                position_mgr.close(ctx, setup, "closed_exit",
                                   price, {}, realized=realized)
            self.assertNotIn("close_price", setup)

    def test_close_funnel_dry_run_placeholder_still_records(self):
        ctx = make_ctx(now=NOW, dry_run=True)
        setup = bx_setup()
        status = position_mgr.close(ctx, setup, "closed_exit",
                                    None, {})
        self.assertEqual(status, "closed_exit")


class TestHistoryPagination(unittest.TestCase):
    def test_truncated_total_raises(self):
        signer = history_signer(
            [{"positionId": "p9", "closePrice": "1",
              "realizedPNL": "1"}], extra={"total": 500})
        with self.assertRaises(RuntimeError) as cm:
            bitunix_broker(signer).history_positions("BTCUSDT")
        self.assertIn("truncated", str(cm.exception))

    def test_duplicate_pid_differing_raises_identical_ok(self):
        rows = [{"positionId": "p1", "closePrice": "46000",
                 "realizedPNL": "1"},
                {"positionId": "p1", "closePrice": "46001",
                 "realizedPNL": "1"}]
        with self.assertRaises(RuntimeError):
            bitunix_broker(history_signer(rows)).history_positions(
                "BTCUSDT")
        rows[1] = dict(rows[0])
        got = bitunix_broker(history_signer(rows)).history_positions(
            "BTCUSDT")
        self.assertEqual(len(got), 2)


class TestExitCloseWording(unittest.TestCase):
    def _broker(self, cancel_error=None, close_error=None):
        class B:
            def __init__(self):
                self.calls = []

            def cancel_tpsl(self, ctx, setup):
                self.calls.append("cancel_tpsl")
                if cancel_error:
                    raise RuntimeError(cancel_error)

            def close_market(self, ctx, setup, pid, qty):
                self.calls.append("close_market")
                if close_error:
                    raise RuntimeError(close_error)
                return "c1"
        return B()

    def test_close_failure_names_unprotected(self):
        ctx = make_ctx(now=NOW, dry_run=False)
        brk = self._broker(close_error="venue 500")
        with self.assertRaises(store.SetupError) as cm:
            position_mgr._cancel_then_close(
                ctx, bx_setup(stop=46000), brk, "p1", 0.02)
        msg = str(cm.exception)
        self.assertIn("UNPROTECTED", msg)
        self.assertIn("50000", msg)
        self.assertEqual(brk.calls, ["cancel_tpsl", "close_market"])

    def test_cancel_failure_partway_close_not_attempted(self):
        ctx = make_ctx(now=NOW, dry_run=False)
        brk = self._broker(cancel_error="cancel boom")
        with self.assertRaises(store.SetupError) as cm:
            position_mgr._cancel_then_close(
                ctx, bx_setup(), brk, "p1", 0.02,
                remainder_cancelled=True)
        self.assertIn("partway", str(cm.exception))
        self.assertIn("remainder already cancelled",
                      str(cm.exception))
        self.assertEqual(brk.calls, ["cancel_tpsl"])

    def test_success_order_unchanged(self):
        ctx = make_ctx(now=NOW, dry_run=False)
        brk = self._broker()
        oid = position_mgr._cancel_then_close(
            ctx, bx_setup(), brk, "p1", 0.02)
        self.assertEqual(oid, "c1")
        self.assertEqual(brk.calls, ["cancel_tpsl", "close_market"])


class TestDigestDedupNull(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="tpt-batch-h-")
        self.conn = outbox_db.connect(
            os.path.join(self.dir, "outbox.db"))

    def _insert(self, kind, setup_id, created="2026-12-12T20:00:00-08:00"):
        return outbox_db.insert_message(
            self.conn, kind=kind, setup_id=setup_id, ticker="BTC",
            direction="long", venue="bitunix", entry_price=None,
            close_price=None, realized_pnl=None,
            created_at=created, reason="r", body="b",
            channels=("discord",))

    def test_entry_null_setup_id_refused(self):
        with self.assertRaises(ValueError):
            self._insert("entry", None)
        with self.assertRaises(ValueError):
            self._insert("exit", "")

    def test_digest_deduped_by_date_atomically(self):
        first = self._insert("digest", None)
        self.assertIsNotNone(first)
        self.assertIsNone(self._insert("digest", None))
        # Next day inserts.
        self.assertIsNotNone(self._insert(
            "digest", None, created="2026-12-13T20:00:00-08:00"))

    def test_digest_with_setup_id_refused(self):
        with self.assertRaises(ValueError):
            self._insert("digest", "some-setup")

    def test_entry_dedup_unchanged(self):
        self.assertIsNotNone(self._insert("entry", "x"))
        self.assertIsNone(self._insert("entry", "x"))


class TestSyncLockAndAtomic(unittest.TestCase):
    def test_sync_refuses_while_lock_held(self):
        tmp = tempfile.mkdtemp(prefix="tpt-batch-h-sync-")
        setups = os.path.join(tmp, "setups")
        os.makedirs(setups)
        dest = os.path.join(tmp, "stage")
        fd = runlock.acquire(tmp, filename=".stage.sync.lock")
        self.assertIsNotNone(fd)
        try:
            with self.assertRaises(RuntimeError) as cm:
                outbox_sync.sync(setups, os.path.join(tmp, "no.db"),
                                 "host", "/data", dest=dest)
            self.assertIn("already running", str(cm.exception))
        finally:
            runlock.release(fd)
        # Released: sync proceeds.
        meta = outbox_sync.sync(setups, os.path.join(tmp, "no.db"),
                                "host", "/data", dest=dest)
        self.assertEqual(meta["setups"], 0)

    def test_atomic_write_long_basename(self):
        tmp = tempfile.mkdtemp(prefix="tpt-batch-h-atomic-")
        name = "s" * 240 + ".json"
        path = os.path.join(tmp, name)
        atomic.atomic_write_json(path, {"id": "x"})
        with open(path) as f:
            self.assertEqual(json.load(f), {"id": "x"})
        # Overwrite also works, no temp residue.
        atomic.atomic_write_json(path, {"id": "y"})
        self.assertEqual(os.listdir(tmp), [name])


class TestPendingOpValidation(unittest.TestCase):
    def test_valid_records_pass(self):
        for op in (
                {"kind": "tpsl", "from": {"target": 1},
                 "to": {"target": 2, "stop": "none"},
                 "also": {"note": "x", "watermarks": {}},
                 "also_unset": ["note"],
                 "recorded_at": "2026-12-12T20:00:00-08:00"},
                {"kind": "move_limit", "from": 100.0, "to": 101.0},
                {"kind": "replace_entry", "to": {"stop": 90}}):
            self.assertIs(edit_ops.validate_pending_op(op), op)

    def test_malformed_records_raise_named(self):
        bad_ops = [
            "tpsl",
            {"kind": "bogus"},
            {"kind": "tpsl"},
            {"kind": "tpsl", "to": {"target": "abc"}},
            {"kind": "tpsl", "to": {"target": -5}},
            {"kind": "tpsl", "to": {"target": math.nan}},
            {"kind": "tpsl", "to": {"target": 2, "bogus": 1}},
            {"kind": "tpsl", "to": {}, "also": ["note"]},
            {"kind": "tpsl", "to": {}, "also": {"direction": "short"}},
            {"kind": "tpsl", "to": {}, "also_unset": "note"},
            {"kind": "tpsl", "to": {}, "also_unset": ["direction"]},
            {"kind": "tpsl", "to": {}, "surprise": 1},
            {"kind": "move_limit", "to": None},
            {"kind": "move_limit", "to": -1},
            {"kind": "replace_entry", "to": {"stop": 0}},
        ]
        for op in bad_ops:
            with self.subTest(op=repr(op)):
                with self.assertRaises(store.SetupError) as cm:
                    edit_ops.validate_pending_op(op)
                self.assertIn("malformed pending_op",
                              str(cm.exception))

    def test_repair_malformed_left_in_place(self):
        ctx = make_ctx(now=NOW, dry_run=False)
        setup = bx_setup(pending_op={"kind": "tpsl",
                                     "to": {"target": "abc"}})
        with self.assertRaises(store.SetupError):
            edit_ops.repair_pending_op(ctx, setup)
        self.assertIn("pending_op", setup)


class TestEditDryRunPreview(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="tpt-batch-h-edit-")
        self.lock_dir = os.path.join(self.dir, "state")
        os.makedirs(self.lock_dir)
        self.path = os.path.join(self.dir, "s.json")
        self.broker = FakeBroker()

    def _edit(self, setup, sets, dry_run=True):
        with open(self.path, "w") as f:
            json.dump(setup, f)
        return edit_setup.edit_setup(
            self.path, sets, [], now=NOW, dry_run=dry_run,
            brokers={"bitunix": self.broker, "ibkr": self.broker},
            lock_dir=self.lock_dir, lock_timeout=0.2)

    def test_dry_run_with_pending_op_refused(self):
        setup = bx_setup(status="watching", limit_price=46000.0,
                         order_id="o1",
                         pending_op={"kind": "move_limit",
                                     "from": 46000.0, "to": 46100.0})
        code, out = self._edit(setup, [("target", 51000)])
        self.assertEqual(code, 1)
        self.assertIn("cannot preview", out["reason"])

    def test_dry_run_partial_resting_previews_replace_entry(self):
        setup = bx_setup(status="watching", limit_price=46000.0,
                         order_id="o1", filled_qty=0.01,
                         filled_qty_base=0.01)
        code, out = self._edit(setup, [("target", 51000)])
        self.assertEqual(code, 0, out)
        actions = " ".join(a["action"]
                           for a in out["dry_run_actions"])
        self.assertIn("replace_entry", actions)
        self.assertNotIn("move TP/SL", actions)

    def test_dry_run_in_trade_no_position_id_refused(self):
        setup = bx_setup(position_id=None)
        code, out = self._edit(setup, [("target", 51000)])
        self.assertEqual(code, 1)
        self.assertIn("position_id", out["reason"])


class TestCheckerStreakPersistence(unittest.TestCase):
    def test_streak_persisted_on_exception_narrowly(self):
        tmp = tempfile.mkdtemp(prefix="tpt-batch-h-streak-")
        path = os.path.join(tmp, "s.json")
        before = bx_setup(status="watching", checker_error_streak=2,
                          note="original")
        with open(path, "w") as f:
            json.dump(before, f)
        setup = dict(before, checker_error_streak=3,
                     note="partial mutation must not persist")
        ctx = make_ctx(now=NOW, dry_run=False)
        monitor._persist_checker_streak(ctx, path, before, setup,
                                        dry_run=False)
        with open(path) as f:
            on_disk = json.load(f)
        self.assertEqual(on_disk["checker_error_streak"], 3)
        self.assertEqual(on_disk["note"], "original")

    def test_streak_unchanged_no_write(self):
        tmp = tempfile.mkdtemp(prefix="tpt-batch-h-streak-")
        path = os.path.join(tmp, "s.json")
        before = bx_setup(status="watching", checker_error_streak=2)
        with open(path, "w") as f:
            json.dump(before, f)
        ctx = make_ctx(now=NOW, dry_run=False)
        monitor._persist_checker_streak(
            ctx, path, before, dict(before), dry_run=False)
        with open(path) as f:
            self.assertEqual(json.load(f)["checker_error_streak"], 2)



class TestBatchHAmendments(unittest.TestCase):
    """Gaps named by the read-only verification reports that
    landed after the first Batch H commit."""

    def test_pending_op_must_match_file_state(self):
        setup = bx_setup(target=50000, stop="none")
        # tpsl from mismatch
        with self.assertRaises(store.SetupError):
            edit_ops.validate_pending_op(
                {"kind": "tpsl", "from": {"target": 1},
                 "to": {"target": 51000}}, setup)
        # replace_entry to not yet in file
        with self.assertRaises(store.SetupError):
            edit_ops.validate_pending_op(
                {"kind": "replace_entry",
                 "to": {"target": 51000}}, setup)
        # move_limit to != file limit_price
        with self.assertRaises(store.SetupError):
            edit_ops.validate_pending_op(
                {"kind": "move_limit", "to": 101.0},
                bx_setup(limit_price=100.0))
        # also values applied verbatim are shape-checked
        with self.assertRaises(store.SetupError):
            edit_ops.validate_pending_op(
                {"kind": "tpsl",
                 "from": {"target": 50000, "stop": "none"},
                 "to": {"target": 51000},
                 "also": {"exit": {"price": "x"}}}, setup)
        # also_unset must name also keys
        with self.assertRaises(store.SetupError):
            edit_ops.validate_pending_op(
                {"kind": "tpsl", "to": {"target": 51000},
                 "also": {}, "also_unset": ["note"]}, setup)
        # wrong-side target refused
        with self.assertRaises(store.SetupError):
            edit_ops.validate_pending_op(
                {"kind": "tpsl",
                 "from": {"target": 50000, "stop": "none"},
                 "to": {"target": 40000}}, setup)
        # producer-shaped record passes against its file
        op = {"kind": "tpsl",
              "from": {"target": 50000, "stop": "none"},
              "to": {"target": 51000, "stop": "none"},
              "also": {"note": "x"}}
        self.assertIs(
            edit_ops.validate_pending_op(op, setup), op)

    def test_trigger_text_missing_fields_raises(self):
        with self.assertRaises(store.SetupError):
            report.trigger_text(bx_setup(trigger_price=48000.0,
                                         timeframe=None))
        with self.assertRaises(store.SetupError):
            report.trigger_text(bx_setup(trigger_price=None))
        self.assertEqual(
            report.trigger_text(bx_setup(trigger_price=48000.0)),
            "1h close above 48000")

    def test_collect_waiting_missing_limit_flags_error(self):
        ctx = make_ctx(now=NOW)
        setup = bx_setup(status="watching", order_id="o1",
                         line_limit={"kind": "trendline"})
        setup.pop("target")
        report.collect_waiting(ctx, setup, "bitunix", "p")
        self.assertEqual(ctx.waiting, [])
        self.assertEqual(len(ctx.error_items), 1)
        self.assertIn("no recorded limit price",
                      ctx.error_items[0]["reason"])

    def test_sync_dry_run_ignores_lock(self):
        tmp = tempfile.mkdtemp(prefix="tpt-batch-h-sync-dry-")
        setups = os.path.join(tmp, "setups")
        os.makedirs(setups)
        dest = os.path.join(tmp, "stage")
        fd = runlock.acquire(tmp, filename=".stage.sync.lock")
        try:
            meta = outbox_sync.sync(
                setups, os.path.join(tmp, "no.db"), "host",
                "/data", dest=dest, dry_run=True)
            self.assertEqual(meta["setups"], 0)
        finally:
            runlock.release(fd)

    def test_message_exists_null_refused(self):
        tmp = tempfile.mkdtemp(prefix="tpt-batch-h-db-")
        conn = outbox_db.connect(os.path.join(tmp, "o.db"))
        with self.assertRaises(ValueError):
            outbox_db.message_exists(conn, None, "entry")

    def test_bar_window_matches_checker_common(self):
        checker_common = load_lib("checker_common")
        for stamp in ("2026-07-14T03:01:00+00:00",
                      "2026-12-11T04:01:00+00:00"):
            close = dt.datetime.fromisoformat(stamp)
            open_ = close - dt.timedelta(hours=1)
            self.assertEqual(
                report.format_bar_window(open_, close, "1h"),
                checker_common.format_report_window(
                    open_, close, "1h"))

    def test_atomic_write_multibyte_long_basename(self):
        tmp = tempfile.mkdtemp(prefix="tpt-batch-h-atomic2-")
        name = "é" * 120 + ".json"  # 245 bytes
        path = os.path.join(tmp, name)
        atomic.atomic_write_json(path, {"id": "x"})
        with open(path) as f:
            self.assertEqual(json.load(f), {"id": "x"})
        self.assertEqual(os.listdir(tmp), [name])


if __name__ == "__main__":
    unittest.main()
