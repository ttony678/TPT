"""Manual market-close CLI tests (Dec 20, 2026).

One sanctioned single-setup close: lock, exact position/bracket
attribution, scoped TP/SL cancel (hedge leg preserved), exact-qty
market close, verify gone, history fill, closed_manual archive,
outbox transition queued. Refusals send nothing. History lag keeps
the manual intent and re-running reconciles without a second close.
All venue contact is a stateful FakeBroker; no network.
"""

import copy
import json
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(HERE))  # execution/

from _harness import FakeBroker, load_lib, load_monitor  # noqa: E402
import test_entry_refactor as ter  # noqa: E402

monitor = load_monitor()
import close  # noqa: E402
import position as position_mgr  # noqa: E402
import runlock  # noqa: E402

NOW = ter.utc(2026, 12, 20, 16, 11)


def live_setup(**overrides):
    setup = ter.limit_setup(
        status="in_trade", position_id="pos-1", order_id="ord-1",
        entry_price=46375.1, target=47442.6, stop=45000,
        size=0.0221, filled_qty=0.0221)
    setup.update(overrides)
    return setup


def pos_row(pid="pos-1", qty="0.0221", side="BUY"):
    return {"positionId": pid, "symbol": "BTCUSDT", "side": side,
            "qty": qty, "avgOpenPrice": "46375.1",
            "unrealizedPNL": "2.76", "leverage": 50,
            "marginMode": "CROSS"}


def tp_row(pid="pos-1", price="47442.6", qty="0.0221", rid="tp-1"):
    return {"id": rid, "positionId": pid, "tpPrice": price,
            "tpQty": qty, "tpStopType": "LAST_PRICE"}


def sl_row(pid="pos-1", price="45000", qty="0.0221", rid="sl-1"):
    return {"id": rid, "positionId": pid, "slPrice": price,
            "slQty": qty, "slStopType": "MARK_PRICE"}


class CloseBroker(FakeBroker):
    """Stateful venue: scoped cancel removes only this position's
    legs, close removes the position and lands it in history."""

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.positions_list = [pos_row(), pos_row(
            pid="pos-hedge", qty="0.01", side="SELL")]
        self.pending = [tp_row(), sl_row(),
                        tp_row(pid="pos-hedge", price="44000",
                               qty="0.01", rid="tp-hedge")]
        self.history = []
        self.close_error = None
        self.fill_error = None
        self.intent_at_cancel = None

    def cancel_tpsl(self, ctx, setup):
        self.calls.append(("cancel_tpsl", setup.get("id")))
        # The write-ahead intent must already be on disk.
        with open(ctx.setup_paths[setup["id"]]) as f:
            self.intent_at_cancel = json.load(f).get("close_intent")
        pid = str(setup["position_id"])
        self.pending = [r for r in self.pending
                        if str(r.get("positionId")) != pid]

    def close_market(self, ctx, setup, position_id, qty):
        self.calls.append(("close_market", position_id, qty))
        if self.close_error is not None:
            raise self.close_error
        self.positions_list = [
            p for p in self.positions_list
            if str(p.get("positionId")) != str(position_id)]
        self.history.append({
            "positionId": str(position_id), "symbol": "BTCUSDT",
            "closePrice": "46500", "realizedPNL": "1.64"})
        return "close-1"

    def read_close_fill(self, ctx, setup, close_order_id):
        self.calls.append(("read_close_fill", close_order_id))
        if self.fill_error is not None:
            raise self.fill_error
        rec = [r for r in self.history
               if str(r["positionId"]) == str(setup["position_id"])][0]
        return float(rec["closePrice"]), float(rec["realizedPNL"])


class CloseCliCase(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="tpt-close-test-")
        self.lock_dir = os.path.join(self.dir, "state")
        os.makedirs(self.lock_dir)
        self.path = os.path.join(self.dir, "btc-long-limit.json")
        self.broker = CloseBroker()

    def write(self, setup):
        with open(self.path, "w") as f:
            json.dump(setup, f, indent=2)

    def read(self, path=None):
        with open(path or self.path) as f:
            return json.load(f)

    def close(self, **kw):
        kw.setdefault("now", NOW)
        kw.setdefault("brokers", {"bitunix": self.broker})
        kw.setdefault("lock_dir", self.lock_dir)
        return close.close(self.path, **kw)

    def writes(self):
        return [c for c in self.broker.calls
                if c[0] in ("cancel_tpsl", "close_market")]

    def test_success_scoped_archive_and_handoff(self):
        self.write(live_setup())
        code, out = self.close(reason="take the win")
        self.assertEqual(code, 0, out)
        self.assertEqual(out["result"], "closed")
        self.assertEqual(out["status"], "closed_manual")
        self.assertEqual(out["close_price"], 46500)
        self.assertEqual(out["realized_pnl"], 1.64)
        self.assertIn("take the win", out["close_reason"])
        # Intent was persisted before the cancel, kind manual.
        self.assertEqual(self.broker.intent_at_cancel["kind"], "manual")
        self.assertEqual(self.broker.intent_at_cancel["reason"],
                         "take the win")
        # Exact qty bound to the position; hedge leg untouched.
        self.assertIn(("close_market", "pos-1", 0.0221),
                      self.broker.calls)
        self.assertEqual([r["id"] for r in self.broker.pending],
                         ["tp-hedge"])
        self.assertEqual(
            [p["positionId"] for p in self.broker.positions_list],
            ["pos-hedge"])
        # Archived terminal, intent cleared, transition queued.
        self.assertFalse(os.path.exists(self.path))
        done = self.read(out["archived_to"])
        self.assertEqual(done["status"], "closed_manual")
        self.assertNotIn("close_intent", done)
        with open(out["handoff_queued"]) as f:
            handoff = json.load(f)
        self.assertEqual(handoff["setups_changed"], [{
            "setup_id": "btc-long-limit", "old_status": "in_trade",
            "new_status": "closed_manual"}])

    def test_dry_run_reports_exact_actions_sends_nothing(self):
        self.write(live_setup())
        with open(self.path, "rb") as f:
            before = f.read()
        code, out = self.close(dry_run=True)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["result"], "would_close")
        self.assertTrue(any("tp-1" in a for a in out["actions"]))
        self.assertTrue(any("sl-1" in a for a in out["actions"]))
        self.assertTrue(any("0.0221 BTCUSDT" in a
                            for a in out["actions"]))
        self.assertEqual(self.writes(), [])
        with open(self.path, "rb") as f:
            self.assertEqual(f.read(), before)

    def test_refusals_send_nothing(self):
        cases = [
            ("watching", live_setup(status="watching"), None),
            ("terminal", live_setup(status="closed_manual"), None),
            ("ibkr", live_setup(venue="ibkr", symbol="MES"), None),
            ("no pid", live_setup(position_id=None), None),
            ("pending_op", live_setup(pending_op={"kind": "x"}), None),
            ("partial qty", live_setup(filled_qty=0.01), None),
        ]
        for name, setup, _ in cases:
            with self.subTest(name=name):
                self.broker = CloseBroker()
                self.write(setup)
                code, out = self.close()
                self.assertEqual(code, 1, out)
                self.assertEqual(out["result"], "refused")
                self.assertEqual(self.writes(), [])

    def test_venue_mismatch_refusals(self):
        variants = [
            ("wrong side", [pos_row(side="SELL")], None),
            ("wrong qty", [pos_row(qty="0.02")], None),
            ("gone no intent", [], None),
            ("duplicate pid", [pos_row(), pos_row()], None),
            ("unattributed leg", None,
             [tp_row(), sl_row(), {"id": "tp-x", "tpPrice": "1"}]),
            ("leg price drift", None,
             [tp_row(price="47000"), sl_row()]),
            ("declared leg missing", None, [tp_row()]),
            ("leg qty drift", None, [tp_row(qty="0.01"), sl_row()]),
        ]
        for name, positions, pending in variants:
            with self.subTest(name=name):
                self.broker = CloseBroker()
                if positions is not None:
                    self.broker.positions_list = positions
                if pending is not None:
                    self.broker.pending = pending
                self.write(live_setup())
                code, out = self.close()
                self.assertEqual(code, 1, out)
                self.assertEqual(self.writes(), [])

    def test_history_lag_then_rerun_reconciles_no_second_close(self):
        self.write(live_setup())
        self.broker.fill_error = RuntimeError("history lag")
        code, out = self.close(reason="out now")
        self.assertEqual(code, 2, out)
        self.assertEqual(out["result"], "pending_reconciliation")
        on_disk = self.read()
        self.assertEqual(on_disk["status"], "in_trade")
        self.assertEqual(on_disk["close_intent"]["kind"], "manual")
        self.assertEqual(on_disk["close_intent"]["order_id"], "close-1")
        # Re-run: position gone, intent on file, history now reads.
        self.broker.fill_error = None
        code, out = self.close()
        self.assertEqual(code, 0, out)
        self.assertEqual(out["result"], "closed")
        self.assertEqual(out["close_price"], 46500)
        self.assertIn("out now", out["close_reason"])
        closes = [c for c in self.broker.calls
                  if c[0] == "close_market"]
        self.assertEqual(len(closes), 1)

    def test_ambiguous_submission_keeps_intent(self):
        self.write(live_setup())
        self.broker.close_error = RuntimeError("ssh timeout")
        code, out = self.close()
        self.assertEqual(code, 2, out)
        self.assertEqual(out["result"], "pending_reconciliation")
        self.assertEqual(self.read()["close_intent"]["kind"], "manual")

    def test_duplicate_invocation_after_archive_refuses(self):
        self.write(live_setup())
        code, out = self.close()
        self.assertEqual(code, 0, out)
        # Same path now archived away; the completed record refuses
        # as non-live and sends nothing.
        self.path = out["archived_to"]
        self.broker.calls = []
        code, out = self.close()
        self.assertEqual(code, 1, out)
        self.assertEqual(self.writes(), [])

    def test_lock_held_refuses(self):
        self.write(live_setup())
        fd = runlock.acquire(self.lock_dir, timeout=0)
        try:
            code, out = self.close(lock_timeout=0)
        finally:
            runlock.release(fd)
        self.assertEqual(code, 1, out)
        self.assertEqual(self.writes(), [])

    def test_monitor_reconcile_attributes_manual(self):
        setup = live_setup(close_intent={
            "kind": "manual", "position_id": "pos-1", "qty": 0.0221,
            "order_id": "close-1", "reason": "take the win"})
        # Fill near the TP still attributes manual, not closed_tp.
        status, reason = position_mgr.classify_bitunix_close(
            setup, 47442.6)
        self.assertEqual(status, "closed_manual")
        self.assertIn("take the win", reason)

    def test_journal_and_outbox_see_closed_manual(self):
        # Load journal/lib.py by path: plain `import lib` gets
        # the root lib/ package once any earlier test imported
        # it (order-dependent failure in full-suite/CI runs).
        import importlib.util
        spec = importlib.util.spec_from_file_location(
            "journal_lib",
            os.path.join(os.path.dirname(os.path.dirname(HERE)),
                         "journal", "lib.py"))
        journal_lib = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(journal_lib)
        self.assertIn("closed_manual",
                      journal_lib.CLOSED_WITH_POSITION)
        setup = {"status": "closed_manual",
                 "close_reason": "Manual close at 46500"}
        self.assertTrue(journal_lib.exit_reason(setup)
                        .startswith("Manual close"))
        self.assertEqual(journal_lib.exit_reason_short(setup),
                         "manual close")


if __name__ == "__main__":
    unittest.main()
