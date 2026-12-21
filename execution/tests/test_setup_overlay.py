#!/usr/bin/env python3
"""Tests for lib/setup_overlay.py: the canonical active-setup ->
chart-overlay projection (entry/TP/SL/exit geometry, live vs
watching, no size/P&L fields ever).

Run: python3 execution/tests/test_setup_overlay.py
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _harness import load_lib  # noqa: E402

overlay = load_lib("setup_overlay")

LINE = {
    "kind": "ray", "scale": "log",
    "anchor1": {"price": 31.16, "time_utc": "2026-12-05 00:00"},
    "anchor2": {"price": 40.12, "time_utc": "2026-12-18 00:00"},
}
EXIT_LINE = {
    "kind": "ray", "scale": "log",
    "anchor1": {"price": 72.28, "time_utc": "2026-10-04 00:00"},
    "anchor2": {"price": 42.93, "time_utc": "2026-12-16 00:00"},
}


def setup(**over):
    base = {
        "id": "ltc-long-1d", "symbol": "LTCUSDT",
        "chart_symbol": "LTCUSDT", "venue": "bitunix",
        "direction": "long", "status": "watching",
        "timeframe": "1d", "line_limit": dict(LINE, buffer_pct=0.3),
        "line_limit_price": 41.84, "target": 43.90, "stop": "none",
        "exit": {"line": EXIT_LINE, "timeframe": "1d"},
        "size": 26.45, "leverage": 50, "margin": 20,
    }
    base.update(over)
    return base


class OverlayTests(unittest.TestCase):
    def test_watching_line_limit_geometry(self):
        got = overlay.overlay_for_setup(setup())
        self.assertEqual(got["state"], "watching")
        self.assertEqual(got["entryKind"], "line_limit")
        self.assertEqual(got["entryPrice"], 41.84)
        self.assertEqual(got["bufferPct"], 0.3)
        self.assertEqual(
            [a["price"] for a in got["entryLine"]], [31.16, 40.12])
        self.assertLess(got["entryLine"][0]["time"],
                        got["entryLine"][1]["time"])
        self.assertEqual(got["tp"], 43.90)
        self.assertIsNone(got["sl"])
        self.assertEqual(
            [a["price"] for a in got["exitLine"]], [72.28, 42.93])
        self.assertEqual(got["exitTimeframe"], "1d")

    def test_live_entry_and_origin_line(self):
        got = overlay.overlay_for_setup(setup(
            status="in_trade", entry_price=42.66,
            line_limit=None, line=LINE, stop=40.0,
            exit={"price": 39.5, "timeframe": "1d"}))
        self.assertEqual(got["state"], "live")
        self.assertEqual(got["entryKind"], "live")
        self.assertEqual(got["entryPrice"], 42.66)
        self.assertEqual(
            [a["price"] for a in got["entryLine"]], [31.16, 40.12])
        self.assertEqual(got["sl"], 40.0)
        self.assertEqual(got["exitPrice"], 39.5)
        self.assertIsNone(got["exitLine"])

    def test_entry_kinds(self):
        cases = [
            ({"line_limit": None, "line": LINE}, "line", None),
            ({"line_limit": None, "limit_price": 40.0}, "limit", 40.0),
            ({"line_limit": None, "trigger_price": 44.0},
             "trigger_price", 44.0),
            ({"line_limit": None}, "market", None),
        ]
        for over, kind, price in cases:
            got = overlay.overlay_for_setup(setup(**over))
            self.assertEqual(got["entryKind"], kind, over)
            self.assertEqual(got["entryPrice"], price, over)

    def test_retry_paints_watching_status_preserved(self):
        got = overlay.overlay_for_setup(
            setup(status="trigger_retry"))
        self.assertEqual(got["state"], "watching")
        self.assertEqual(got["status"], "trigger_retry")

    def test_terminal_and_junk_return_none(self):
        for status in ("closed_tp", "closed_manual", "expired",
                       "discarded", "trigger_failed"):
            self.assertIsNone(
                overlay.overlay_for_setup(setup(status=status)))
        self.assertIsNone(overlay.overlay_for_setup(None))
        self.assertIsNone(overlay.overlay_for_setup("junk"))

    def test_no_size_or_pnl_fields_ever(self):
        got = overlay.overlay_for_setup(setup(status="in_trade",
                                              entry_price=42.66))
        for forbidden in ("size", "qty", "quantity", "margin",
                          "leverage", "pnl", "unrealized"):
            self.assertNotIn(forbidden, got)

    def test_malformed_anchor_drops_line_not_setup(self):
        bad = {"anchor1": {"price": 1, "time_utc": "junk"},
               "anchor2": {"price": 2, "time_utc": "2026-12-18 00:00"}}
        got = overlay.overlay_for_setup(setup(line_limit=bad))
        self.assertIsNone(got["entryLine"])
        self.assertEqual(got["tp"], 43.90)
        same_time = {
            "anchor1": {"price": 1, "time_utc": "2026-12-18 00:00"},
            "anchor2": {"price": 2, "time_utc": "2026-12-18 00:00"}}
        self.assertIsNone(overlay.overlay_for_setup(
            setup(line_limit=same_time))["entryLine"])

    def test_bad_prices_become_none(self):
        got = overlay.overlay_for_setup(setup(
            target=float("nan"), stop=-1, line_limit_price=0))
        self.assertIsNone(got["tp"])
        self.assertIsNone(got["sl"])
        self.assertIsNone(got["entryPrice"])

    def test_symbol_matching(self):
        self.assertTrue(overlay.setup_matches_symbol(
            setup(), "LTCUSDT"))
        self.assertFalse(overlay.setup_matches_symbol(
            setup(), "BTCUSDT"))
        mes = setup(symbol="MES", chart_symbol=None)
        self.assertTrue(overlay.setup_matches_symbol(mes, "MES1!"))
        self.assertFalse(overlay.setup_matches_symbol(mes, ""))


if __name__ == "__main__":
    unittest.main()
