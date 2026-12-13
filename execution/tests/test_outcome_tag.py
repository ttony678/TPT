#!/usr/bin/env python3
"""Tests for the closed-trade outcome tag percent (Dec 13, 2026).

Tony picked Option 1: the W/L/S tag gains the direction-adjusted
percentage price move inside the tag, e.g. `BTC short (W +1.2%)`,
`LTC long (L -1.0%)`. Raw price move entry -> close, never the
leveraged/margin return; two significant digits; exact zero is the
unsigned 0.0%; missing/invalid recorded prices render the letter
alone, never an invented percentage.

lib/report.py carries the monitor copy of the formatter;
journal/lib.py carries the published/journal copy (the core must
not import the journal package, the journal is standalone). The
vector table below is IDENTICAL to the one in
journal/tests/test_lib.py and pins both copies; change both or
neither.

Run: python3 tests/test_outcome_tag.py
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _harness import load_monitor, make_ctx  # noqa: E402

monitor = load_monitor()
import report  # noqa: E402  (lib/report.py)


# IDENTICAL vectors to journal/tests/test_lib.py.
VECTORS = (
    ("long", 100, 101.2, "+1.2%"),      # long win
    ("long", 100, 99, "-1.0%"),         # long loss
    ("short", 100, 98.8, "+1.2%"),      # short win (exits lower)
    ("short", 100, 101, "-1.0%"),       # short loss
    ("long", 100, 100, "0.0%"),         # scratch, unsigned zero
    ("short", 100, 100, "0.0%"),
    ("long", 1000, 1000.56, "+0.056%"),  # sub-0.1% sig figs
    ("long", 100, 99.66, "-0.34%"),
    ("long", 100, 100.1, "+0.10%"),     # trailing zero kept
    ("long", 100, 112, "+12%"),         # >= 10%, no decimals
    ("long", 100, 220, "+120%"),        # >= 100%, no decimals
    ("long", 100, 109.96, "+10%"),      # rounds up a magnitude
    ("long", 100, 100.996, "+1.0%"),
    ("long", 100, 101.25, "+1.3%"),     # half-up rounding
    ("LONG", 90000, 91234.5, "+1.4%"),  # monitor passes upper
    ("long", None, 101, None),          # missing entry
    ("long", 100, None, None),          # missing close
    ("long", 0, 101, None),             # zero entry
    ("long", -5, 101, None),            # invalid entry
    ("long", 100, 0, None),             # invalid close
    ("long", float("nan"), 101, None),
    ("long", 100, float("inf"), None),
    ("up", 100, 101, None),             # unknown direction
    (None, 100, 101, None),
)


def exit_entry(**kw):
    e = {"ticker": "BTC", "direction": "SHORT", "venue": "Bitunix",
         "setup_id": "btc-short", "entry": 100.0, "close": 98.8,
         "realized": 12.0, "wl": "W", "realized_unit": "USDT",
         "report_bar": None, "basis": None, "status": "closed_tp",
         "review": None}
    e.update(kw)
    return e


class PctMoveVectorTests(unittest.TestCase):
    def test_vectors(self):
        for direction, entry, close, want in VECTORS:
            with self.subTest(direction=direction, entry=entry,
                              close=close):
                self.assertEqual(
                    report.pct_move(direction, entry, close), want)

    def test_outcome_tag(self):
        self.assertEqual(report.outcome_tag("W", "short", 100, 98.8),
                         "W +1.2%")
        self.assertEqual(report.outcome_tag("L", "long", 100, 99),
                         "L -1.0%")
        self.assertEqual(report.outcome_tag("S", "long", 100, 100),
                         "S 0.0%")
        self.assertEqual(report.outcome_tag("W", "long", None, None), "W")
        self.assertEqual(report.outcome_tag("", "long", 100, 101.2), "")


class MonitorRenderTests(unittest.TestCase):
    """Both monitor render sites carry the tag: the EXIT state line
    and the closed block header."""

    def _render(self, entry):
        ctx = make_ctx()
        ctx.exits.append(entry)
        return report.render_report(ctx)

    def test_short_win(self):
        rendered = self._render(exit_entry())
        self.assertIn("**EXIT:** BTC short (W +1.2%)", rendered)
        self.assertIn("**BTC short closed (W +1.2%) — Bitunix**", rendered)

    def test_long_loss(self):
        rendered = self._render(exit_entry(
            ticker="LTC", direction="LONG", entry=100.0, close=99.0,
            realized=-10.0, wl="L"))
        self.assertIn("**EXIT:** LTC long (L -1.0%)", rendered)
        self.assertIn("**LTC long closed (L -1.0%) — Bitunix**", rendered)

    def test_scratch_zero_unsigned(self):
        rendered = self._render(exit_entry(
            direction="LONG", entry=100.0, close=100.0,
            realized=0.0, wl="S"))
        self.assertIn("(S 0.0%)", rendered)
        self.assertNotIn("+0.0%", rendered)
        self.assertNotIn("-0.0%", rendered)

    def test_missing_prices_letter_alone(self):
        rendered = self._render(exit_entry(entry=None, close=None))
        self.assertIn("**EXIT:** BTC short (W)\n", rendered)
        self.assertIn("**BTC short closed (W) — Bitunix**", rendered)

    def test_unknown_realized_no_tag(self):
        rendered = self._render(exit_entry(wl="", realized=None))
        self.assertIn("**EXIT:** BTC short\n", rendered)
        self.assertIn("**BTC short closed — Bitunix**", rendered)


if __name__ == "__main__":
    unittest.main()
