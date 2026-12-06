#!/usr/bin/env python3
"""Unit tests for images associated with trades (Dec 3, 2026).

Motivation: the XAG short closed Dec 3 at -31.11 USDT and its review
references a 4h FVG screenshot the user sent in chat; the XRP short's
breakout-candle retrace is the same kind of record. Trades carry chart
screenshots in the setup file's `images` list, the image files sit next
to the setup file, and the monitor moves them to `completed/` with the
JSON when the setup archives.

Covered here:
  1. Checker validation (both checkers): good and bad `images` values,
     via the validator directly and wired through main() and
     --anchor-check. Missing field is fine (old files carry no images).
     No file-exists check in the checkers: a missing file must not
     spam the monitor every 30 minutes.
  2. The archive move: a listed image moves with the setup to
     `completed/`; a missing listed image does not block the archive
     (the JSON archives anyway and the missing file is noted in the run
     log); a dry-run records the move as a would-action and moves
     nothing.

The checker main() tests run the real main() in-process with the fetch
layer monkey-patched to canned bars (no live API), following the
pattern of tests/test_checkers_no_target.py. The anchor-check tests
use a price-entry setup (no line), which returns anchor_ok early with
no fetch. The archive tests run the monitor in-process on a temp setup
dir, driving a watching setup past max_wait so it expires (a terminal
status that archives without any order flow).

Run from the trading goal dir:
    python3 tests/test_trade_images.py
"""
import contextlib
import datetime as dt
import importlib.util
import io
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "bin"))

import monitor

HERE = os.path.dirname(os.path.abspath(__file__))
BITUNIX_CHECKER = os.path.join(
    os.path.expanduser("~"), "workspace", "custom-connectors",
    "custom.bitunix", "bin", "check_setup.py")
IBKR_CHECKER = os.path.join(
    os.path.expanduser("~"), "workspace", "custom-connectors",
    "custom.ibkr", "bin", "check_setup.py")


def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


BITUNIX = load_module("bitunix_checker_images", BITUNIX_CHECKER)
IBKR = load_module("ibkr_checker_images", IBKR_CHECKER)


def run_main(mod, setup, patches=None):
    """Run a checker's main() on `setup` (a dict) with `patches`
    applied. Returns (exit_code, parsed_json). Exit 0 is a normal run;
    exit 1 is err() (SystemExit)."""
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
        json.dump(setup, f)
        path = f.name
    saved_argv = sys.argv
    saved = {}
    try:
        for name, fn in (patches or {}).items():
            saved[name] = getattr(mod, name)
            setattr(mod, name, fn)
        sys.argv = ["check_setup.py", path]
        buf = io.StringIO()
        code = 0
        with contextlib.redirect_stdout(buf):
            try:
                mod.main()
            except SystemExit as e:
                code = e.code
        return code, json.loads(buf.getvalue())
    finally:
        for name, fn in saved.items():
            setattr(mod, name, fn)
        sys.argv = saved_argv
        os.unlink(path)


def run_anchor_check(mod, setup):
    """Run a checker's --anchor-check on `setup` (a dict). Returns
    (exit_code, parsed_json). No fetch patching needed for a price
    entry (no line): it returns anchor_ok early."""
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
        json.dump(setup, f)
        path = f.name
    saved_argv = sys.argv
    try:
        sys.argv = ["check_setup.py", "--anchor-check", path]
        buf = io.StringIO()
        code = None
        with contextlib.redirect_stdout(buf):
            try:
                mod.main()
            except SystemExit as e:
                code = e.code
        return code, json.loads(buf.getvalue())
    finally:
        sys.argv = saved_argv
        os.unlink(path)


def bitunix_price_setup(**overrides):
    setup = {
        "id": "test-images", "symbol": "BTCUSDT", "direction": "short",
        "timeframe": "30m", "trigger_price": 59500, "target": 57750,
        "created": "2026-12-03T09:45:00+00:00", "watermarks": {},
        # Newest close 60000 is above the 59500 trigger (short: no
        # trigger) and below the 61000 exit (no hit).
        "exit": {"price": 61000, "timeframe": "4h"},
    }
    setup.update(overrides)
    return setup


def bitunix_bars(newest_close=60000.0):
    base = dt.datetime(2026, 12, 3, 9, 0, tzinfo=dt.timezone.utc)
    bars = []
    for i, close in enumerate((newest_close, 60000.0, 60000.0)):
        open_utc = base - dt.timedelta(minutes=30 * i)
        bars.append({"open_utc": open_utc, "open": close, "high": close,
                     "low": close, "close": close})
    return bars


BITUNIX_PATCHES = {
    "spot_bars": lambda symbol, timeframe, limit=10,
    end_time_s=None: bitunix_bars(),
    "spot_last_price": lambda symbol: 60000.0,
}


def ibkr_price_setup(**overrides):
    setup = {
        "id": "test-images", "symbol": "MES", "direction": "short",
        "timeframe": "1h", "trigger_price": 7200, "target": 7150,
        "created": "2026-12-03T16:15:00+00:00", "watermarks": {},
        # Newest close 7240 is above the 7200 trigger (short: no
        # trigger) and below the 7250 exit (no hit).
        "exit": {"price": 7250, "timeframe": "1h"},
    }
    setup.update(overrides)
    return setup


def ibkr_bars(newest_close=7240.0):
    base = dt.datetime(2026, 12, 3, 13, 0, tzinfo=dt.timezone.utc)
    bars = []
    for i, close in enumerate((7180.0, 7180.0, newest_close)):
        open_utc = base + dt.timedelta(hours=i)
        bars.append({"open_ts": int(open_utc.timestamp()),
                     "open": close, "high": close, "low": close,
                     "close": close})
    return bars


IBKR_PATCHES = {
    "resolve_front_month": lambda symbol: (815824257, 5),
    "fetch_1h_bars": lambda conid, period="5d": (ibkr_bars(), 7240.0),
    "fetch_30m_bars": lambda conid, period="1d": (ibkr_bars(), 7240.0),
    "fetch_1d_bars": lambda conid, period="1y": (ibkr_bars(), 7240.0, None),
    "fetch_line_bars": lambda conid, line_tf, anchor_ts: ibkr_bars(),
}


def good_images():
    return [
        {"file": "test-images-review-4h-fvg.jpg", "role": "review",
         "label": "4h FVG that failed, price went straight over it",
         "added_at": "2026-12-03T21:46:39-08:00"},
        {"file": "test-images-creation-chart.png", "role": "creation",
         "label": "setup chart at creation",
         "added_at": "2026-12-03T09:45:00-08:00"},
    ]


# ---------------------------------------------------------------- validation

class ValidateImagesTests(unittest.TestCase):
    """The validator itself, on both checkers (identical logic)."""

    def test_missing_is_fine(self):
        for mod in (BITUNIX, IBKR):
            self.assertIsNone(mod.validate_images({}))
            self.assertIsNone(mod.validate_images({"images": None}))

    def test_good_images(self):
        for mod in (BITUNIX, IBKR):
            self.assertIsNone(mod.validate_images(
                {"images": good_images()}))
            # An empty list is fine, and label/added_at are optional.
            self.assertIsNone(mod.validate_images({"images": []}))
            self.assertIsNone(mod.validate_images({"images": [
                {"file": "x.jpg", "role": "entry"}]}))
            for role in ("creation", "entry", "close", "review"):
                self.assertIsNone(mod.validate_images({"images": [
                    {"file": "x.jpg", "role": role}]}), role)

    def test_bad_shape(self):
        for mod in (BITUNIX, IBKR):
            for images in (
                    "x.jpg",
                    42,
                    {"file": "x.jpg", "role": "review"},
                    ["x.jpg"],
                    [42],
                    [{"role": "review"}],
                    [{"file": "", "role": "review"}],
                    [{"file": 42, "role": "review"}],
                    [{"file": "sub/x.jpg", "role": "review"}],
                    [{"file": "..\\x.jpg", "role": "review"}],
                    [{"file": "..", "role": "review"}],
                    [{"file": "x.jpg", "role": "review", "label": 42}],
                    [{"file": "x.jpg", "role": "review",
                      "added_at": 20261203}]):
                err = mod.validate_images({"images": images})
                self.assertIsNotNone(err, images)
                self.assertIn("images", err)

    def test_bad_role(self):
        for mod in (BITUNIX, IBKR):
            for role in ("screenshot", "REVIEW", "", None, 5, ["review"]):
                err = mod.validate_images({"images": [
                    {"file": "x.jpg", "role": role}]})
                self.assertIsNotNone(err, role)
                self.assertIn("images[].role", err)

    def test_missing_file_is_not_an_error(self):
        # No file-exists check in the checkers: a missing file must
        # not spam the monitor every 30 minutes.
        for mod in (BITUNIX, IBKR):
            self.assertIsNone(mod.validate_images({"images": [
                {"file": "does-not-exist.jpg", "role": "review"}]}))


class CheckerWiringTests(unittest.TestCase):
    """Validation wired through main() and --anchor-check."""

    def test_bitunix_main_rejects_bad_role(self):
        code, out = run_main(BITUNIX, bitunix_price_setup(images=[
            {"file": "x.jpg", "role": "screenshot"}]), BITUNIX_PATCHES)
        self.assertEqual(code, 1)
        self.assertEqual(out["status"], "error")
        self.assertIn("images[].role", out["reason"])

    def test_bitunix_main_rejects_bad_shape(self):
        code, out = run_main(BITUNIX, bitunix_price_setup(images=[
            {"file": "sub/x.jpg", "role": "review"}]), BITUNIX_PATCHES)
        self.assertEqual(code, 1)
        self.assertEqual(out["status"], "error")
        self.assertIn("images[].file", out["reason"])

    def test_bitunix_main_accepts_good_images(self):
        code, out = run_main(BITUNIX, bitunix_price_setup(
            images=good_images()), BITUNIX_PATCHES)
        self.assertEqual(code, 0)
        self.assertEqual(out["status"], "no_trigger")

    def test_bitunix_main_accepts_missing_images(self):
        code, out = run_main(BITUNIX, bitunix_price_setup(),
                             BITUNIX_PATCHES)
        self.assertEqual(code, 0)
        self.assertEqual(out["status"], "no_trigger")

    def test_bitunix_anchor_check_rejects_bad_role(self):
        code, out = run_anchor_check(BITUNIX, bitunix_price_setup(
            images=[{"file": "x.jpg", "role": "photo"}]))
        self.assertEqual(code, 1)
        self.assertEqual(out["status"], "anchor_refused")
        self.assertIn("images[].role", out["reason"])

    def test_bitunix_anchor_check_accepts_good_images(self):
        code, out = run_anchor_check(BITUNIX, bitunix_price_setup(
            images=good_images()))
        self.assertEqual(code, 0)
        self.assertEqual(out["status"], "anchor_ok")

    def test_ibkr_main_rejects_bad_role(self):
        code, out = run_main(IBKR, ibkr_price_setup(images=[
            {"file": "x.jpg", "role": "screenshot"}]), IBKR_PATCHES)
        self.assertEqual(code, 1)
        self.assertEqual(out["status"], "error")
        self.assertIn("images[].role", out["reason"])

    def test_ibkr_main_accepts_good_images(self):
        code, out = run_main(IBKR, ibkr_price_setup(
            images=good_images()), IBKR_PATCHES)
        self.assertEqual(code, 0)
        self.assertEqual(out["status"], "no_trigger")

    def test_ibkr_anchor_check_rejects_bad_shape(self):
        code, out = run_anchor_check(IBKR, ibkr_price_setup(images=[
            {"file": "x.jpg", "role": "review", "label": 42}]))
        self.assertEqual(code, 1)
        self.assertEqual(out["status"], "anchor_refused")
        self.assertIn("images[].label", out["reason"])

    def test_ibkr_anchor_check_accepts_good_images(self):
        code, out = run_anchor_check(IBKR, ibkr_price_setup(
            images=good_images()))
        self.assertEqual(code, 0)
        self.assertEqual(out["status"], "anchor_ok")


# ------------------------------------------------------------------- archive

class _StubCtx:
    """Minimal stand-in for the monitor's RunContext: only log() and
    would() are used by move_setup_images."""

    def __init__(self):
        self.logs = []
        self.woulds = []

    def log(self, msg):
        self.logs.append(msg)

    def would(self, sid, action):
        self.woulds.append((sid, action))


class ArchiveMoveTests(unittest.TestCase):
    """A listed image moves to completed/ with the setup; a missing
    listed image does not block the archive."""

    def setUp(self):
        self._old_checker = monitor._CHECKER_MOCK
        self._old_venue = monitor._VENUE_MOCK
        self.tmp = tempfile.TemporaryDirectory()
        self.setup_dir = os.path.join(self.tmp.name, "setups")
        self.out_dir = os.path.join(self.tmp.name, "out")
        self.bitunix_dir = os.path.join(
            self.setup_dir, "bitunix", "setups")
        os.makedirs(os.path.join(self.setup_dir, "ibkr", "setups"))
        os.makedirs(self.bitunix_dir)
        monitor._CHECKER_MOCK = {
            "aaa-btc-short-test": {"status": "no_trigger",
                                   "now_price": 59000.0},
        }
        monitor._VENUE_MOCK = {
            "GET /api/v1/futures/account": {
                "code": 0, "data": {"marginCoin": "USDT"}},
            "GET /iserver/accounts": {
                "accounts": ["DUA190049"], "isPaper": True,
                "selectedAccount": "DUA190049"},
        }

    def tearDown(self):
        monitor._CHECKER_MOCK = self._old_checker
        monitor._VENUE_MOCK = self._old_venue
        self.tmp.cleanup()

    def _write_setup(self, with_image_file=True):
        setup = {
            "id": "aaa-btc-short-test", "venue": "bitunix",
            "symbol": "BTCUSDT", "direction": "short",
            "timeframe": "30m", "trigger_price": 59500,
            "target": 57750, "exit": {"price": 61984, "timeframe": "4h"},
            "stop": "none", "size": 0.0004,
            # Created Nov 30, past the 2-day max_wait at the run time
            # below, so the setup expires (terminal, archives).
            "created": "2026-11-30T10:00:00-08:00",
            "max_wait": "2 days", "status": "watching",
            "images": [
                {"file": "aaa-btc-short-test-review-4h-fvg.jpg",
                 "role": "review",
                 "label": "4h FVG that failed",
                 "added_at": "2026-12-03T10:00:00-08:00"}],
            "watermarks": {},
        }
        with open(os.path.join(self.bitunix_dir,
                               "aaa-btc-short-test.json"),
                  "w", encoding="utf-8") as f:
            json.dump(setup, f)
        if with_image_file:
            with open(os.path.join(
                    self.bitunix_dir,
                    "aaa-btc-short-test-review-4h-fvg.jpg"),
                    "wb") as f:
                f.write(b"fake-jpg-bytes")

    def _run(self):
        return monitor.run(
            dt.datetime(2026, 12, 3, 18, 31, tzinfo=dt.timezone.utc),
            dry_run=False, setup_dir=self.setup_dir, out_dir=self.out_dir,
            ignore_ibkr_file=os.path.join(self.tmp.name, "no-such-flag"),
            bitunix_defaults_file=os.path.join(self.tmp.name,
                                               "no-such-defaults"))

    def test_listed_image_moves_with_setup(self):
        self._write_setup(with_image_file=True)
        handoff = self._run()
        completed = os.path.join(self.bitunix_dir, "completed")
        self.assertTrue(os.path.isfile(os.path.join(
            completed, "aaa-btc-short-test.json")))
        self.assertTrue(os.path.isfile(os.path.join(
            completed, "aaa-btc-short-test-review-4h-fvg.jpg")))
        self.assertFalse(os.path.exists(os.path.join(
            self.bitunix_dir, "aaa-btc-short-test.json")))
        self.assertFalse(os.path.exists(os.path.join(
            self.bitunix_dir, "aaa-btc-short-test-review-4h-fvg.jpg")))
        # The archived record keeps the images list.
        with open(os.path.join(completed,
                               "aaa-btc-short-test.json")) as f:
            archived = json.load(f)
        self.assertEqual(archived["status"], "expired")
        self.assertEqual(len(archived["images"]), 1)
        self.assertIn("Expired", handoff["report"] or "")

    def test_missing_listed_image_does_not_block_archive(self):
        self._write_setup(with_image_file=False)
        handoff = self._run()
        completed = os.path.join(self.bitunix_dir, "completed")
        self.assertTrue(os.path.isfile(os.path.join(
            completed, "aaa-btc-short-test.json")))
        with open(os.path.join(completed,
                               "aaa-btc-short-test.json")) as f:
            archived = json.load(f)
        self.assertEqual(archived["status"], "expired")
        # The missing file is noted in the run log, and the run
        # completed without error.
        with open(handoff["log_path"]) as f:
            log = f.read()
        self.assertIn("aaa-btc-short-test-review-4h-fvg.jpg", log)
        self.assertIn("missing", log)
        self.assertEqual(handoff["errors"], [])

    def test_dry_run_records_would_action_and_moves_nothing(self):
        self._write_setup(with_image_file=True)
        ctx = _StubCtx()
        path = os.path.join(self.bitunix_dir, "aaa-btc-short-test.json")
        with open(path) as f:
            setup = json.load(f)
        monitor.move_setup_images(path, setup, True, ctx,
                                  "aaa-btc-short-test")
        self.assertEqual(ctx.woulds, [(
            "aaa-btc-short-test",
            "move image aaa-btc-short-test-review-4h-fvg.jpg "
            "to completed/")])
        self.assertTrue(os.path.isfile(os.path.join(
            self.bitunix_dir, "aaa-btc-short-test-review-4h-fvg.jpg")))
        self.assertFalse(os.path.exists(os.path.join(
            self.bitunix_dir, "completed",
            "aaa-btc-short-test-review-4h-fvg.jpg")))

    def test_bad_filename_is_skipped_not_followed(self):
        self._write_setup(with_image_file=True)
        ctx = _StubCtx()
        path = os.path.join(self.bitunix_dir, "aaa-btc-short-test.json")
        with open(path) as f:
            setup = json.load(f)
        setup["images"] = [{"file": "../escape.jpg", "role": "review"}]
        monitor.move_setup_images(path, setup, False, ctx,
                                  "aaa-btc-short-test")
        self.assertFalse(os.path.exists(os.path.join(
            self.bitunix_dir, "completed", "escape.jpg")))
        self.assertTrue(any("not a plain filename" in m
                            for m in ctx.logs))


if __name__ == "__main__":
    unittest.main(verbosity=2)
