#!/usr/bin/env python3
"""Tests for Placement (lib/placement.py, Dec 10, 2026 monitor split).

Placement owns the guarded single-order execution: the entry guards
(idempotency, pairing, market-close for market entries, placement
guard, position cap, account state), the Broker call, recording the
order id and price, placement-failure counting (3 strikes ->
trigger_failed), fill detection, and the line-limit move. These tests
call it directly with a fake Broker on the run context (or the real
BitunixBroker on a recording fake transport). All exchange calls are
faked; nothing leaves the process, no live state is touched.

Run from the trading goal dir:
    python3 tests/test_placement.py
"""
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _harness import (FakeBroker, RecordingSigner, bitunix_broker,  # noqa: E402
                      inject_broker, load_monitor, make_ctx)
import test_entry_refactor as ter  # noqa: E402  (shared setup/checker builders)

monitor = load_monitor()
import entry  # noqa: E402  (Dec 10 Entry abstraction; lib/ on sys.path via monitor)
import exit as exit_rules  # noqa: E402  (lib/exit.py)
import placement  # noqa: E402  (lib/placement.py)
import position as position_mgr  # noqa: E402  (lib/position.py)
import setup as store  # noqa: E402  (lib/setup.py)

NOW = ter.utc(2026, 12, 9, 13, 0)
def ctx_with(fb=None, dry_run=False, checker_mock=None, setup=None):
    """A run context with `fb` injected and the anchor check passing
    (the pairing check runs the checker mock's ':anchor-check' entry).
    The setup file lives in a fresh temp dir per call (Item 6): the
    same-direction lockout scans the setup's own directory, so two tests
    must never share one."""
    ctx = make_ctx(now=NOW, dry_run=dry_run)
    if fb is not None:
        inject_broker(ctx, fb)
    ctx.checker_mock = dict(checker_mock or {})
    if setup is not None:
        # The checker mock keys on the id read from the setup file.
        # Kept on the ctx so the dir lives as long as the test does.
        ctx._tmpdir = tempfile.TemporaryDirectory(prefix="placement-test-")
        path = os.path.join(ctx._tmpdir.name, "%s.json" % setup["id"])
        with open(path, "w", encoding="utf-8") as f:
            json.dump(setup, f)
        ctx.setup_paths[setup["id"]] = path
        ctx.checker_mock.setdefault(setup["id"] + ":anchor-check",
                                    {"status": "anchor_ok"})
    return ctx


def matching_position(setup, avg=47010.0, pid="pos-1"):
    side = "BUY" if setup.get("direction", "long") == "long" else "SELL"
    return {"positionId": pid, "avgOpenPrice": avg, "qty": str(setup["size"]),
            "side": side, "leverage": 5, "marginMode": "CROSS"}


class PlaceTests(unittest.TestCase):
    def test_market_places_and_records_fill(self):
        s = ter.line_setup()
        fb = FakeBroker(positions=[matching_position(s)], place_result="m-1")
        ctx = ctx_with(fb, setup=s)
        res = placement.place(ctx, s, ter.checker_out("trigger", 47100.0))
        self.assertTrue(res.placed)
        self.assertEqual(res.status, "in_trade")
        self.assertEqual(s["order_id"], "m-1")
        self.assertEqual(s["entry_price"], 47010.0)
        self.assertEqual(s["position_id"], "pos-1")
        self.assertEqual(s["entry_attempts"], 0)
        self.assertIn("place_market", fb.names())

    def test_plain_limit_records_order_and_bracket_tp(self):
        # Audit item 7: the bracket stop id is recorded exactly like
        # the TP id, so evaluate_legs can find a filled stop leg.
        s = ter.limit_setup(venue="ibkr", symbol="MES", limit_price=7180.0,
                            target=7400.0, stop=7000.0)
        fb = FakeBroker("ibkr", place_result=("e-1", "tp-1", "sl-1"))
        ctx = ctx_with(fb, setup=s)
        res = placement.place(ctx, s, ter.checker_out("no_trigger", 7200.0),
                              price=7180.0)
        self.assertTrue(res.placed)
        self.assertEqual(res.status, "watching")
        self.assertEqual((s["order_id"], s["tp_order_id"],
                          s["stop_order_id"]), ("e-1", "tp-1", "sl-1"))
        self.assertEqual(res.stop_order_id, "sl-1")
        self.assertEqual(res.price, 7180.0)
        # End to end: the recorded stop id is the one evaluate_legs
        # reads, and a filled stop leg now closes the setup.
        fb.order_details = {
            "tp-1": {"status": "Submitted"},
            "sl-1": {"status": "Filled", "average_price": "6995.0"}}
        leg = exit_rules.evaluate_legs(ctx, s, fb)
        self.assertEqual((leg.leg, leg.status, leg.price, leg.level),
                         ("sl", "closed_other", "6995.0", 7000.0))
        self.assertIn("btc-long-limit limit order placed @ 7180.0",
                      ctx.main_notes)
        self.assertIn(("place_limit", "btc-long-limit", 7180.0, None), fb.calls)

    def test_line_limit_records_price_never_tp(self):
        s = ter.ll_setup()
        fb = FakeBroker(place_result=("ll-1", "tp-ignored", "sl-ignored"))
        ctx = ctx_with(fb, setup=s)
        res = placement.place(
            ctx, s, ter.checker_out("no_trigger", 47500.0,
                                    line_limit_price=47000.0), price=47000.0)
        self.assertEqual(res.status, "watching")
        self.assertEqual(s["order_id"], "ll-1")
        self.assertEqual(s["line_limit_price"], 47000.0)
        self.assertNotIn("tp_order_id", s)
        self.assertNotIn("stop_order_id", s)
        self.assertIn("btc-long-ll line-limit order placed @ 47000.0",
                      ctx.main_notes)

    def test_limit_entry_on_market_path_raises(self):
        s = ter.limit_setup()
        ctx = ctx_with(FakeBroker(), setup=s)
        with self.assertRaises(store.SetupError) as cm:
            placement.place(ctx, s, ter.checker_out("trigger", 47500.0))
        self.assertIn("limit entries route to the limit flows",
                      str(cm.exception))


class GuardTests(unittest.TestCase):
    def test_idempotency_own_order_not_placed(self):
        s = ter.limit_setup(order_id="o-9")
        fb = FakeBroker(order_details={"o-9": {"status": "NEW_"}})
        ctx = ctx_with(fb, setup=s)
        res = placement.place(ctx, s, ter.checker_out("no_trigger", 47500.0),
                              price=47000.0)
        self.assertFalse(res.placed)
        self.assertEqual(res.status, "in_trade")
        self.assertNotIn("place_limit", fb.names())

    def test_idempotency_own_position(self):
        s = ter.line_setup(position_id="pos-7")
        fb = FakeBroker(positions=[matching_position(s, pid="pos-7")])
        ctx = ctx_with(fb, setup=s)
        res = placement.place(ctx, s, ter.checker_out("trigger", 47100.0))
        self.assertEqual((res.placed, res.status), (False, "in_trade"))
        self.assertNotIn("place_market", fb.names())

    def test_pairing_refused_error_item(self):
        s = ter.line_setup()
        fb = FakeBroker()
        ctx = ctx_with(fb, setup=s, checker_mock={
            s["id"] + ":anchor-check": {"status": "anchor_refused"}})
        res = placement.place(ctx, s, ter.checker_out("trigger", 47100.0))
        self.assertEqual((res.placed, res.status), (False, "watching"))
        self.assertEqual(ctx.error_items[0]["reason"],
                         "Pairing refused (chart_feed/anchor mismatch); "
                         "not arming")
        self.assertNotIn("place_market", fb.names())

    def test_market_close_trigger_market_only(self):
        s = ter.line_setup()
        fb = FakeBroker()
        ctx = ctx_with(fb, setup=s)
        out = ter.checker_out("trigger", 47100.0)
        out["market_close_trigger"] = True
        res = placement.place(ctx, s, out)
        self.assertEqual((res.placed, res.status), (False, "watching"))
        self.assertEqual(ctx.error_items[0]["reason"],
                         "Triggered at market close; manual entry required")
        self.assertEqual(s["watermarks"]["4h"], "2026-12-09T08:00:00Z")
        # A limit placement has no trigger event: the flag is ignored.
        s2 = ter.limit_setup()
        ctx2 = ctx_with(FakeBroker(), setup=s2)
        out2 = ter.checker_out("no_trigger", 47500.0)
        out2["market_close_trigger"] = True
        self.assertTrue(placement.place(ctx2, s2, out2, price=47000.0).placed)

    def test_placement_guard_past_target_long_and_short(self):
        s = ter.line_setup(target=50000)
        fb = FakeBroker()
        ctx = ctx_with(fb, setup=s)
        res = placement.place(ctx, s, ter.checker_out("trigger", 50000.0))
        self.assertEqual(res.status, "closed_past_target")
        self.assertEqual(res.current, 50000.0)
        self.assertEqual(ctx.skipped[0]["reason"], "TP exceeded")
        self.assertNotIn("place_market", fb.names())
        # Batch E item 13: a short limit beyond its target
        # (39000 < TP 40000) closes past-target even though
        # current (48000) has not reached it; the guard measures
        # the limit price, not current.
        short = ter.limit_setup(direction="short", target=40000,
                                limit_price=39000.0)
        ctx2 = ctx_with(FakeBroker(), setup=short)
        res2 = placement.place(ctx2, short,
                               ter.checker_out("no_trigger", 48000.0),
                               price=39000.0)
        self.assertEqual(res2.status, "closed_past_target")

    def test_no_current_price_raises(self):
        # A market placement measures current price; none given
        # raises. (A limit placement measures its limit price
        # and needs no current price, Batch E item 13.)
        s = ter.line_setup()
        ctx = ctx_with(FakeBroker(), setup=s)
        with self.assertRaises(store.SetupError):
            placement.place(ctx, s, {"status": "trigger"})

    def test_position_cap(self):
        s = ter.limit_setup()
        fb = FakeBroker()
        ctx = ctx_with(fb, setup=s)
        ctx.in_trade_count["bitunix"] = placement.MAX_POSITIONS_PER_VENUE
        res = placement.place(ctx, s, ter.checker_out("no_trigger", 47500.0),
                              price=47000.0)
        self.assertEqual((res.placed, res.status), (False, "watching"))
        self.assertEqual(ctx.skipped[0]["reason"], "At cap (10/10)")
        self.assertNotIn("place_limit", fb.names())

    def test_account_state_runs_before_placement(self):
        s = ter.limit_setup()
        fb = FakeBroker()
        ctx = ctx_with(fb, setup=s)
        placement.place(ctx, s, ter.checker_out("no_trigger", 47500.0),
                        price=47000.0)
        names = fb.names()
        self.assertLess(names.index("ensure_account"),
                        names.index("place_limit"))

    def test_account_state_failure_places_nothing(self):
        s = ter.limit_setup()
        fb = FakeBroker(account_error="signer down")
        ctx = ctx_with(fb, setup=s)
        with self.assertRaises(store.SetupError):
            placement.place(ctx, s, ter.checker_out("no_trigger", 47500.0),
                            price=47000.0)
        self.assertNotIn("place_limit", fb.names())

    def test_five_x_cross_default_applied_on_real_broker(self):
        s = ter.limit_setup()
        signer = RecordingSigner(account_state={"marginMode": "ISOLATION",
                                                "leverage": 20})
        ctx = ctx_with(bitunix_broker(signer), setup=s)
        ctx.bitunix_defaults = {"leverage": 5, "margin_mode": "CROSS"}
        placement.place(ctx, s, ter.checker_out("no_trigger", 47500.0),
                        price=47000.0)
        self.assertEqual(signer.posts("change_margin_mode")[0][3]["marginMode"],
                         "CROSS")
        self.assertEqual(signer.posts("change_leverage")[0][3]["leverage"], 5)
        self.assertLess(signer.index_of("POST", "change_leverage"),
                        signer.index_of("POST", "place_order"))


class CapCountingTests(unittest.TestCase):
    """Audit item 10: transitions into in_trade that do not place a
    new order still consume a cap slot exactly once. The baseline
    counts setups already in_trade at run start; watching setups
    that become in-trade during the run must increment it."""

    def test_trigger_idempotency_increments_once(self):
        s = ter.line_setup(position_id="pos-7")
        fb = FakeBroker(positions=[matching_position(s, pid="pos-7")])
        ctx = ctx_with(fb, setup=s)
        ctx.in_trade_count["bitunix"] = 9
        status = entry.TriggerEntry().place(
            ctx, s, ter.checker_out("trigger", 47100.0))
        self.assertEqual(status, "in_trade")
        self.assertEqual(ctx.in_trade_count["bitunix"], 10)
        self.assertNotIn("place_market", fb.names())
        # A repeated transition report for the same setup in the
        # same run does not count the slot twice.
        status = entry.TriggerEntry().place(
            ctx, s, ter.checker_out("trigger", 47100.0))
        self.assertEqual(status, "in_trade")
        self.assertEqual(ctx.in_trade_count["bitunix"], 10)

    def test_move_limit_filled_backstop_increments_once(self):
        s = ter.ll_setup(order_id="ll-1", line_limit_price=47000.0)
        fb = FakeBroker(order_details={"ll-1": {"status": "FILLED"}})
        ctx = ctx_with(fb, setup=s)
        ctx.in_trade_count["bitunix"] = 9
        res = placement.move_limit(ctx, s, 47250.0)
        self.assertEqual((res.placed, res.status), (False, "in_trade"))
        self.assertEqual(ctx.in_trade_count["bitunix"], 10)
        res = placement.move_limit(ctx, s, 47250.0)
        self.assertEqual(res.status, "in_trade")
        self.assertEqual(ctx.in_trade_count["bitunix"], 10)
        self.assertNotIn("cancel_order", fb.names())
        self.assertNotIn("place_limit", fb.names())

    def test_move_limit_fully_filled_partial_increments_once(self):
        s = ter.ll_setup(id="xrp-long-ll", symbol="XRPUSDT", size=64,
                         size_unit="XRP", target=0.9, order_id="xrp-1",
                         line_limit_price=0.78)
        fb = FakeBroker(order_details={
            "xrp-1": {"status": "PART_FILLED", "qty": "64",
                      "tradeQty": "64"}})
        ctx = ctx_with(fb, setup=s)
        res = placement.move_limit(ctx, s, 0.79)
        self.assertEqual((res.placed, res.status), (False, "in_trade"))
        self.assertEqual(ctx.in_trade_count["bitunix"], 1)

    def test_transition_to_cap_refuses_next_entry(self):
        # At 9/10, the idempotency transition takes the last slot;
        # the next entry in the same run is refused at cap.
        s = ter.line_setup(position_id="pos-7")
        fb = FakeBroker(positions=[matching_position(s, pid="pos-7")])
        ctx = ctx_with(fb, setup=s)
        ctx.in_trade_count["bitunix"] = 9
        self.assertEqual(entry.TriggerEntry().place(
            ctx, s, ter.checker_out("trigger", 47100.0)), "in_trade")
        self.assertEqual(ctx.in_trade_count["bitunix"], 10)

        nxt = ter.limit_setup(id="eth-long-limit", symbol="ETHUSDT",
                              limit_price=3000.0, target=4000.0, size=1.0)
        # Register the second setup file for the lockout guard.
        path = os.path.join(ctx._tmpdir.name, nxt["id"] + ".json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(nxt, f)
        ctx.setup_paths[nxt["id"]] = path
        res = placement.place(ctx, nxt,
                              ter.checker_out("no_trigger", 3100.0),
                              price=3000.0)
        self.assertEqual((res.placed, res.status), (False, "watching"))
        self.assertEqual(ctx.skipped[-1]["reason"], "At cap (10/10)")
        self.assertNotIn("place_limit", fb.names())

    def test_baseline_in_trade_not_double_counted(self):
        # A setup already in_trade at run start is in the baseline
        # count; an idempotency transition report for it must not
        # increment again.
        s = ter.line_setup(status="in_trade", position_id="pos-7")
        fb = FakeBroker(positions=[matching_position(s, pid="pos-7")])
        ctx = ctx_with(fb, setup=s)
        ctx.in_trade_count["bitunix"] = 1  # the run-start baseline
        status = entry.TriggerEntry().place(
            ctx, s, ter.checker_out("trigger", 47100.0))
        self.assertEqual(status, "in_trade")
        self.assertEqual(ctx.in_trade_count["bitunix"], 1)


class FailureTests(unittest.TestCase):
    def test_market_failure_counts_and_retries(self):
        s = ter.line_setup()
        ctx = ctx_with(FakeBroker(place_error="boom"), setup=s)
        res = placement.place(ctx, s, ter.checker_out("trigger", 47100.0))
        self.assertEqual((res.placed, res.status), (False, "trigger_retry"))
        self.assertEqual(s["entry_attempts"], 1)
        self.assertEqual(s["last_entry_error"], "boom")
        self.assertEqual(ctx.error_items[0]["current"], 47100.0)
        self.assertIn("Entry failed (attempt 1 of 3): boom, retrying next run",
                      ctx.error_items[0]["reason"])
        self.assertNotIn("order_id", s)

    def test_limit_failure_stays_watching_no_current(self):
        s = ter.limit_setup()
        ctx = ctx_with(FakeBroker(place_error="nope"), setup=s)
        res = placement.place(ctx, s, ter.checker_out("no_trigger", 47500.0),
                              price=47000.0)
        self.assertEqual(res.status, "watching")
        self.assertIsNone(ctx.error_items[0]["current"])
        self.assertTrue(ctx.error_items[0]["reason"].startswith(
            "Limit placement failed (attempt 1 of 3)"))

    def test_third_failure_trigger_failed(self):
        # Batch D: exhaustion archives only on a definitive venue
        # rejection (error code present, no order created); an
        # ambiguous failure keeps the placement intent and never
        # archives (covered in test_batch_d.py).
        s = ter.ll_setup(entry_attempts=2)
        ctx = ctx_with(FakeBroker(
            place_error='bitunix error: {"code": 20003, '
                        '"msg": "still no"}'), setup=s)
        res = placement.place(
            ctx, s, ter.checker_out("no_trigger", 47500.0,
                                    line_limit_price=47000.0), price=47000.0)
        self.assertEqual(res.status, "trigger_failed")
        self.assertEqual(s["entry_attempts"], 3)
        self.assertNotIn("placement_intent", s)
        self.assertIn("still no", ctx.skipped[0]["reason"])
        self.assertEqual(ctx.error_items, [])
        self.assertIn("btc-long-ll line-limit placement failed (attempt 3 of 3)",
                      ctx.main_notes)


class DryRunTests(unittest.TestCase):
    def test_dry_run_real_broker_places_nothing(self):
        s = ter.ll_setup()
        signer = RecordingSigner()
        ctx = ctx_with(bitunix_broker(signer), dry_run=True, setup=s)
        res = placement.place(
            ctx, s, ter.checker_out("no_trigger", 47500.0,
                                    line_limit_price=47000.0), price=47000.0)
        self.assertTrue(res.placed)
        self.assertEqual(signer.posts("place_order"), [])
        self.assertTrue(any("place" in a["action"] for a in ctx.dry_run_actions))

    def test_dry_run_market_fill_unverified_without_reading(self):
        s = ter.line_setup()
        fb = FakeBroker(positions=[matching_position(s)])
        ctx = ctx_with(fb, dry_run=True, setup=s)
        res = placement.place(ctx, s, ter.checker_out("trigger", 47100.0))
        self.assertEqual(res.status, "in_trade")
        self.assertEqual(s["entry_price"], 47100.0)
        self.assertTrue(s["entry_price_unverified"])
        self.assertNotIn("find_position_for_entry", fb.names())


class MoveLimitTests(unittest.TestCase):
    def test_move_cancels_then_replaces(self):
        s = ter.ll_setup(order_id="ll-1", line_limit_price=47000.0)
        fb = FakeBroker(place_result="ll-2")
        ctx = ctx_with(fb, setup=s)
        res = placement.move_limit(ctx, s, 47250.0)
        self.assertEqual((res.placed, res.status), (True, "watching"))
        names = fb.names()
        self.assertLess(names.index("ensure_account"),
                        names.index("cancel_order"))
        self.assertLess(names.index("cancel_order"), names.index("place_limit"))
        self.assertEqual((s["order_id"], s["line_limit_price"]),
                         ("ll-2", 47250.0))
        self.assertIn("btc-long-ll line-limit moved to 47250.0", ctx.main_notes)

    def test_failed_replace_clears_order_for_retry(self):
        s = ter.ll_setup(order_id="ll-1", line_limit_price=47000.0)
        ctx = ctx_with(FakeBroker(place_error="rejected"), setup=s)
        res = placement.move_limit(ctx, s, 47250.0)
        self.assertEqual((res.placed, res.status), (False, "watching"))
        self.assertNotIn("order_id", s)
        self.assertNotIn("line_limit_price", s)
        self.assertEqual(s["entry_attempts"], 1)
        self.assertTrue(ctx.error_items[0]["reason"].startswith(
            "Line-limit re-place failed (attempt 1 of 3)"))


class MoveLimitReplacementTests(unittest.TestCase):
    """Line-limit replacement (Dec 10, polymorphic replacement): the
    bar-roll move's own guard set, not run_entry_guards'. The TP
    guard measures the NEW limit price; a resting order is expected,
    not a duplicate; there is no cap check; a filled old order means
    in_trade."""

    def test_resting_order_does_not_block_move(self):
        # Case 1: the idempotency false-refusal. A resting order
        # (NEW_) is expected on a move, not a duplicate: the XRP
        # short's limit resting at 0.7832 moves to the new line
        # value 0.7810.
        s = ter.ll_setup(id="xrp-short-ll", direction="short",
                         symbol="XRPUSDT", size=64, size_unit="XRP",
                         target=0.767, order_id="xrp-1",
                         line_limit_price=0.7832)
        fb = FakeBroker(place_result="xrp-2")
        ctx = ctx_with(fb, setup=s)
        res = placement.move_limit(ctx, s, 0.7810)
        self.assertEqual((res.placed, res.status), (True, "watching"))
        self.assertEqual((s["order_id"], s["line_limit_price"]),
                         ("xrp-2", 0.7810))
        names = fb.names()
        self.assertLess(names.index("cancel_order"),
                        names.index("place_limit"))
        self.assertIn("xrp-short-ll line-limit moved to 0.781",
                      ctx.main_notes)

    def test_new_price_past_target_closes_and_cancels(self):
        # Case 2: the new line value (0.7660) is past the TP (0.767)
        # for a short: the setup closes past-target and the old
        # order is cancelled, none left resting.
        s = ter.ll_setup(id="xrp-short-ll", direction="short",
                         symbol="XRPUSDT", size=64, size_unit="XRP",
                         target=0.767, order_id="xrp-1",
                         line_limit_price=0.7832)
        fb = FakeBroker(place_result="xrp-2")
        ctx = ctx_with(fb, setup=s)
        res = placement.move_limit(ctx, s, 0.7660)
        self.assertEqual((res.placed, res.status),
                         (False, "closed_past_target"))
        self.assertIn("cancel_order", fb.names())
        self.assertEqual(fb.order_details["xrp-1"]["status"], "CANCELED")
        self.assertNotIn("place_limit", fb.names())
        self.assertEqual(ctx.skipped[0]["reason"], "TP exceeded")
        self.assertEqual(ctx.skipped[0]["current"], 0.7660)
        self.assertIn("xrp-short-ll past target; closed", ctx.main_notes)

    def test_current_price_past_target_does_not_block_move(self):
        # Case 3: the placement-guard price mismatch. Current price
        # 0.7650 is past the TP (0.767), but the new line value
        # 0.7810 is still valid for a short: the move proceeds.
        # Driven through the Entry so the current price is actually
        # present (move_limit itself never reads it).
        s = ter.ll_setup(id="xrp-short-ll", direction="short",
                         symbol="XRPUSDT", size=64, size_unit="XRP",
                         target=0.767, order_id="xrp-1",
                         line_limit_price=0.7832)
        fb = FakeBroker(place_result="xrp-2")
        ctx = ctx_with(fb, setup=s)
        out = ter.checker_out("no_trigger", 0.7650,
                              line_limit_price=0.7810)
        status = entry.LineLimitEntry().watch(ctx, s, out)
        self.assertEqual(status, "watching")
        self.assertEqual((s["order_id"], s["line_limit_price"]),
                         ("xrp-2", 0.7810))
        self.assertEqual(ctx.skipped, [])
        self.assertIn("place_limit", fb.names())

    def test_move_proceeds_at_cap(self):
        # Case 4: no cap check on a move. The venue is at 10/10,
        # but the move opens no new position, so it proceeds.
        s = ter.ll_setup(order_id="ll-1", line_limit_price=47000.0)
        fb = FakeBroker(place_result="ll-2")
        ctx = ctx_with(fb, setup=s)
        ctx.in_trade_count["bitunix"] = placement.MAX_POSITIONS_PER_VENUE
        res = placement.move_limit(ctx, s, 47250.0)
        self.assertEqual((res.placed, res.status), (True, "watching"))
        self.assertEqual(s["order_id"], "ll-2")
        self.assertEqual(ctx.skipped, [])

    def test_filled_old_order_is_in_trade_no_move(self):
        # Case 5: the old order already filled: no move, the setup
        # is in_trade (the fill itself is recorded by detect_fill,
        # which runs before the move).
        s = ter.ll_setup(order_id="ll-1", line_limit_price=47000.0)
        fb = FakeBroker(order_details={"ll-1": {"status": "FILLED"}})
        ctx = ctx_with(fb, setup=s)
        res = placement.move_limit(ctx, s, 47250.0)
        self.assertEqual((res.placed, res.status), (False, "in_trade"))
        self.assertEqual(s["order_id"], "ll-1")
        self.assertNotIn("cancel_order", fb.names())
        self.assertNotIn("place_limit", fb.names())


    def test_move_never_refused_against_itself(self):
        # The same-direction lockout never refuses a setup against
        # itself: the live XRP long's line-limit move keeps working
        # with its own file on disk and its own same-run claim
        # recorded. (move_limit runs no lockout check at all; this
        # pins that the widened lockout did not change that.)
        s = ter.ll_setup(id="xrp-long-ll", direction="long",
                         symbol="XRPUSDT", size=32, size_unit="XRP",
                         target=0.7940, order_id="xrp-1",
                         line_limit_price=0.7721)
        fb = FakeBroker(place_result="xrp-2")
        ctx = ctx_with(fb, setup=s)
        ctx.placed_claims = {
            ("bitunix", "XRPUSDT", "long", 32, "xrp-long-ll")}
        res = placement.move_limit(ctx, s, 0.7726)
        self.assertEqual((res.placed, res.status), (True, "watching"))
        self.assertEqual((s["order_id"], s["line_limit_price"]),
                         ("xrp-2", 0.7726))
        self.assertEqual(ctx.skipped, [])


class PartialFillMoveTests(unittest.TestCase):
    """Partial fill + line-limit move (Item 3): a move must never
    increase total exposure beyond the setup size. The re-place is
    sized to the unfilled remainder (filled quantity from the
    exchange order detail); when the filled quantity cannot be
    determined, the move is refused (NEEDS AGENT). The partial fill
    is recorded on the setup (filled_qty) so the position is tracked,
    not invisible."""

    def test_partial_fill_moves_remainder_only(self):
        # The XRP case: 64 XRP setup, 32 filled, the line moved to
        # 0.7810. The re-place is 32, not 64 (total exposure stays
        # 64: 32 held + 32 resting).
        s = ter.ll_setup(id="xrp-short-ll", direction="short",
                         symbol="XRPUSDT", size=64, size_unit="XRP",
                         target=0.767, order_id="xrp-1",
                         line_limit_price=0.7832)
        fb = FakeBroker(place_result="xrp-2", order_details={
            "xrp-1": {"status": "PART_FILLED", "qty": "64",
                      "tradeQty": "32"}})
        ctx = ctx_with(fb, setup=s)
        res = placement.move_limit(ctx, s, 0.7810)
        self.assertEqual((res.placed, res.status), (True, "watching"))
        self.assertEqual((s["order_id"], s["line_limit_price"]),
                         ("xrp-2", 0.7810))
        self.assertEqual(s["filled_qty"], 32.0)
        self.assertIn(("place_limit", "xrp-short-ll", 0.7810, 32.0),
                      fb.calls)
        names = fb.names()
        self.assertLess(names.index("cancel_order"),
                        names.index("place_limit"))

    def test_partial_fill_undeterminable_refuses(self):
        # PART_FILLED with no tradeQty: the filled quantity cannot
        # be determined, so the move is refused (fail closed, never
        # guess) and nothing is cancelled or placed.
        s = ter.ll_setup(id="xrp-short-ll", direction="short",
                         symbol="XRPUSDT", size=64, size_unit="XRP",
                         target=0.767, order_id="xrp-1",
                         line_limit_price=0.7832)
        fb = FakeBroker(place_result="xrp-2", order_details={
            "xrp-1": {"status": "PART_FILLED", "qty": "64"}})
        ctx = ctx_with(fb, setup=s)
        with self.assertRaises(store.SetupError) as cm:
            placement.move_limit(ctx, s, 0.7810)
        self.assertIn("cannot determine filled quantity", str(cm.exception))
        self.assertEqual(s["order_id"], "xrp-1")
        self.assertNotIn("cancel_order", fb.names())
        self.assertNotIn("place_limit", fb.names())

    def test_partial_fill_fully_filled_is_in_trade(self):
        # PART_FILLED with the full size filled: the remainder is 0,
        # so the setup is in_trade and nothing is placed.
        s = ter.ll_setup(id="xrp-short-ll", direction="short",
                         symbol="XRPUSDT", size=64, size_unit="XRP",
                         target=0.767, order_id="xrp-1",
                         line_limit_price=0.7832)
        fb = FakeBroker(place_result="xrp-2", order_details={
            "xrp-1": {"status": "PART_FILLED", "qty": "64",
                      "tradeQty": "64"}})
        ctx = ctx_with(fb, setup=s)
        res = placement.move_limit(ctx, s, 0.7810)
        self.assertEqual((res.placed, res.status), (False, "in_trade"))
        self.assertNotIn("place_limit", fb.names())

    def test_check_order_fill_records_partial(self):
        # A PART_FILLED order is still watching, but the fill is
        # recorded on the setup (filled_qty) so it is tracked.
        s = ter.limit_setup(order_id="o-1")
        fb = FakeBroker(order_details={
            "o-1": {"status": "PART_FILLED", "qty": "0.02",
                    "tradeQty": "0.01"}})
        ctx = ctx_with(fb, setup=s)
        self.assertEqual(placement.check_order_fill(
            ctx, s, "o-1", "limit", lambda: {}), "watching")
        self.assertEqual(s["filled_qty"], 0.01)

    def test_partial_fill_past_target_flags_not_closes(self):
        # The new line value is past the target AND a partial
        # position exists: closing past-target would archive the
        # setup and orphan the partial, so the move raises instead
        # (NEEDS AGENT) and the old order is left resting.
        s = ter.ll_setup(id="xrp-short-ll", direction="short",
                         symbol="XRPUSDT", size=64, size_unit="XRP",
                         target=0.767, order_id="xrp-1",
                         line_limit_price=0.7832)
        fb = FakeBroker(place_result="xrp-2", order_details={
            "xrp-1": {"status": "PART_FILLED", "qty": "64",
                      "tradeQty": "32"}})
        ctx = ctx_with(fb, setup=s)
        with self.assertRaises(store.SetupError) as cm:
            placement.move_limit(ctx, s, 0.7660)
        self.assertIn("partial position exists", str(cm.exception))
        self.assertEqual(s["order_id"], "xrp-1")
        self.assertNotIn("cancel_order", fb.names())
        self.assertNotIn("place_limit", fb.names())

    def test_partial_fill_moves_through_entry(self):
        # End to end through the Entry: the checker moves the line,
        # the order is partially filled, the move re-places the
        # remainder only.
        s = ter.ll_setup(id="xrp-short-ll", direction="short",
                         symbol="XRPUSDT", size=64, size_unit="XRP",
                         target=0.767, order_id="xrp-1",
                         line_limit_price=0.7832)
        fb = FakeBroker(place_result="xrp-2", order_details={
            "xrp-1": {"status": "PART_FILLED", "qty": "64",
                      "tradeQty": "32"}})
        ctx = ctx_with(fb, setup=s)
        out = ter.checker_out("no_trigger", 0.7800,
                              line_limit_price=0.7810)
        status = entry.LineLimitEntry().watch(ctx, s, out)
        self.assertEqual(status, "watching")
        self.assertEqual((s["order_id"], s["line_limit_price"]),
                         ("xrp-2", 0.7810))
        self.assertEqual(s["filled_qty"], 32.0)
        self.assertIn(("place_limit", "xrp-short-ll", 0.7810, 32.0),
                      fb.calls)


class ReplaceLimitTests(unittest.TestCase):
    """Plain-limit replacement (Dec 10, polymorphic replacement):
    the retry / re-place path for a fixed `limit_price`. The TP guard
    measures the fixed price; idempotency is adapted (refuse only
    when a live order is actually still resting); the cap applies."""

    def test_no_live_order_proceeds_with_fixed_price_guard(self):
        # Case 6: no live order, the re-place proceeds. The TP guard
        # measures the FIXED limit price (47000, valid), not the
        # current price (50100, past the target for a long): the
        # current price being past the target does not block a limit
        # whose fill price is still valid.
        s = ter.limit_setup()
        fb = FakeBroker(place_result="o-2")
        ctx = ctx_with(fb, setup=s)
        res = placement.replace_limit(
            ctx, s, ter.checker_out("no_trigger", 50100.0))
        self.assertEqual((res.placed, res.status), (True, "watching"))
        self.assertEqual(s["order_id"], "o-2")
        self.assertIn("btc-long-limit limit order placed @ 47000.0",
                      ctx.main_notes)
        # And the cap still applies to a re-place: at 10/10 it is
        # refused, placing nothing.
        s2 = ter.limit_setup()
        ctx2 = ctx_with(FakeBroker(), setup=s2)
        ctx2.in_trade_count["bitunix"] = placement.MAX_POSITIONS_PER_VENUE
        res2 = placement.replace_limit(
            ctx2, s2, ter.checker_out("no_trigger", 47500.0))
        self.assertEqual((res2.placed, res2.status), (False, "watching"))
        self.assertEqual(ctx2.skipped[0]["reason"], "At cap (10/10)")
        self.assertNotIn("order_id", s2)

    def test_live_order_still_resting_refused(self):
        # Case 7: adapted idempotency. A live order is still
        # resting, so the re-place is refused and the setup stays
        # watching with the order untouched.
        s = ter.limit_setup(order_id="o-9")
        fb = FakeBroker(order_details={"o-9": {"status": "NEW_"}})
        ctx = ctx_with(fb, setup=s)
        res = placement.replace_limit(
            ctx, s, ter.checker_out("no_trigger", 47500.0))
        self.assertEqual((res.placed, res.status), (False, "watching"))
        self.assertEqual(s["order_id"], "o-9")
        self.assertNotIn("place_limit", fb.names())
        self.assertNotIn("ensure_account", fb.names())

    def test_fixed_price_past_target_closes(self):
        # Case 8: the FIXED limit price (51000) is past the target
        # (50000) for a long: refused, the setup closes past-target.
        # The current price (48000) is NOT past the target, proving
        # the guard measures the fixed price.
        s = ter.limit_setup(limit_price=51000.0)
        ctx = ctx_with(FakeBroker(), setup=s)
        res = placement.replace_limit(
            ctx, s, ter.checker_out("no_trigger", 48000.0))
        self.assertEqual((res.placed, res.status),
                         (False, "closed_past_target"))
        self.assertEqual(ctx.skipped[0]["reason"], "TP exceeded")
        self.assertEqual(ctx.skipped[0]["current"], 51000.0)
        self.assertNotIn("order_id", s)


    def test_re_place_never_refused_against_itself(self):
        # The same-direction lockout never refuses a setup against
        # itself: re-placing its own plain limit proceeds with its
        # own file on disk and its own same-run claim recorded.
        s = ter.limit_setup()
        fb = FakeBroker(place_result="o-2")
        ctx = ctx_with(fb, setup=s)
        ctx.placed_claims = {
            ("bitunix", "BTCUSDT", "long", 0.02, "btc-long-limit")}
        res = placement.replace_limit(
            ctx, s, ter.checker_out("no_trigger", 47500.0))
        self.assertEqual((res.placed, res.status), (True, "watching"))
        self.assertEqual(s["order_id"], "o-2")
        self.assertEqual(ctx.skipped, [])


class FillTests(unittest.TestCase):
    def test_bitunix_fill_lazy_checker(self):
        s = ter.limit_setup(order_id="o-1")
        calls = []

        def lazy():
            calls.append(1)
            return ter.checker_out("no_trigger", 47020.0)
        fb = FakeBroker(order_details={"o-1": {"status": "NEW_"}},
                        positions=[matching_position(s)])
        ctx = ctx_with(fb, setup=s)
        self.assertEqual(placement.check_order_fill(ctx, s, "o-1", "limit",
                                                    lazy), "watching")
        self.assertEqual(calls, [])
        fb.order_details["o-1"] = {"status": "FILLED"}
        self.assertEqual(placement.check_order_fill(ctx, s, "o-1", "limit",
                                                    lazy), "in_trade")
        self.assertEqual(calls, [1])
        self.assertEqual(s["entry_price"], 47010.0)
        self.assertEqual(ctx.in_trade_count["bitunix"], 1)
        self.assertIn("btc-long-limit limit filled @ 47010.0", ctx.main_notes)

    def test_cancelled_on_exchange_trigger_failed(self):
        s = ter.limit_setup(order_id="o-1")
        fb = FakeBroker(order_details={"o-1": {"status": "CANCELED"}})
        ctx = ctx_with(fb, setup=s)
        self.assertEqual(placement.check_order_fill(
            ctx, s, "o-1", "limit", lambda: {}), "trigger_failed")
        self.assertEqual(ctx.skipped[0]["reason"],
                         "Limit order cancelled on the exchange; no auto-retry")

    def test_ibkr_filled_and_rejected(self):
        s = ter.limit_setup(venue="ibkr", symbol="MES", order_id="i-1")
        fb = FakeBroker("ibkr", order_details={
            "i-1": {"status": "Filled", "average_price": "7180.25"},
            "i-2": {"status": "Rejected"}})
        ctx = ctx_with(fb, setup=s)
        out = ter.checker_out("no_trigger", 7181.0)
        self.assertEqual(placement.check_order_fill(ctx, s, "i-1", "limit",
                                                    out), "in_trade")
        self.assertEqual(s["entry_price"], 7180.25)
        s2 = ter.limit_setup(venue="ibkr", symbol="MES", order_id="i-2")
        self.assertEqual(placement.check_order_fill(ctx, s2, "i-2", "limit",
                                                    out), "trigger_failed")
        self.assertIn("Limit order rejected on the exchange; no auto-retry",
                      [x["reason"] for x in ctx.skipped])

    def test_result_as_dict(self):
        r = placement.PlacementResult(True, "watching", "o", None, 1.5, 2.0)
        self.assertEqual(r.as_dict(), {
            "placed": True, "status": "watching", "order_id": "o",
            "tp_order_id": None, "stop_order_id": None,
            "price": 1.5, "current": 2.0})


class NonPositiveLimitPriceTests(unittest.TestCase):
    """Audit item 8: a non-positive limit price is refused with
    SetupError (NEEDS AGENT) and no order is placed, on every limit
    path: first placement, the line-limit move (the resting order is
    left untouched, never cancelled), and the plain-limit re-place."""

    def test_place_refuses_zero_and_negative(self):
        for bad in (0.0, -0.0001):
            s = ter.ll_setup()
            fb = FakeBroker(place_result="ll-1")
            ctx = ctx_with(fb, setup=s)
            with self.assertRaises(store.SetupError) as cm:
                placement.place(
                    ctx, s, ter.checker_out("no_trigger", 47500.0,
                                            line_limit_price=bad),
                    price=bad)
            self.assertIn("non-positive", str(cm.exception))
            self.assertNotIn("place_limit", fb.names())
            self.assertNotIn("order_id", s)
            self.assertNotIn("line_limit_price", s)

    def test_move_refuses_and_leaves_resting_order(self):
        s = ter.ll_setup(order_id="ll-1", line_limit_price=0.0002)
        fb = FakeBroker(place_result="ll-2")
        ctx = ctx_with(fb, setup=s)
        with self.assertRaises(store.SetupError) as cm:
            placement.move_limit(ctx, s, 0.0)
        self.assertIn("non-positive", str(cm.exception))
        # The resting order is untouched: no cancel, no re-place, the
        # recorded order id and price are unchanged.
        self.assertEqual(fb.names(), [])
        self.assertEqual((s["order_id"], s["line_limit_price"]),
                         ("ll-1", 0.0002))

    def test_replace_refuses_stored_non_positive(self):
        s = ter.limit_setup(limit_price=0.0)
        fb = FakeBroker(place_result="o-2")
        ctx = ctx_with(fb, setup=s)
        with self.assertRaises(store.SetupError) as cm:
            placement.replace_limit(
                ctx, s, ter.checker_out("no_trigger", 47500.0))
        self.assertIn("non-positive", str(cm.exception))
        self.assertNotIn("place_limit", fb.names())
        self.assertNotIn("order_id", s)


class BadSetupFileTest(unittest.TestCase):
    """Item 1: a setup file with valid JSON of the wrong shape must
    be flagged and skipped, never crash the whole run. load_setup
    raises SetupError when the parsed JSON is not a dict, and the
    run loop's except lists catch SetupError at every load site."""

    def test_load_setup_rejects_non_dict(self):
        with tempfile.TemporaryDirectory() as tmp:
            for name, text in (("list.json", "[1, 2]"),
                               ("string.json", '"hello"'),
                               ("null.json", "null"),
                               ("number.json", "42")):
                path = os.path.join(tmp, name)
                with open(path, "w", encoding="utf-8") as f:
                    f.write(text)
                with self.assertRaises(store.SetupError):
                    store.load_setup(path)
            good = os.path.join(tmp, "good.json")
            with open(good, "w", encoding="utf-8") as f:
                json.dump({"id": "x", "status": "watching",
                       "venue": "bitunix", "symbol": "BTCUSDT",
                       "direction": "long", "timeframe": "30m",
                       "category": "reps", "size": 0.01,
                       "created": "2026-12-09T10:00:00-08:00"}, f)
            self.assertEqual(store.load_setup(good)["id"], "x")

    def test_bad_file_flagged_and_skipped_run_completes(self):
        # A [1,2] file next to a good watching line trigger: the run
        # completes, the bad file is flagged (NEEDS AGENT) and
        # skipped, and the good setup processes normally.
        with tempfile.TemporaryDirectory() as tmp:
            setup_dir = os.path.join(tmp, "setups")
            out_dir = os.path.join(tmp, "out")
            bitunix_dir = os.path.join(setup_dir, "bitunix", "setups")
            ibkr_dir = os.path.join(setup_dir, "ibkr", "setups")
            os.makedirs(bitunix_dir)
            os.makedirs(ibkr_dir)
            with open(os.path.join(bitunix_dir, "bad-shape.json"),
                      "w", encoding="utf-8") as f:
                json.dump([1, 2], f)
            good = ter.line_setup()
            with open(os.path.join(bitunix_dir, good["id"] + ".json"),
                      "w", encoding="utf-8") as f:
                json.dump(good, f)
            mock = {good["id"]: ter.checker_out("no_trigger", 48000.0),
                    good["id"] + ":anchor-check": {"status": "anchor_ok"}}
            old_brokers = monitor._BROKER_MOCK
            try:
                monitor._BROKER_MOCK = {"bitunix": FakeBroker()}
                handoff = monitor.run(
                    ter.utc(2026, 12, 9, 18, 1), dry_run=True,
                    setup_dir=setup_dir, out_dir=out_dir,
                    ignore_ibkr_file=os.path.join(tmp, "no-such-flag"),
                    bitunix_defaults_file=os.path.join(tmp,
                                                       "no-such-defaults"),
                    checker_mock=mock, venue_mock=dict(ter.VENUE_ACCOUNT))
            finally:
                monitor._BROKER_MOCK = old_brokers
            # The run completed and wrote its handoff.
            # Dry-run handoff is its own file (Batch E item 12).
            self.assertTrue(os.path.exists(
                os.path.join(out_dir, "last-run-dry.json")))
            self.assertFalse(os.path.exists(
                os.path.join(out_dir, "last-run.json")))
            # The bad file is flagged, once, and nothing else is.
            self.assertEqual(len(handoff["errors"]), 1)
            self.assertEqual(handoff["errors"][0]["setup_id"], "bad-shape")
            self.assertIn("not a JSON object",
                          handoff["errors"][0]["detail"])
            # The good setup processed normally: still watching, in
            # the report, no error, file untouched.
            self.assertIn("**WAIT:** BTC long", handoff["report"] or "")
            self.assertEqual(handoff["setups_changed"], [])
            with open(os.path.join(bitunix_dir, good["id"] + ".json"),
                      "r", encoding="utf-8") as f:
                self.assertEqual(json.load(f)["status"], "watching")


class BatchAPartialAccumulationTests(unittest.TestCase):
    """Batch A item 4: repeated partial fills accumulate. Size 10,
    first order fills 4, the remainder order fills 2, the next move
    re-places 4 (never 8): total exposure never exceeds the setup
    size. Both directions."""

    def _accumulate(self, direction, target, prices):
        s = ter.ll_setup(id="xrp-%s-ll" % direction, direction=direction,
                         symbol="XRPUSDT", size=10, size_unit="XRP",
                         target=target, order_id="xrp-1",
                         line_limit_price=prices[0])
        fb = FakeBroker(place_result="xrp-2", order_details={
            "xrp-1": {"status": "PART_FILLED", "qty": "10",
                      "tradeQty": "4"}})
        ctx = ctx_with(fb, setup=s)
        res = placement.move_limit(ctx, s, prices[1])
        self.assertEqual((res.placed, res.status), (True, "watching"))
        self.assertIn(("place_limit", s["id"], prices[1], 6.0), fb.calls)
        self.assertEqual(s["filled_qty"], 4.0)
        self.assertEqual(s["filled_qty_base"], 4.0)
        self.assertEqual(s["order_id"], "xrp-2")
        # The remainder order partially fills 2 more; the next move
        # re-places 10 - (4 + 2) = 4, not 10 - 2 = 8.
        fb.place_result = "xrp-3"
        fb.order_details["xrp-2"] = {"status": "PART_FILLED", "qty": "6",
                                     "tradeQty": "2"}
        res = placement.move_limit(ctx, s, prices[2])
        self.assertEqual((res.placed, res.status), (True, "watching"))
        self.assertIn(("place_limit", s["id"], prices[2], 4.0), fb.calls)
        self.assertNotIn(("place_limit", s["id"], prices[2], 8.0),
                         fb.calls)
        self.assertEqual(s["filled_qty"], 6.0)
        self.assertEqual(s["filled_qty_base"], 6.0)
        self.assertEqual(s["order_id"], "xrp-3")

    def test_partial_fills_accumulate_long(self):
        self._accumulate("long", 0.9, (0.78, 0.79, 0.80))

    def test_partial_fills_accumulate_short(self):
        self._accumulate("short", 0.70, (0.78, 0.77, 0.76))

    def test_remainder_resting_unfilled_moves_at_remainder(self):
        # After a partial fill and a move, the remainder order rests
        # unfilled (NEW_, tradeQty 0). The next move still sizes to
        # the remainder, not the full setup size.
        s = ter.ll_setup(id="xrp-long-ll", symbol="XRPUSDT", size=10,
                         size_unit="XRP", target=0.9, order_id="xrp-2",
                         line_limit_price=0.79, filled_qty=4.0,
                         filled_qty_base=4.0)
        fb = FakeBroker(place_result="xrp-3", order_details={
            "xrp-2": {"status": "NEW_", "qty": "6", "tradeQty": "0"}})
        ctx = ctx_with(fb, setup=s)
        res = placement.move_limit(ctx, s, 0.80)
        self.assertEqual((res.placed, res.status), (True, "watching"))
        self.assertIn(("place_limit", "xrp-long-ll", 0.80, 6.0), fb.calls)
        self.assertEqual(s["filled_qty"], 4.0)


class BatchACancelledPartialTests(unittest.TestCase):
    """Batch A item 5a: a cancelled partially-filled limit never
    archives trigger_failed with a live partial position unmanaged.
    Attributed, it transitions to in_trade; unattributed, it flags
    NEEDS AGENT and stays watching."""

    def test_cancelled_partial_transitions_in_trade(self):
        s = ter.limit_setup(order_id="o-1", size=10)
        fb = FakeBroker(
            positions=[{"positionId": "pos-1", "avgOpenPrice": 47000.0,
                        "qty": "4", "side": "BUY", "leverage": 5,
                        "marginMode": "CROSS"}],
            order_details={"o-1": {"status": "CANCELED", "qty": "10",
                                   "tradeQty": "4"}})
        ctx = ctx_with(fb, setup=s)
        status = placement.check_order_fill(
            ctx, s, "o-1", "limit",
            lambda: ter.checker_out("no_trigger", 48000.0))
        self.assertEqual(status, "in_trade")
        self.assertEqual(s["filled_qty"], 4.0)
        self.assertEqual(s["position_id"], "pos-1")
        self.assertEqual(s["entry_price"], 47000.0)
        self.assertEqual(s["watermarks"]["1d"],
                         "2026-12-09T00:00:00Z")
        self.assertEqual(ctx.in_trade_count["bitunix"], 1)
        self.assertEqual(ctx.skipped, [])

    def test_cancelled_partial_unattributed_flags_not_archives(self):
        s = ter.limit_setup(order_id="o-1", size=10)
        fb = FakeBroker(positions=[], order_details={
            "o-1": {"status": "CANCELED", "qty": "10", "tradeQty": "4"}})
        ctx = ctx_with(fb, setup=s)
        status = placement.check_order_fill(
            ctx, s, "o-1", "limit",
            lambda: ter.checker_out("no_trigger", 48000.0))
        self.assertEqual(status, "watching")
        self.assertEqual(s["filled_qty"], 4.0)
        self.assertEqual(len(ctx.errors), 1)
        self.assertIn("NEEDS AGENT", ctx.errors[0]["detail"])
        self.assertEqual(ctx.skipped, [])

    def test_cancelled_no_fill_still_trigger_failed(self):
        s = ter.limit_setup(order_id="o-1", size=10)
        fb = FakeBroker(order_details={
            "o-1": {"status": "CANCELED", "qty": "10", "tradeQty": "0"}})
        ctx = ctx_with(fb, setup=s)
        status = placement.check_order_fill(
            ctx, s, "o-1", "limit",
            lambda: ter.checker_out("no_trigger", 48000.0))
        self.assertEqual(status, "trigger_failed")
        self.assertNotIn("filled_qty", s)

    def test_ibkr_cancelled_partial_transitions_in_trade(self):
        s = ter.limit_setup(venue="ibkr", symbol="MES", size=2,
                            limit_price=7180.0, target=7400.0,
                            stop=7000.0, order_id="e-1")
        fb = FakeBroker("ibkr", order_details={
            "e-1": {"status": "Cancelled", "filled": "1",
                    "average_price": "7180.5"}})
        ctx = ctx_with(fb, setup=s)
        status = placement.check_order_fill(
            ctx, s, "e-1", "limit",
            lambda: ter.checker_out("no_trigger", 7200.0))
        self.assertEqual(status, "in_trade")
        self.assertEqual(s["filled_qty"], 1.0)
        self.assertEqual(s["entry_price"], 7180.5)


class BatchACancelFailureTests(unittest.TestCase):
    """Batch A item 5b: cancel-failure exhaustion never archives a
    setup while its GTC order still rests or a partial position is
    open; it stays watching, flagged NEEDS AGENT."""

    def _failing_cancel_broker(self, **kw):
        fb = FakeBroker(**kw)

        def cancel_order(ctx, setup, order_id, reason):
            fb.calls.append(("cancel_order", order_id, reason))
            raise RuntimeError("cancel did not take")

        fb.cancel_order = cancel_order
        return fb

    def test_move_cancel_failure_exhaustion_stays_watching(self):
        s = ter.ll_setup(order_id="ll-1", line_limit_price=47000.0,
                         entry_attempts=2)
        fb = self._failing_cancel_broker(order_details={
            "ll-1": {"status": "NEW_", "qty": "0.02", "tradeQty": "0"}})
        ctx = ctx_with(fb, setup=s)
        res = placement.move_limit(ctx, s, 47100.0)
        self.assertEqual((res.placed, res.status), (False, "watching"))
        self.assertEqual(s["entry_attempts"], 3)
        self.assertEqual(s["order_id"], "ll-1")
        self.assertNotIn("place_limit", fb.names())
        self.assertEqual(len(ctx.errors), 1)
        self.assertIn("NEEDS AGENT", ctx.errors[0]["detail"])
        self.assertIn("still live", ctx.errors[0]["detail"])
        self.assertEqual(ctx.skipped, [])

    def test_past_target_cancel_failure_exhaustion_stays_watching(self):
        s = ter.ll_setup(order_id="ll-1", line_limit_price=47000.0,
                         entry_attempts=2)
        fb = self._failing_cancel_broker(order_details={
            "ll-1": {"status": "NEW_", "qty": "0.02", "tradeQty": "0"}})
        ctx = ctx_with(fb, setup=s)
        # New line value past the 50000 target: the close needs the
        # resting order cancelled first, and the cancel keeps failing.
        res = placement.move_limit(ctx, s, 50100.0)
        self.assertEqual((res.placed, res.status), (False, "watching"))
        self.assertEqual(s["order_id"], "ll-1")
        self.assertEqual(len(ctx.errors), 1)
        self.assertIn("NEEDS AGENT", ctx.errors[0]["detail"])
        self.assertEqual(ctx.skipped, [])

    def test_replace_failure_with_partial_exhaustion_stays_watching(self):
        # Cancel succeeds, re-place fails for the third time, and a
        # partial position is open: no archive, NEEDS AGENT, and the
        # accumulated fill survives for the from-scratch retry.
        s = ter.ll_setup(id="xrp-long-ll", symbol="XRPUSDT", size=10,
                         size_unit="XRP", target=0.9, order_id="xrp-1",
                         line_limit_price=0.78, entry_attempts=2)
        fb = FakeBroker(place_error="boom", order_details={
            "xrp-1": {"status": "PART_FILLED", "qty": "10",
                      "tradeQty": "4"}})
        ctx = ctx_with(fb, setup=s)
        res = placement.move_limit(ctx, s, 0.79)
        self.assertEqual((res.placed, res.status), (False, "watching"))
        self.assertNotIn("order_id", s)
        self.assertEqual(s["filled_qty"], 4.0)
        self.assertEqual(s["filled_qty_base"], 4.0)
        self.assertEqual(len(ctx.errors), 1)
        self.assertIn("partial position", ctx.errors[0]["detail"])
        self.assertEqual(ctx.skipped, [])
        # The next run places from scratch at the remainder only,
        # once the venue shows exactly that partial (ADR-0032).
        fb.positions_list = [dict(matching_position(s), qty="4")]
        fb.place_error = None
        fb.place_result = "xrp-2"
        out = ter.checker_out("no_trigger", 0.80, line_limit_price=0.79)
        status = entry.LineLimitEntry().watch(ctx, s, out)
        self.assertEqual(status, "watching")
        self.assertIn(("place_limit", "xrp-long-ll", 0.79, 6.0), fb.calls)
        self.assertEqual(s["order_id"], "xrp-2")


class BatchAExpireFillTests(unittest.TestCase):
    """Batch A item 3: expiry checks fill state first. A limit that
    filled just before max_wait transitions to in_trade instead of
    wedging on cancel verification; a cancelled partial does the
    same for the filled part; a resting partial still flags."""

    def _ctx(self, s, fb, checker_out=None):
        ctx = ctx_with(fb, setup=s, checker_mock={
            s["id"]: checker_out or ter.checker_out(
                "no_trigger", 48000.0, line_limit_price=47000.0)})
        return ctx

    def test_expire_filled_order_transitions_in_trade(self):
        s = ter.ll_setup(order_id="ll-1", line_limit_price=47000.0,
                         created="2026-12-06T10:00:00-08:00")
        fb = FakeBroker(
            positions=[matching_position(s)],
            order_details={"ll-1": {"status": "FILLED", "qty": "0.02",
                                    "tradeQty": "0.02"}})
        ctx = self._ctx(s, fb)
        status = position_mgr.expire(ctx, s)
        self.assertEqual(status, "in_trade")
        self.assertEqual(s["position_id"], "pos-1")
        self.assertEqual(s["entry_price"], 47010.0)
        self.assertEqual(s["watermarks"]["1d"],
                         "2026-12-09T00:00:00Z")
        self.assertNotIn("cancel_order", fb.names())
        self.assertEqual(ctx.skipped, [])
        # The next run manages the position: exit evaluation runs
        # and closes on a hit instead of the setup wedging.
        s["status"] = "in_trade"
        ctx.checker_cache.clear()
        ctx.checker_mock[s["id"]] = {
            "status": "no_trigger", "exit_hit": True,
            "exit_close": 46000.0, "close": 46000.0,
            "watermark": {"exit": {"stored": None,
                                   "newest_open_utc":
                                       "2026-12-09T00:00:00Z"}}}
        fb.close_fill = (46000.0, -20.0)
        self.assertEqual(position_mgr.manage(ctx, s), "closed_exit")
        self.assertIn("cancel_tpsl", fb.names())
        self.assertIn("close_market", fb.names())

    def test_expire_filled_remainder_transitions_in_trade(self):
        # The resting order was a remainder (6 of 10); it filled
        # fully, so tradeQty (6) is below the setup size. Not a
        # partial: in_trade with the accumulated total recorded.
        s = ter.ll_setup(id="xrp-long-ll", symbol="XRPUSDT", size=10,
                         size_unit="XRP", target=0.9, order_id="xrp-2",
                         line_limit_price=0.79, filled_qty=4.0,
                         filled_qty_base=4.0,
                         created="2026-12-06T10:00:00-08:00")
        fb = FakeBroker(
            positions=[{"positionId": "pos-1", "avgOpenPrice": 0.785,
                        "qty": "10", "side": "BUY", "leverage": 5,
                        "marginMode": "CROSS"}],
            order_details={"xrp-2": {"status": "FILLED", "qty": "6",
                                     "tradeQty": "6"}})
        ctx = self._ctx(s, fb, ter.checker_out(
            "no_trigger", 0.80, line_limit_price=0.79))
        status = position_mgr.expire(ctx, s)
        self.assertEqual(status, "in_trade")
        self.assertEqual(s["filled_qty"], 10.0)
        self.assertEqual(s["position_id"], "pos-1")
        self.assertNotIn("cancel_order", fb.names())

    def test_expire_cancelled_partial_transitions_in_trade(self):
        s = ter.limit_setup(order_id="o-1", size=10,
                            created="2026-12-06T10:00:00-08:00")
        fb = FakeBroker(
            positions=[{"positionId": "pos-1", "avgOpenPrice": 47000.0,
                        "qty": "4", "side": "BUY", "leverage": 5,
                        "marginMode": "CROSS"}],
            order_details={"o-1": {"status": "CANCELED", "qty": "10",
                                   "tradeQty": "4"}})
        ctx = self._ctx(s, fb)
        status = position_mgr.expire(ctx, s)
        self.assertEqual(status, "in_trade")
        self.assertEqual(s["filled_qty"], 4.0)
        self.assertEqual(s["position_id"], "pos-1")
        self.assertEqual(ctx.skipped, [])

    def test_expire_resting_partial_accumulates_and_flags(self):
        # Prior partial 4 (base) plus this order's 2: the expiry
        # flag reports the accumulated 6, cancels the remainder,
        # and stays watching.
        s = ter.ll_setup(id="xrp-long-ll", symbol="XRPUSDT", size=10,
                         size_unit="XRP", target=0.9, order_id="xrp-2",
                         line_limit_price=0.79, filled_qty=4.0,
                         filled_qty_base=4.0,
                         created="2026-12-06T10:00:00-08:00")
        fb = FakeBroker(order_details={
            "xrp-2": {"status": "PART_FILLED", "qty": "6",
                      "tradeQty": "2"}})
        ctx = self._ctx(s, fb, ter.checker_out(
            "no_trigger", 0.80, line_limit_price=0.79))
        status = position_mgr.expire(ctx, s)
        self.assertEqual(status, "watching")
        self.assertEqual(s["filled_qty"], 6.0)
        self.assertIn("cancel_order", fb.names())
        self.assertEqual(len(ctx.errors), 1)
        self.assertIn("filled 6.0 of 10", ctx.errors[0]["detail"])


class BracketGuardTests(unittest.TestCase):
    """Dec 16, 2026 abstraction audit: bracket-leg hazards refuse
    in the placement layer before anything is cancelled."""

    def ibkr_limit(self, **kw):
        base = dict(venue="ibkr", symbol="MES", limit_price=7180.0,
                    target=7400.0, stop=7000.0, size=2,
                    order_id="e-1", tp_order_id="tp-1",
                    stop_order_id="sl-1")
        base.update(kw)
        return ter.limit_setup(**base)

    def test_move_limit_bracket_legs_refused_no_cancel(self):
        s = self.ibkr_limit()
        fb = FakeBroker("ibkr", order_details={
            "e-1": {"status": "Submitted", "filled": "0"}})
        ctx = ctx_with(fb, setup=s)
        with self.assertRaises(store.SetupError) as cm:
            placement.move_limit(ctx, s, 7190.0, label="limit",
                                 stored_price_field=None)
        self.assertIn("orphan", str(cm.exception))
        self.assertNotIn("cancel_order", fb.names())
        self.assertNotIn("place_limit", fb.names())
        self.assertEqual(s["order_id"], "e-1")

    def test_move_limit_bracket_partial_refused_no_cancel(self):
        # No declared legs, but a known partial: the remainder
        # re-place would be refused after the cancel.
        s = self.ibkr_limit(target=None, stop="none",
                            tp_order_id=None, stop_order_id=None,
                            filled_qty=1.0)
        s.pop("tp_order_id"); s.pop("stop_order_id")
        fb = FakeBroker("ibkr", order_details={
            "e-1": {"status": "Submitted", "filled": "1"}})
        ctx = ctx_with(fb, setup=s)
        with self.assertRaises(store.SetupError) as cm:
            placement.move_limit(ctx, s, 7190.0, label="limit",
                                 stored_price_field=None)
        self.assertIn("partial", str(cm.exception))
        self.assertNotIn("cancel_order", fb.names())

    def test_expire_bracket_legs_refused_no_cancel(self):
        s = self.ibkr_limit()
        fb = FakeBroker("ibkr", order_details={
            "e-1": {"status": "Submitted", "filled": "0"}})
        ctx = ctx_with(fb, setup=s)
        with self.assertRaises(store.SetupError) as cm:
            position_mgr.expire(ctx, s)
        self.assertIn("orphan", str(cm.exception))
        self.assertNotIn("cancel_order", fb.names())

    def test_expire_bracket_partial_refused_no_cancel(self):
        s = self.ibkr_limit(filled_qty=1.0)
        fb = FakeBroker("ibkr", order_details={
            "e-1": {"status": "PartiallyFilled", "filled": "1",
                    "quantity": "2"}})
        ctx = ctx_with(fb, setup=s)
        with self.assertRaises(store.SetupError) as cm:
            position_mgr.expire(ctx, s)
        self.assertIn("partial", str(cm.exception))
        self.assertNotIn("cancel_order", fb.names())

    def test_partial_close_bracket_refused_before_cancel_tpsl(self):
        s = self.ibkr_limit(status="in_trade")
        fb = FakeBroker("ibkr")
        ctx = ctx_with(fb, setup=s)
        with self.assertRaises(store.SetupError) as cm:
            position_mgr._cancel_then_close(ctx, s, fb, None, 1)
        self.assertIn("partial close", str(cm.exception))
        self.assertNotIn("cancel_tpsl", fb.names())
        self.assertNotIn("close_market", fb.names())

    def test_full_close_bracket_passes_guard(self):
        s = self.ibkr_limit(status="in_trade")
        fb = FakeBroker("ibkr")
        ctx = ctx_with(fb, setup=s)
        oid = position_mgr._cancel_then_close(ctx, s, fb, None, 2)
        self.assertEqual(oid, "fake-close")
        self.assertIn("close_market", fb.names())

    def test_bitunix_partial_close_unaffected(self):
        s = ter.limit_setup(status="in_trade", size=0.02)
        fb = FakeBroker()
        ctx = ctx_with(fb, setup=s)
        oid = position_mgr._cancel_then_close(
            ctx, s, fb, "pos-1", 0.01)
        self.assertEqual(oid, "fake-close")


if __name__ == "__main__":
    unittest.main(verbosity=2)
