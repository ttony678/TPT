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
import placement  # noqa: E402  (lib/placement.py)
import setup as store  # noqa: E402  (lib/setup.py)

NOW = ter.utc(2026, 12, 9, 13, 0)
_TMP = tempfile.TemporaryDirectory(prefix="placement-test-")


def tearDownModule():
    _TMP.cleanup()


def ctx_with(fb=None, dry_run=False, checker_mock=None, setup=None):
    """A run context with `fb` injected and the anchor check passing
    (the pairing check runs the checker mock's ':anchor-check' entry)."""
    ctx = make_ctx(now=NOW, dry_run=dry_run)
    if fb is not None:
        inject_broker(ctx, fb)
    ctx.checker_mock = dict(checker_mock or {})
    if setup is not None:
        # The checker mock keys on the id read from the setup file.
        path = os.path.join(_TMP.name, "%s.json" % setup["id"])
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
        s = ter.limit_setup(venue="ibkr", symbol="MES", limit_price=7180.0,
                            target=7400.0)
        fb = FakeBroker("ibkr", place_result=("e-1", "tp-1"))
        ctx = ctx_with(fb, setup=s)
        res = placement.place(ctx, s, ter.checker_out("no_trigger", 7200.0),
                              price=7180.0)
        self.assertTrue(res.placed)
        self.assertEqual(res.status, "watching")
        self.assertEqual((s["order_id"], s["tp_order_id"]), ("e-1", "tp-1"))
        self.assertEqual(res.price, 7180.0)
        self.assertIn("btc-long-limit limit order placed @ 7180.0",
                      ctx.main_notes)
        self.assertIn(("place_limit", "btc-long-limit", 7180.0), fb.calls)

    def test_line_limit_records_price_never_tp(self):
        s = ter.ll_setup()
        fb = FakeBroker(place_result=("ll-1", "tp-ignored"))
        ctx = ctx_with(fb, setup=s)
        res = placement.place(
            ctx, s, ter.checker_out("no_trigger", 47500.0,
                                    line_limit_price=47000.0), price=47000.0)
        self.assertEqual(res.status, "watching")
        self.assertEqual(s["order_id"], "ll-1")
        self.assertEqual(s["line_limit_price"], 47000.0)
        self.assertNotIn("tp_order_id", s)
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
        short = ter.limit_setup(direction="short", target=40000,
                                limit_price=48000.0)
        ctx2 = ctx_with(FakeBroker(), setup=short)
        res2 = placement.place(ctx2, short,
                               ter.checker_out("no_trigger", 39999.0),
                               price=48000.0)
        self.assertEqual(res2.status, "closed_past_target")

    def test_no_current_price_raises(self):
        s = ter.limit_setup()
        ctx = ctx_with(FakeBroker(), setup=s)
        with self.assertRaises(store.SetupError):
            placement.place(ctx, s, {"status": "no_trigger"}, price=47000.0)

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
        s = ter.ll_setup(entry_attempts=2)
        ctx = ctx_with(FakeBroker(place_error="still no"), setup=s)
        res = placement.place(
            ctx, s, ter.checker_out("no_trigger", 47500.0,
                                    line_limit_price=47000.0), price=47000.0)
        self.assertEqual(res.status, "trigger_failed")
        self.assertEqual(s["entry_attempts"], 3)
        self.assertEqual(ctx.skipped[0]["reason"], "Entry failed: still no")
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
            "tp_order_id": None, "price": 1.5, "current": 2.0})


if __name__ == "__main__":
    unittest.main(verbosity=2)
