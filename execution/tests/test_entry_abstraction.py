#!/usr/bin/env python3
"""Tests for the Dec 10 Entry abstraction (lib/entry.py).

- entry_for resolves each entry type to its strategy.
- TriggerEntry places a MARKET order and refuses a limit (SetupError).
- A trigger_price setup ("price") enters through the Entry (Dec 10
  guard fix must not regress).
- PlainLimitEntry places at the fixed limit_price and never moves.
- LineLimitEntry places at the line value, adjusts only when the
  4-decimal-rounded line value changes, a re-place failure counts
  toward the 3-attempt exhaustion.
- The account-state check runs before every placement (all three
  strategies) and before a line-limit cancel+replace.
- process_setup routes through entry_for(...).watch.
- Dry-run placement returns early (no exchange placement).

All exchange calls go through the harness FakeBroker.

Run from the trading goal dir:
    python3 tests/test_entry_abstraction.py
"""
import os
import sys
import unittest
import unittest.mock as mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _harness import FakeBroker, inject_broker, load_monitor, make_ctx
import test_entry_refactor as ter

monitor = load_monitor()
import setup as store  # noqa: E402  (lib/setup.py, the Store + Setup)
import placement  # noqa: E402  (lib/placement.py)
import checker as checker_runner  # noqa: E402  (lib/checker.py)
import entry  # noqa: E402  (lib/ is on sys.path via monitor)

UTC_NOW = ter.utc(2026, 12, 9, 13, 0)

# Pairing (chart_feed/anchor) is covered by test_entry_refactor; these
# unit tests pin the Entry strategies, so pairing passes here.
_PAIRING = mock.patch.object(placement, "pairing_check", return_value=True)


def setUpModule():
    _PAIRING.start()


def tearDownModule():
    _PAIRING.stop()


def ctx_with(fb, dry_run=False):
    ctx = make_ctx(now=UTC_NOW, dry_run=dry_run)
    inject_broker(ctx, fb)
    return ctx


class EntryForTest(unittest.TestCase):
    def test_resolution(self):
        self.assertIsInstance(entry.entry_for(ter.line_setup()),
                              entry.TriggerEntry)
        price = ter.limit_setup()
        price.pop("limit_price")
        price["trigger_price"] = 47000.0
        self.assertIsInstance(entry.entry_for(price), entry.TriggerEntry)
        self.assertIsInstance(entry.entry_for(ter.limit_setup()),
                              entry.PlainLimitEntry)
        self.assertIsInstance(entry.entry_for(ter.ll_setup()),
                              entry.LineLimitEntry)

    def test_interface(self):
        for cls in (entry.TriggerEntry, entry.PlainLimitEntry,
                    entry.LineLimitEntry):
            for name in ("watch", "place", "adjust", "detect_fill"):
                self.assertTrue(callable(getattr(cls, name)))
            self.assertTrue(issubclass(cls, entry.Entry))


class TriggerEntryTest(unittest.TestCase):
    def test_places_market(self):
        fb = FakeBroker()
        ctx = ctx_with(fb)
        st = entry.TriggerEntry().place(ctx, ter.line_setup(),
                                        ter.checker_out("trigger", 47100.0))
        self.assertEqual(st, "in_trade")
        self.assertIn("place_market", fb.names())
        self.assertNotIn("place_limit", fb.names())

    def test_refuses_limit_types(self):
        for setup in (ter.limit_setup(), ter.ll_setup()):
            fb = FakeBroker()
            ctx = ctx_with(fb)
            with self.assertRaises(store.SetupError):
                entry.TriggerEntry().place(
                    ctx, setup, ter.checker_out("trigger", 47100.0,
                                                line_limit_price=47000.0))
            self.assertNotIn("place_market", fb.names())

    def test_trigger_price_enters(self):
        setup = ter.limit_setup(id="btc-long-price")
        setup.pop("limit_price")
        setup["trigger_price"] = 47000.0
        fb = FakeBroker()
        ctx = ctx_with(fb)
        st = entry.entry_for(setup).watch(
            ctx, setup, ter.checker_out("trigger", 47100.0))
        self.assertEqual(st, "in_trade")
        self.assertIn("place_market", fb.names())

    def test_watch_verdicts(self):
        fb = FakeBroker()
        ctx = ctx_with(fb)
        s = ter.line_setup(status="trigger_retry", entry_attempts=2)
        self.assertEqual(entry.TriggerEntry().watch(
            ctx, s, ter.checker_out("no_trigger", 47100.0)), "watching")
        self.assertEqual(s["entry_attempts"], 0)
        self.assertEqual(entry.TriggerEntry().watch(
            ctx, ter.line_setup(), ter.checker_out("past_target", 51000.0)),
            "closed_past_target")
        self.assertIsNone(entry.TriggerEntry().adjust(ctx, s, {}))


class PlainLimitEntryTest(unittest.TestCase):
    def test_places_at_fixed_price_and_never_moves(self):
        fb = FakeBroker()
        ctx = ctx_with(fb)
        s = ter.limit_setup()
        with mock.patch.object(checker_runner, "run_checker_cached",
                               return_value=ter.checker_out("no_trigger",
                                                            47500.0)):
            st = entry.PlainLimitEntry().watch(ctx, s)
            self.assertEqual(st, "watching")
            self.assertIn(("place_limit", s["id"], 47000.0, None), fb.calls)
            # Order open: detect_fill only, never a cancel/replace.
            fb.calls.clear()
            self.assertEqual(entry.PlainLimitEntry().watch(ctx, s),
                             "watching")
        self.assertNotIn("cancel_order", fb.names())
        self.assertNotIn("place_limit", fb.names())
        self.assertIsNone(entry.PlainLimitEntry().adjust(ctx, s, {}))

    def test_cancelled_on_exchange(self):
        fb = FakeBroker(order_details={"o1": {"status": "CANCELED"}})
        ctx = ctx_with(fb)
        s = ter.limit_setup(order_id="o1")
        self.assertEqual(entry.PlainLimitEntry().detect_fill(ctx, s, None),
                         "trigger_failed")

    def test_checker_error_on_fill_still_records_fill(self):
        # Audit item 13, plain limit: the checker runs lazily only
        # on a fill, and its failure must not lose that fill. The
        # order status comes from the exchange; the fill price from
        # the matched position.
        fb = FakeBroker(
            order_details={"o1": {"status": "FILLED"}},
            positions=[{"positionId": "pos-1", "side": "BUY",
                        "qty": "0.02", "avgOpenPrice": 46950.0,
                        "leverage": 5, "marginMode": "CROSS"}])
        ctx = ctx_with(fb)
        s = ter.limit_setup(order_id="o1")
        with mock.patch.object(
                checker_runner, "run_checker_cached",
                side_effect=store.SetupError("checker failed: stale")):
            st = entry.PlainLimitEntry().watch(ctx, s)
        self.assertEqual(st, "in_trade")
        self.assertEqual(s["entry_price"], 46950.0)
        self.assertEqual(s["position_id"], "pos-1")


class LineLimitEntryTest(unittest.TestCase):
    def test_places_at_line_value(self):
        fb = FakeBroker()
        ctx = ctx_with(fb)
        s = ter.ll_setup()
        st = entry.LineLimitEntry().watch(
            ctx, s, ter.checker_out("no_trigger", 47500.0,
                                    line_limit_price=47000.1234))
        self.assertEqual(st, "watching")
        self.assertIn(("place_limit", s["id"], 47000.1234, None), fb.calls)
        self.assertEqual(s["line_limit_price"], 47000.1234)

    def test_adjust_only_when_rounded_value_changes(self):
        fb = FakeBroker()
        ctx = ctx_with(fb)
        s = ter.ll_setup(order_id="o1", line_limit_price=47000.12341)
        entry.LineLimitEntry().watch(
            ctx, s, ter.checker_out("no_trigger", 47500.0,
                                    line_limit_price=47000.12344))
        self.assertNotIn("cancel_order", fb.names())
        entry.LineLimitEntry().watch(
            ctx, s, ter.checker_out("no_trigger", 47500.0,
                                    line_limit_price=47100.0))
        names = fb.names()
        self.assertIn("cancel_order", names)
        self.assertLess(names.index("ensure_account"),
                        names.index("cancel_order"))
        self.assertEqual(s["line_limit_price"], 47100.0)

    def test_replace_failure_counts_toward_exhaustion(self):
        # Batch D: a definitive venue rejection (error code
        # present) exhausts to trigger_failed; an ambiguous
        # failure keeps the intent and stays watching.
        for attempt in range(1, 4):
            fb = FakeBroker(
                place_error='bitunix error: {"code": 20003, '
                            '"msg": "boom"}')
            ctx = ctx_with(fb)
            s = ter.ll_setup(order_id="o1", line_limit_price=47000.0,
                             entry_attempts=attempt - 1)
            st = entry.LineLimitEntry().adjust(
                ctx, s, ter.checker_out("no_trigger", 47500.0,
                                        line_limit_price=47100.0))
            self.assertEqual(s["entry_attempts"], attempt)
            self.assertNotIn("order_id", s)
            self.assertEqual(st, "trigger_failed" if attempt == 3
                             else "watching")

    def _resting(self, **kw):
        return ter.ll_setup(order_id="o1", line_limit_price=47000.0, **kw)

    def _filled_broker(self):
        return FakeBroker(
            order_details={"o1": {"status": "FILLED"}},
            positions=[{"positionId": "pos-1", "side": "BUY",
                        "qty": "0.02", "avgOpenPrice": 46900.0,
                        "leverage": 5, "marginMode": "CROSS"}])

    def test_checker_error_still_detects_fill(self):
        # Audit item 13(a): checker error + resting order filled ->
        # in_trade on this run; no move attempted.
        fb = self._filled_broker()
        ctx = ctx_with(fb)
        s = self._resting()
        st = entry.LineLimitEntry().watch(
            ctx, s, {"status": "error", "reason": "bars stale"})
        self.assertEqual(st, "in_trade")
        self.assertEqual(s["entry_price"], 46900.0)
        self.assertEqual(s["position_id"], "pos-1")
        self.assertEqual(s["checker_error_streak"], 1)
        self.assertNotIn("cancel_order", fb.names())
        self.assertNotIn("place_limit", fb.names())

    def test_checker_runner_failure_still_detects_fill(self):
        # The production path: run_checker_cached raises SetupError
        # on a checker failure instead of returning an error dict.
        fb = self._filled_broker()
        ctx = ctx_with(fb)
        s = self._resting()
        with mock.patch.object(
                checker_runner, "run_checker_cached",
                side_effect=store.SetupError("checker failed: stale")):
            st = entry.LineLimitEntry().watch(ctx, s)
        self.assertEqual(st, "in_trade")
        self.assertEqual(s["position_id"], "pos-1")

    def test_checker_error_unfilled_watching_no_move_streak(self):
        # Audit item 13(b): checker error + resting order not filled
        # -> still watching, no move, streak incremented, ERROR item.
        fb = FakeBroker()  # order detail defaults to NEW_
        ctx = ctx_with(fb)
        s = self._resting()
        st = entry.LineLimitEntry().watch(
            ctx, s, {"status": "error", "reason": "bars stale"})
        self.assertEqual(st, "watching")
        self.assertEqual(s["checker_error_streak"], 1)
        self.assertEqual(s["order_id"], "o1")
        self.assertNotIn("cancel_order", fb.names())
        self.assertNotIn("place_limit", fb.names())
        self.assertEqual(len(ctx.error_items), 1)
        self.assertIn("attempt 1 of 3", ctx.error_items[0]["reason"])
        self.assertEqual(ctx.errors, [])

    def test_three_checker_errors_escalate_needs_agent(self):
        # Audit item 13(c): the third consecutive checker error
        # escalates to NEEDS AGENT (ctx.errors), not just an ERROR.
        s = self._resting()
        for attempt in (1, 2, 3):
            fb = FakeBroker()
            ctx = ctx_with(fb)
            st = entry.LineLimitEntry().watch(
                ctx, s, {"status": "error", "reason": "bars stale"})
            self.assertEqual(st, "watching")
            self.assertEqual(s["checker_error_streak"], attempt)
            if attempt < 3:
                self.assertEqual(ctx.errors, [])
            else:
                self.assertEqual(len(ctx.errors), 1)
                self.assertIn("NEEDS AGENT", ctx.errors[0]["detail"])
                self.assertIn("attempt 3 of 3", ctx.errors[0]["detail"])

    def test_good_checker_run_resets_streak(self):
        # Audit item 13(d).
        fb = FakeBroker()
        ctx = ctx_with(fb)
        s = self._resting(checker_error_streak=2)
        st = entry.LineLimitEntry().watch(
            ctx, s, ter.checker_out("no_trigger", 47500.0,
                                    line_limit_price=47000.0))
        self.assertEqual(st, "watching")
        self.assertEqual(s["checker_error_streak"], 0)
        self.assertEqual(ctx.error_items, [])
        self.assertEqual(ctx.errors, [])

    def test_checker_error_no_order_blocks_placement(self):
        # Audit item 13(e): no resting order and no line value ->
        # nothing placed; the error counts toward the streak.
        fb = FakeBroker()
        ctx = ctx_with(fb)
        s = ter.ll_setup()
        st = entry.LineLimitEntry().watch(
            ctx, s, {"status": "error", "reason": "bars stale"})
        self.assertEqual(st, "watching")
        self.assertEqual(s["checker_error_streak"], 1)
        self.assertNotIn("order_id", s)
        self.assertNotIn("place_limit", fb.names())
        self.assertEqual(len(ctx.error_items), 1)
        self.assertIn("not placed", ctx.error_items[0]["reason"])


class AccountBeforePlacementTest(unittest.TestCase):
    def _assert_account_first(self, fb, place_name):
        names = fb.names()
        self.assertIn("ensure_account", names)
        self.assertLess(names.index("ensure_account"),
                        names.index(place_name))

    def test_all_strategies(self):
        fb = FakeBroker()
        entry.TriggerEntry().place(ctx_with(fb), ter.line_setup(),
                                   ter.checker_out("trigger", 47100.0))
        self._assert_account_first(fb, "place_market")
        fb = FakeBroker()
        with mock.patch.object(checker_runner, "run_checker_cached",
                               return_value=ter.checker_out("no_trigger",
                                                            47500.0)):
            entry.PlainLimitEntry().place(ctx_with(fb), ter.limit_setup())
        self._assert_account_first(fb, "place_limit")
        fb = FakeBroker()
        entry.LineLimitEntry().place(
            ctx_with(fb), ter.ll_setup(),
            ter.checker_out("no_trigger", 47500.0, line_limit_price=47000.0))
        self._assert_account_first(fb, "place_limit")

    def test_account_failure_keeps_old_order(self):
        fb = FakeBroker(account_error="mode mismatch")
        s = ter.ll_setup(order_id="o1", line_limit_price=47000.0)
        with self.assertRaises(store.SetupError):
            entry.LineLimitEntry().adjust(
                ctx_with(fb), s, ter.checker_out("no_trigger", 47500.0,
                                                 line_limit_price=47100.0))
        self.assertNotIn("cancel_order", fb.names())
        self.assertEqual(s["order_id"], "o1")


class RoutingTest(unittest.TestCase):
    def test_process_setup_routes_through_entry(self):
        seen = []

        class Spy(entry.Entry):
            def watch(self, ctx, setup, checker_out=None):
                seen.append(checker_out)
                return "watching"
        fb = FakeBroker()
        ctx = ctx_with(fb)
        for s in (ter.limit_setup(), ter.ll_setup()):
            seen.clear()
            with mock.patch.object(entry, "entry_for", return_value=Spy()):
                self.assertEqual(monitor.process_setup(ctx, s, "x.json"),
                                 "watching")
            self.assertEqual(seen, [None])  # limits: no checker here
        class TriggerSpy(entry.TriggerEntry):
            def watch(self, ctx, setup, checker_out=None):
                seen.append(checker_out)
                return "watching"
        seen.clear()
        co = ter.checker_out("no_trigger", 47100.0)
        with mock.patch.object(entry, "entry_for",
                               return_value=TriggerSpy()), \
                mock.patch.object(checker_runner, "run_checker_cached",
                                  return_value=co):
            monitor.process_setup(ctx, ter.line_setup(), "x.json")
        self.assertEqual(seen, [co])


class DryRunTest(unittest.TestCase):
    def test_dry_run_placement_returns_early(self):
        fb = FakeBroker(place_result="REAL")
        ctx = ctx_with(fb, dry_run=True)
        s = ter.ll_setup()
        entry.LineLimitEntry().place(
            ctx, s, ter.checker_out("no_trigger", 47500.0,
                                    line_limit_price=47000.0))
        self.assertEqual(s["order_id"], "dry-run-order")


if __name__ == "__main__":
    unittest.main()
