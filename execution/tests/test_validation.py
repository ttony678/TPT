#!/usr/bin/env python3
"""Setup validation at load (Dec 12, 2026 audit Batch B, item 6).

No setup field was validated anywhere: the checkers treated
direction != "short" as long while the broker treated direction
!= "long" as short, so direction "buy" fired long logic and placed
a SELL; missing direction defaulted long; NaN/Infinity parsed and
flowed into orders; a missing target key crashed the checkers
despite no-TP being normal; stop: 0 attached slPrice "0".

Now lib/setup.py validate_setup is the one pure validator (reusable
by the future create/validate CLI), load_setup fails closed with
every bad field named, NaN/Infinity literals are rejected at JSON
parse, and direction handling is strict in the store, the broker,
and both checkers. Missing target trades normally.

Run from the trading goal dir:
    python3 tests/test_validation.py
"""
import copy
import glob
import json
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(HERE))  # execution/

from _harness import (FakeBroker, RecordingSigner, bitunix_broker,  # noqa: E402
                      load_checker, load_lib, load_monitor, make_ctx,
                      run_checker)
import test_entry_refactor as ter  # noqa: E402

monitor = load_monitor()
store = load_lib("setup")
import edit_setup  # noqa: E402

BITUNIX = load_checker("bitunix")
IBKR = load_checker("ibkr")
ROOT = os.path.dirname(os.path.dirname(HERE))


def valid_setup(**overrides):
    setup = {
        "id": "btc-long-limit", "venue": "bitunix", "symbol": "BTCUSDT",
        "direction": "long", "timeframe": "30m", "status": "watching",
        "limit_price": 47000.0, "target": 50000.0, "stop": "none",
        "exit": {"price": 46000.0, "timeframe": "1d"},
        "size": 0.02, "size_unit": "BTC", "category": "reps",
        "created": "2026-12-09T10:00:00-08:00", "max_wait": "2 days",
        "watermarks": {},
    }
    setup.update(overrides)
    return setup


def fields(errors):
    return [e["field"] for e in errors]


class ValidatorTests(unittest.TestCase):
    def test_valid_setup_passes(self):
        self.assertEqual(store.validate_setup(valid_setup()), [])

    def test_missing_target_is_normal_no_tp(self):
        setup = valid_setup()
        del setup["target"]
        self.assertEqual(store.validate_setup(setup), [])
        self.assertEqual(
            store.validate_setup(valid_setup(target=None)), [])

    def test_committed_examples_validate(self):
        paths = sorted(glob.glob(os.path.join(
            ROOT, "data", "setups", "*", "examples", "*.json")))
        self.assertTrue(paths)
        for path in paths:
            with self.subTest(path=path):
                self.assertEqual(
                    store.validate_setup(store.load_setup(path)), [])

    def test_invalid_cases_name_the_field(self):
        cases = [
            ({"direction": "buy"}, "direction"),
            ({"direction": None}, "direction"),
            ({"venue": "kraken"}, "venue"),
            ({"timeframe": "2h"}, "timeframe"),
            ({"category": "yolo"}, "category"),
            ({"category": None}, "category"),
            ({"size": 0}, "size"),
            ({"size": -1}, "size"),
            ({"size": "0.02"}, "size"),
            ({"size": True}, "size"),
            ({"size": float("inf")}, "size"),
            ({"target": float("nan")}, "target"),
            ({"target": 0}, "target"),
            ({"stop": 0}, "stop"),
            ({"stop": -5}, "stop"),
            ({"limit_price": -47000.0}, "limit_price"),
            ({"limit_price": float("nan")}, "limit_price"),
            ({"trigger_price": 48000.0}, "entry_type"),  # two entries
            ({"created": "2026-12-09"}, "created"),
            ({"created": None}, "created"),
            ({"id": ""}, "id"),
            ({"symbol": None}, "symbol"),
            ({"exit": {"price": 46000.0,
                       "line": {"anchor1": {"price": 1,
                                            "time_utc": "2026-12-09 00:00"},
                                "anchor2": {"price": 1,
                                            "time_utc": "2026-12-09 04:00"},
                                "log_slope_per_bar": 0.0},
                       "timeframe": "1d"}}, "exit"),
            ({"exit": {"price": -1, "timeframe": "1d"}}, "exit.price"),
            ({"leverage": 0}, "leverage"),
            ({"margin_mode": "cross"}, "margin_mode"),
        ]
        for overrides, field in cases:
            with self.subTest(overrides=overrides):
                errors = store.validate_setup(valid_setup(**overrides))
                self.assertIn(field, fields(errors))

    def test_missing_direction_and_required_fields(self):
        setup = valid_setup()
        for field in ("direction", "venue", "timeframe", "category",
                      "size", "created", "id", "symbol"):
            broken = copy.deepcopy(setup)
            del broken[field]
            with self.subTest(field=field):
                self.assertIn(field,
                              fields(store.validate_setup(broken)))

    def test_all_errors_collected_not_just_first(self):
        errors = store.validate_setup(
            valid_setup(direction="buy", category="yolo", size=-1))
        self.assertEqual(
            sorted(fields(errors)), ["category", "direction", "size"])

    def test_line_anchor_prices_validated(self):
        setup = valid_setup()
        del setup["limit_price"]
        setup["line"] = {
            "kind": "ray", "scale": "log",
            "anchor1": {"price": float("nan"),
                        "time_utc": "2026-12-09 00:00"},
            "anchor2": {"price": 47000.0,
                        "time_utc": "2026-12-09 04:00"},
            "log_slope_per_bar": 0.0}
        self.assertIn("line.anchor1.price",
                      fields(store.validate_setup(setup)))

    def test_line_limit_ibkr_refused(self):
        setup = valid_setup(venue="ibkr", symbol="MES")
        del setup["limit_price"]
        setup["line_limit"] = {
            "kind": "ray", "scale": "log",
            "anchor1": {"price": 7000.0,
                        "time_utc": "2026-12-09 00:00"},
            "anchor2": {"price": 7000.0,
                        "time_utc": "2026-12-09 04:00"},
            "log_slope_per_bar": 0.0}
        self.assertIn("line_limit",
                      fields(store.validate_setup(setup)))


class LoadSetupTests(unittest.TestCase):
    def _write(self, tmp, name, text):
        path = os.path.join(tmp, name)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        return path

    def test_nan_literal_rejected_at_parse(self):
        with tempfile.TemporaryDirectory() as tmp:
            setup = valid_setup()
            text = json.dumps(setup).replace("50000.0", "NaN")
            path = self._write(tmp, "nan.json", text)
            with self.assertRaises(ValueError) as cm:
                store.load_setup(path)
            self.assertIn("NaN", str(cm.exception))

    def test_infinity_literal_rejected_at_parse(self):
        with tempfile.TemporaryDirectory() as tmp:
            setup = valid_setup()
            text = json.dumps(setup).replace("0.02", "Infinity")
            path = self._write(tmp, "inf.json", text)
            with self.assertRaises(ValueError) as cm:
                store.load_setup(path)
            self.assertIn("Infinity", str(cm.exception))

    def test_invalid_setup_raises_structured_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = self._write(
                tmp, "bad.json",
                json.dumps(valid_setup(direction="buy", stop=0)))
            with self.assertRaises(store.SetupValidationError) as cm:
                store.load_setup(path)
            self.assertEqual(
                sorted(fields(cm.exception.errors)),
                ["direction", "stop"])
            self.assertIn("direction", str(cm.exception))

    def test_load_unvalidated_for_repair(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = self._write(
                tmp, "bad.json",
                json.dumps(valid_setup(direction="buy")))
            setup = store.load_setup(path, validate=False)
            self.assertEqual(setup["direction"], "buy")


class DirectionDefenseTests(unittest.TestCase):
    def test_store_helpers_refuse_unknown_direction(self):
        for bad in ("buy", None, "", 42):
            with self.subTest(bad=bad):
                with self.assertRaises(store.SetupError):
                    store.direction_of({"direction": bad})
                with self.assertRaises(store.SetupError):
                    store.closing_side(bad)
                with self.assertRaises(store.SetupError):
                    store.position_side(bad)
        self.assertEqual(store.direction_of({"direction": "Long"}),
                         "long")
        self.assertEqual(store.closing_side("short"), "BUY")
        self.assertEqual(store.position_side("short"), "SELL")

    def test_broker_refuses_unknown_direction_no_order(self):
        signer = RecordingSigner()
        broker = bitunix_broker(signer)
        ctx = make_ctx(now=ter.utc(2026, 12, 9, 18, 1), dry_run=False)
        with self.assertRaises(store.SetupError):
            broker.place_market(ctx, valid_setup(direction="buy"))
        self.assertEqual(signer.calls, [])

    def test_bitunix_checker_refuses_unknown_direction(self):
        setup = {"id": "t", "symbol": "BTCUSDT", "direction": "buy",
                 "timeframe": "30m", "trigger_price": 60500,
                 "created": "2026-11-26T09:45:00+00:00",
                 "watermarks": {}, "exit": None}
        out = run_checker(BITUNIX, setup, {}, expect_exit=1)
        self.assertEqual(out["status"], "error")
        self.assertIn("direction must be long|short", out["reason"])

    def test_ibkr_checker_refuses_unknown_direction(self):
        setup = {"id": "t", "symbol": "MES", "direction": "buy",
                 "timeframe": "1h", "trigger_price": 7250,
                 "created": "2026-11-26T16:15:00+00:00",
                 "watermarks": {}, "exit": None}
        out = run_checker(IBKR, setup, {}, expect_exit=1)
        self.assertEqual(out["status"], "error")
        self.assertIn("direction must be long|short", out["reason"])

    def test_classify_close_refuses_unknown_direction(self):
        with self.assertRaises(ValueError):
            BITUNIX.classify_close("buy", 100.0, 90.0, None)


class MissingTargetTradesTests(unittest.TestCase):
    """A missing target KEY (not just null) is normal no-TP: both
    checkers evaluate, and the monitor places."""

    def test_bitunix_checker_missing_target_key(self):
        setup = {"id": "t", "symbol": "BTCUSDT", "direction": "long",
                 "timeframe": "30m", "trigger_price": 60500,
                 "created": "2026-11-26T09:45:00+00:00",
                 "watermarks": {}, "exit": None}
        base = ter.utc(2026, 11, 26, 9, 0)
        import datetime as dt
        bars = [{"open_utc": base - dt.timedelta(minutes=30 * i),
                 "open": 60534.25, "high": 60534.25, "low": 60534.25,
                 "close": 60534.25} for i in range(3)]
        out = run_checker(BITUNIX, setup, {
            "spot_bars": lambda symbol, timeframe, limit=10,
            end_time_s=None: bars,
            "spot_last_price": lambda symbol: 60534.25,
        })
        self.assertEqual(out["status"], "trigger")
        self.assertIsNone(out["target"])

    def test_ibkr_checker_missing_target_key(self):
        setup = {"id": "t", "symbol": "MES", "direction": "long",
                 "timeframe": "1h", "trigger_price": 7250,
                 "created": "2026-11-26T16:15:00+00:00",
                 "watermarks": {}, "exit": None}
        base = ter.utc(2026, 11, 26, 13, 0)
        import datetime as dt
        bars = []
        for i, close in enumerate((7250.0, 7250.0, 7255.0)):
            open_utc = base + dt.timedelta(hours=i)
            bars.append({"open_ts": int(open_utc.timestamp()),
                         "open": close, "high": close, "low": close,
                         "close": close})
        out = run_checker(IBKR, setup, {
            "resolve_front_month": lambda symbol: (815824257, 5),
            "fetch_1h_bars": lambda conid, period="5d": (bars, 7255.0),
            "fetch_30m_bars": lambda conid, period="1d": (bars, 7255.0),
            "fetch_1d_bars": lambda conid, period="1y": (bars, 7255.0,
                                                         None),
            "fetch_line_bars": lambda conid, line_tf, anchor_ts: bars,
        })
        self.assertEqual(out["status"], "trigger")
        self.assertIsNone(out["target"])


class MonitorRunValidationTests(unittest.TestCase):
    def _run(self, setup, checker_mock=None):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        setup_dir = os.path.join(tmp.name, "setups")
        out_dir = os.path.join(tmp.name, "out")
        bitunix_dir = os.path.join(setup_dir, "bitunix", "setups")
        ibkr_dir = os.path.join(setup_dir, "ibkr", "setups")
        os.makedirs(bitunix_dir)
        os.makedirs(ibkr_dir)
        path = os.path.join(bitunix_dir, setup["id"] + ".json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(setup, f)
        with open(path, "rb") as f:
            before = f.read()
        fb = FakeBroker()
        old = monitor._BROKER_MOCK
        try:
            monitor._BROKER_MOCK = {"bitunix": fb}
            handoff = monitor.run(
                ter.utc(2026, 12, 9, 18, 1), dry_run=False,
                setup_dir=setup_dir, out_dir=out_dir,
                ignore_ibkr_file=os.path.join(tmp.name, "no-flag"),
                bitunix_defaults_file=os.path.join(tmp.name, "no-def"),
                checker_mock=checker_mock or {},
                venue_mock=dict(ter.VENUE_ACCOUNT))
        finally:
            monitor._BROKER_MOCK = old
        with open(path, "rb") as f:
            after = f.read()
        return handoff, fb, before, after

    def test_invalid_direction_flagged_no_order_file_unchanged(self):
        setup = ter.limit_setup(direction="buy")
        handoff, fb, before, after = self._run(setup)
        self.assertEqual(len(handoff["errors"]), 1)
        self.assertIn("direction", handoff["errors"][0]["detail"])
        self.assertNotIn("place_limit", fb.names())
        self.assertNotIn("place_market", fb.names())
        self.assertEqual(before, after)

    def test_missing_target_limit_places(self):
        setup = ter.limit_setup()
        del setup["target"]
        mock = {setup["id"]: ter.checker_out("no_trigger", 48000.0)}
        handoff, fb, _before, _after = self._run(setup, mock)
        self.assertEqual(handoff["errors"], [])
        self.assertIn("place_limit", fb.names())

    def test_invalid_in_trade_flagged_while_venue_offline(self):
        # Blindness/offline must not hide an invalid file, and the
        # unverified-LIVE rendering must not crash or invent a side.
        setup = valid_setup(direction="buy", status="in_trade",
                            position_id="pos-1", entry_price=48000.0)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        setup_dir = os.path.join(tmp.name, "setups")
        bitunix_dir = os.path.join(setup_dir, "bitunix", "setups")
        os.makedirs(bitunix_dir)
        os.makedirs(os.path.join(setup_dir, "ibkr", "setups"))
        with open(os.path.join(bitunix_dir, setup["id"] + ".json"),
                  "w", encoding="utf-8") as f:
            json.dump(setup, f)
        handoff = monitor.run(
            ter.utc(2026, 12, 9, 18, 1), dry_run=True,
            setup_dir=setup_dir, out_dir=os.path.join(tmp.name, "out"),
            force_down="bitunix",
            ignore_ibkr_file=os.path.join(tmp.name, "no-flag"),
            bitunix_defaults_file=os.path.join(tmp.name, "no-def"),
            checker_mock={}, venue_mock=dict(ter.VENUE_ACCOUNT))
        self.assertEqual(len(handoff["errors"]), 1)
        self.assertIn("direction", handoff["errors"][0]["detail"])
        self.assertIn("LIVE", handoff["report"] or "")


class EditRepairTests(unittest.TestCase):
    def _edit(self, setup, sets):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = os.path.join(tmp.name, "s.json")
        lock_dir = os.path.join(tmp.name, "state")
        os.makedirs(lock_dir)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(setup, f)
        with open(path, "rb") as f:
            before = f.read()
        code, out = edit_setup.edit_setup(
            path, sets, [], now=ter.utc(2026, 12, 11, 22, 0),
            brokers={"bitunix": FakeBroker(), "ibkr": FakeBroker()},
            lock_dir=lock_dir, lock_timeout=0.2)
        with open(path, "rb") as f:
            after = f.read()
        return code, out, before, after, path

    def test_edit_can_repair_invalid_category(self):
        code, out, _b, _a, path = self._edit(
            valid_setup(category="yolo"), [("category", "reps")])
        self.assertEqual(code, 0, out)
        self.assertEqual(store.load_setup(path)["category"], "reps")

    def test_edit_leaving_setup_invalid_refused_unchanged(self):
        code, out, before, after, _p = self._edit(
            valid_setup(direction="buy"), [("target", 51000.0)])
        self.assertEqual(code, 1, out)
        self.assertIn("direction", out["reason"])
        self.assertEqual(before, after)


if __name__ == "__main__":
    unittest.main(verbosity=2)
