"""Unit tests for exit_text line-exit wording (Nov 30).

The user (Nov 30 10:38 PT), on the monitor report reading
"Exit: 1d close beyond the line": '"above" is better than "beyond"'.

The fix: a line exit renders with the direction word, mirroring the
price exit ("1d close above 60250" for a short, "1h close below 58750"
for a long). Short -> "above the line", long -> "below the line".
Price exits are unchanged.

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


class TestExitText(unittest.TestCase):
    def test_line_exit_short_reads_above(self):
        self.assertEqual(
            report.exit_text(setup("short", {"line": {"anchor1": {}, "anchor2": {}}, "timeframe": "1d"})),
            "1d close above the line")

    def test_line_exit_long_reads_below(self):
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
