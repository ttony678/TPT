#!/usr/bin/env python3
"""Tests for the same-direction lockout guard (Item 6, widened
Dec 11, 2026).

Same-direction adds (averaging down / adding on) are explicitly not
supported yet, until a tranche design lands. Attribution by order id
is not feasible: Bitunix get_order_detail carries no positionId
(official docs), and same-direction orders on one symbol merge into
a single position (Bitunix official, hedge mode), so two setup
files would claim one exchange position. The guard therefore
refuses a second setup while another watching / trigger_retry /
in_trade setup already claims its (venue, symbol, direction) slot,
regardless of size. The second setup stays watching and can place
once the claimant resolves. Opposite direction is a separate
hedge-mode position and stays allowed. The guard lives in
lib/placement.py (find_duplicate_setup), called from
run_entry_guards and replace_limit; move_limit needs none (a move
opens no position), and the guard never refuses a setup against
itself.

Run from the trading goal dir:
    python3 tests/test_duplicate_setup.py
"""
import datetime as dt
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _harness import FakeBroker, load_monitor, make_ctx  # noqa: E402
import test_entry_refactor as ter  # noqa: E402  (checker_out builder)
import test_monitor_lock as tml  # noqa: E402  (co, VENUE_MOCK)

monitor = load_monitor()
import placement  # noqa: E402  (lib/placement.py)
import setup as store  # noqa: E402  (lib/setup.py)

NOW = ter.utc(2026, 12, 10, 20, 0)


def utc(y, m, d, hh, mm):
    return dt.datetime(y, m, d, hh, mm, tzinfo=dt.timezone.utc)


def xrp_short(sid, **overrides):
    """An XRP short plain-limit setup (the Dec 10 test trade's shape:
    64 XRP, limit 0.7832, TP 0.767, no exit, no stop, reps)."""
    s = {"id": sid, "venue": "bitunix", "symbol": "XRPUSDT",
         "direction": "short", "timeframe": "30m",
         "limit_price": 0.7832,
         "chart_feed": None, "anchor_check": "not_applicable",
         "target": 0.767, "exit": None, "stop": "none",
         "size": 64, "size_unit": "XRP", "status": "watching",
         "created": "2026-12-10T19:44:00-08:00",
         "max_wait": "2 days", "category": "reps",
         # Real setup files carry this (the live XRP file does): the
         # run loop only saves a still-watching file when watermarks
         # (or a status change / filled_qty) is present, so a
         # placement's order_id persists to disk on the same run.
         "watermarks": {}}
    s.update(overrides)
    return s


def write_setup(tmpdir, setup):
    path = os.path.join(tmpdir, setup["id"] + ".json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(setup, f)
    return path


class FindDuplicateTest(unittest.TestCase):
    """Unit tests for placement.find_duplicate_setup."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="dup-unit-")
        self.own = xrp_short("xrp-short-a")
        self.own_path = write_setup(self.tmp.name, self.own)
        self.ctx = make_ctx(now=NOW, dry_run=True)
        self.ctx.setup_paths = {"xrp-short-a": self.own_path}

    def tearDown(self):
        self.tmp.cleanup()

    def dup(self, sibling):
        write_setup(self.tmp.name, sibling)
        return placement.find_duplicate_setup(self.ctx, self.own)

    def test_claimant_with_order_id(self):
        # A resting order claims the slot even when the sibling was
        # created later.
        sib = xrp_short("xrp-short-b", order_id="ord-b",
                        created="2026-12-10T20:00:00-08:00")
        self.assertEqual(self.dup(sib), "xrp-short-b")

    def test_claimant_in_trade_with_position_id(self):
        sib = xrp_short("xrp-short-b", status="in_trade",
                        position_id="pos-b", entry_price=0.7832)
        self.assertEqual(self.dup(sib), "xrp-short-b")

    def test_earlier_created_claims_without_order(self):
        # Neither has placed: the earlier-created setup claims the slot.
        sib = xrp_short("xrp-short-b",
                        created="2026-12-10T19:00:00-08:00")
        self.assertEqual(self.dup(sib), "xrp-short-b")

    def test_later_created_does_not_claim_without_order(self):
        sib = xrp_short("xrp-short-b",
                        created="2026-12-10T20:00:00-08:00")
        self.assertIsNone(self.dup(sib))

    def test_equal_created_lower_id_claims(self):
        sib = xrp_short("xrp-short-0")  # same created, lower id
        self.assertEqual(self.dup(sib), "xrp-short-0")

    def test_equal_created_higher_id_does_not_claim(self):
        sib = xrp_short("xrp-short-z")  # same created, higher id
        self.assertIsNone(self.dup(sib))

    def test_different_size_claims_lockout(self):
        # The lockout ignores size: a different-size second
        # same-direction setup is refused exactly like an identical
        # one (adds are not supported yet).
        sib = xrp_short("xrp-short-b", size=32, order_id="ord-b")
        self.assertEqual(self.dup(sib), "xrp-short-b")

    def test_different_direction_no_claim(self):
        sib = xrp_short("xrp-short-b", direction="long", order_id="ord-b")
        self.assertIsNone(self.dup(sib))

    def test_different_symbol_no_claim(self):
        sib = xrp_short("xrp-short-b", symbol="BTCUSDT", order_id="ord-b")
        self.assertIsNone(self.dup(sib))

    def test_resolved_sibling_no_claim(self):
        # A closed or failed sibling frees the slot, even with an
        # order id on it.
        for status in ("closed_exit", "trigger_failed", "expired"):
            sib = xrp_short("xrp-short-b", status=status,
                            order_id="ord-b")
            self.assertIsNone(self.dup(sib), status)

    def test_same_run_claim(self):
        # A placement earlier in this run claims the slot even before
        # its file is saved (belt-and-braces with the disk check).
        # The claim tuple carries qty (32, different from own 64);
        # the lockout check ignores it.
        self.ctx.setup_paths = {}
        self.ctx.placed_claims = {
            ("bitunix", "XRPUSDT", "short", 32, "xrp-short-b")}
        self.assertEqual(
            placement.find_duplicate_setup(self.ctx, self.own),
            "xrp-short-b")

    def test_own_file_no_claim_copy_id_blocks(self):
        # Own file only, plus own same-run claim: no claimant. A
        # second file carrying the setup's own id is a duplicate
        # id (Batch G item 23): it blocks placement, neither
        # file places until resolved.
        self.ctx.placed_claims = {
            ("bitunix", "XRPUSDT", "short", 64, "xrp-short-a")}
        self.assertIsNone(placement.find_duplicate_setup(self.ctx,
                                                         self.own))
        copy_path = os.path.join(self.tmp.name, "xrp-short-a-copy.json")
        with open(copy_path, "w", encoding="utf-8") as f:
            json.dump(xrp_short("xrp-short-a", order_id="ord-a"), f)
        self.assertEqual(placement.find_duplicate_setup(self.ctx,
                                                        self.own),
                         "xrp-short-a")

    def test_unreadable_sibling_blocks(self):
        # Batch G item 23: an unparseable sibling cannot be proven
        # to be a different slot, so it conservatively blocks.
        with open(os.path.join(self.tmp.name, "xrp-short-bad.json"),
                  "w", encoding="utf-8") as f:
            f.write("{not json")
        self.assertEqual(placement.find_duplicate_setup(self.ctx,
                                                        self.own),
                         "xrp-short-bad")

    def test_unknown_own_path_allowed(self):
        # No setup path on the context: the check cannot run, so the
        # setup is allowed (a guard, not a gate).
        self.ctx.setup_paths = {}
        sib = xrp_short("xrp-short-b", order_id="ord-b")
        write_setup(self.tmp.name, sib)
        self.assertIsNone(placement.find_duplicate_setup(self.ctx,
                                                         self.own))

    def test_size_ignored_even_unparseable(self):
        # Size plays no part in the lockout, so an unparseable or
        # missing size on either side still locks out (fail closed
        # on adds, never a guess in the other direction).
        sib = xrp_short("xrp-short-b", size="abc", order_id="ord-b")
        self.assertEqual(self.dup(sib), "xrp-short-b")
        own = xrp_short("xrp-short-a", size=None)
        sib = xrp_short("xrp-short-b", order_id="ord-b")
        write_setup(self.tmp.name, sib)
        self.assertEqual(placement.find_duplicate_setup(self.ctx, own),
                         "xrp-short-b")


class PlaceRefusesDuplicateTest(unittest.TestCase):
    """placement.place refuses the second same-direction setup in
    the same run, via the in-memory claim (the first setup's file
    has not been re-saved yet), even at a different size. The
    opposite direction on the same symbol places normally."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="dup-place-")
        self.a = xrp_short("xrp-short-a")
        # Different size (32 vs 64): the lockout ignores size.
        self.b = xrp_short("xrp-short-b", size=32,
                           created="2026-12-10T20:00:00-08:00")
        self.pa = write_setup(self.tmp.name, self.a)
        self.pb = write_setup(self.tmp.name, self.b)
        self.ctx = make_ctx(now=NOW, dry_run=False)
        self.ctx.setup_paths = {"xrp-short-a": self.pa,
                                "xrp-short-b": self.pb}
        self.fb = FakeBroker("bitunix", place_result="ord-a")
        from _harness import inject_broker  # noqa: E402
        inject_broker(self.ctx, self.fb)

    def tearDown(self):
        self.tmp.cleanup()

    def test_second_place_refused(self):
        out = ter.checker_out("no_trigger", 0.79)
        res_a = placement.place(self.ctx, self.a, out, price=0.7832)
        self.assertTrue(res_a.placed)
        self.assertEqual(self.a["order_id"], "ord-a")
        res_b = placement.place(self.ctx, self.b, out, price=0.7832)
        self.assertFalse(res_b.placed)
        self.assertEqual(res_b.status, "watching")
        self.assertNotIn("order_id", self.b)
        self.assertEqual(
            self.ctx.skipped[0]["reason"],
            "Same-direction setup xrp-short-a live; "
            "adds not supported yet")
        self.assertIn("xrp-short-b same-direction setup xrp-short-a "
                      "live; adds not supported yet; not placing",
                      self.ctx.main_notes)
        self.assertEqual([c for c in self.fb.calls
                          if c[0] == "place_limit"], [("place_limit",
                                                       "xrp-short-a",
                                                       0.7832, None)])


    def test_opposite_direction_places(self):
        # Hedge mode: a long on the same symbol is a separate
        # position from the live short, so it places normally.
        out = ter.checker_out("no_trigger", 0.79)
        res_a = placement.place(self.ctx, self.a, out, price=0.7832)
        self.assertTrue(res_a.placed)
        c = xrp_short("xrp-long-c", direction="long", size=32,
                      target=0.80,
                      created="2026-12-10T20:00:00-08:00")
        self.ctx.setup_paths["xrp-long-c"] = write_setup(self.tmp.name, c)
        res_c = placement.place(self.ctx, c, out, price=0.7832)
        self.assertTrue(res_c.placed)
        self.assertEqual(c["order_id"], "ord-a")
        self.assertEqual(self.ctx.skipped, [])


class DuplicateMonitorTest(unittest.TestCase):
    """End to end (real runs, FakeBroker via _BROKER_MOCK): two
    identical XRP shorts. The first places and fills with a
    position_id and closes on its TP; the second is refused while the
    first is live, and places only once the slot frees."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="dup-monitor-")
        self.setup_dir = os.path.join(self.tmp.name, "setups")
        self.out_dir = os.path.join(self.tmp.name, "out")
        self.bitunix_dir = os.path.join(self.setup_dir, "bitunix",
                                        "setups")
        os.makedirs(os.path.join(self.setup_dir, "ibkr", "setups"))
        os.makedirs(self.bitunix_dir)
        self.flag = os.path.join(self.tmp.name, "ignore-ibkr")
        with open(self.flag, "w", encoding="utf-8") as f:
            f.write("")
        self.checker_mock = {}
        self._old_broker_mock = monitor._BROKER_MOCK

    def tearDown(self):
        monitor._BROKER_MOCK = self._old_broker_mock
        self.tmp.cleanup()

    def write_setup(self, setup):
        with open(os.path.join(self.bitunix_dir, setup["id"] + ".json"),
                  "w", encoding="utf-8") as f:
            json.dump(setup, f)

    def read_setup(self, sid, subdir="bitunix/setups"):
        with open(os.path.join(self.setup_dir, subdir, sid + ".json"),
                  encoding="utf-8") as f:
            return json.load(f)

    def run_monitor(self, now_utc):
        return monitor.run(
            now_utc, dry_run=False,
            setup_dir=self.setup_dir, out_dir=self.out_dir,
            ignore_ibkr_file=self.flag,
            bitunix_defaults_file=os.path.join(self.tmp.name,
                                               "no-such-defaults"),
            checker_mock=self.checker_mock,
            venue_mock=dict(tml.VENUE_MOCK))

    def test_two_identical_xrp_shorts(self):
        a = xrp_short("xrp-short-a")
        b = xrp_short("xrp-short-b",
                      created="2026-12-10T20:00:00-08:00")
        self.write_setup(a)
        self.write_setup(b)
        # Run 1: the first places, the second is refused.
        fb = FakeBroker("bitunix", place_result="ord-a")
        monitor._BROKER_MOCK = {"bitunix": fb}
        self.checker_mock = {
            "xrp-short-a": tml.co("no_trigger", 0.79),
            "xrp-short-b": tml.co("no_trigger", 0.79),
        }
        handoff = self.run_monitor(utc(2026, 12, 11, 4, 1))
        self.assertEqual([c for c in fb.calls if c[0] == "place_limit"],
                         [("place_limit", "xrp-short-a", 0.7832, None)])
        saved_a = self.read_setup("xrp-short-a")
        self.assertEqual(saved_a["order_id"], "ord-a")
        self.assertEqual(saved_a["status"], "watching")
        saved_b = self.read_setup("xrp-short-b")
        self.assertNotIn("order_id", saved_b)
        self.assertEqual(saved_b["status"], "watching")
        self.assertIn("Same-direction setup xrp-short-a live; "
                      "adds not supported yet", handoff["report"])
        self.assertIn("xrp-short-b same-direction setup xrp-short-a "
                      "live; adds not supported yet; not placing",
                      handoff["main_notes"])
        # Run 2: the first fills (position attributed by side + qty,
        # unambiguous now that only one setup placed); the second is
        # still refused while the first is in trade.
        fb2 = FakeBroker(
            "bitunix",
            positions=[{"positionId": "pos-a", "avgOpenPrice": 0.7832,
                        "qty": "64", "side": "SELL", "leverage": 5,
                        "marginMode": "CROSS"}],
            order_details={"ord-a": {"status": "FILLED"}})
        monitor._BROKER_MOCK = {"bitunix": fb2}
        self.checker_mock = {
            "xrp-short-a": tml.co("no_trigger", 0.782),
            "xrp-short-b": tml.co("no_trigger", 0.782),
        }
        handoff = self.run_monitor(utc(2026, 12, 11, 4, 31))
        saved_a = self.read_setup("xrp-short-a")
        self.assertEqual(saved_a["status"], "in_trade")
        self.assertEqual(saved_a["position_id"], "pos-a")
        self.assertEqual(saved_a["entry_price"], 0.7832)
        saved_b = self.read_setup("xrp-short-b")
        self.assertNotIn("order_id", saved_b)
        self.assertEqual(saved_b["status"], "watching")
        self.assertEqual([c for c in fb2.calls if c[0] == "place_limit"],
                         [])
        # Run 3: the position is gone (TP filled on the exchange) and
        # closes from history; the slot frees and the second setup
        # places on the same run.
        fb3 = FakeBroker(
            "bitunix", positions=[],
            history=[{"positionId": "pos-a", "closePrice": "0.767",
                      "realizedPNL": "1.024"}])
        monitor._BROKER_MOCK = {"bitunix": fb3}
        self.checker_mock = {
            "xrp-short-a": tml.co("no_trigger", 0.767, exit_hit=False),
            "xrp-short-b": tml.co("no_trigger", 0.767),
        }
        handoff = self.run_monitor(utc(2026, 12, 11, 5, 1))
        completed = os.path.join(self.setup_dir, "bitunix", "setups",
                                 "completed")
        self.assertTrue(os.path.exists(
            os.path.join(completed, "xrp-short-a.json")))
        with open(os.path.join(completed, "xrp-short-a.json"),
                  encoding="utf-8") as f:
            archived = json.load(f)
        self.assertEqual(archived["status"], "closed_tp")
        self.assertEqual(archived["realized_pnl"], 1.02)
        saved_b = self.read_setup("xrp-short-b")
        self.assertEqual(saved_b["status"], "watching")
        self.assertIn("order_id", saved_b)


if __name__ == "__main__":
    unittest.main(verbosity=2)
