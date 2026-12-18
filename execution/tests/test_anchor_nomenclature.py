#!/usr/bin/env python3
"""Compact anchor-pair nomenclature (Tony option 3, Dec 18, 2026).

Daily anchors render UTC dates, intraday anchors PT date:hour,
suffix after both anchors: H (falling line, anchors are highs) or
L (rising line, anchors are lows), then the zone. Stored time_utc
unchanged. Monitor trigger/exit/line-limit lines carry the pair;
digest and published entry/exit bodies do not (anchors were never
shown there, frozen format).

Vectors IDENTICAL to journal/tests/test_lib.py (lib/report.py and
journal/lib.py carry duplicate helpers; change both or neither).

Run: python3 tests/test_anchor_nomenclature.py
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _harness import load_monitor  # noqa: E402

load_monitor()
import report as reporter  # noqa: E402


def line(p1, t1, p2, t2, slope):
    return {"kind": "ray", "scale": "log",
            "anchor1": {"price": p1, "time_utc": t1},
            "anchor2": {"price": p2, "time_utc": t2},
            "log_slope_per_bar": slope}


# (line, timeframe, expected) -- IDENTICAL in journal/tests/test_lib.py
VECTORS = (
    # Daily rising: lows, UTC dates (Tony's example shape).
    (line(31.16, "2026-12-05 00:00", 39.69, "2026-12-17 00:00", 0.02),
     "1d", "2026-12-05 -> 2026-12-17 L UTC"),
    # Daily falling: highs.
    (line(72.28, "2026-10-04 00:00", 42.93, "2026-12-16 00:00", -0.01),
     "1d", "2026-10-04 -> 2026-12-16 H UTC"),
    # Weekly renders like daily (UTC date).
    (line(31.16, "2026-12-05 00:00", 39.69, "2026-12-17 00:00", 0.02),
     "1w", "2026-12-05 -> 2026-12-17 L UTC"),
    # Intraday falling: PT date:hour, PST (Tony's example shape:
    # 12:00 UTC = 04 PST, 04:00 UTC next day = 20 PST prior day).
    (line(100.0, "2026-12-05 12:00", 90.0, "2026-12-06 04:00", -0.01),
     "4h", "2026-12-05:04 -> 2026-12-05:20 H PST"),
    # Intraday rising in daylight time: PDT suffix.
    (line(90.0, "2026-07-05 12:00", 100.0, "2026-07-06 04:00", 0.01),
     "1h", "2026-07-05:05 -> 2026-07-05:21 L PDT"),
    # DST spring-forward boundary: 2026-03-08 10:00 UTC is the
    # jump (02 PST -> 03 PDT); pair straddles, both zones named.
    (line(100.0, "2026-03-08 08:00", 90.0, "2026-03-08 12:00", -0.01),
     "1h", "2026-03-08:00 -> 2026-03-08:05 H PST/PDT"),
    # DST fall-back boundary: 2026-11-01 09:00 UTC (02 PDT ->
    # 01 PST); straddling pair names both zones.
    (line(90.0, "2026-11-01 07:00", 100.0, "2026-11-01 11:00", 0.01),
     "30m", "2026-11-01:00 -> 2026-11-01:03 L PDT/PST"),
    # Flat line: no H/L letter, zone suffix only.
    (line(40.0, "2026-12-05 00:00", 40.0, "2026-12-17 00:00", 0.0),
     "1d", "2026-12-05 -> 2026-12-17 UTC"),
    # Missing/unparseable anchor time: no pair invented.
    ({"anchor1": {"price": 1.0},
      "anchor2": {"price": 2.0, "time_utc": "2026-12-17 00:00"},
      "log_slope_per_bar": 0.01}, "1d", None),
    (line(1.0, "bogus", 2.0, "2026-12-17 00:00", 0.01), "1d", None),
    (None, "1d", None),
)


class TestAnchorPairText(unittest.TestCase):
    def test_vectors(self):
        for cfg, tf, want in VECTORS:
            with self.subTest(tf=tf, want=want):
                self.assertEqual(
                    reporter.anchor_pair_text(cfg, tf), want)


class TestMonitorDisplay(unittest.TestCase):
    def setup(self, **overrides):
        s = {"id": "x", "venue": "bitunix", "symbol": "LTCUSDT",
             "direction": "short", "timeframe": "4h",
             "line_timeframe": "4h", "status": "watching",
             "category": "reps", "size": 1, "target": 1}
        s.update(overrides)
        return s

    def test_line_limit_trigger_carries_pair(self):
        cfg = line(100.0, "2026-12-05 12:00",
                   90.0, "2026-12-06 04:00", -0.01)
        setup = self.setup(line_limit=cfg)
        self.assertEqual(
            reporter.skip_trigger_text(setup),
            "4h limit on the line "
            "(2026-12-05:04 -> 2026-12-05:20 H PST)")

    def test_line_timeframe_decides_daily_vs_intraday(self):
        # 30m trigger on a 1d line: daily UTC-date form.
        cfg = line(31.16, "2026-12-05 00:00",
                   39.69, "2026-12-17 00:00", 0.02)
        setup = self.setup(timeframe="30m", line_timeframe="1d",
                           line=cfg)
        self.assertEqual(
            reporter.skip_trigger_text(setup),
            "30m close under uptrend "
            "(2026-12-05 -> 2026-12-17 L UTC)")


if __name__ == "__main__":
    unittest.main()
