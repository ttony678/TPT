#!/usr/bin/env python3
"""Batch E tests (Dec 12, 2026 audit): P1 guards and watermarks.

Item 12: dry-run writes its own handoff/log/lock; the watcher
never publishes simulated transitions.
Item 13: first limit/line-limit placement guards on the limit
price like replacements; market guard re-reads current price.
Item 14: pairing wherever a line is involved, on every placement
path; exactly two anchors; slope recomputed/refused on edit.
Item 15: trigger watermark advances on evaluated bars and guard
refusals, never on genuine placement failure.
Item 16: every in_trade transition records fill/position/exit
watermark seeded from the fill bound; partials exit-managed.
Item 17: close reconciliation independent of checker success.

All venue/checker contact is faked; no network, no live state.
"""
import datetime as dt
import fcntl
import json
import math
import os
import sys
import tempfile
import unittest
import unittest.mock as mock

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(HERE))  # execution/
sys.path.insert(0, ROOT)  # outbox/journal packages

from _harness import (FakeBroker, load_checker, load_lib,  # noqa: E402
                      load_monitor, make_ctx, run_checker)
import test_entry_refactor as ter  # noqa: E402

monitor = load_monitor()
placement = load_lib("placement")
position_mgr = load_lib("position")
entry = load_lib("entry")
edit_ops = load_lib("edit")
store = load_lib("setup")
BITUNIX = load_checker("bitunix")
IBKR = load_checker("ibkr")
NOW = ter.utc(2026, 12, 11, 22, 0)


def ctx_for(setup, broker, path="x.json", dry_run=False, **kw):
    ctx = make_ctx(now=NOW, dry_run=dry_run, **kw)
    ctx.brokers[setup["venue"]] = broker
    ctx.setup_paths = {setup["id"]: path}
    ctx.checker_cache = {}
    return ctx


def write_setup(tmp, setup):
    path = os.path.join(tmp, setup["id"] + ".json")
    with open(path, "w") as f:
        json.dump(setup, f)
    return path


def position(qty=0.02, pid="pos-1", avg=47000.0):
    return {"positionId": pid, "side": "BUY", "qty": qty,
            "avgOpenPrice": avg, "leverage": 5,
            "marginMode": "CROSS", "unrealizedPNL": 0.0}


LINE_EXIT = {"line": {"kind": "ray", "scale": "log",
                      "anchor1": {"price": 46000.0,
                                  "time_utc": "2026-12-09 00:00"},
                      "anchor2": {"price": 46000.0,
                                  "time_utc": "2026-12-09 04:00"},
                      "log_slope_per_bar": 0.0},
             "timeframe": "1d"}


class Item12DryRunIsolationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.setup_dir = os.path.join(self.tmp.name, "setups")
        self.out_dir = os.path.join(self.tmp.name, "out")
        os.makedirs(os.path.join(self.setup_dir, "bitunix", "setups"))
        os.makedirs(os.path.join(self.setup_dir, "ibkr", "setups"))
        os.makedirs(self.out_dir)

    def run_monitor(self, dry_run, checker_mock=None):
        return monitor.run(
            NOW, dry_run=dry_run, setup_dir=self.setup_dir,
            out_dir=self.out_dir,
            ignore_ibkr_file=os.path.join(self.tmp.name, "no-flag"),
            bitunix_defaults_file=os.path.join(self.tmp.name, "no-def"),
            checker_mock=checker_mock or {},
            venue_mock=dict(ter.VENUE_ACCOUNT))

    def test_dry_run_never_touches_real_handoff_or_watcher(self):
        from outbox import watcher
        setup = ter.line_setup(created="2026-12-11T09:00:00-08:00")
        path = os.path.join(self.setup_dir, "bitunix", "setups",
                            setup["id"] + ".json")
        with open(path, "w") as f:
            json.dump(setup, f)
        real_handoff = os.path.join(self.out_dir, "last-run.json")
        sentinel = b'{"sentinel": true}\n'
        with open(real_handoff, "wb") as f:
            f.write(sentinel)
        cm = {setup["id"]: ter.checker_out("trigger", 47100.0),
              setup["id"] + ":anchor-check": {"status": "anchor_ok"}}
        handoff = self.run_monitor(dry_run=True, checker_mock=cm)
        self.assertTrue(handoff["dry_run"])
        self.assertEqual(handoff["setups_changed"][0]["new_status"],
                         "in_trade")
        with open(real_handoff, "rb") as f:
            self.assertEqual(f.read(), sentinel)  # byte-identical
        dry_handoff = os.path.join(self.out_dir, "last-run-dry.json")
        self.assertTrue(os.path.exists(dry_handoff))
        self.assertTrue(handoff["log_path"].endswith("-dry.log"))
        self.assertTrue(os.path.exists(handoff["log_path"]))
        # Watcher inserts nothing from the dry handoff, even
        # pointed at it directly; the same transition in a real
        # handoff still publishes (dedup not poisoned).
        setups_dir = os.path.join(self.tmp.name, "watcher-setups")
        os.makedirs(setups_dir)
        entered = dict(setup, status="in_trade", entry_price=47100.0)
        with open(os.path.join(setups_dir, setup["id"] + ".json"),
                  "w") as f:
            json.dump(entered, f)
        db_path = os.path.join(self.tmp.name, "outbox.db")
        inserted, _ = watcher.run(dry_handoff, db_path, setups_dir,
                                  channels=["discord"])
        self.assertEqual(inserted, 0)
        live = dict(handoff, dry_run=False)
        with open(real_handoff, "w") as f:
            json.dump(live, f)
        inserted, _ = watcher.run(real_handoff, db_path, setups_dir,
                                  channels=["discord"])
        self.assertEqual(inserted, 1)

    def test_dry_and_live_locks_do_not_block_each_other(self):
        for held, dry_run in (("monitor-dry.lock", False),
                              ("monitor.lock", True)):
            with self.subTest(held=held, dry_run=dry_run):
                lock_path = os.path.join(self.out_dir, held)
                fd = os.open(lock_path, os.O_RDWR | os.O_CREAT, 0o644)
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX)
                    handoff = self.run_monitor(dry_run=dry_run)
                finally:
                    fcntl.flock(fd, fcntl.LOCK_UN)
                    os.close(fd)
                self.assertNotIn("skipped", handoff)


class Item13LimitGuardTests(unittest.TestCase):
    def test_first_limit_beyond_target_refuses(self):
        # Long limit 50100, TP 50000, current 48000: a fill would
        # be beyond the TP. Creation and retry agree.
        for flow in ("creation", "retry"):
            with self.subTest(flow=flow):
                s = ter.limit_setup(limit_price=50100.0)
                fb = FakeBroker()
                ctx = ctx_for(s, fb)
                out = ter.checker_out("no_trigger", 48000.0)
                if flow == "creation":
                    res = placement.place(ctx, s, out, price=50100.0)
                else:
                    res = placement.replace_limit(ctx, s, out)
                self.assertEqual(res.status, "closed_past_target")
                self.assertNotIn("place_limit", fb.names())

    def test_pullback_limit_places_despite_current_past_target(self):
        # Long pullback limit 47000, TP 50000, current 50100: a
        # fill at 47000 is valid. Creation and retry agree.
        for flow in ("creation", "retry"):
            with self.subTest(flow=flow):
                s = ter.limit_setup(limit_price=47000.0)
                fb = FakeBroker()
                ctx = ctx_for(s, fb)
                out = ter.checker_out("no_trigger", 50100.0)
                if flow == "creation":
                    res = placement.place(ctx, s, out, price=47000.0)
                else:
                    res = placement.replace_limit(ctx, s, out)
                self.assertTrue(res.placed)
                self.assertIn("place_limit", fb.names())

    def test_line_limit_first_placement_guards_on_line_price(self):
        s = ter.ll_setup()
        fb = FakeBroker()
        ctx = ctx_for(s, fb)
        ctx.checker_mock = {s["id"] + ":anchor-check":
                            {"status": "anchor_ok"}}
        with tempfile.TemporaryDirectory() as tmp:
            ctx.setup_paths = {s["id"]: write_setup(tmp, s)}
            out = ter.checker_out("no_trigger", 48000.0,
                                  line_limit_price=50100.0)
            res = placement.place(ctx, s, out, price=50100.0)
            self.assertEqual(res.status, "closed_past_target")
            self.assertNotIn("place_limit", fb.names())
            out = ter.checker_out("no_trigger", 50100.0,
                                  line_limit_price=47000.0)
            res = placement.place(ctx, s, out, price=47000.0)
            self.assertTrue(res.placed)

    def test_market_guard_rereads_current_price(self):
        # Cached checker output says 48000; the fresh re-read
        # says 50100, past the 50000 target: no placement.
        s = ter.line_setup()
        fb = FakeBroker()
        with tempfile.TemporaryDirectory() as tmp:
            path = write_setup(tmp, s)
            ctx = ctx_for(s, fb, path=path)
            cached = ter.checker_out("trigger", 48000.0)
            ctx.checker_cache[path] = cached

            def fresh(p, anchor_check=False, checker_mock=None):
                if anchor_check:
                    return {"status": "anchor_ok"}
                return ter.checker_out("trigger", 50100.0)

            with mock.patch.object(placement.checker_runner,
                                   "run_checker", side_effect=fresh):
                res = placement.place(ctx, s, cached)
            self.assertEqual(res.status, "closed_past_target")
            self.assertEqual(res.current, 50100.0)
            self.assertNotIn("place_market", fb.names())


class Item14PairingTests(unittest.TestCase):
    def refused_ctx(self, setup, broker):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        ctx = ctx_for(setup, broker, path=write_setup(tmp.name, setup))
        ctx.checker_mock = {setup["id"] + ":anchor-check":
                            {"status": "anchor_refused"}}
        return ctx

    def test_price_entry_with_line_exit_pairs(self):
        s = ter.line_setup()
        del s["line"]
        s["trigger_price"] = 47100.0
        s["exit"] = dict(LINE_EXIT)
        fb = FakeBroker()
        ctx = self.refused_ctx(s, fb)
        res = placement.place(ctx, s,
                              ter.checker_out("trigger", 47200.0))
        self.assertEqual(res.status, "watching")
        self.assertNotIn("place_market", fb.names())
        self.assertIn("Pairing refused", ctx.error_items[0]["reason"])

    def test_plain_limit_replace_pairs_line_exit(self):
        s = ter.limit_setup(exit=dict(LINE_EXIT))
        fb = FakeBroker()
        ctx = self.refused_ctx(s, fb)
        res = placement.replace_limit(
            ctx, s, ter.checker_out("no_trigger", 48000.0))
        self.assertEqual(res.status, "watching")
        self.assertNotIn("place_limit", fb.names())

    def test_line_limit_move_repairs_and_leaves_order_resting(self):
        s = ter.ll_setup(order_id="ord-1", line_limit_price=47000.0)
        fb = FakeBroker(order_details={"ord-1": {"status": "NEW_"}})
        ctx = self.refused_ctx(s, fb)
        res = placement.move_limit(ctx, s, 47100.0)
        self.assertEqual(res.status, "watching")
        self.assertNotIn("cancel_order", fb.names())
        self.assertNotIn("place_limit", fb.names())
        self.assertEqual(s["order_id"], "ord-1")

    def test_anchor_check_requires_two_anchors(self):
        for checker, venue_setup in (
                (BITUNIX, ter.ll_setup()),
                (IBKR, {"id": "mes-line", "venue": "ibkr",
                        "symbol": "MES", "direction": "long",
                        "timeframe": "30m", "target": 7600,
                        "category": "reps",
                        "chart_feed": "CME:MES",
                        "line": {"anchor1": {
                            "price": 7500.0,
                            "time_utc": "2026-12-09 14:00"},
                            "log_slope_per_bar": 0.0}})):
            for drop in ("anchor2", "anchor1"):
                with self.subTest(venue=venue_setup["venue"], drop=drop):
                    s = json.loads(json.dumps(venue_setup))
                    line = s.get("line_limit") or s.get("line")
                    line.pop(drop, None)
                    if drop == "anchor1":
                        line.pop("anchor2", None)
                    code, out = run_checker(
                        checker, s, anchor_check=True, return_code=True)
                    self.assertEqual(code, 1)
                    self.assertEqual(out["status"], "anchor_refused")

    def test_slope_recomputed_on_anchor_edit(self):
        s = ter.line_setup()
        new, changes = edit_ops.apply_edits(
            s, [("line.anchor2.price", 48000.0)], [])
        expected = math.log(48000.0 / 47000.0) / 1  # 4h bars, 1 apart
        # flat_line anchors: 47000 at 00:00 and 04:00 on 4h.
        self.assertAlmostEqual(new["line"]["log_slope_per_bar"],
                               expected)
        self.assertIn("line.log_slope_per_bar",
                      [c["field"] for c in changes])

    def test_stale_explicit_slope_refused(self):
        s = ter.line_setup()
        with self.assertRaises(edit_ops.EditRefused):
            edit_ops.apply_edits(
                s, [("line.anchor2.price", 48000.0),
                    ("line.log_slope_per_bar", 0.0)], [])

    def test_ibkr_anchor_edit_needs_slope(self):
        s = ter.line_setup(venue="ibkr", symbol="MES")
        with self.assertRaises(edit_ops.EditRefused):
            edit_ops.apply_edits(
                s, [("line.anchor2.price", 48000.0)], [])
        new, _ = edit_ops.apply_edits(
            s, [("line.anchor2.price", 48000.0),
                ("line.log_slope_per_bar", 0.001)], [])
        self.assertEqual(new["line"]["log_slope_per_bar"], 0.001)


class Item15TriggerWatermarkTests(unittest.TestCase):
    def trigger_ctx(self, setup, broker):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        ctx = ctx_for(setup, broker, path=write_setup(tmp.name, setup))
        ctx.checker_mock = {setup["id"] + ":anchor-check":
                            {"status": "anchor_ok"}}
        return ctx

    def test_no_trigger_advances_watermark(self):
        s = ter.line_setup()
        ctx = self.trigger_ctx(s, FakeBroker())
        out = ter.checker_out("no_trigger", 47100.0)
        status = entry.TriggerEntry().watch(ctx, s, out)
        self.assertEqual(status, "watching")
        self.assertEqual(s["watermarks"]["4h"],
                         out["watermark"]["trigger"]["newest_open_utc"])

    def test_blocked_trigger_reevaluates_newest_bar(self):
        s = ter.line_setup()
        fb = FakeBroker()
        ctx = self.trigger_ctx(s, fb)
        ctx.in_trade_count["bitunix"] = \
            placement.MAX_POSITIONS_PER_VENUE
        out = ter.checker_out("trigger", 47100.0)
        status = entry.TriggerEntry().watch(ctx, s, out)
        self.assertEqual(status, "watching")  # cap skip
        self.assertEqual(s.get("entry_attempts", 0), 0)
        self.assertEqual(s["watermarks"]["4h"],
                         out["watermark"]["trigger"]["newest_open_utc"])
        # Cap frees, but the condition is gone on the newest bar:
        # no stale creation-bar entry.
        ctx.in_trade_count["bitunix"] = 0
        status = entry.TriggerEntry().watch(
            ctx, s, ter.checker_out("no_trigger", 46900.0))
        self.assertEqual(status, "watching")
        self.assertNotIn("place_market", fb.names())
        # Condition still true on a later newest bar: entry fires.
        status = entry.TriggerEntry().watch(
            ctx, s, ter.checker_out("trigger", 47200.0))
        self.assertEqual(status, "in_trade")
        self.assertIn("place_market", fb.names())

    def test_placement_failure_keeps_trigger_event(self):
        s = ter.line_setup()
        fb = FakeBroker(place_error="exchange said no")
        ctx = self.trigger_ctx(s, fb)
        out = ter.checker_out("trigger", 47100.0)
        status = entry.TriggerEntry().watch(ctx, s, out)
        self.assertEqual(status, "trigger_retry")
        self.assertNotIn("watermarks", s)


class Item16FillSeedingTests(unittest.TestCase):
    def test_idempotency_adoption_records_fill(self):
        s = ter.limit_setup(order_id="ord-1")
        fb = FakeBroker(
            positions=[position()],
            order_details={"ord-1": {"status": "FILLED"}})
        ctx = ctx_for(s, fb)
        res = placement.place(ctx, s,
                              ter.checker_out("no_trigger", 47100.0),
                              price=47000.0)
        self.assertEqual(res.status, "in_trade")
        self.assertEqual(s["entry_price"], 47000.0)
        self.assertEqual(s["position_id"], "pos-1")
        self.assertIn("1d", s["watermarks"])

    def test_move_filled_adoption_records_fill(self):
        s = ter.ll_setup(order_id="ord-1", line_limit_price=47000.0)
        fb = FakeBroker(
            positions=[position()],
            order_details={"ord-1": {"status": "FILLED"}})
        ctx = ctx_for(s, fb)
        ctx.checker_mock = {s["id"] + ":anchor-check":
                            {"status": "anchor_ok"}}
        res = placement.move_limit(
            ctx, s, 47100.0,
            checker_out=ter.checker_out("no_trigger", 47100.0,
                                        line_limit_price=47100.0))
        self.assertEqual(res.status, "in_trade")
        self.assertEqual(s["position_id"], "pos-1")
        self.assertIn("1d", s["watermarks"])

    def test_detect_fill_seeds_from_last_unfilled_check(self):
        # Fill bound 01:10Z, exit tf 1h: seed on the 00:00 bar so
        # the 01:00 and 02:00 exit bars (closed after the fill,
        # before detection) are walked, not skipped.
        s = ter.limit_setup(
            order_id="ord-1",
            exit={"price": 46000, "timeframe": "1h"},
            order_checked_at="2026-12-11T01:10:00+00:00")
        fb = FakeBroker(
            positions=[position()],
            order_details={"ord-1": {"status": "FILLED"}})
        ctx = ctx_for(s, fb)
        out = ter.checker_out("no_trigger", 47100.0)
        out["watermark"]["exit"]["newest_open_utc"] = \
            "2026-12-11T03:00:00Z"
        status = placement.check_order_fill(ctx, s, "ord-1",
                                            "limit", out)
        self.assertEqual(status, "in_trade")
        self.assertEqual(s["watermarks"]["1h"],
                         "2026-12-11T00:00:00Z")

    def test_checker_error_fill_still_seeds(self):
        s = ter.limit_setup(
            order_id="ord-1",
            exit={"price": 46000, "timeframe": "1h"},
            order_checked_at="2026-12-11T01:10:00+00:00")
        fb = FakeBroker(
            positions=[position()],
            order_details={"ord-1": {"status": "FILLED"}})
        ctx = ctx_for(s, fb)

        def boom():
            raise store.SetupError("checker failed: feed down")

        status = placement.check_order_fill(ctx, s, "ord-1",
                                            "limit", boom)
        self.assertEqual(status, "in_trade")
        self.assertEqual(s["watermarks"]["1h"],
                         "2026-12-11T00:00:00Z")

    def partial_setup(self):
        s = ter.limit_setup(
            order_id="ord-1",
            exit={"price": 46000, "timeframe": "1h"},
            order_checked_at="2026-12-11T01:10:00+00:00")
        fb = FakeBroker(
            positions=[position(qty=0.01)],
            order_details={"ord-1": {"status": "PART_FILLED",
                                     "tradeQty": 0.01}})
        return s, fb

    def test_partial_recorded_and_exit_managed(self):
        s, fb = self.partial_setup()
        with tempfile.TemporaryDirectory() as tmp:
            ctx = ctx_for(s, fb, path=write_setup(tmp, s))
            status = placement.check_order_fill(
                ctx, s, "ord-1", "limit",
                ter.checker_out("no_trigger", 47100.0))
            self.assertEqual(status, "watching")
            self.assertEqual(s["filled_qty"], 0.01)
            self.assertEqual(s["position_id"], "pos-1")
            self.assertIn("1h", s["watermarks"])
            # Exit fires while the remainder rests: remainder
            # cancelled, partial closed.
            out = ter.checker_out("no_trigger", 45900.0)
            out["exit_hit"] = True
            out["exit_close"] = 45900.0
            ctx.checker_cache[ctx.setup_paths[s["id"]]] = out
            fb.close_fill = (45900.0, -1.0)
            status = position_mgr.manage_partial(ctx, s)
            self.assertEqual(status, "closed_exit")
            self.assertIn("cancel_order", fb.names())
            self.assertIn("close_market", fb.names())

    def test_partial_no_exit_hit_stays_watching(self):
        s, fb = self.partial_setup()
        with tempfile.TemporaryDirectory() as tmp:
            ctx = ctx_for(s, fb, path=write_setup(tmp, s))
            placement.check_order_fill(
                ctx, s, "ord-1", "limit",
                ter.checker_out("no_trigger", 47100.0))
            out = ter.checker_out("no_trigger", 47100.0)
            out["exit_hit"] = False
            ctx.checker_cache[ctx.setup_paths[s["id"]]] = out
            status = position_mgr.manage_partial(ctx, s)
            self.assertEqual(status, "watching")
            self.assertNotIn("close_market", fb.names())


class Item17CheckerErrorReconciliationTests(unittest.TestCase):
    def in_trade_ctx(self, setup, broker):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        ctx = ctx_for(setup, broker, path=write_setup(tmp.name, setup))
        ctx.checker_mock = {setup["id"]: {"status": "error",
                                          "reason": "feed down"}}
        return ctx

    def test_tp_filled_position_gone_reconciles_despite_checker(self):
        s = ter.limit_setup(status="in_trade", position_id="pos-1",
                            order_id="ord-1", entry_price=47000.0,
                            target=50000)
        fb = FakeBroker(
            positions=[], pending=[],
            history=[{"positionId": "pos-1", "closePrice": 50000.0,
                      "realizedPNL": 60.0}])
        ctx = self.in_trade_ctx(s, fb)
        status = position_mgr.manage(ctx, s)
        self.assertEqual(status, "closed_tp")
        self.assertEqual(s["close_price"], 50000.0)

    def test_position_open_checker_error_still_flags(self):
        s = ter.limit_setup(status="in_trade", position_id="pos-1",
                            order_id="ord-1", entry_price=47000.0)
        fb = FakeBroker(positions=[position()])
        ctx = self.in_trade_ctx(s, fb)
        with self.assertRaises(store.SetupError):
            position_mgr.manage(ctx, s)


if __name__ == "__main__":
    unittest.main()
