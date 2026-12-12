#!/usr/bin/env python3
"""Tests for bin/place.py, the creation-time placement CLI (W3, Dec 10).

The creation flow runs bin/place.py as a subprocess right after writing a
limit or line-limit setup, so the order goes in at creation through the
same guarded Placement code the monitor runs. These tests run the CLI as
a real subprocess (with the monitor's --mock-checker / --mock-venue
flags) and in-process (place_setup with a fake Broker), on throwaway
setup files in a temp dir.

Safety: every venue mock carries catch-all keys ("GET /", "POST /",
"DELETE /"), so a call the test did not anticipate gets a canned answer
instead of reaching the exchange; every checker mock covers its setup
id, so no real checker runs. Nothing leaves the process, no live setup
file is touched, no order is placed.

Run from the trading goal dir:
    python3 tests/test_place_cli.py
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _harness import (FakeBroker, EXECUTION_DIR, RecordingSigner,  # noqa: E402
                      bitunix_broker, load_monitor)
import test_entry_refactor as ter  # noqa: E402

monitor = load_monitor()
import place  # noqa: E402  (bin/place.py; bin/ on sys.path via monitor)

PLACE = os.path.join(EXECUTION_DIR, "place.py")
NOW = "2026-12-09T05:00:00-08:00"

CATCH_ALL = {
    "GET /": {"code": 0, "data": {}},
    "POST /": {"code": 0, "data": {}},
    "DELETE /": {"code": 0, "data": {}},
}


def venue_mock(order_id="cli-1"):
    m = dict(CATCH_ALL)
    m.update({
        "GET /api/v1/futures/account/get_leverage_margin_mode": {
            "code": 0, "data": {"marginMode": "CROSS", "leverage": 5}},
        "POST /api/v1/futures/trade/place_order": {
            "code": 0, "data": {"orderId": order_id}},
    })
    return m


class CliCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="place-cli-")
        self.dir = os.path.join(self.tmp.name, "bitunix", "setups")
        os.makedirs(self.dir)
        self.no_flag = os.path.join(self.tmp.name, "no-ignore-ibkr")
        self.lock_dir = os.path.join(self.tmp.name, "state")
        self.defaults = os.path.join(self.tmp.name, "defaults.json")
        with open(self.defaults, "w") as f:
            json.dump({"leverage": 5, "margin_mode": "CROSS"}, f)

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, setup, name=None):
        path = os.path.join(self.dir, (name or setup["id"]) + ".json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(setup, f, indent=2)
        return path

    def read(self, path):
        with open(path, "rb") as f:
            return f.read()

    def mocks(self, checker, venue=None):
        cpath = os.path.join(self.tmp.name, "checker.json")
        vpath = os.path.join(self.tmp.name, "venue.json")
        with open(cpath, "w") as f:
            json.dump(checker, f)
        with open(vpath, "w") as f:
            json.dump(venue if venue is not None else venue_mock(), f)
        return cpath, vpath

    def cli(self, path, checker, venue=None, dry_run=False, flag=None,
            lock_timeout=None):
        cpath, vpath = self.mocks(checker, venue)
        cmd = [sys.executable, PLACE, path, "--now", NOW,
               "--mock-checker", cpath, "--mock-venue", vpath,
               "--ignore-ibkr-file", flag or self.no_flag,
               "--bitunix-defaults-file", self.defaults,
               "--lock-dir", self.lock_dir]
        if lock_timeout is not None:
            cmd += ["--lock-timeout", str(lock_timeout)]
        if dry_run:
            cmd.append("--dry-run")
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
        return p.returncode, json.loads(p.stdout)


def limit_checker(setup, now_price=47500.0, **extra):
    out = ter.checker_out("no_trigger", now_price)
    out.update(extra)
    return {setup["id"]: out,
            setup["id"] + ":anchor-check": {"status": "anchor_ok"}}


class SubprocessTests(CliCase):
    def test_dry_run_places_nothing_and_writes_nothing(self):
        s = ter.limit_setup()
        path = self.write(s)
        before = self.read(path)
        code, out = self.cli(path, limit_checker(s), dry_run=True)
        self.assertEqual(code, 0)
        self.assertEqual(out["result"], "placed")
        self.assertFalse(out["saved"])
        self.assertEqual(self.read(path), before)
        self.assertTrue(any("place" in a["action"]
                            for a in out["dry_run_actions"]))

    def test_plain_limit_placed_and_recorded(self):
        s = ter.limit_setup()
        path = self.write(s)
        code, out = self.cli(path, limit_checker(s))
        self.assertEqual((code, out["result"], out["status"]),
                         (0, "placed", "watching"))
        self.assertEqual((out["order_id"], out["price"]), ("cli-1", 47000.0))
        saved = json.loads(self.read(path))
        self.assertEqual(saved["order_id"], "cli-1")
        self.assertEqual(saved["entry_attempts"], 0)
        self.assertEqual(saved["status"], "watching")
        self.assertIn("btc-long-limit limit order placed @ 47000.0",
                      out["main_notes"])

    def test_line_limit_uses_checker_price(self):
        s = ter.ll_setup()
        path = self.write(s)
        code, out = self.cli(path, limit_checker(s, line_limit_price=47123.5),
                             venue=venue_mock("ll-cli"))
        self.assertEqual(code, 0)
        saved = json.loads(self.read(path))
        self.assertEqual((saved["order_id"], saved["line_limit_price"]),
                         ("ll-cli", 47123.5))

    def test_line_limit_without_checker_price_errors(self):
        s = ter.ll_setup()
        path = self.write(s)
        before = self.read(path)
        code, out = self.cli(path, limit_checker(s))
        self.assertEqual((code, out["result"]), (2, "error"))
        self.assertIn("line_limit_price", out["reason"])
        self.assertEqual(self.read(path), before)

    def test_refuses_trigger_entry(self):
        s = ter.line_setup()
        path = self.write(s)
        before = self.read(path)
        code, out = self.cli(path, limit_checker(s))
        self.assertEqual((code, out["result"]), (1, "refused"))
        self.assertIn("places when its trigger fires", out["reason"])
        self.assertEqual(self.read(path), before)

    def test_refuses_setup_with_order(self):
        s = ter.limit_setup(order_id="already")
        path = self.write(s)
        code, out = self.cli(path, limit_checker(s))
        self.assertEqual((code, out["result"]), (1, "refused"))
        self.assertIn("already has order already", out["reason"])

    def test_refuses_non_watching(self):
        s = ter.limit_setup(status="in_trade")
        path = self.write(s)
        code, out = self.cli(path, limit_checker(s))
        self.assertEqual((code, out["result"]), (1, "refused"))

    def test_refuses_ibkr_while_paused(self):
        s = ter.limit_setup(venue="ibkr", symbol="MES", limit_price=7180.0)
        path = self.write(s)
        flag = os.path.join(self.tmp.name, "ignore-ibkr")
        with open(flag, "w"):
            pass
        code, out = self.cli(path, limit_checker(s), flag=flag)
        self.assertEqual((code, out["result"]), (1, "refused"))
        self.assertIn("IBKR is paused", out["reason"])

    def test_past_target_not_placed_file_untouched(self):
        # Batch E item 13: the creation guard measures the limit
        # price; a limit beyond the target never places.
        s = ter.limit_setup(target=50000, limit_price=50100.0)
        path = self.write(s)
        before = self.read(path)
        code, out = self.cli(path, limit_checker(s, now_price=50100.0))
        self.assertEqual((code, out["result"]), (1, "not_placed"))
        self.assertEqual(out["status"], "closed_past_target")
        self.assertEqual(out["reason"], "TP exceeded")
        self.assertEqual(self.read(path), before)

    def test_unreadable_setup_errors(self):
        path = os.path.join(self.dir, "broken.json")
        with open(path, "w") as f:
            f.write("{not json")
        code, out = self.cli(path, {})
        self.assertEqual((code, out["result"]), (2, "error"))


class InProcessTests(CliCase):
    def test_failure_counted_and_persisted(self):
        s = ter.limit_setup()
        path = self.write(s)
        code, out = place.place_setup(
            path, now=ter.utc(2026, 12, 9, 13, 0),
            checker_mock=limit_checker(s), venue_mock=dict(CATCH_ALL),
            ignore_ibkr_file=self.no_flag, bitunix_defaults_file=self.defaults,
            lock_dir=self.lock_dir,
            brokers={"bitunix": FakeBroker(place_error="exchange down")})
        self.assertEqual((code, out["result"], out["status"]),
                         (1, "not_placed", "watching"))
        saved = json.loads(self.read(path))
        self.assertEqual(saved["entry_attempts"], 1)
        self.assertNotIn("order_id", saved)
        self.assertTrue(out["reason"].startswith("Limit placement failed"))

    def test_five_x_cross_default_at_creation(self):
        s = ter.limit_setup()
        path = self.write(s)
        signer = RecordingSigner(account_state={"marginMode": "ISOLATION",
                                                "leverage": 20},
                                 order_id="def-1")
        code, out = place.place_setup(
            path, now=ter.utc(2026, 12, 9, 13, 0),
            checker_mock=limit_checker(s), venue_mock=dict(CATCH_ALL),
            ignore_ibkr_file=self.no_flag, bitunix_defaults_file=self.defaults,
            lock_dir=self.lock_dir,
            brokers={"bitunix": bitunix_broker(signer)})
        self.assertEqual(code, 0)
        self.assertEqual(signer.posts("change_margin_mode")[0][3]["marginMode"],
                         "CROSS")
        self.assertEqual(signer.posts("change_leverage")[0][3]["leverage"], 5)
        self.assertLess(signer.index_of("POST", "change_leverage"),
                        signer.index_of("POST", "place_order"))

    def test_creation_refuses_same_direction_add(self):
        # Same-direction adds are not supported yet: a second
        # plain-limit setup on the same symbol and direction is
        # refused at creation, even at a different size, with the
        # plain not-supported reason. Nothing is placed.
        live = ter.limit_setup(id="btc-long-live", status="in_trade",
                               position_id="pos-live", size=0.02)
        self.write(live)
        s = ter.limit_setup(id="btc-long-add", size=0.01)
        path = self.write(s)
        fb = FakeBroker()
        code, out = place.place_setup(
            path, now=ter.utc(2026, 12, 9, 13, 0),
            checker_mock=limit_checker(s), venue_mock=dict(CATCH_ALL),
            ignore_ibkr_file=self.no_flag,
            bitunix_defaults_file=self.defaults, lock_dir=self.lock_dir,
            brokers={"bitunix": fb})
        self.assertEqual((code, out["result"], out["status"]),
                         (1, "not_placed", "watching"))
        self.assertEqual(
            out["reason"],
            "Same-direction setup btc-long-live live; "
            "adds not supported yet")
        self.assertNotIn("place_limit", fb.names())
        self.assertNotIn("order_id", json.loads(self.read(path)))

    def test_creation_refuses_same_direction_line_limit_add(self):
        # The same lockout at creation for a line-limit add.
        live = ter.limit_setup(id="btc-long-live", status="in_trade",
                               position_id="pos-live", size=0.02)
        self.write(live)
        s = ter.ll_setup(id="btc-long-ll-add", size=0.01)
        path = self.write(s)
        fb = FakeBroker()
        code, out = place.place_setup(
            path, now=ter.utc(2026, 12, 9, 13, 0),
            checker_mock=limit_checker(s, line_limit_price=47123.5),
            venue_mock=dict(CATCH_ALL),
            ignore_ibkr_file=self.no_flag,
            bitunix_defaults_file=self.defaults, lock_dir=self.lock_dir,
            brokers={"bitunix": fb})
        self.assertEqual((code, out["result"], out["status"]),
                         (1, "not_placed", "watching"))
        self.assertEqual(
            out["reason"],
            "Same-direction setup btc-long-live live; "
            "adds not supported yet")
        self.assertNotIn("place_limit", fb.names())
        self.assertNotIn("order_id", json.loads(self.read(path)))

    def test_cap_counts_in_trade_neighbours(self):
        for i in range(10):
            self.write(ter.line_setup(id="open-%d" % i, status="in_trade"))
        s = ter.limit_setup()
        path = self.write(s)
        fb = FakeBroker()
        code, out = place.place_setup(
            path, now=ter.utc(2026, 12, 9, 13, 0),
            checker_mock=limit_checker(s), venue_mock=dict(CATCH_ALL),
            ignore_ibkr_file=self.no_flag, bitunix_defaults_file=self.defaults,
            lock_dir=self.lock_dir,
            brokers={"bitunix": fb})
        self.assertEqual((code, out["result"]), (1, "not_placed"))
        self.assertEqual(out["reason"], "At cap (10/10)")
        self.assertNotIn("place_limit", fb.names())


if __name__ == "__main__":
    unittest.main(verbosity=2)
