import datetime as dt
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _harness import (load_checker, load_monitor, run_checker)

monitor = load_monitor()
import report  # noqa: E402  (lib/report.py, the Reporter)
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
        "id": "test-categories", "symbol": "BTCUSDT", "direction": "short",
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
        "id": "test-categories", "symbol": "MES", "direction": "short",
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


# ---------------------------------------------------------------- validation

class ValidateCategoryReviewTests(unittest.TestCase):
    """The validator itself, on both checkers (identical logic)."""

    def test_missing_both_is_fine(self):
        for mod in (BITUNIX, IBKR):
            self.assertIsNone(mod.validate_category_review({}))
            self.assertIsNone(mod.validate_category_review(
                {"category": None, "review": None}))

    def test_good_category(self):
        for mod in (BITUNIX, IBKR):
            for cat in ("thesis", "reps"):
                self.assertIsNone(
                    mod.validate_category_review({"category": cat}))

    def test_bad_category(self):
        for mod in (BITUNIX, IBKR):
            for cat in ("long_term", "THESIS", "Thesis", "", 5, ["thesis"]):
                err = mod.validate_category_review({"category": cat})
                self.assertIsNotNone(err, cat)
                self.assertIn("category", err)

    def test_good_review(self):
        for mod in (BITUNIX, IBKR):
            for review in (
                    {"direction": "right", "exit": "too_tight"},
                    {"direction": "wrong", "exit": "right"},
                    {"direction": "right", "exit": "too_wide",
                     "note": "dumped to 52.6k after the exit fired"},
                    {"direction": "wrong", "exit": "too_tight", "note": ""}):
                self.assertIsNone(mod.validate_category_review(
                    {"review": review}), review)

    def test_bad_review(self):
        for mod in (BITUNIX, IBKR):
            for review in (
                    "good",
                    {"direction": "correct", "exit": "right"},
                    {"direction": "right", "exit": "tight"},
                    {"direction": "right"},
                    {"exit": "right"},
                    {},
                    {"direction": "right", "exit": "right", "note": 42}):
                err = mod.validate_category_review({"review": review})
                self.assertIsNotNone(err, review)
                self.assertIn("review", err)

    def test_good_category_and_review_together(self):
        for mod in (BITUNIX, IBKR):
            self.assertIsNone(mod.validate_category_review({
                "category": "thesis",
                "review": {"direction": "right", "exit": "too_tight"}}))


class CheckerWiringTests(unittest.TestCase):
    """Validation wired through main() and --anchor-check."""

    def test_bitunix_main_rejects_bad_category(self):
        code, out = run_main(BITUNIX, bitunix_price_setup(
            category="long_term"), BITUNIX_PATCHES, expect_exit=1)
        self.assertEqual(code, 1)
        self.assertEqual(out["status"], "error")
        self.assertIn("category", out["reason"])

    def test_bitunix_main_accepts_good_category_and_review(self):
        code, out = run_main(BITUNIX, bitunix_price_setup(
            category="thesis",
            review={"direction": "right", "exit": "too_tight"}),
            BITUNIX_PATCHES)
        self.assertEqual(code, 0)
        self.assertEqual(out["status"], "no_trigger")

    def test_bitunix_main_accepts_missing_category(self):
        code, out = run_main(BITUNIX, bitunix_price_setup(),
                             BITUNIX_PATCHES)
        self.assertEqual(code, 0)
        self.assertEqual(out["status"], "no_trigger")

    def test_bitunix_main_rejects_bad_review(self):
        code, out = run_main(BITUNIX, bitunix_price_setup(
            review={"direction": "right", "exit": "tight"}),
            BITUNIX_PATCHES, expect_exit=1)
        self.assertEqual(code, 1)
        self.assertEqual(out["status"], "error")
        self.assertIn("review.exit", out["reason"])

    def test_bitunix_anchor_check_rejects_bad_category(self):
        code, out = run_anchor_check(BITUNIX, bitunix_price_setup(
            category="hold"), expect_exit=1)
        self.assertEqual(code, 1)
        self.assertEqual(out["status"], "anchor_refused")
        self.assertIn("category", out["reason"])

    def test_bitunix_anchor_check_accepts_good_fields(self):
        code, out = run_anchor_check(BITUNIX, bitunix_price_setup(
            category="reps",
            review={"direction": "wrong", "exit": "right"}))
        self.assertEqual(code, 0)
        self.assertEqual(out["status"], "anchor_ok")

    def test_ibkr_main_rejects_bad_category(self):
        code, out = run_main(IBKR, ibkr_price_setup(category="thesis!"),
                             IBKR_PATCHES, expect_exit=1)
        self.assertEqual(code, 1)
        self.assertEqual(out["status"], "error")
        self.assertIn("category", out["reason"])

    def test_ibkr_main_accepts_good_category_and_review(self):
        code, out = run_main(IBKR, ibkr_price_setup(
            category="reps",
            review={"direction": "wrong", "exit": "too_wide"}),
            IBKR_PATCHES)
        self.assertEqual(code, 0)
        self.assertEqual(out["status"], "no_trigger")

    def test_ibkr_anchor_check_rejects_bad_review(self):
        code, out = run_anchor_check(IBKR, ibkr_price_setup(
            review={"direction": "right", "exit": "wide"}), expect_exit=1)
        self.assertEqual(code, 1)
        self.assertEqual(out["status"], "anchor_refused")
        self.assertIn("review.exit", out["reason"])

    def test_ibkr_anchor_check_accepts_good_fields(self):
        code, out = run_anchor_check(IBKR, ibkr_price_setup(
            category="thesis"))
        self.assertEqual(code, 0)
        self.assertEqual(out["status"], "anchor_ok")


# ---------------------------------------------------------------- guard

class ThesisExitGuardTests(unittest.TestCase):
    """The creation-time guard: a thesis exit is too tight when it
    fires before price reaches the structural invalidation the user
    named."""

    def test_btc_shorts_dec_3(self):
        # The motivating case: short, exit 4h close above 59,500,
        # invalidation the FVG top at 61,984. The exit fires on chop
        # well below the level that would prove the thesis wrong.
        self.assertTrue(report.thesis_exit_too_tight("short", 59500, 61984))

    def test_short_exit_at_invalidation_is_not_tight(self):
        self.assertFalse(report.thesis_exit_too_tight("short", 61984, 61984))

    def test_short_exit_beyond_invalidation_is_not_tight(self):
        self.assertFalse(report.thesis_exit_too_tight("short", 63000, 61984))

    def test_long_exit_above_invalidation_is_tight(self):
        self.assertTrue(report.thesis_exit_too_tight("long", 59000, 57000))

    def test_long_exit_at_invalidation_is_not_tight(self):
        self.assertFalse(report.thesis_exit_too_tight("long", 57000, 57000))

    def test_long_exit_below_invalidation_is_not_tight(self):
        self.assertFalse(report.thesis_exit_too_tight("long", 55000, 57000))

    def test_direction_case_insensitive(self):
        self.assertTrue(report.thesis_exit_too_tight("SHORT", 59500, 61984))
        self.assertTrue(report.thesis_exit_too_tight("Long", 59000, 57000))


# ---------------------------------------------------------------- rendering

def live_entry(**overrides):
    entry = {
        "ticker": "BTC", "direction": "short", "venue": "Bitunix",
        "setup_id": "btc-short-20261129", "entry": 60130.6,
        "tp": 57750, "sl": None, "exit": "4h close above 59500",
        "unrealized": -1.23, "unrealized_unit": "USDT",
        "now_price": 59000.0, "leverage": 50,
    }
    entry.update(overrides)
    return entry


def wait_entry(**overrides):
    entry = {
        "ticker": "BTC", "direction": "short", "venue": "Bitunix",
        "setup_id": "btc-short-20261129", "wait_kind": "price",
        "trigger": "4h close below 59500", "limit": 59500,
        "tp": 57750, "exit": "4h close above 61984",
        "now_price": 59000.0,
    }
    entry.update(overrides)
    return entry


def closed_entry(**overrides):
    entry = {
        "ticker": "BTC", "direction": "short", "venue": "Bitunix",
        "setup_id": "btc-short-20261129", "entry": 60130.6,
        "close": 59512.4, "realized": -0.85, "realized_unit": "USDT",
    }
    entry.update(overrides)
    return entry


class RenderCategoryTests(unittest.TestCase):
    """No category suffix on live and waiting block headers (revert,
    Dec 3 21:51 PT: the periodic monitoring message format never
    changes without his word). The category lives in the setup file
    only; the report renders the old format even when it is present."""

    def test_live_header_with_leverage_ignores_category(self):
        block = report.render_block(
            live_entry(category="thesis"), "live")
        self.assertIn("**BTC short — Bitunix, 50x**", block)
        self.assertNotIn("(thesis)", block)

    def test_live_header_reps_no_leverage_ignores_category(self):
        block = report.render_block(
            live_entry(category="reps", leverage=None), "live")
        self.assertIn("**BTC short — Bitunix**", block)
        self.assertNotIn("(reps)", block)

    def test_live_header_no_category_unchanged(self):
        block = report.render_block(live_entry(), "live")
        self.assertIn("**BTC short — Bitunix, 50x**", block)
        self.assertNotIn("thesis", block)
        self.assertNotIn("reps", block)

    def test_live_header_invalid_category_no_suffix(self):
        # The checker is the enforcement point; the renderer never
        # prints a category value in the header.
        block = report.render_block(
            live_entry(category="long_term"), "live")
        self.assertIn("**BTC short — Bitunix, 50x**", block)
        self.assertNotIn("long_term", block)

    def test_wait_header_ignores_category(self):
        block = report.render_block(
            wait_entry(category="thesis"), "wait")
        self.assertIn("**BTC short — Bitunix (waiting)**", block)
        self.assertNotIn("(thesis)", block)
        self.assertIn("Trigger: 4h close below 59500", block)

    def test_wait_header_no_category_unchanged(self):
        block = report.render_block(wait_entry(), "wait")
        self.assertIn("**BTC short — Bitunix (waiting)**", block)
        self.assertNotIn("thesis", block)

    def test_skip_and_error_headers_unchanged(self):
        entry = {"ticker": "BTC", "direction": "short", "venue": "Bitunix",
                 "setup_id": "btc-short-20261129", "trigger": "x",
                 "target": 57750, "current": 59000.0, "reason": "Expired",
                 "category": "thesis"}
        skip = report.render_block(entry, "skip")
        self.assertIn("**BTC short — Bitunix**", skip)
        self.assertNotIn("thesis", skip)
        error = report.render_block(entry, "error")
        self.assertIn("**BTC short — Bitunix (error)**", error)
        self.assertNotIn("thesis", error)


class RenderReviewTests(unittest.TestCase):
    """No Review line on closed blocks (revert, Dec 3 21:51 PT).
    A closed block is Entry / Close / Realized only, even when the
    setup carries a review; the review lives in the file only."""

    def test_closed_block_with_review_has_no_review_line(self):
        block = report.render_block(closed_entry(
            review={"direction": "right", "exit": "too_tight"}), "exit")
        # Price-based tag (short 60130.6 -> 59512.4 is +1.0%): W
        # even though net realized is -0.85 after fees.
        self.assertIn("**BTC short closed (W +1.0%) — Bitunix**", block)
        self.assertIn("Realized: -0.85 USDT", block)
        self.assertNotIn("Review:", block)
        self.assertNotIn("too tight", block)

    def test_closed_block_with_review_and_note_has_no_review_line(self):
        block = report.render_block(closed_entry(
            review={"direction": "right", "exit": "too_tight",
                    "note": "FVG top 61984 never closed above"}), "exit")
        self.assertNotIn("Review:", block)
        self.assertNotIn("FVG top", block)

    def test_closed_block_no_review_no_line(self):
        block = report.render_block(closed_entry(), "exit")
        self.assertNotIn("Review:", block)


if __name__ == "__main__":
    unittest.main()
