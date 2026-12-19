#!/usr/bin/env python3
"""Evening queue Dec 18, 2026: per-action monitor run logging,
history reconcile row counts, and exit-close attribution.

Incident: the Dec 18 16:01 PT run fired the ETH short exit close,
the history read missed the just-closed position (9 rows), and the
run log could not distinguish that from arriving to find the
position flat. The 16:31 reconcile then recorded closed_other
instead of an exit close (exit 1517.23, realized -0.48), because
nothing on file said the monitor had submitted the exit close.

Fixes pinned here:
- trigger/exit evaluation, order submission, venue response/order
  id, and history reconcile attempts (row count + reported total)
  all log per action;
- an exit close persists a close_intent before the cancel/close
  sequence and gains the venue order id on submission, so the
  next run's reconcile attributes it closed_exit;
- reconcile classification: TP/SL fill first, then close intent,
  then a complete checker exit_hit, else closed_other.

All venue calls are faked; no live orders, no live state.
Run: python3 tests/test_evening_queue_20261218.py
"""
import datetime as dt
import json
import os
import sys
import tempfile
import types
import unittest
import unittest.mock as mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(os.path.dirname(HERE)))  # execution/
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, ROOT)

from _harness import (FakeBroker, bitunix_broker, ctx_for,  # noqa: E402
                      load_lib, make_ctx)

store = load_lib("setup")
entry = load_lib("entry")
exit_rules = load_lib("exit")
position_mgr = load_lib("position")

NOW = dt.datetime(2026, 12, 19, 0, 1, tzinfo=dt.timezone.utc)


def eth_setup(**kw):
    """The incident shape: ETH short, entry 1490, TP 1427, no stop,
    1d line exit, origin ai."""
    s = {"id": "eth-short-1d-20261217", "venue": "bitunix",
         "symbol": "ETHUSDT", "direction": "short",
         "timeframe": "1d", "status": "in_trade",
         "target": 1427, "stop": "none", "size": 0.017,
         "entry_price": 1490.0, "position_id": "p-eth",
         "origin": "ai", "category": "reps",
         "exit": {"line": {"kind": "ray", "scale": "log",
                           "anchor1": {"price": 1845.23,
                                       "time_utc": "2026-11-23 00:00"},
                           "anchor2": {"price": 1508.06,
                                       "time_utc": "2026-12-17 00:00"},
                           "log_slope_per_bar": -0.0084,
                           "anchor_kind": "high"},
                  "timeframe": "1d"},
         "created": "2026-12-17T10:00:00-08:00",
         "max_wait": "2 weeks"}
    s.update(kw)
    return s


def log_text(ctx):
    return "\n".join(ctx.log_lines)


class TestEvaluationLogging(unittest.TestCase):
    def test_trigger_evaluation_logs_no_trigger(self):
        ctx = make_ctx(now=NOW, dry_run=False)
        setup = eth_setup(status="watching", position_id=None,
                          line={"kind": "ray", "scale": "log",
                                "anchor1": {"price": 1},
                                "anchor2": {"price": 2},
                                "log_slope_per_bar": 0.01})
        out = entry.TriggerEntry().watch(
            ctx, setup,
            {"status": "no_trigger", "close": 1518.0, "line": 1500.0,
             "now_price": 1519.0})
        self.assertEqual(out, "watching")
        self.assertIn("trigger evaluation: no_trigger", log_text(ctx))
        self.assertIn("close 1518.0", log_text(ctx))
        self.assertIn("line 1500.0", log_text(ctx))

    def test_trigger_evaluation_logs_trigger(self):
        ctx = make_ctx(now=NOW, dry_run=False)
        setup = eth_setup(status="watching", position_id=None,
                          trigger_price=1500)
        refused = types.SimpleNamespace(placed=False, status="watching")
        with mock.patch.object(entry.placement, "place",
                               return_value=refused):
            out = entry.TriggerEntry().watch(
                ctx, setup,
                {"status": "trigger", "close": 1518.0,
                 "now_price": 1519.0})
        self.assertEqual(out, "watching")
        self.assertIn("trigger evaluation: trigger", log_text(ctx))
        self.assertIn("trigger_price 1500", log_text(ctx))

    def test_exit_evaluation_logs_hit_and_no_hit(self):
        ctx = make_ctx(now=NOW, dry_run=False)
        setup = eth_setup()
        self.assertFalse(exit_rules.evaluate_exit(
            ctx, setup, {"exit_hit": False, "exit_close": 1495.0}).hit)
        self.assertTrue(exit_rules.evaluate_exit(
            ctx, setup, {"exit_hit": True, "exit_close": 1518.0}).hit)
        text = log_text(ctx)
        self.assertIn("exit evaluation: no hit", text)
        self.assertIn("exit evaluation: HIT", text)
        self.assertIn("checker close 1518.0", text)


class TestSubmissionLogging(unittest.TestCase):
    def _signer(self, place_error=None, history=None, total=None):
        def signer(method, path, params=None, data=None, timeout=30):
            if "place_order" in path:
                if place_error:
                    raise RuntimeError(place_error)
                return {"code": 0, "data": {"orderId": "ord-99"}}
            if "get_history_positions" in path:
                data_out = {"positionList": list(history or [])}
                if total is not None:
                    data_out["total"] = total
                return {"code": 0, "data": data_out}
            if "get_order_detail" in path:
                return {"code": 0, "data": {"status": "FILLED",
                                            "avgPrice": "1517.23"}}
            return {"code": 0, "data": {}}
        return signer

    def test_entry_submission_and_venue_order_id_logged(self):
        ctx = make_ctx(now=NOW, dry_run=False)
        brk = bitunix_broker(self._signer())
        oid = brk.place_market(ctx, eth_setup(status="watching"),
                               client_id="eth-1")
        self.assertEqual(oid, "ord-99")
        text = log_text(ctx)
        self.assertIn("submitting place market order", text)
        self.assertIn("clientId eth-1", text)
        self.assertIn("accepted by venue, order id ord-99", text)

    def test_close_submission_failure_logged(self):
        ctx = make_ctx(now=NOW, dry_run=False)
        brk = bitunix_broker(self._signer(place_error="venue down"))
        with self.assertRaises(RuntimeError):
            brk.close_market(ctx, eth_setup(), "p-eth", 0.017)
        text = log_text(ctx)
        self.assertIn("submitting close position", text)
        self.assertIn("positionId p-eth", text)
        self.assertIn("close order submission failed: venue down",
                      text)

    def test_history_rows_and_total_logged(self):
        rows = [{"positionId": "p%d" % i, "closePrice": "1",
                 "realizedPNL": "0"} for i in range(9)]
        ctx = make_ctx(now=NOW, dry_run=False)
        brk = bitunix_broker(self._signer(history=rows, total="9"))
        got = brk.history_positions("ETHUSDT", ctx=ctx,
                                    setup_id="eth-short-1d-20261217")
        self.assertEqual(len(got), 9)
        self.assertIn("history reconcile ETHUSDT: 9 rows returned, "
                      "reported total '9'", log_text(ctx))

    def test_history_absent_total_logged_unverified(self):
        ctx = make_ctx(now=NOW, dry_run=False)
        brk = bitunix_broker(self._signer(history=[]))
        brk.history_positions("ETHUSDT", ctx=ctx, setup_id="x")
        self.assertIn("0 rows returned, reported total absent "
                      "(pagination unverified)", log_text(ctx))

    def test_history_truncated_total_logs_then_raises(self):
        rows = [{"positionId": "p1", "closePrice": "1",
                 "realizedPNL": "0"}]
        ctx = make_ctx(now=NOW, dry_run=False)
        brk = bitunix_broker(self._signer(history=rows, total="500"))
        with self.assertRaises(RuntimeError):
            brk.history_positions("ETHUSDT", ctx=ctx, setup_id="x")
        self.assertIn("1 rows returned, reported total '500'",
                      log_text(ctx))

    def test_read_close_fill_miss_and_found_logged(self):
        ctx = make_ctx(now=NOW, dry_run=False)
        setup = eth_setup()
        others = [{"positionId": "p%d" % i, "closePrice": "1",
                   "realizedPNL": "0"} for i in range(9)]
        brk = bitunix_broker(self._signer(history=others, total="9"))
        with self.assertRaises(store.SetupError):
            brk.read_close_fill(ctx, setup, "close-1")
        text = log_text(ctx)
        self.assertIn("reading close fill for close order close-1",
                      text)
        self.assertIn("9 rows returned, reported total '9'", text)
        self.assertIn("position p-eth not found in 9 rows", text)

        ctx2 = make_ctx(now=NOW, dry_run=False)
        brk2 = bitunix_broker(self._signer(
            history=[{"positionId": "p-eth",
                      "closePrice": "1517.23",
                      "realizedPNL": "-0.48"}], total="1"))
        fill, realized = brk2.read_close_fill(ctx2, setup, "close-1")
        self.assertEqual((fill, realized), (1517.23, -0.48))
        self.assertIn("position p-eth found in 1 rows, closePrice "
                      "1517.23, realizedPNL -0.48", log_text(ctx2))


class TestCloseIntent(unittest.TestCase):
    def _ctx_with_file(self, setup, broker):
        tmp = tempfile.mkdtemp(prefix="close-intent-")
        path = os.path.join(tmp, setup["id"] + ".json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(setup, f)
        return ctx_for(setup, broker, NOW, path=path), path

    def test_intent_persisted_before_cancel_and_gains_order_id(self):
        setup = eth_setup()
        seen = {}

        class B(FakeBroker):
            def cancel_tpsl(self, ctx, s):
                with open(path) as f:
                    seen["at_cancel"] = json.load(f).get(
                        "close_intent")
                return super().cancel_tpsl(ctx, s)

        broker = B()
        ctx, path = self._ctx_with_file(setup, broker)
        oid = position_mgr._cancel_then_close(
            ctx, setup, broker, "p-eth", 0.017)
        self.assertEqual(oid, "fake-close")
        self.assertEqual(seen["at_cancel"]["kind"], "exit")
        self.assertEqual(seen["at_cancel"]["position_id"], "p-eth")
        self.assertNotIn("order_id", seen["at_cancel"])
        with open(path) as f:
            on_disk = json.load(f)
        self.assertEqual(on_disk["close_intent"]["order_id"],
                         "fake-close")
        text = log_text(ctx)
        self.assertIn("exit close intent recorded", text)
        self.assertIn("TP/SL cancelled for exit close", text)
        self.assertIn("exit close submitted, venue order id "
                      "fake-close", text)
        # Recording the close clears the intent.
        position_mgr.close(ctx, setup, "closed_exit", 1517.23, {},
                           realized=-0.48)
        self.assertNotIn("close_intent", setup)
        self.assertIn("close recorded closed_exit at 1517.23",
                      log_text(ctx))

    def test_intent_persist_failure_never_blocks_close(self):
        # A risk-reducing exit close must not die on a bookkeeping
        # write: unwritable setup path logs loud, close proceeds,
        # intent still rides the dict for this run's reconcile.
        setup = eth_setup()
        broker = FakeBroker()
        ctx = ctx_for(setup, broker, NOW,
                      path="/nonexistent-dir-xyz/eth.json")
        oid = position_mgr._cancel_then_close(
            ctx, setup, broker, "p-eth", 0.017)
        self.assertEqual(oid, "fake-close")
        self.assertEqual(setup["close_intent"]["order_id"],
                         "fake-close")
        self.assertIn("close intent persist FAILED", log_text(ctx))

    def test_history_miss_keeps_intent_then_reconcile_closed_exit(self):
        # The incident, end to end: exit hit, close submitted, the
        # fill read misses history, setup stays in_trade with the
        # intent on file; next run the position is gone and history
        # has it, so reconcile records closed_exit, not closed_other.
        setup = eth_setup()

        class MissBroker(FakeBroker):
            def read_close_fill(self, ctx, s, oid):
                raise store.SetupError(
                    "position p-eth not in history yet (9 rows "
                    "returned); close NOT recorded")

        broker = MissBroker()
        ctx, path = self._ctx_with_file(setup, broker)
        position = {"positionId": "p-eth", "qty": 0.017,
                    "symbol": "ETHUSDT", "side": "SELL"}
        with self.assertRaises(store.SetupError):
            position_mgr.evaluate_exit_bitunix(
                ctx, setup, {"exit_hit": True, "exit_close": 1518.0},
                position)
        with open(path) as f:
            on_disk = json.load(f)
        self.assertEqual(on_disk["close_intent"]["order_id"],
                         "fake-close")
        self.assertEqual(on_disk["status"], "in_trade")

        # Next run: position gone, history has the close.
        setup2 = dict(on_disk)
        broker2 = FakeBroker(history=[
            {"positionId": "p-eth", "closePrice": "1517.23",
             "realizedPNL": "-0.48"}])
        ctx2, _path2 = self._ctx_with_file(setup2, broker2)
        status = position_mgr.reconcile_bitunix_close(
            ctx2, setup2, broker2, {})
        self.assertEqual(status, "closed_exit")
        self.assertEqual(setup2["close_price"], 1517.23)
        self.assertEqual(setup2["realized_pnl"], -0.48)
        self.assertIn("exit close intent reconciled from history",
                      setup2["close_reason"])
        self.assertIn("close order fake-close",
                      setup2["close_reason"])
        self.assertNotIn("close_intent", setup2)
        text = log_text(ctx2)
        self.assertIn("close reconcile: position p-eth gone", text)
        self.assertIn("history reconcile ETHUSDT: 1 rows returned",
                      text)
        self.assertIn("position p-eth found in 1 rows", text)
        self.assertIn("close reconcile classified closed_exit", text)

    def test_cancel_failure_clears_intent(self):
        setup = eth_setup()

        class B(FakeBroker):
            def cancel_tpsl(self, ctx, s):
                raise RuntimeError("cancel boom")

        broker = B()
        ctx, path = self._ctx_with_file(setup, broker)
        with self.assertRaises(store.SetupError):
            position_mgr._cancel_then_close(
                ctx, setup, broker, "p-eth", 0.017)
        self.assertNotIn("close_intent", setup)
        with open(path) as f:
            self.assertNotIn("close_intent", json.load(f))
        self.assertIn("close intent cleared (TP/SL cancel failed",
                      log_text(ctx))

    def test_ambiguous_close_failure_keeps_intent(self):
        setup = eth_setup()

        class B(FakeBroker):
            def close_market(self, ctx, s, pid, qty):
                raise RuntimeError("connection reset")

        broker = B()
        ctx, path = self._ctx_with_file(setup, broker)
        with self.assertRaises(store.SetupError):
            position_mgr._cancel_then_close(
                ctx, setup, broker, "p-eth", 0.017)
        self.assertEqual(setup["close_intent"]["kind"], "exit")
        with open(path) as f:
            self.assertIn("close_intent", json.load(f))
        self.assertIn("outcome ambiguous; close intent kept",
                      log_text(ctx))

    def test_definitive_close_rejection_clears_intent(self):
        setup = eth_setup()

        class B(FakeBroker):
            def close_market(self, ctx, s, pid, qty):
                raise store.SetupError("local refusal")

        broker = B()
        ctx, _path = self._ctx_with_file(setup, broker)
        with self.assertRaises(store.SetupError):
            position_mgr._cancel_then_close(
                ctx, setup, broker, "p-eth", 0.017)
        self.assertNotIn("close_intent", setup)

    def test_stale_intent_cleared_when_position_still_open(self):
        setup = eth_setup(close_intent={"kind": "exit",
                                        "position_id": "p-eth",
                                        "order_id": "old-close"})
        broker = FakeBroker()
        ctx, _path = self._ctx_with_file(setup, broker)
        position = {"positionId": "p-eth", "qty": 0.017,
                    "symbol": "ETHUSDT", "side": "SELL",
                    "unrealizedPNL": "0"}
        out = position_mgr.evaluate_exit_bitunix(
            ctx, setup, {"exit_hit": False, "exit_close": 1495.0},
            position)
        self.assertEqual(out, "in_trade")
        self.assertNotIn("close_intent", setup)
        self.assertIn("position still open on a later run",
                      log_text(ctx))

    def test_dry_run_records_no_intent(self):
        setup = eth_setup()
        broker = FakeBroker()
        ctx = make_ctx(now=NOW, dry_run=True)
        ctx.brokers["bitunix"] = broker
        ctx.setup_paths = {}
        position_mgr._cancel_then_close(
            ctx, setup, broker, "p-eth", 0.017)
        self.assertNotIn("close_intent", setup)


class TestReconcileClassification(unittest.TestCase):
    def test_manual_close_stays_closed_other(self):
        status, reason = position_mgr.classify_bitunix_close(
            eth_setup(), 1517.23, checker_out={"exit_hit": False})
        self.assertEqual(status, "closed_other")
        self.assertIn("not the TP or the SL", reason)

    def test_checker_exit_hit_reconciles_closed_exit(self):
        status, reason = position_mgr.classify_bitunix_close(
            eth_setup(), 1517.23, checker_out={"exit_hit": True})
        self.assertEqual(status, "closed_exit")
        self.assertIn("Exit line (1d) hit at 1517.23", reason)
        self.assertIn("checker exit hit", reason)

    def test_incomplete_exit_evaluation_never_infers(self):
        status, _reason = position_mgr.classify_bitunix_close(
            eth_setup(), 1517.23,
            checker_out={"exit_hit": True,
                         "exit_evaluation_incomplete": "gap"})
        self.assertEqual(status, "closed_other")

    def test_tp_fill_wins_over_close_intent(self):
        setup = eth_setup(close_intent={"kind": "exit",
                                        "order_id": "c1"})
        status, reason = position_mgr.classify_bitunix_close(
            setup, 1427.0, checker_out={"exit_hit": True})
        self.assertEqual(status, "closed_tp")
        self.assertIn("TP 1427 filled", reason)

    def test_sl_fill_wins_over_close_intent(self):
        setup = eth_setup(stop=1550,
                          close_intent={"kind": "exit",
                                        "order_id": "c1"})
        status, reason = position_mgr.classify_bitunix_close(
            setup, 1550.0, checker_out={"exit_hit": True})
        self.assertEqual(status, "closed_other")
        self.assertIn("SL 1550 filled", reason)

    def test_reconcile_miss_logs_row_count(self):
        setup = eth_setup()
        broker = FakeBroker(history=[
            {"positionId": "other", "closePrice": "1",
             "realizedPNL": "0"}])
        ctx = make_ctx(now=NOW, dry_run=False)
        ctx.brokers["bitunix"] = broker
        with self.assertRaises(store.SetupError):
            position_mgr.reconcile_bitunix_close(
                ctx, setup, broker, {})
        text = log_text(ctx)
        self.assertIn("history reconcile ETHUSDT: 1 rows returned",
                      text)
        self.assertIn("position p-eth not found in 1 rows", text)


if __name__ == "__main__":
    unittest.main(verbosity=2)
