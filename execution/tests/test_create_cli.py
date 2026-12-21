#!/usr/bin/env python3
"""Tests for execution/create_setup.py, the create/validate CLI.

Creation is the last direct-write surface closed (ADR-0017): intent
in, validated all-or-nothing, atomic write and limit placement
under the run lock, JSON result out. These tests run the CLI
in-process (fake Broker for placement) and as a subprocess (stdin
intent), always against a throwaway TPT_HOME in a temp dir. No
live setup file is touched and no order leaves the process.
"""
import copy
import json
import os
import subprocess
import sys
import tempfile
import unittest
import unittest.mock as mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _harness import EXECUTION_DIR, FakeBroker, load_lib, load_monitor  # noqa: E402
import test_entry_refactor as ter  # noqa: E402

load_monitor()
import create_setup  # noqa: E402  (execution/ on sys.path via monitor)
store = load_lib("setup")
runlock = load_lib("runlock")

NOW = ter.utc(2026, 12, 13, 10, 15)
CREATE = os.path.join(EXECUTION_DIR, "create_setup.py")


def intent(entry="limit", **overrides):
    """A valid creation intent for one entry type."""
    setup = {
        "id": "btc-long-%s-20261213" % entry.replace("_", "-"),
        "symbol": "BTCUSDT", "venue": "bitunix",
        "instrument_class": "crypto", "chart_symbol": "BTCUSDT",
        "chart_feed": None, "anchor_check": "not_applicable",
        "timeframe": "4h", "direction": "long", "category": "reps",
        "target": 50000.0, "stop": "none",
        "exit": {"price": 46000.0, "timeframe": "1d"},
        "size": 0.02, "size_unit": "BTC", "max_wait": "2 days",
    }
    if entry == "limit":
        setup["limit_price"] = 47000.0
    elif entry == "price":
        setup["trigger_price"] = 48000.0
        setup["target"] = 51000.0
    elif entry in ("line", "line_limit"):
        setup[entry] = ter.flat_line()
        setup["line_timeframe"] = "4h"
        setup["chart_feed"] = "BITUNIX:BTCUSDT"
        setup["anchor_check"] = "ok"
    elif entry != "market":
        raise AssertionError(entry)
    setup.update(overrides)
    return setup


def checker_mock(setup, **extra):
    out = ter.checker_out("no_trigger", 47500.0)
    out.update(extra)
    return {setup["id"]: out,
            setup["id"] + ":anchor-check": {"status": "anchor_ok"}}


class CreateCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="create-cli-")
        self.root = self.tmp.name
        self.state = os.path.join(self.root, "state")
        self.config = os.path.join(self.root, "config")
        os.makedirs(self.state)
        os.makedirs(self.config)
        with open(os.path.join(self.config, "bitunix-defaults.json"),
                  "w", encoding="utf-8") as f:
            json.dump({"leverage": 5, "margin_mode": "CROSS"}, f)

    def tearDown(self):
        self.tmp.cleanup()

    def create(self, setup, **kw):
        kw.setdefault("now", NOW)
        kw.setdefault("tpt_home", self.root)
        kw.setdefault("lock_timeout", 0.2)
        return create_setup.create_setup(setup, **kw)

    def path(self, setup, venue=None, completed=False):
        parts = [self.root, "setups", venue or setup["venue"]]
        if completed:
            parts.append("completed")
        return os.path.join(*(parts + [setup["id"] + ".json"]))

    def write_existing(self, setup, venue=None, completed=False):
        path = self.path(setup, venue=venue, completed=completed)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(setup, f)
        return path

    def assert_refused(self, setup, field):
        code, out = self.create(setup, place=False)
        self.assertEqual((code, out["result"], out["saved"]),
                         (1, "refused", False), out)
        self.assertIn(field, [e["field"] for e in out["errors"]], out)
        self.assertFalse(os.path.exists(self.path(
            setup if isinstance(setup, dict) and setup.get("venue")
            in store.VENUES else intent())), out)
        return out


class ValidCreationTests(CreateCase):
    def test_valid_creation_each_entry_type(self):
        for entry in ("market", "limit", "price", "line", "line_limit"):
            with self.subTest(entry=entry):
                setup = intent(entry)
                code, out = self.create(setup, place=False)
                self.assertEqual((code, out["result"]), (0, "created"), out)
                self.assertEqual(out["entry_type"],
                                 "limit" if entry == "limit" else entry)
                saved = store.load_setup(out["path"])
                self.assertEqual(saved["status"], "watching")
                self.assertEqual(saved["created"],
                                 "2026-12-13T02:15:00-08:00")
                self.assertEqual(saved["entry_attempts"], 0)
                self.assertEqual(saved["watermarks"], {})
                self.assertEqual(store.validate_setup(saved), [])

    def test_limit_placement_handoff_fake_broker(self):
        setup = intent("limit")
        fb = FakeBroker(place_result="ord-create-1")
        code, out = self.create(
            setup, checker_mock=checker_mock(setup),
            venue_mock=dict(ter.VENUE_ACCOUNT),
            brokers={"bitunix": fb})
        self.assertEqual((code, out["result"]), (0, "created"), out)
        self.assertEqual(out["placement"]["result"], "placed")
        self.assertEqual(out["placement"]["order_id"], "ord-create-1")
        self.assertIn("place_limit", fb.names())
        saved = store.load_setup(out["path"])
        self.assertEqual(saved["order_id"], "ord-create-1")
        self.assertEqual(saved["status"], "watching")

    def test_line_limit_placement_uses_checker_price(self):
        setup = intent("line_limit")
        fb = FakeBroker(place_result="ord-ll-1")
        code, out = self.create(
            setup,
            checker_mock=checker_mock(setup, line_limit_price=47123.5),
            venue_mock=dict(ter.VENUE_ACCOUNT),
            brokers={"bitunix": fb})
        self.assertEqual(code, 0, out)
        saved = store.load_setup(out["path"])
        self.assertEqual((saved["order_id"], saved["line_limit_price"]),
                         ("ord-ll-1", 47123.5))

    def test_line_limit_buffer_default_stamped(self):
        setup = intent("line_limit")
        code, out = self.create(setup, place=False)
        self.assertEqual(code, 0, out)
        saved = store.load_setup(out["path"])
        self.assertEqual(saved["line_limit"]["buffer_pct"], 0.3)

    def test_time_pt_accepted_never_written(self):
        # Legacy/derived (Dec 18, 2026): intent may carry it,
        # the written file never does; UTC + display config win.
        setup = intent("line")
        setup["line"]["anchor1"]["time_pt"] = "2026-12-09 00:00"
        code, out = self.create(setup, place=False)
        self.assertEqual((code, out["result"]), (0, "created"), out)
        with open(self.path(setup)) as f:
            saved = json.load(f)
        self.assertNotIn("time_pt", saved["line"]["anchor1"])
        self.assertEqual(saved["line"]["anchor_kind"], "low")

    def test_line_limit_buffer_explicit_zero_kept(self):
        setup = intent("line_limit")
        setup["line_limit"]["buffer_pct"] = 0
        code, out = self.create(setup, place=False)
        self.assertEqual(code, 0, out)
        saved = store.load_setup(out["path"])
        self.assertEqual(saved["line_limit"]["buffer_pct"], 0)

    def test_placement_failure_keeps_created_setup(self):
        setup = intent("limit")
        fb = FakeBroker(place_error="exchange down")
        code, out = self.create(
            setup, checker_mock=checker_mock(setup),
            venue_mock=dict(ter.VENUE_ACCOUNT),
            brokers={"bitunix": fb})
        self.assertEqual((code, out["result"], out["saved"]),
                         (1, "created", True), out)
        self.assertEqual(out["placement"]["result"], "not_placed")
        saved = store.load_setup(out["path"])
        self.assertEqual(saved["entry_attempts"], 1)
        self.assertNotIn("order_id", saved)

    def test_dry_run_writes_nothing(self):
        setup = intent("limit")
        code, out = self.create(setup, dry_run=True)
        self.assertEqual((code, out["result"], out["saved"]),
                         (0, "would_create", False), out)
        self.assertEqual(out["placement"]["result"], "would_place")
        self.assertFalse(os.path.exists(self.path(setup)))

    def test_stdin_subprocess_dry_run(self):
        setup = intent("market")
        proc = subprocess.run(
            [sys.executable, CREATE, "--tpt-home", self.root,
             "--dry-run", "-"],
            input=json.dumps(setup), capture_output=True, text=True,
            timeout=60)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        out = json.loads(proc.stdout)
        self.assertEqual(out["result"], "would_create")
        self.assertFalse(os.path.exists(self.path(setup)))

    def test_stdin_duplicate_keys_refused(self):
        proc = subprocess.run(
            [sys.executable, CREATE, "--tpt-home", self.root,
             "--dry-run", "-"],
            input='{"id": "a", "id": "b"}', capture_output=True,
            text=True, timeout=60)
        self.assertEqual(proc.returncode, 2, proc.stderr)
        out = json.loads(proc.stdout)
        self.assertEqual(out["result"], "error")
        self.assertIn("duplicate key", out["reason"])


class InvalidIntentTests(CreateCase):
    def test_invalid_matrix(self):
        cases = []

        def case(name, mutate, field, entry="limit"):
            setup = intent(entry)
            mutate(setup)
            cases.append((name, setup, field))

        case("missing category", lambda s: s.pop("category"), "category")
        case("bad direction", lambda s: s.update(direction="buy"),
             "direction")
        case("bad instrument", lambda s: s.update(
            instrument_class="forex"), "instrument_class")
        case("unsupported instrument", lambda s: s.update(
            venue="ibkr", symbol="AAPL",
            instrument_class="us_equity"), "instrument_class")
        case("instrument venue mismatch", lambda s: s.update(
            instrument_class="cme_futures"), "instrument_class")
        case("bad chart feed type", lambda s: s.update(chart_feed=42),
             "chart_feed")
        case("market chart feed string", lambda s: s.update(
            chart_feed="BITUNIX:BTCUSDT"), "chart_feed", entry="market")
        case("line chart feed null", lambda s: s.update(chart_feed=None),
             "chart_feed", entry="line")
        case("bad anchor check", lambda s: s.update(
            anchor_check="probably"), "anchor_check")
        case("line anchor not applicable", lambda s: s.update(
            anchor_check="not_applicable"), "anchor_check", entry="line")
        case("unknown field", lambda s: s.update(taget=51000.0), "taget")
        case("images", lambda s: s.update(images=[]), "images")
        case("review", lambda s: s.update(review={}), "review")
        case("wrong side target", lambda s: s.update(target=46000.0),
             "target")
        case("exit no timeframe", lambda s: s.update(
            exit={"price": 46000.0}), "exit.timeframe")
        case("nested unknown", lambda s: s["line"].update(
            anchor3={}), "line.anchor3", entry="line")
        case("missing anchor kind", lambda s: s["line"].pop(
            "anchor_kind"), "line.anchor_kind", entry="line")
        case("bad anchor kind", lambda s: s["line"].update(
            anchor_kind="middle"), "line.anchor_kind", entry="line")
        case("path traversal id", lambda s: s.update(id="../escape"),
             "id")
        for field in ("status", "created", "order_id", "position_id",
                      "watermarks", "pending_op", "placement_intent",
                      "placement_seq", "filled_qty", "filled_qty_base",
                      "entry_attempts", "line_limit_price"):
            case("runtime " + field,
                 lambda s, f=field: s.update({f: "x"}), field)
        for name, setup, field in cases:
            with self.subTest(name=name):
                self.assert_refused(setup, field)

    def test_all_errors_named(self):
        setup = intent("limit", direction="buy", taget=1)
        del setup["category"]
        code, out = self.create(setup, place=False)
        self.assertEqual(code, 1, out)
        self.assertEqual(
            sorted(e["field"] for e in out["errors"]),
            ["category", "direction", "taget"])

    def test_duplicate_id_same_cross_and_completed(self):
        for venue, completed in (("bitunix", False), ("ibkr", False),
                                 ("bitunix", True)):
            with self.subTest(venue=venue, completed=completed):
                setup = intent("market")
                existing = dict(setup, status="watching",
                                created="2026-12-01T00:00:00-08:00")
                self.write_existing(existing, venue=venue,
                                    completed=completed)
                code, out = self.create(setup)
                self.assertEqual((code, out["result"]), (1, "refused"), out)
                self.assertIn("duplicate setup id", out["reason"])
                if venue != "bitunix" or completed:
                    self.assertFalse(os.path.exists(self.path(setup)))
                os.unlink(self.path(existing, venue=venue,
                                    completed=completed))

    def test_lock_held_refuses_writes_nothing(self):
        setup = intent("market")
        fd = runlock.acquire(self.state, timeout=0)
        try:
            code, out = self.create(setup, lock_timeout=0.01)
        finally:
            runlock.release(fd)
        self.assertEqual((code, out["result"], out["saved"]),
                         (1, "refused", False), out)
        self.assertIn("monitor lock still held", out["reason"])
        self.assertFalse(os.path.exists(self.path(setup)))

    def test_atomic_write_failure_leaves_no_file(self):
        setup = intent("market")
        with mock.patch.object(
                create_setup.atomic, "atomic_write_json",
                side_effect=OSError("disk full")):
            code, out = self.create(setup)
        self.assertEqual((code, out["result"], out["saved"]),
                         (2, "error", False), out)
        self.assertFalse(os.path.exists(self.path(setup)))
        venue_dir = os.path.dirname(self.path(setup))
        self.assertEqual(os.listdir(venue_dir), [])


class ValidatorExtensionTests(unittest.TestCase):
    def base(self, **overrides):
        setup = intent("limit")
        setup.update(status="watching",
                     created="2026-12-13T02:15:00-08:00")
        setup.update(overrides)
        return setup

    def fields(self, setup):
        return [e["field"] for e in store.validate_setup(setup)]

    def test_new_fields_validated_when_present(self):
        cases = [
            ({"instrument_class": "forex"}, "instrument_class"),
            ({"instrument_class": "cme_futures"}, "instrument_class"),
            ({"chart_feed": 42}, "chart_feed"),
            ({"anchor_check": "probably"}, "anchor_check"),
            ({"anchor_check": {"status": "probably"}},
             "anchor_check.status"),
            ({"anchor_check": {"status": "verified", "bogus": 1}},
             "anchor_check"),
            ({"bar_source": "mark"}, "bar_source"),
            ({"max_wait": "48h"}, "max_wait"),
            ({"chart_symbol": ""}, "chart_symbol"),
        ]
        for overrides, field in cases:
            with self.subTest(overrides=overrides):
                self.assertIn(field, self.fields(self.base(**overrides)))

    def test_legacy_absent_fields_not_bricked(self):
        setup = self.base()
        for field in ("instrument_class", "chart_symbol",
                      "chart_feed", "anchor_check"):
            del setup[field]
        self.assertEqual(store.validate_setup(setup), [])

    def test_line_requires_chart_feed_at_load(self):
        setup = intent("line", chart_feed=None)
        setup.update(status="watching",
                     created="2026-12-13T02:15:00-08:00")
        self.assertIn("chart_feed", self.fields(setup))

    def test_recorded_anchor_check_object_valid(self):
        setup = intent("line", anchor_check={
            "status": "verified", "reason": "anchors match OHLC",
            "checked_at": "2026-12-13T02:15:00-08:00"})
        setup.update(status="watching",
                     created="2026-12-13T02:15:00-08:00")
        self.assertEqual(store.validate_setup(setup), [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
