"""Kill switch tests (Dec 25, 2026; ADR-0043).

Whole-trade against a stateful FakeBroker: dry-run default lists
everything and writes nothing, the exact confirmation phrase
executes (resting entries cancelled first, positions closed like
close.py, setups archived), unattributed venue rows / active IBKR
/ watching partials refuse the whole run before any write, and a
partway failure is named per setup with no blind retry (a re-run
reconciles the kept manual intent from history). No network.
"""

import json
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(HERE))  # execution/

from _harness import FakeBroker, bitunix_broker, load_monitor  # noqa: E402
import test_entry_refactor as ter  # noqa: E402

monitor = load_monitor()
import kill_switch  # noqa: E402
import runlock  # noqa: E402

NOW = ter.utc(2026, 12, 25, 20, 30)


def btc_trade(**overrides):
    setup = ter.limit_setup(
        id="btc-long", status="in_trade", position_id="pos-1",
        order_id="ord-1", entry_price=46375.1, target=47442.6,
        stop=45000, size=0.0221, filled_qty=0.0221)
    setup.update(overrides)
    return setup


def eth_watch(**overrides):
    setup = ter.limit_setup(
        id="eth-long", symbol="ETHUSDT", status="watching",
        order_id="ord-eth", limit_price=3000.0, target=3300,
        exit={"price": 2900, "timeframe": "1d"}, size=0.5)
    setup.update(overrides)
    return setup


def sol_watch(**overrides):
    setup = ter.limit_setup(
        id="sol-long", symbol="SOLUSDT", status="watching",
        limit_price=100.0, target=120,
        exit={"price": 95, "timeframe": "1d"}, size=2)
    setup.update(overrides)
    return setup


class KillBroker(FakeBroker):
    """Stateful venue: cancels remove resting rows, close removes
    the position into history."""

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.positions_list = [{
            "positionId": "pos-1", "symbol": "BTCUSDT",
            "side": "BUY", "qty": "0.0221",
            "avgOpenPrice": "46375.1", "unrealizedPNL": "2.76"}]
        self.pending = [
            {"id": "tp-1", "positionId": "pos-1",
             "tpPrice": "47442.6", "tpQty": "0.0221"},
            {"id": "sl-1", "positionId": "pos-1",
             "slPrice": "45000", "slQty": "0.0221"}]
        self.pending_entry_orders = [{
            "orderId": "ord-eth", "symbol": "ETHUSDT",
            "side": "BUY", "qty": "0.5", "price": "3000"}]
        self.order_details = {
            "ord-eth": {"status": "NEW_", "tradeQty": "0"}}
        self.history = []
        self.close_error = None

    def cancel_order(self, ctx, setup, order_id, reason):
        result = super().cancel_order(ctx, setup, order_id, reason)
        self.pending_entry_orders = [
            r for r in self.pending_entry_orders
            if str(r.get("orderId")) != str(order_id)]
        return result

    def cancel_tpsl(self, ctx, setup):
        self.calls.append(("cancel_tpsl", setup.get("id")))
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
        rec = [r for r in self.history
               if str(r["positionId"])
               == str(setup["position_id"])][0]
        return float(rec["closePrice"]), float(rec["realizedPNL"])


class KillSwitchCase(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp(prefix="tpt-kill-test-")
        for venue in ("bitunix", "ibkr"):
            os.makedirs(os.path.join(
                self.home, "setups", venue, "completed"))
        os.makedirs(os.path.join(self.home, "state"))
        self.broker = KillBroker()
        self.write("bitunix", btc_trade())
        self.write("bitunix", eth_watch())
        self.write("bitunix", sol_watch())

    def write(self, venue, setup):
        path = os.path.join(self.home, "setups", venue,
                            setup["id"] + ".json")
        with open(path, "w") as f:
            json.dump(setup, f, indent=2)
        return path

    def run_ks(self, **kw):
        kw.setdefault("home", self.home)
        kw.setdefault("now", NOW)
        kw.setdefault("brokers", {"bitunix": self.broker})
        return kill_switch.kill_switch(**kw)

    def writes(self):
        return [c for c in self.broker.calls
                if c[0] in ("cancel_order", "cancel_tpsl",
                            "close_market")]

    def by_id(self, out):
        return {e["setup_id"]: e for e in out["setups"]}

    def test_dry_run_default_lists_everything_writes_nothing(self):
        before = {}
        for name in os.listdir(os.path.join(
                self.home, "setups", "bitunix")):
            if name.endswith(".json"):
                with open(os.path.join(
                        self.home, "setups", "bitunix", name),
                        "rb") as f:
                    before[name] = f.read()
        code, out = self.run_ks()
        self.assertEqual(code, 0, out)
        self.assertEqual(out["result"], "would_close_all")
        self.assertTrue(out["dry_run"])
        self.assertEqual(out["confirmation_required"], "CLOSE ALL")
        entries = self.by_id(out)
        self.assertEqual(entries["btc-long"]["result"], "would_close")
        self.assertEqual(entries["btc-long"]["position"]["qty"],
                         0.0221)
        self.assertEqual(entries["btc-long"]["tpsl_order_ids"],
                         ["tp-1", "sl-1"])
        self.assertEqual(
            entries["eth-long"]["resting_entry_order_id"], "ord-eth")
        self.assertEqual(entries["eth-long"]["result"],
                         "would_cancel")
        self.assertEqual(entries["sol-long"]["result"],
                         "would_cancel")
        self.assertEqual(self.writes(), [])
        for name, blob in before.items():
            with open(os.path.join(
                    self.home, "setups", "bitunix", name),
                    "rb") as f:
                self.assertEqual(f.read(), blob)

    def test_wrong_phrase_refuses(self):
        code, out = self.run_ks(confirm="close all")
        self.assertEqual(code, 1, out)
        self.assertEqual(out["result"], "refused")
        self.assertTrue(any("CLOSE ALL" in r
                            for r in out["refusals"]))
        self.assertEqual(self.writes(), [])

    def test_confirm_closes_all_and_rerun_is_nothing(self):
        code, out = self.run_ks(confirm="CLOSE ALL",
                                reason="flat for the night")
        self.assertEqual(code, 0, out)
        self.assertEqual(out["result"], "closed_all")
        entries = self.by_id(out)
        self.assertEqual(entries["btc-long"]["result"], "closed")
        self.assertEqual(entries["btc-long"]["close_price"], 46500)
        self.assertEqual(entries["eth-long"]["result"], "cancelled")
        self.assertEqual(entries["sol-long"]["result"], "cancelled")
        # Resting entry cancelled before the position close.
        names = [c[0] for c in self.broker.calls]
        self.assertLess(names.index("cancel_order"),
                        names.index("close_market"))
        self.assertEqual(self.broker.positions_list, [])
        self.assertEqual(self.broker.pending_entry_orders, [])
        self.assertEqual(self.broker.pending, [])
        with open(entries["btc-long"]["archived_to"]) as f:
            done = json.load(f)
        self.assertEqual(done["status"], "closed_manual")
        self.assertIn("kill switch", done["close_reason"])
        self.assertIn("flat for the night", done["close_reason"])
        with open(entries["eth-long"]["archived_to"]) as f:
            done = json.load(f)
        self.assertEqual(done["status"], "discarded")
        self.assertIn("Kill switch cancelled", done["close_reason"])
        # Idempotent: a second confirmed run finds nothing.
        code, out = self.run_ks(confirm="CLOSE ALL")
        self.assertEqual(code, 0, out)
        self.assertEqual(out["result"], "nothing_to_do")

    def test_unattributed_rows_refuse_whole_run(self):
        variants = [
            ("position", lambda b: b.positions_list.append({
                "positionId": "pos-x", "symbol": "BTCUSDT",
                "side": "SELL", "qty": "0.01",
                "avgOpenPrice": "46000", "unrealizedPNL": "0"})),
            ("resting", lambda b: b.pending_entry_orders.append({
                "orderId": "ord-x", "symbol": "BTCUSDT"})),
            ("tpsl", lambda b: b.pending.append(
                {"id": "tp-x", "tpPrice": "1"})),
        ]
        for name, mutate in variants:
            with self.subTest(name=name):
                self.setUp()
                mutate(self.broker)
                code, out = self.run_ks(confirm="CLOSE ALL")
                self.assertEqual(code, 1, out)
                self.assertEqual(out["result"], "refused")
                self.assertTrue(out["unattributed"], out)
                self.assertEqual(self.writes(), [])

    def test_active_ibkr_refuses_loudly(self):
        self.write("ibkr", ter.limit_setup(
            id="mes-long", venue="ibkr", symbol="MES",
            status="watching"))
        code, out = self.run_ks(confirm="CLOSE ALL")
        self.assertEqual(code, 1, out)
        self.assertTrue(any("Bitunix-only" in r
                            for r in out["refusals"]), out)
        self.assertEqual(self.writes(), [])

    def test_watching_partial_refuses(self):
        self.write("bitunix", eth_watch(filled_qty=0.2))
        code, out = self.run_ks(confirm="CLOSE ALL")
        self.assertEqual(code, 1, out)
        self.assertTrue(any("holds a fill" in r
                            for r in out["refusals"]), out)
        self.assertEqual(self.writes(), [])

    def test_partial_failure_named_no_blind_retry(self):
        self.broker.close_error = RuntimeError("ssh timeout")
        code, out = self.run_ks(confirm="CLOSE ALL")
        self.assertEqual(code, 2, out)
        self.assertEqual(out["result"], "partial")
        entries = self.by_id(out)
        # Watching setups still cancelled/archived.
        self.assertEqual(entries["eth-long"]["result"], "cancelled")
        self.assertEqual(entries["btc-long"]["result"],
                         "pending_reconciliation")
        self.assertTrue(entries["btc-long"]["error"])
        path = os.path.join(self.home, "setups", "bitunix",
                            "btc-long.json")
        with open(path) as f:
            on_disk = json.load(f)
        self.assertEqual(on_disk["close_intent"]["kind"], "manual")
        # The ambiguous close did land; re-run reconciles from
        # history and submits no second close.
        self.broker.close_error = None
        self.broker.positions_list = []
        self.broker.history.append({
            "positionId": "pos-1", "symbol": "BTCUSDT",
            "closePrice": "46500", "realizedPNL": "1.64"})
        code, out = self.run_ks(confirm="CLOSE ALL")
        self.assertEqual(code, 0, out)
        self.assertEqual(out["result"], "closed_all")
        closes = [c for c in self.broker.calls
                  if c[0] == "close_market"]
        self.assertEqual(len(closes), 1)

    def test_definitive_rejection_rerun_still_closes(self):
        # Review HIGH (Dec 25): a coded venue rejection strips
        # TP/SL and clears the intent; the re-run must still
        # flatten the naked position, not refuse on the missing
        # declared legs.
        self.broker.close_error = RuntimeError(
            '{"code": 30001, "msg": "rejected"}')
        code, out = self.run_ks(confirm="CLOSE ALL")
        self.assertEqual(code, 2, out)
        self.assertEqual(out["result"], "partial")
        self.assertEqual(self.broker.pending, [])
        self.broker.close_error = None
        code, out = self.run_ks(confirm="CLOSE ALL")
        self.assertEqual(code, 0, out)
        self.assertEqual(out["result"], "closed_all")
        entry = self.by_id(out)["btc-long"]
        self.assertTrue(any("bracket state noted" in n
                            for n in entry["notes"]), entry)

    def test_bracket_drift_noted_still_closes(self):
        self.broker.pending[0]["tpPrice"] = "47000"
        code, out = self.run_ks(confirm="CLOSE ALL")
        self.assertEqual(code, 0, out)
        entry = self.by_id(out)["btc-long"]
        self.assertTrue(any("bracket state noted" in n
                            for n in entry["notes"]), entry)

    def test_fill_during_cancel_not_archived(self):
        orig = self.broker.cancel_order
        def cancel_with_fill(ctx, setup, order_id, reason):
            result = orig(ctx, setup, order_id, reason)
            self.broker.order_details[order_id] = {
                "status": "CANCELED", "tradeQty": "0.2"}
            return result
        self.broker.cancel_order = cancel_with_fill
        code, out = self.run_ks(confirm="CLOSE ALL")
        self.assertEqual(code, 2, out)
        entry = self.by_id(out)["eth-long"]
        self.assertEqual(entry["result"], "failed")
        self.assertIn("NOT archived", entry["error"])
        self.assertTrue(os.path.exists(os.path.join(
            self.home, "setups", "bitunix", "eth-long.json")))

    def test_archive_failure_after_close_reported(self):
        import unittest.mock as mock
        with mock.patch.object(
                kill_switch.store, "move_to_completed",
                side_effect=OSError("disk full")):
            code, out = self.run_ks(confirm="CLOSE ALL")
        self.assertEqual(code, 2, out)
        entry = self.by_id(out)["btc-long"]
        self.assertEqual(entry["result"], "closed_unrecorded")
        self.assertEqual(entry["close_price"], 46500)
        self.assertIn("closed at 46500", entry["error"])

    def test_leftover_tpsl_fails_final_verify(self):
        self.broker.cancel_tpsl = lambda ctx, setup:             self.broker.calls.append(("cancel_tpsl", setup["id"]))
        code, out = self.run_ks(confirm="CLOSE ALL")
        self.assertEqual(code, 2, out)
        self.assertTrue(any("tpsl tp-1" in e
                            for e in out["errors"]), out)

    def test_verify_read_failure_pending_reconciliation(self):
        orig_positions = self.broker.positions
        calls = {"n": 0}
        def flaky(symbol=None, ctx=None):
            calls["n"] += 1
            if symbol == "BTCUSDT" and calls["n"] > 1:
                raise RuntimeError("read timeout")
            return orig_positions(symbol, ctx=ctx)
        self.broker.positions = flaky
        code, out = self.run_ks(confirm="CLOSE ALL")
        self.assertEqual(code, 2, out)
        entry = self.by_id(out)["btc-long"]
        self.assertEqual(entry["result"],
                         "pending_reconciliation")
        self.assertIn("close order close-1 submitted",
                      entry["error"])

    def test_lock_held_refuses(self):
        fd = runlock.acquire(os.path.join(self.home, "state"),
                             timeout=0)
        try:
            code, out = self.run_ks(confirm="CLOSE ALL",
                                    lock_timeout=0)
        finally:
            runlock.release(fd)
        self.assertEqual(code, 1, out)
        self.assertEqual(self.writes(), [])

    def test_pending_orders_broker_shape(self):
        def signer(method, path, params=None, data=None, timeout=30):
            self.assertIn("get_pending_orders", path)
            return {"code": 0, "data": {
                "orderList": [{"orderId": "o1",
                               "symbol": "BTCUSDT"}],
                "total": "1"}}
        rows = bitunix_broker(signer).pending_orders()
        self.assertEqual(rows[0]["orderId"], "o1")

        def bad(method, path, params=None, data=None, timeout=30):
            return {"code": 0, "data": {}}
        with self.assertRaises(RuntimeError):
            bitunix_broker(bad).pending_orders()


if __name__ == "__main__":
    unittest.main()
