#!/usr/bin/env python3
"""Mutation-survivor tests for lib/placement.py.

Each class pins the observable behaviour a surviving mutant changed:

- cap_counted return-None at the resting-order branch (line 81):
  identity assertions (``is True`` / ``is False``), because None is
  falsy and would slip past assertTrue/assertFalse-style checks on
  the False side and truthiness checks would not name the contract.
- find_duplicate_setup venue-equality flip in the same-run claim
  scan (line 217): same venue claims, a different venue does not,
  with symbol/direction flips pinned alongside.
- _adopted_row_matches return-True on a qty/price mismatch
  (line 480): mismatched rows are refused, directly and through
  reconcile_placement_intent wedging instead of adopting.
- exit-seeding ``(setup.get("exit") or {})`` or->and at the three
  adoption sites (lines 591, 694, 1211): the mutant makes the
  condition always falsy, so it suppresses the "exit watermark
  unseeded" NEEDS AGENT error exactly when an exit exists and no
  seed could be computed. Each site is exercised with an exit and
  no seed bound (error must fire), with no exit (no error), and
  with a seed bound (watermark seeded, no error). Seeding itself
  does not consult the exit; the error gate does.
- check_idempotency ``if oid`` negation on the IBKR branch
  (line 776): a recorded order id is read and can prove the
  duplicate; no order id means no order-detail read at all.
- is_partial_fill return-None for an IBKR filled order (line 863):
  ``is False`` identity, plus the filled<size / filled==size
  quantity predicate on both venues.
- remaining_qty negation at ``filled <= 0`` (line 937): a positive
  partial fill yields the remainder, not None.
- record_fill marginMode branch (line 1048): the position's actual
  margin mode is recorded when present and left untouched when
  absent/None.

All venue contact is faked; nothing leaves the process.

Run: python3 execution/tests/test_mutation_placement.py
"""
import datetime as dt
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _harness import (FakeBroker, inject_broker, load_monitor,  # noqa: E402
                      make_ctx)

monitor = load_monitor()
import placement  # noqa: E402
from setup import SetupError  # noqa: E402

NOW = dt.datetime(2026, 12, 13, 12, 0, tzinfo=dt.timezone.utc)
CID = "ltc-long-30m-20261213-1"
EXIT = {"price": 39.50, "timeframe": "1h"}


def base_setup(**over):
    s = {"id": "ltc-long-30m-20261213", "venue": "bitunix",
         "symbol": "LTCUSDT", "direction": "long",
         "timeframe": "30m", "status": "watching",
         "limit_price": 40.39, "target": 40.79, "stop": 39.99,
         "size": 0.62, "category": "reps",
         "exit": dict(EXIT), "watermarks": {}}
    s.update(over)
    return s


def intent_setup(**over):
    s = base_setup(
        placement_seq=1,
        placement_intent={"kind": "limit", "client_id": CID,
                          "price": 40.39, "qty": 0.62})
    s.update(over)
    return s


def position(**over):
    p = {"positionId": "pos-9", "symbol": "LTCUSDT", "side": "BUY",
         "qty": "0.62", "avgOpenPrice": "40.39",
         "leverage": 5, "marginMode": "CROSS"}
    p.update(over)
    return p


def ctx_with(fb, dry_run=False):
    ctx = make_ctx(now=NOW, dry_run=dry_run)
    if fb is not None:
        inject_broker(ctx, fb)
    ctx.setup_paths = {}
    return ctx


def unseeded_errors(ctx):
    return [e for e in ctx.errors
            if e["what"] == "exit watermark unseeded"]


class CapCountedTests(unittest.TestCase):
    """Line 81: a resting order / recorded position returns True
    itself, never None."""

    def test_resting_order_counts(self):
        for status in ("watching", "trigger_retry"):
            s = base_setup(status=status, order_id="ord-1")
            self.assertIs(placement.cap_counted(s), True, status)

    def test_recorded_position_counts(self):
        s = base_setup(status="watching", position_id="pos-1")
        self.assertIs(placement.cap_counted(s), True)

    def test_unknown_status_with_order_counts(self):
        # Conservative: exposure is determinable even when the
        # status is not a known one.
        s = base_setup(status="bogus", order_id="ord-1")
        self.assertIs(placement.cap_counted(s), True)

    def test_in_trade_counts_without_ids(self):
        s = base_setup(status="in_trade")
        self.assertIs(placement.cap_counted(s), True)

    def test_terminal_never_counts(self):
        for status in ("closed_exit", "closed_tp", "expired",
                       "trigger_failed", "discarded"):
            s = base_setup(status=status, order_id="ord-1",
                           position_id="pos-1", filled_qty=0.62)
            self.assertIs(placement.cap_counted(s), False, status)

    def test_partial_exposure_counts_without_order(self):
        s = base_setup(status="watching", filled_qty=0.30)
        self.assertIs(placement.cap_counted(s), True)

    def test_no_exposure_does_not_count(self):
        for filled in (0, None, "abc"):
            s = base_setup(status="watching", filled_qty=filled)
            self.assertIs(placement.cap_counted(s), False,
                          repr(filled))
        s = base_setup(status="watching")
        self.assertIs(placement.cap_counted(s), False)


class DuplicateClaimTests(unittest.TestCase):
    """Line 217: a same-run claim blocks only on the same venue,
    symbol, and direction (size ignored, never against itself)."""

    def claim_result(self, claim):
        ctx = ctx_with(None, dry_run=True)
        ctx.placed_claims = {claim}
        return placement.find_duplicate_setup(ctx, base_setup())

    def test_same_venue_symbol_direction_claims(self):
        # Size differs (999 vs 0.62): the lockout ignores size.
        claim = ("bitunix", "LTCUSDT", "long", 999, "other-setup")
        self.assertEqual(self.claim_result(claim), "other-setup")

    def test_different_venue_does_not_claim(self):
        claim = ("ibkr", "LTCUSDT", "long", 0.62, "other-setup")
        self.assertIsNone(self.claim_result(claim))

    def test_different_symbol_does_not_claim(self):
        claim = ("bitunix", "BTCUSDT", "long", 0.62, "other-setup")
        self.assertIsNone(self.claim_result(claim))

    def test_different_direction_does_not_claim(self):
        claim = ("bitunix", "LTCUSDT", "short", 0.62, "other-setup")
        self.assertIsNone(self.claim_result(claim))

    def test_own_claim_does_not_claim(self):
        claim = ("bitunix", "LTCUSDT", "long", 0.62,
                 "ltc-long-30m-20261213")
        self.assertIsNone(self.claim_result(claim))

    def test_sibling_file_venue_must_match(self):
        # The sibling-file scan applies the same venue rule: a
        # same-symbol/direction sibling on another venue frees the
        # slot, one on this venue with a resting order claims it.
        with tempfile.TemporaryDirectory(prefix="dup-venue-") as tmp:
            own = base_setup()
            own_path = os.path.join(tmp, own["id"] + ".json")
            with open(own_path, "w", encoding="utf-8") as f:
                json.dump(own, f)
            ctx = ctx_with(None, dry_run=True)
            ctx.setup_paths = {own["id"]: own_path}
            ctx.placed_claims = set()
            sibling = base_setup(id="ltc-long-other", venue="ibkr",
                                 order_id="ord-other")
            sib_path = os.path.join(tmp, "ltc-long-other.json")
            with open(sib_path, "w", encoding="utf-8") as f:
                json.dump(sibling, f)
            self.assertIsNone(
                placement.find_duplicate_setup(ctx, own))
            sibling["venue"] = "bitunix"
            with open(sib_path, "w", encoding="utf-8") as f:
                json.dump(sibling, f)
            self.assertEqual(
                placement.find_duplicate_setup(ctx, own),
                "ltc-long-other")


class AdoptedRowMatchesTests(unittest.TestCase):
    """Line 480: a qty/price mismatch returns False, so reconcile
    wedges instead of adopting another order's fill."""

    def row(self, **over):
        r = {"orderId": "111", "clientId": CID, "symbol": "LTCUSDT",
             "side": "BUY", "price": "40.39", "qty": "0.62",
             "tradeQty": "0.62", "status": "FILLED"}
        r.update(over)
        return r

    def matches(self, row):
        s = intent_setup()
        return placement._adopted_row_matches(
            s, s["placement_intent"], row)

    def test_exact_row_matches(self):
        self.assertIs(self.matches(self.row()), True)

    def test_qty_mismatch_refused(self):
        self.assertIs(self.matches(self.row(qty="1.24")), False)

    def test_price_mismatch_refused(self):
        self.assertIs(self.matches(self.row(price="41.00")), False)

    def test_unparseable_qty_refused(self):
        self.assertIs(self.matches(self.row(qty="abc")), False)

    def test_other_field_mismatches_refused(self):
        for over in ({"clientId": "someone-else"},
                     {"symbol": "BTCUSDT"},
                     {"side": "SELL"}):
            self.assertIs(self.matches(self.row(**over)), False,
                          repr(over))

    def test_reconcile_wedges_on_qty_mismatch(self):
        # Observable behaviour: the mismatched filled order is not
        # adopted, the intent stays for a human, no order id lands.
        fb = FakeBroker(positions=[position()])
        fb.client_orders = {CID: self.row(qty="1.24")}
        s = intent_setup()
        with self.assertRaises(SetupError):
            placement.reconcile_placement_intent(ctx_with(fb), s)
        self.assertIn("placement_intent", s)
        self.assertNotIn("order_id", s)

    def test_reconcile_wedges_on_price_mismatch(self):
        fb = FakeBroker(positions=[position()])
        fb.client_orders = {CID: self.row(price="41.00")}
        s = intent_setup()
        with self.assertRaises(SetupError):
            placement.reconcile_placement_intent(ctx_with(fb), s)
        self.assertIn("placement_intent", s)
        self.assertNotIn("order_id", s)


class ExitWatermarkUnseededTests(unittest.TestCase):
    """Lines 591/694/1211: with an exit and no computable seed,
    each adoption site must raise the unseeded-watermark error;
    without an exit there is nothing to seed and no error; with a
    seed bound the watermark lands on the newest exit bar closed
    by that bound and no error fires."""

    # -- line 591: adopted filled order (_record_adopted_fill) --

    def reconcile_filled_order(self, row_over=None, **setup_over):
        row = {"orderId": "111", "clientId": CID,
               "symbol": "LTCUSDT", "side": "BUY",
               "price": "40.39", "qty": "0.62",
               "tradeQty": "0.62", "status": "FILLED"}
        row.update(row_over or {})
        fb = FakeBroker(positions=[position()])
        fb.client_orders = {CID: row}
        s = intent_setup(**setup_over)
        ctx = ctx_with(fb)
        adopted = placement.reconcile_placement_intent(ctx, s)
        return ctx, s, adopted

    def test_adopted_order_exit_unseeded_errors(self):
        # No ctime/mtime on the row and no order_checked_at: no
        # fill bound exists, so no seed can be computed.
        ctx, s, adopted = self.reconcile_filled_order()
        self.assertTrue(adopted.filled)
        errors = unseeded_errors(ctx)
        self.assertEqual(len(errors), 1)
        self.assertIn("adopted filled order", errors[0]["detail"])
        self.assertNotIn("1h", s["watermarks"])

    def test_adopted_order_no_exit_no_error(self):
        ctx, s, adopted = self.reconcile_filled_order(exit=None)
        self.assertTrue(adopted.filled)
        self.assertEqual(unseeded_errors(ctx), [])

    def test_adopted_order_seeded_from_fill_time_no_error(self):
        # mtime is the fill bound: 01:39 fill on a 1h exit seeds
        # the 00:00 bar (the newest closed by the fill).
        def ms(hour, minute):
            t = dt.datetime(2026, 12, 13, hour, minute,
                            tzinfo=dt.timezone.utc)
            return str(int(t.timestamp() * 1000))
        ctx, s, adopted = self.reconcile_filled_order(
            row_over={"ctime": ms(0, 30), "mtime": ms(1, 39)})
        self.assertTrue(adopted.filled)
        self.assertEqual(s["watermarks"]["1h"],
                         "2026-12-13T00:00:00Z")
        self.assertEqual(unseeded_errors(ctx), [])

    # -- line 694: adopted position (_adopt_intent_position) --

    def reconcile_position(self, **setup_over):
        # No order found by clientId; the exact position adopts.
        fb = FakeBroker(positions=[position()])
        fb.client_orders = {}
        s = intent_setup(**setup_over)
        ctx = ctx_with(fb)
        adopted = placement.reconcile_placement_intent(ctx, s)
        return ctx, s, adopted

    def test_adopted_position_exit_unseeded_errors(self):
        ctx, s, adopted = self.reconcile_position()
        self.assertTrue(adopted.position)
        errors = unseeded_errors(ctx)
        self.assertEqual(len(errors), 1)
        self.assertIn("adopted position", errors[0]["detail"])
        self.assertNotIn("1h", s["watermarks"])

    def test_adopted_position_no_exit_no_error(self):
        ctx, s, adopted = self.reconcile_position(exit=None)
        self.assertTrue(adopted.position)
        self.assertEqual(unseeded_errors(ctx), [])

    def test_adopted_position_seeded_from_checked_bound(self):
        # Last unfilled check 01:10 seeds the 00:00 1h bar.
        ctx, s, adopted = self.reconcile_position(
            order_checked_at="2026-12-13T01:10:00+00:00")
        self.assertTrue(adopted.position)
        self.assertEqual(s["watermarks"]["1h"],
                         "2026-12-13T00:00:00Z")
        self.assertEqual(unseeded_errors(ctx), [])

    # -- line 1211: adopt_filled_position --

    def adopt_filled(self, **setup_over):
        fb = FakeBroker(positions=[position()])
        s = base_setup(order_id="111", **setup_over)
        ctx = ctx_with(fb)
        result = placement.adopt_filled_position(ctx, s, None)
        return ctx, s, result

    def test_adopt_filled_exit_unseeded_errors(self):
        ctx, s, result = self.adopt_filled()
        self.assertEqual(result, "in_trade")
        errors = unseeded_errors(ctx)
        self.assertEqual(len(errors), 1)
        self.assertIn("filled position adopted", errors[0]["detail"])
        self.assertNotIn("1h", s["watermarks"])

    def test_adopt_filled_no_exit_no_error(self):
        ctx, s, result = self.adopt_filled(exit=None)
        self.assertEqual(result, "in_trade")
        self.assertEqual(unseeded_errors(ctx), [])

    def test_adopt_filled_empty_exit_no_error(self):
        # An empty exit dict is no exit: nothing to walk, no error.
        ctx, s, result = self.adopt_filled(exit={})
        self.assertEqual(result, "in_trade")
        self.assertEqual(unseeded_errors(ctx), [])

    def test_adopt_filled_seeded_from_checked_bound(self):
        ctx, s, result = self.adopt_filled(
            order_checked_at="2026-12-13T01:10:00+00:00")
        self.assertEqual(result, "in_trade")
        self.assertEqual(s["watermarks"]["1h"],
                         "2026-12-13T00:00:00Z")
        self.assertEqual(unseeded_errors(ctx), [])


class CheckIdempotencyTests(unittest.TestCase):
    """Line 776: on IBKR the recorded order id is the identifier;
    it is read when present and never read when absent."""

    def ibkr_setup(self, **over):
        s = base_setup(id="mes-long-30m", venue="ibkr",
                       symbol="MES", size=1, exit=None)
        s.update(over)
        return s

    def test_ibkr_live_order_is_duplicate(self):
        for status in ("Submitted", "PreSubmitted", "Filled",
                       "PartiallyFilled"):
            fb = FakeBroker("ibkr",
                            order_details={"o-1": {"status": status}})
            s = self.ibkr_setup(order_id="o-1")
            result = placement.check_idempotency(ctx_with(fb), s)
            self.assertIs(result, True, status)
            self.assertIn(("order_detail", "o-1"), fb.calls)

    def test_ibkr_dead_order_is_not_duplicate(self):
        fb = FakeBroker("ibkr",
                        order_details={"o-1": {"status": "Cancelled"}})
        s = self.ibkr_setup(order_id="o-1")
        self.assertIs(
            placement.check_idempotency(ctx_with(fb), s), False)
        self.assertIn(("order_detail", "o-1"), fb.calls)

    def test_ibkr_no_order_id_reads_nothing(self):
        # A position_id alone cannot be attributed on IBKR, and
        # with no order id there is no detail read to make.
        fb = FakeBroker("ibkr",
                        order_details={None: {"status": "Filled"}})
        s = self.ibkr_setup(position_id="pos-1")
        self.assertIs(
            placement.check_idempotency(ctx_with(fb), s), False)
        self.assertNotIn("order_detail", fb.names())

    def test_bitunix_order_id_still_read(self):
        fb = FakeBroker(order_details={"o-9": {"status": "NEW_"}})
        s = base_setup(order_id="o-9")
        self.assertIs(
            placement.check_idempotency(ctx_with(fb), s), True)
        fb = FakeBroker(order_details={"o-9": {"status": "NEW_"}})
        s = base_setup()
        self.assertIs(
            placement.check_idempotency(ctx_with(fb), s), False)
        self.assertNotIn("order_detail", fb.names())


class IsPartialFillTests(unittest.TestCase):
    """Line 863: an IBKR filled order is False itself, never None,
    even when its filled qty is below the setup size."""

    def test_ibkr_filled_is_false_not_none(self):
        s = base_setup(venue="ibkr", symbol="MES", size=2)
        for status in ("Filled", "filled", "FILLED"):
            detail = {"status": status, "filled": 1}
            self.assertIs(placement.is_partial_fill(detail, s),
                          False, status)

    def test_ibkr_partially_filled_is_true(self):
        s = base_setup(venue="ibkr", symbol="MES", size=2)
        detail = {"status": "PartiallyFilled", "filled": 2}
        self.assertIs(placement.is_partial_fill(detail, s), True)

    def test_ibkr_quantity_predicate(self):
        s = base_setup(venue="ibkr", symbol="MES", size=2)
        cases = [(1, True), (2, False), (0, False), (3, False),
                 (None, False)]
        for filled, want in cases:
            detail = {"status": "Submitted", "filled": filled}
            self.assertIs(placement.is_partial_fill(detail, s),
                          want, repr(filled))

    def test_bitunix_status_and_quantity_predicate(self):
        s = base_setup(size=2)
        cases = [({"status": "FILLED", "tradeQty": "1"}, False),
                 ({"status": "PART_FILLED", "tradeQty": "2"}, True),
                 ({"status": "NEW_", "tradeQty": "1"}, True),
                 ({"status": "NEW_", "tradeQty": "2"}, False),
                 ({"status": "NEW_", "tradeQty": "0"}, False),
                 ({"status": "NEW_"}, False)]
        for detail, want in cases:
            self.assertIs(placement.is_partial_fill(detail, s),
                          want, repr(detail))


class RemainingQtyTests(unittest.TestCase):
    """Line 937: a positive partial fill leaves a remainder to
    place; nothing (or a non-positive amount) filled leaves None,
    meaning place the full size."""

    def test_positive_partial_leaves_remainder(self):
        s = base_setup(size=10, filled_qty=3)
        self.assertEqual(placement.remaining_qty(s), 7.0)

    def test_fractional_partial_leaves_remainder(self):
        s = base_setup(size=10, filled_qty="3.5")
        self.assertEqual(placement.remaining_qty(s), 6.5)

    def test_nothing_filled_is_none(self):
        for filled in (None, 0, "abc"):
            s = base_setup(size=10, filled_qty=filled)
            self.assertIsNone(placement.remaining_qty(s),
                              repr(filled))
        s = base_setup(size=10)
        self.assertIsNone(placement.remaining_qty(s))

    def test_negative_filled_is_none(self):
        s = base_setup(size=10, filled_qty=-2)
        self.assertIsNone(placement.remaining_qty(s))

    def test_fully_or_over_filled_refuses(self):
        for filled in (10, 12):
            s = base_setup(size=10, filled_qty=filled)
            with self.assertRaises(SetupError):
                placement.remaining_qty(s)


class RecordFillMarginModeTests(unittest.TestCase):
    """Line 1048: the position's actual margin mode is recorded
    when the venue reports one, and the setup is left untouched
    when it does not."""

    def record(self, pos, **setup_over):
        fb = FakeBroker(positions=[pos])
        s = base_setup(order_id="111", **setup_over)
        placement.record_fill(ctx_with(fb), s, "bitunix", "111",
                              40.00)
        return s

    def test_margin_mode_recorded_from_position(self):
        # ISOLATED, not the CROSS default: the recorded value can
        # only have come from the position row.
        s = self.record(position(marginMode="ISOLATED", leverage=7))
        self.assertEqual(s["position_margin_mode"], "ISOLATED")
        self.assertEqual(s["position_leverage"], 7)
        self.assertEqual(s["position_id"], "pos-9")
        self.assertEqual(s["entry_price"], 40.39)

    def test_absent_margin_mode_leaves_setup_untouched(self):
        pos = position()
        del pos["marginMode"]
        s = self.record(pos)
        self.assertNotIn("position_margin_mode", s)
        # The rest of the fill still records.
        self.assertEqual(s["position_id"], "pos-9")
        self.assertEqual(s["entry_price"], 40.39)

    def test_none_margin_mode_preserves_prior_value(self):
        s = self.record(position(marginMode=None),
                        position_margin_mode="CROSS")
        self.assertEqual(s["position_margin_mode"], "CROSS")


if __name__ == "__main__":
    unittest.main()
