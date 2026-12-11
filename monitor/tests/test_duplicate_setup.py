#!/usr/bin/env python3
"""Tests for the duplicate-setup guard (Item 6, Dec 11, 2026).

Attribution by order id is not feasible: Bitunix get_order_detail
carries no positionId (official docs), and same-direction orders on
one symbol merge into a single position (Bitunix official). So the
fix is a narrow creation-time guard: a setup may not place while
another watching / trigger_retry / in_trade setup already claims its
(venue, symbol, direction, size) slot. The second setup stays
watching and can place once the claimant resolves. The guard lives in
lib/placement.py (find_duplicate_setup), called from run_entry_guards
and replace_limit; move_limit needs none (a move opens no position).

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

    def test_different_size_no_claim(self):
        sib = xrp_short("xrp-short-b", size=32, order_id="ord-b")
        self.assertIsNone(self.dup(sib))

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
        self.ctx.setup_paths = {}
        self.ctx.placed_claims = {
            ("bitunix", "XRPUSDT", "short", 64, "xrp-short-b")}
        self.assertEqual(
            placement.find_duplicate_setup(self.ctx, self.own),
            "xrp-short-b")

    def test_unreadable_sibling_skipped(self):
        with open(os.path.join(self.tmp.name, "xrp-short-bad.json"),
                  "w", encoding="utf-8") as f:
            f.write("{not json")
        self.assertIsNone(placement.find_duplicate_setup(self.ctx,
                                                         self.own))

    def test_unknown_own_path_allowed(self):
        # No setup path on the context: the check cannot run, so the
        # setup is allowed (a guard, not a gate).
        self.ctx.setup_paths = {}
        sib = xrp_short("xrp-short-b", order_id="ord-b")
        write_setup(self.tmp.name, sib)
        self.assertIsNone(placement.find_duplicate_setup(self.ctx,
                                                         self.own))

    def test_unparseable_size_never_matches(self):
        sib = xrp_short("xrp-short-b", size="abc", order_id="ord-b")
        self.assertIsNone(self.dup(sib))
        own = xrp_short("xrp-short-a", size=None)
        sib = xrp_short("xrp-short-b", order_id="ord-b")
        write_setup(self.tmp.name, sib)
        self.assertIsNone(placement.find_duplicate_setup(self.ctx, own))


class PlaceRefusesDuplicateTest(unittest.TestCase):
    """placement.place refuses the second of two identical setups in
    the same run, via the in-memory claim (the first setup's file has
    not been re-saved yet)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="dup-place-")
        self.a = xrp_short("xrp-short-a")
        self.b = xrp_short("xrp-short-b",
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
        self.assertEqual(self.ctx.skipped[0]["reason"],
                         "Duplicate setup xrp-short-a")
        self.assertEqual([c for c in self.fb.calls
                          if c[0] == "place_limit"], [("place_limit",
                                                       "xrp-short-a",
                                                       0.7832, None)])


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
        self.assertIn("Duplicate setup xrp-short-a", handoff["report"])
        self.assertIn("xrp-short-b duplicate setup xrp-short-a; "
                      "not placing", handoff["main_notes"])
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
