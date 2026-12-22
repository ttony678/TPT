import datetime as dt
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _harness import (load_checker, load_monitor, make_ctx, run_checker)

monitor = load_monitor()
import setup as store  # noqa: E402  (lib/setup.py, the Store + Setup)
BITUNIX = load_checker("bitunix")
IBKR = load_checker("ibkr")


def run_main(mod, setup, patches=None, expect_exit=None):
    """Run a checker's main() on `setup` (a dict) with `patches`
    applied. Returns (exit_code, parsed_json). Exit 0 is a normal run;
    a test that expects an error exit passes expect_exit=1."""
    return run_checker(mod, setup, patches, expect_exit=expect_exit,
                       return_code=True)


def run_anchor_check(mod, setup, expect_exit=None):
    """Run a checker's --anchor-check on `setup` (a dict). Returns
    (exit_code, parsed_json). No fetch patching needed for a price
    entry (no line): it returns anchor_ok early. A test that expects
    a refusal passes expect_exit=1."""
    return run_checker(mod, setup, None, expect_exit=expect_exit,
                       anchor_check=True, return_code=True)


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


def bitunix_bars(newest_close=60000.0, timeframe="30m"):
    # Bars spaced at the requested timeframe (Batch G item 22:
    # the checker refuses non-contiguous bars, so a fake that
    # returns 30m bars for a 4h exit fetch is not a venue double).
    step = {"30m": 30, "1h": 60, "4h": 240, "1d": 1440}[timeframe]
    # Grid-aligned base (ADR-0031: off-grid opens are refused, so a
    # venue double must sit on the UTC grid for its timeframe).
    base = dt.datetime(2026, 12, 3, 8, 0, tzinfo=dt.timezone.utc)
    if timeframe == "1d":
        base = dt.datetime(2026, 12, 3, 0, 0, tzinfo=dt.timezone.utc)
    bars = []
    for i, close in enumerate((newest_close, 60000.0, 60000.0)):
        open_utc = base - dt.timedelta(minutes=step * i)
        bars.append({"open_utc": open_utc, "open": close, "high": close,
                     "low": close, "close": close})
    return bars


BITUNIX_PATCHES = {
    "spot_bars": lambda symbol, timeframe, limit=10,
    end_time_s=None: bitunix_bars(timeframe=timeframe),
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
            {"file": "x.jpg", "role": "screenshot"}]), BITUNIX_PATCHES,
            expect_exit=1)
        self.assertEqual(code, 1)
        self.assertEqual(out["status"], "error")
        self.assertIn("images[].role", out["reason"])

    def test_bitunix_main_rejects_bad_shape(self):
        code, out = run_main(BITUNIX, bitunix_price_setup(images=[
            {"file": "sub/x.jpg", "role": "review"}]), BITUNIX_PATCHES,
            expect_exit=1)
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
            images=[{"file": "x.jpg", "role": "photo"}]),
            expect_exit=1)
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
            {"file": "x.jpg", "role": "screenshot"}]), IBKR_PATCHES,
            expect_exit=1)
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
            {"file": "x.jpg", "role": "review", "label": 42}]),
            expect_exit=1)
        self.assertEqual(code, 1)
        self.assertEqual(out["status"], "anchor_refused")
        self.assertIn("images[].label", out["reason"])

    def test_ibkr_anchor_check_accepts_good_images(self):
        code, out = run_anchor_check(IBKR, ibkr_price_setup(
            images=good_images()))
        self.assertEqual(code, 0)
        self.assertEqual(out["status"], "anchor_ok")


# ------------------------------------------------------------------- archive

class ArchiveMoveTests(unittest.TestCase):
    """A listed image moves to completed/ with the setup; a missing
    listed image does not block the archive."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.setup_dir = os.path.join(self.tmp.name, "setups")
        self.out_dir = os.path.join(self.tmp.name, "out")
        self.bitunix_dir = os.path.join(
            self.setup_dir, "bitunix", "setups")
        os.makedirs(os.path.join(self.setup_dir, "ibkr", "setups"))
        os.makedirs(self.bitunix_dir)
        # Per-run mocks (Dec 10): passed to monitor.run(), carried on
        # the RunContext.
        self.checker_mock = {
            "aaa-btc-short-test": {"status": "no_trigger",
                                   "now_price": 59000.0},
        }
        self.venue_mock = {
            "GET /api/v1/futures/account": {
                "code": 0, "data": {"marginCoin": "USDT"}},
            "GET /iserver/accounts": {
                "accounts": ["DUA190049"], "isPaper": True,
                "selectedAccount": "DUA190049"},
        }

    def tearDown(self):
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
            "category": "thesis",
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
                                               "no-such-defaults"),
            checker_mock=self.checker_mock, venue_mock=self.venue_mock)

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
        ctx = make_ctx()
        path = os.path.join(self.bitunix_dir, "aaa-btc-short-test.json")
        with open(path) as f:
            setup = json.load(f)
        store.move_setup_images(path, setup, True, ctx,
                                  "aaa-btc-short-test")
        self.assertEqual(ctx.dry_run_actions, [{
            "setup_id": "aaa-btc-short-test",
            "action": "move image aaa-btc-short-test-review-4h-fvg.jpg "
                      "to completed/"}])
        self.assertTrue(os.path.isfile(os.path.join(
            self.bitunix_dir, "aaa-btc-short-test-review-4h-fvg.jpg")))
        self.assertFalse(os.path.exists(os.path.join(
            self.bitunix_dir, "completed",
            "aaa-btc-short-test-review-4h-fvg.jpg")))

    def test_bad_filename_is_skipped_not_followed(self):
        self._write_setup(with_image_file=True)
        ctx = make_ctx()
        path = os.path.join(self.bitunix_dir, "aaa-btc-short-test.json")
        with open(path) as f:
            setup = json.load(f)
        setup["images"] = [{"file": "../escape.jpg", "role": "review"}]
        store.move_setup_images(path, setup, False, ctx,
                                  "aaa-btc-short-test")
        self.assertFalse(os.path.exists(os.path.join(
            self.bitunix_dir, "completed", "escape.jpg")))
        self.assertTrue(any("not a plain filename" in m
                            for m in ctx.log_lines))


if __name__ == "__main__":
    unittest.main(verbosity=2)
