"""Unit tests for exit_text line-exit wording.

Nov 30, 2026: a line exit renders with the direction word,
mirroring the price exit. Dec 18, 2026, 11:21 PM PT: the noun
is the trend from the exit line's slope, matching the trigger
wording: short over a falling line reads "above downtrend",
long under a rising line reads "below uptrend" (the other two
slope/direction pairs likewise). A flat or unreadable slope
keeps "the line" rather than inventing a trend. Price exits
are unchanged. The journal copy is pinned by identical vectors
in journal/tests/test_lib.py.

Run from the trading goal dir:
    python3 tests/test_exit_text.py
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _harness import load_monitor

monitor = load_monitor()
import report  # noqa: E402  (lib/report.py, the Reporter)


def setup(direction, exit_cfg):
    return {"direction": direction, "exit": exit_cfg}


RISING = {"anchor1": {"price": 31.16}, "anchor2": {"price": 39.69},
          "log_slope_per_bar": 0.02}
FALLING = {"anchor1": {"price": 72.28}, "anchor2": {"price": 42.93},
           "log_slope_per_bar": -0.01}
FLAT = {"anchor1": {"price": 40.0}, "anchor2": {"price": 40.0},
        "log_slope_per_bar": 0.0}


class TestExitText(unittest.TestCase):
    def test_line_exit_trend_word_vectors(self):
        # IDENTICAL vectors pin journal/lib.py exit_description
        # in journal/tests/test_lib.py.
        for direction, line, want in (
                ("short", FALLING, "1d close above downtrend"),
                ("long", RISING, "1d close below uptrend"),
                ("short", RISING, "1d close above uptrend"),
                ("long", FALLING, "1d close below downtrend"),
                ("short", FLAT, "1d close above the line"),
                ("long", FLAT, "1d close below the line")):
            with self.subTest(direction=direction, want=want):
                self.assertEqual(
                    report.exit_text(setup(
                        direction,
                        {"line": dict(line), "timeframe": "1d"})),
                    want)

    def test_line_exit_unreadable_slope_keeps_the_line(self):
        self.assertEqual(
            report.exit_text(setup("short", {"line": {"anchor1": {}, "anchor2": {}}, "timeframe": "1d"})),
            "1d close above the line")
        self.assertEqual(
            report.exit_text(setup("long", {"line": {"anchor1": {}, "anchor2": {}}, "timeframe": "4h"})),
            "4h close below the line")

    def test_line_exit_missing_direction_refused(self):
        # Audit item 6: unknown/missing direction is an error,
        # never a default long.
        with self.assertRaises(Exception) as cm:
            report.exit_text({"exit": {"line": {}, "timeframe": "1h"}})
        self.assertIn("direction must be long|short",
                      str(cm.exception))

    def test_price_exit_unchanged(self):
        self.assertEqual(
            report.exit_text(setup("short", {"price": 60250, "timeframe": "1d"})),
            "1d close above 60250")
        self.assertEqual(
            report.exit_text(setup("long", {"price": 58750, "timeframe": "1h"})),
            "1h close below 58750")

    def test_no_exit_returns_none(self):
        self.assertIsNone(report.exit_text({"direction": "short", "exit": {}}))
        self.assertIsNone(report.exit_text({"direction": "short"}))


if __name__ == "__main__":
    unittest.main()
