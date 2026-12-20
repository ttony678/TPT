#!/usr/bin/env python3
"""Anchor nomenclature refinement (Tony, Dec 18, 2026).

Letter + sign: H- downtrend on highs, L+ uptrend on lows,
H+ uptrend on highs, L- downtrend on lows. Letter is the
stored anchor_kind, sign is slope; legacy lines without
anchor_kind show sign only, never a guessed letter. Daily
anchors: UTC dates, no zone suffix. Intraday: stored UTC
converted through the display-timezone config, derived zone
suffix. Monitor anchors sit on their own line indented under
the Trigger/Exit condition; digest/published bodies unchanged.

Vectors IDENTICAL to journal/tests/test_lib.py (lib/report.py
and journal/lib.py carry duplicate helpers; change both or
neither).

Run: python3 tests/test_anchor_nomenclature.py
"""
import json
import os
import sys
import tempfile
import unittest
from zoneinfo import ZoneInfo

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _harness import load_lib, load_monitor  # noqa: E402

load_monitor()
import report as reporter  # noqa: E402
health = load_lib("health")
store = load_lib("setup")
edit_ops = load_lib("edit")


def line(p1, t1, p2, t2, slope, kind=None):
    cfg = {"kind": "ray", "scale": "log",
           "anchor1": {"price": p1, "time_utc": t1},
           "anchor2": {"price": p2, "time_utc": t2},
           "log_slope_per_bar": slope}
    if kind is not None:
        cfg["anchor_kind"] = kind
    return cfg


# (line, timeframe, expected) -- IDENTICAL in journal/tests/test_lib.py
VECTORS = (
    # Four letter/sign combos, daily, no zone suffix.
    (line(31.16, "2026-12-05 00:00", 39.69, "2026-12-17 00:00",
          0.02, "low"), "1d", "2026-12-05 -> 2026-12-17 L+"),
    (line(72.28, "2026-10-04 00:00", 42.93, "2026-12-16 00:00",
          -0.01, "high"), "1d", "2026-10-04 -> 2026-12-16 H-"),
    (line(90.0, "2026-12-05 00:00", 100.0, "2026-12-17 00:00",
          0.01, "high"), "1d", "2026-12-05 -> 2026-12-17 H+"),
    (line(100.0, "2026-12-05 00:00", 90.0, "2026-12-17 00:00",
          -0.01, "low"), "1d", "2026-12-05 -> 2026-12-17 L-"),
    # Weekly renders like daily.
    (line(31.16, "2026-12-05 00:00", 39.69, "2026-12-17 00:00",
          0.02, "low"), "1w", "2026-12-05 -> 2026-12-17 L+"),
    # Legacy without anchor_kind: sign only, never guessed.
    (line(31.16, "2026-12-05 00:00", 39.69, "2026-12-17 00:00",
          0.02), "1d", "2026-12-05 -> 2026-12-17 +"),
    (line(72.28, "2026-10-04 00:00", 42.93, "2026-12-16 00:00",
          -0.01), "1d", "2026-10-04 -> 2026-12-16 -"),
    # Flat: letter alone with kind, nothing legacy.
    (line(40.0, "2026-12-05 00:00", 40.0, "2026-12-17 00:00",
          0.0, "low"), "1d", "2026-12-05 -> 2026-12-17 L"),
    (line(40.0, "2026-12-05 00:00", 40.0, "2026-12-17 00:00",
          0.0), "1d", "2026-12-05 -> 2026-12-17"),
    # Intraday: display-zone dateTHH (dateTHH:MM only when minutes are nonzero), derived suffix.
    (line(100.0, "2026-12-05 12:00", 90.0, "2026-12-06 04:00",
          -0.01, "high"), "4h",
     "2026-12-05T04 -> 2026-12-05T20 H- PST"),
    (line(90.0, "2026-07-05 12:00", 100.0, "2026-07-06 04:00",
          0.01, "low"), "1h",
     "2026-07-05T05 -> 2026-07-05T21 L+ PDT"),
    # DST straddles name both zones.
    (line(100.0, "2026-03-08 08:00", 90.0, "2026-03-08 12:00",
          -0.01, "high"), "1h",
     "2026-03-08T00 -> 2026-03-08T05 H- PST/PDT"),
    (line(90.0, "2026-11-01 07:00", 100.0, "2026-11-01 11:00",
          0.01, "low"), "30m",
     "2026-11-01T00 -> 2026-11-01T03 L+ PDT/PST"),
    # Condensed minutes: :00 omitted, nonzero minutes kept.
    (line(90.0, "2026-12-18 21:30", 100.0, "2026-12-18 22:30",
          0.01, "low"), "30m",
     "2026-12-18T13:30 -> 2026-12-18T14:30 L+ PST"),
    (line(90.0, "2026-12-18 21:00", 100.0, "2026-12-18 22:30",
          0.01, "low"), "30m",
     "2026-12-18T13 -> 2026-12-18T14:30 L+ PST"),
    # Legacy intraday: sign only plus zone.
    (line(100.0, "2026-12-05 12:00", 90.0, "2026-12-06 04:00",
          -0.01), "4h", "2026-12-05T04 -> 2026-12-05T20 - PST"),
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

    def test_zone_argument_redisplays(self):
        cfg = line(100.0, "2026-12-05 12:00", 90.0,
                   "2026-12-06 04:00", -0.01, "high")
        self.assertEqual(
            reporter.anchor_pair_text(
                cfg, "4h", ZoneInfo("America/New_York")),
            "2026-12-05T07 -> 2026-12-05T23 H- EST")
        # Daily ignores the zone entirely.
        daily = line(31.16, "2026-12-05 00:00", 39.69,
                     "2026-12-17 00:00", 0.02, "low")
        self.assertEqual(
            reporter.anchor_pair_text(
                daily, "1d", ZoneInfo("Asia/Tokyo")),
            "2026-12-05 -> 2026-12-17 L+")


class TestDisplayTimezoneConfig(unittest.TestCase):
    def _write(self, tmp, payload):
        path = os.path.join(tmp, "display-timezone.json")
        with open(path, "w") as f:
            if isinstance(payload, str):
                f.write(payload)
            else:
                json.dump(payload, f)
        return path

    def test_missing_is_default_no_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            zone, err = health.read_display_timezone(
                os.path.join(tmp, "display-timezone.json"))
        self.assertEqual(str(zone), "America/Los_Angeles")
        self.assertIsNone(err)

    def test_config_change_redisplays(self):
        cfg = line(100.0, "2026-12-05 12:00", 90.0,
                   "2026-12-06 04:00", -0.01, "high")
        with tempfile.TemporaryDirectory() as tmp:
            zone, err = health.read_display_timezone(
                self._write(tmp, {"timezone": "America/New_York"}))
            self.assertIsNone(err)
            self.assertEqual(
                reporter.anchor_pair_text(cfg, "4h", zone),
                "2026-12-05T07 -> 2026-12-05T23 H- EST")
            zone, err = health.read_display_timezone(
                self._write(tmp, {"timezone": "Asia/Tokyo"}))
            self.assertIsNone(err)
            self.assertEqual(
                reporter.anchor_pair_text(cfg, "4h", zone),
                "2026-12-05T21 -> 2026-12-06T13 H- JST")

    def test_invalid_config_defaults_with_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            for payload in ({"timezone": "Not/AZone"}, {},
                            {"timezone": 5}, "not json"):
                zone, err = health.read_display_timezone(
                    self._write(tmp, payload))
                self.assertEqual(str(zone), "America/Los_Angeles")
                self.assertTrue(err)


class TestMonitorDisplay(unittest.TestCase):
    def setup(self, **overrides):
        s = {"id": "x", "venue": "bitunix", "symbol": "LTCUSDT",
             "direction": "short", "timeframe": "1d",
             "line_timeframe": "1d", "status": "watching",
             "category": "thesis", "size": 24.14, "target": 38.5}
        s.update(overrides)
        return s

    def test_indented_block_under_trigger_and_exit(self):
        setup = self.setup(
            line=line(31.16, "2026-12-05 00:00", 39.69,
                      "2026-12-17 00:00", 0.02, "low"),
            exit={"line": line(72.28, "2026-10-04 00:00", 42.93,
                               "2026-12-16 00:00", -0.01, "high"),
                  "timeframe": "1d"})
        entry = {"ticker": "LTC", "direction": "SHORT",
                 "venue": "Bitunix", "wait_kind": "line",
                 "trigger": reporter.skip_trigger_text(setup),
                 "trigger_anchors": reporter.trigger_anchor_pair(setup),
                 "exit": reporter.exit_text(setup),
                 "exit_anchors": reporter.exit_anchor_pair(setup)}
        block = reporter.render_block(entry, "wait")
        self.assertIn(
            "Trigger: 1d close under uptrend\n"
            "         2026-12-05 -> 2026-12-17 L+", block)
        self.assertIn(
            "Exit: 1d close above downtrend\n"
            "      2026-10-04 -> 2026-12-16 H-", block)

    def test_condition_text_carries_no_pair(self):
        setup = self.setup(
            line=line(31.16, "2026-12-05 00:00", 39.69,
                      "2026-12-17 00:00", 0.02, "low"))
        self.assertEqual(reporter.skip_trigger_text(setup),
                         "1d close under uptrend")

    def test_waiting_line_limit_entry_above_limit(self):
        # Tony, Dec 19, 2026: Entry names timeframe/line-limit/
        # trend above Limit, anchors indented under Entry.
        setup = self.setup(
            direction="long", order_id="o1", line_limit_price=41.84,
            line_limit=line(31.16, "2026-12-05 00:00", 40.12,
                            "2026-12-18 00:00", 0.02, "low"))
        self.assertEqual(reporter.line_limit_entry_text(setup),
                         "1d line-limit uptrend")
        entry = {"ticker": "LTCUSDT", "direction": "LONG",
                 "venue": "Bitunix", "wait_kind": "line_limit",
                 "entry_text": reporter.line_limit_entry_text(setup),
                 "entry_anchors": reporter.trigger_anchor_pair(setup),
                 "limit": 41.84, "now_price": 42.0, "tp": 44.28}
        self.assertEqual(
            reporter.render_block(entry, "wait"),
            "**LTCUSDT long — Bitunix (waiting)**\n"
            "Entry: 1d line-limit uptrend\n"
            "       2026-12-05 -> 2026-12-18 L+\n"
            "Limit: 41.84\nCurrent: 42\nTP: 44.28")
        # Downtrend and flat wording; line timeframe wins.
        down = self.setup(timeframe="30m", line_timeframe="4h",
                          line_limit=line(100.0, "2026-12-05 12:00",
                                          90.0, "2026-12-06 04:00",
                                          -0.01, "high"))
        self.assertEqual(reporter.line_limit_entry_text(down),
                         "4h line-limit downtrend")
        flat = self.setup(line_limit=line(
            40.0, "2026-12-05 00:00", 40.0, "2026-12-17 00:00", 0.0))
        self.assertEqual(reporter.line_limit_entry_text(flat),
                         "1d line-limit on the line")
        # Plain limit and trigger blocks unchanged.
        plain = dict(entry, wait_kind=None)
        self.assertNotIn("Entry:", reporter.render_block(plain, "wait"))
        trig = dict(entry, wait_kind="line",
                    trigger="1d close over uptrend",
                    trigger_anchors=entry["entry_anchors"])
        self.assertIn("Trigger: 1d close over uptrend\n"
                      "         2026-12-05",
                      reporter.render_block(trig, "wait"))

    def test_line_limit_pair_and_timeframe(self):
        cfg = line(100.0, "2026-12-05 12:00", 90.0,
                   "2026-12-06 04:00", -0.01, "high")
        setup = self.setup(timeframe="4h", line_timeframe="4h",
                           line_limit=cfg)
        self.assertEqual(reporter.skip_trigger_text(setup),
                         "4h limit on the line")
        self.assertEqual(
            reporter.trigger_anchor_pair(setup),
            "2026-12-05T04 -> 2026-12-05T20 H- PST")
        # 30m trigger on a 1d line: daily form, no suffix.
        setup = self.setup(
            timeframe="30m",
            line=line(31.16, "2026-12-05 00:00", 39.69,
                      "2026-12-17 00:00", 0.02, "low"))
        self.assertEqual(reporter.trigger_anchor_pair(setup),
                         "2026-12-05 -> 2026-12-17 L+")


class TestAnchorKindValidation(unittest.TestCase):
    def _setup(self, cfg):
        return {"id": "x", "symbol": "LTCUSDT", "venue": "bitunix",
                "direction": "short", "timeframe": "1d",
                "category": "thesis", "size": 1,
                "created": "2026-12-18T06:00:00-08:00",
                "line": cfg, "line_timeframe": "1d",
                "chart_feed": "BITUNIX:LTCUSDT"}

    def test_bad_kind_named_at_load(self):
        cfg = line(31.16, "2026-12-05 00:00", 39.69,
                   "2026-12-17 00:00", 0.02, "middle")
        fields = [e["field"] for e in
                  store.validate_setup(self._setup(cfg))]
        self.assertIn("line.anchor_kind", fields)

    def test_legacy_absent_kind_valid(self):
        cfg = line(31.16, "2026-12-05 00:00", 39.69,
                   "2026-12-17 00:00", 0.02)
        self.assertEqual(
            store.validate_setup(self._setup(cfg)), [])

    def test_edit_backfill_terminal_and_in_trade(self):
        cfg = line(31.16, "2026-12-05 00:00", 39.69,
                   "2026-12-17 00:00", 0.02)
        for status in ("watching", "in_trade", "closed"):
            setup = self._setup(dict(cfg))
            setup["status"] = status
            new, changes = edit_ops.apply_edits(
                setup, [("line.anchor_kind", "low")], [])
            self.assertEqual(new["line"]["anchor_kind"], "low")
            self.assertEqual(changes[0]["field"], "line.anchor_kind")

    def test_edit_bad_kind_refused(self):
        setup = self._setup(line(31.16, "2026-12-05 00:00", 39.69,
                                 "2026-12-17 00:00", 0.02))
        setup["status"] = "watching"
        with self.assertRaises(edit_ops.EditRefused):
            edit_ops.apply_edits(
                setup, [("line.anchor_kind", "middle")], [])

    def test_edit_strips_time_pt_from_edited_line(self):
        cfg = line(31.16, "2026-12-05 00:00", 39.69,
                   "2026-12-17 00:00", 0.02, "low")
        cfg["anchor1"]["time_pt"] = "2026-12-04 16:00"
        setup = self._setup(cfg)
        setup["status"] = "watching"
        new, _ = edit_ops.apply_edits(
            setup, [("line.anchor_kind", "low")], [])
        self.assertNotIn("time_pt", new["line"]["anchor1"])


if __name__ == "__main__":
    unittest.main()
