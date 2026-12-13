#!/usr/bin/env python3
"""Tests for the closed-trade outcome tag (Dec 13, 2026).

Tony picked Option 1: the W/L/S tag carries the direction-adjusted
percentage price move, e.g. `BTC short (W +1.2%)`, `LTC long
(L -1.0%)`. Later Dec 13 the letter itself became price-based:
entry vs exit decides regardless of fees/net, scratch within
+/-0.10% inclusive. Raw price move, never the leveraged/margin
return; two significant digits; exact zero is the unsigned 0.0%;
missing/invalid recorded prices render no tag at all, never a
net-based fallback.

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
         "realized": 12.0, "realized_unit": "USDT",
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

    def test_classification_vectors(self):
        for (direction, entry, close), word, tag in (
    # Price-based classification (Tony, Dec 13, 2026): entry vs
    # exit decides, scratch within +/-0.10% inclusive, fees/net
    # never classify. IDENTICAL vectors pin the other copy.
    (("long", 100, 101.2), "win", "W +1.2%"),
    (("long", 100, 99), "loss", "L -1.0%"),
    (("short", 100, 98.8), "win", "W +1.2%"),
    (("short", 100, 101), "loss", "L -1.0%"),
    (("long", 100, 100.1), "scratch", "S +0.10%"),   # boundary incl.
    (("long", 100, 99.9), "scratch", "S -0.10%"),    # boundary incl.
    (("short", 100, 99.9), "scratch", "S +0.10%"),
    (("short", 100, 100.1), "scratch", "S -0.10%"),
    (("long", 100, 100.09), "scratch", "S +0.090%"),  # just inside
    (("long", 100, 99.91), "scratch", "S -0.090%"),
    (("long", 100, 100.11), "win", "W +0.11%"),       # just outside
    (("long", 100, 99.89), "loss", "L -0.11%"),
    (("long", 1000, 1000.56), "scratch", "S +0.056%"),
    (("long", 1000, 999.44), "scratch", "S -0.056%"),
    (("long", 100, 100), "scratch", "S 0.0%"),
    (("long", None, 101), None, ""),     # no net fallback
    (("long", 100, None), None, ""),
    (("long", 0, 101), None, ""),
    (("up", 100, 101), None, ""),
            ):
            with self.subTest(direction=direction, entry=entry,
                              close=close):
                self.assertEqual(
                    report.outcome(direction, entry, close), word)
                self.assertEqual(
                    report.outcome_tag(direction, entry, close), tag)

    def test_letter_percent_sign_never_disagree_outside_scratch(self):
        # (L +x) and (W -x) are impossible by construction.
        for close_x100 in range(9000, 11001, 7):
            tag = report.outcome_tag("long", 100, close_x100 / 100)
            self.assertFalse(tag.startswith("L +"), tag)
            self.assertFalse(tag.startswith("W -"), tag)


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
            realized=-10.0))
        self.assertIn("**EXIT:** LTC long (L -1.0%)", rendered)
        self.assertIn("**LTC long closed (L -1.0%) — Bitunix**", rendered)

    def test_scratch_zero_unsigned(self):
        rendered = self._render(exit_entry(
            direction="LONG", entry=100.0, close=100.0,
            realized=0.0))
        self.assertIn("(S 0.0%)", rendered)
        self.assertNotIn("+0.0%", rendered)
        self.assertNotIn("-0.0%", rendered)

    def test_missing_prices_no_tag_no_net_fallback(self):
        # Realized is positive here; without prices there is still
        # no letter. Net never classifies.
        rendered = self._render(exit_entry(entry=None, close=None))
        self.assertIn("**EXIT:** BTC short\n", rendered)
        self.assertIn("**BTC short closed — Bitunix**", rendered)

    def test_unknown_realized_still_classifies_by_price(self):
        rendered = self._render(exit_entry(realized=None))
        self.assertIn("**EXIT:** BTC short (W +1.2%)", rendered)

    def test_fees_never_flip_the_letter(self):
        # Price up 1.2%, net negative after fees: still W.
        rendered = self._render(exit_entry(
            direction="LONG", entry=100.0, close=101.2, realized=-3.2))
        self.assertIn("**EXIT:** BTC long (W +1.2%)", rendered)
        self.assertIn("Realized: -3.20 USDT", rendered)


if __name__ == "__main__":
    unittest.main()
