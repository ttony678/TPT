"""render_block unit tests for the live-block header leverage (Nov 26).

The live (in-trade) header carries the position's ACTUAL leverage, and
nothing else (Nov 26 20:31, leverage only):
    **{ticker} {direction} — {venue}, {leverage}x**
e.g. **XRPUSDT long — Bitunix, 50x**. The margin mode is read from the
position payload where needed but is NOT shown in the header. When the
leverage is not known, the header is the plain
**{ticker} {direction} — {venue}** form, never a guessed value. The
header is the only change: the body lines are untouched, and waiting,
skip, and error blocks are unchanged.

Run from the trading goal dir:
    python3 tests/test_live_header_leverage.py
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _harness import load_monitor

monitor = load_monitor()
import report  # noqa: E402  (lib/report.py, the Reporter)


def live_entry(**overrides):
    """A live entry dict with the usual fields; overrides win."""
    entry = {
        "venue": "Bitunix", "ticker": "XRPUSDT", "direction": "long",
        "entry": 0.9449, "now_price": 0.9596, "tp": 0.98, "sl": None,
        "exit": "30m close below 0.90",
        "unrealized": 3.75, "unrealized_unit": "USDT",
    }
    entry.update(overrides)
    return entry


class TestLiveHeader(unittest.TestCase):
    def test_50x_header(self):
        block = report.render_block(
            live_entry(leverage=50, margin_mode="CROSS"), "live")
        self.assertTrue(
            block.startswith("**XRPUSDT long — Bitunix, 50x**"), block)
        self.assertNotIn("Cross", block.splitlines()[0])

    def test_5x_header(self):
        block = report.render_block(
            live_entry(ticker="BTC", entry=60617, now_price=61454.36,
                       tp=None, exit="30m close below 60400",
                       unrealized=0.33, leverage=5, margin_mode="CROSS"),
            "live")
        self.assertTrue(
            block.startswith("**BTC long — Bitunix, 5x**"), block)
        self.assertNotIn("Cross", block.splitlines()[0])

    def test_margin_mode_not_shown(self):
        # The margin mode is in the entry dict (still read from the
        # position payload) but is NOT rendered in the header.
        block = report.render_block(
            live_entry(leverage=50, margin_mode="CROSS"), "live")
        self.assertNotIn("Cross", block.splitlines()[0])
        self.assertNotIn("CROSS", block.splitlines()[0])

    def test_no_known_leverage_plain_header(self):
        # No leverage key at all: the plain header, never a guessed value.
        block = report.render_block(live_entry(), "live")
        self.assertTrue(
            block.startswith("**XRPUSDT long — Bitunix**"), block)
        self.assertNotIn("50x", block.splitlines()[0])

    def test_leverage_none_plain_header(self):
        block = report.render_block(
            live_entry(leverage=None, margin_mode="CROSS"), "live")
        self.assertTrue(
            block.startswith("**XRPUSDT long — Bitunix**"), block)

    def test_leverage_without_margin_mode(self):
        # Leverage known, margin mode unknown: leverage still shows.
        block = report.render_block(
            live_entry(leverage=50, margin_mode=None), "live")
        self.assertTrue(
            block.startswith("**XRPUSDT long — Bitunix, 50x**"), block)

    def test_body_lines_unchanged_with_exit_and_tp(self):
        # The header is the only change: Entry, Current, TP (with signed
        # distance), Exit, Unrealized all render exactly as before.
        block = report.render_block(
            live_entry(leverage=50, margin_mode="CROSS"), "live")
        lines = block.splitlines()
        self.assertEqual(lines[0], "**XRPUSDT long — Bitunix, 50x**")
        self.assertEqual(lines[1], "Entry: 0.9449")
        self.assertEqual(lines[2], "Current: 0.9596")
        # Batch H P2: a sub-$0.05 distance no longer rounds to
        # the misleading (+0.0); significant digits render.
        self.assertEqual(lines[3], "TP: 0.98 (+0.0204)")
        self.assertEqual(lines[4], "Exit: 30m close below 0.90")
        self.assertEqual(lines[5], "Unrealized: +3.75 (USDT)")

    def test_unverified_block_plain_header_when_unknown(self):
        # A down-venue unverified block with no recorded leverage renders
        # the plain header (plus the Unverified line).
        block = report.render_block(
            live_entry(leverage=None, margin_mode=None, now_price=None,
                       unrealized=None, unverified=True), "live")
        self.assertTrue(
            block.startswith("**XRPUSDT long — Bitunix**"), block)
        self.assertIn("Unverified this run", block)

    def test_unverified_block_header_when_recorded(self):
        # A down-venue unverified block WITH recorded leverage shows it.
        block = report.render_block(
            live_entry(leverage=50, margin_mode="CROSS", now_price=None,
                       unrealized=None, unverified=True), "live")
        self.assertTrue(
            block.startswith("**XRPUSDT long — Bitunix, 50x**"), block)
        self.assertIn("Unverified this run", block)


class TestOtherBlocksUnchanged(unittest.TestCase):
    def test_waiting_block_unchanged(self):
        block = report.render_block({
            "venue": "Bitunix", "ticker": "XRPUSDT", "direction": "long",
            "trigger": "1d close above 0.94", "now_price": 0.9493,
            "tp": 0.98, "exit": None}, "wait")
        self.assertTrue(
            block.startswith("**XRPUSDT long — Bitunix (waiting)**"), block)
        self.assertNotIn("50x", block)
        self.assertNotIn("Cross", block)

    def test_skip_block_unchanged(self):
        block = report.render_block({
            "venue": "Bitunix", "ticker": "LTCUSDT", "direction": "short",
            "trigger": "30m close below the line", "target": 41.08,
            "current": 44.5, "reason": "Expired"}, "skip")
        # Skip header has no suffix; the block carries no leverage.
        self.assertTrue(
            block.startswith("**LTCUSDT short — Bitunix**"), block)
        self.assertNotIn("50x", block)

    def test_error_block_unchanged(self):
        block = report.render_block({
            "venue": "Bitunix", "ticker": "LTCUSDT", "direction": "short",
            "trigger": "30m close below the line", "target": 41.08,
            "current": 44.5,
            "reason": "Entry failed (attempt 2 of 3): gateway 403"}, "error")
        self.assertTrue(
            block.startswith("**LTCUSDT short — Bitunix (error)**"), block)
        self.assertNotIn("50x", block)


if __name__ == "__main__":
    unittest.main(verbosity=2)
