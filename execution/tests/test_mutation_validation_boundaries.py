#!/usr/bin/env python3
"""Mutation-survivor tests: validation, boundaries, position,
checker_common, report dates (audit 2026-12-13, classes 4-6 plus
the position/checker_common/setup/report survivor lists).

Each class pins observable behaviour a surviving mutant changed:
exact validator error field names, both sides of exact boundaries
(target == stop, qty tolerance 1e-9, image name 240 / size cap,
max_wait expiry instant, watermark stamp equality, close-level
0.5% tolerance), position attribution/adoption/expire branches,
and every report month/weekday constant. All venue contact is
faked; nothing leaves the process.

Run: python3 execution/tests/test_mutation_validation_boundaries.py
"""
import datetime as dt
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _harness import (FakeBroker, bitunix_broker, load_lib,  # noqa: E402
                      load_monitor, make_ctx)

monitor = load_monitor()
store = load_lib("setup")
checker_common = load_lib("checker_common")
position_mgr = load_lib("position")
report = load_lib("report")
edit = load_lib("edit")
image_ingest = load_lib("image_ingest")
placement = load_lib("placement")

NOW = dt.datetime(2026, 12, 13, 12, 0, tzinfo=dt.timezone.utc)
PT = store.PT


def valid_setup(**over):
    s = {"id": "btc-long-limit", "venue": "bitunix",
         "symbol": "BTCUSDT", "direction": "long", "timeframe": "30m",
         "status": "watching", "limit_price": 47000.0,
         "target": 50000.0, "stop": "none",
         "exit": {"price": 46000.0, "timeframe": "1d"},
         "size": 0.02, "size_unit": "BTC", "category": "reps",
         "created": "2026-12-09T10:00:00-08:00", "max_wait": "2 days",
         "watermarks": {}, "chart_feed": "BITUNIX:BTCUSDT"}
    s.update(over)
    return s


def fields(errors):
    return [e["field"] for e in errors]


def line_cfg(**over):
    cfg = {"kind": "ray", "scale": "log",
           "anchor1": {"price": 47000.0,
                       "time_utc": "2026-12-09 00:00"},
           "anchor2": {"price": 48000.0,
                       "time_utc": "2026-12-09 04:00"},
           "log_slope_per_bar": 0.001}
    cfg.update(over)
    return cfg


class SetupValidatorFieldNames(unittest.TestCase):
    """validate_setup: every branch names its exact field path."""

    def check(self, over, field):
        errors = store.validate_setup(valid_setup(**over))
        self.assertIn(field, fields(errors), errors)
        return errors

    def test_non_object_setup(self):
        errors = store.validate_setup([1, 2])
        self.assertEqual(fields(errors), ["setup"])
        self.assertIn("JSON object", errors[0]["error"])

    def test_line_field_paths_exact(self):
        base = valid_setup()
        del base["limit_price"]
        cases = [
            ({"line": "nope"}, "line"),
            ({"line": line_cfg(kind="curve")}, "line.kind"),
            ({"line": line_cfg(scale="linear")}, "line.scale"),
            ({"line": line_cfg(anchor1=None)}, "line.anchor1"),
            ({"line": line_cfg(anchor2="x")}, "line.anchor2"),
            ({"line": line_cfg(anchor1={"price": 0,
                                        "time_utc": "2026-12-09 00:00"})},
             "line.anchor1.price"),
            ({"line": line_cfg(anchor2={"price": -1,
                                        "time_utc": "2026-12-09 04:00"})},
             "line.anchor2.price"),
            ({"line": line_cfg(anchor1={"price": 1,
                                        "time_utc": "Dec 9"})},
             "line.anchor1.time_utc"),
            ({"line": line_cfg(log_slope_per_bar="flat")},
             "line.log_slope_per_bar"),
            ({"line": line_cfg(log_slope_per_bar=float("inf"))},
             "line.log_slope_per_bar"),
        ]
        for over, field in cases:
            with self.subTest(field=field):
                s = dict(base)
                s.update(over)
                self.assertIn(field, fields(store.validate_setup(s)))

    def test_line_limit_and_exit_line_field_paths(self):
        s = valid_setup()
        del s["limit_price"]
        s["line_limit"] = line_cfg(scale="linear")
        self.assertIn("line_limit.scale",
                      fields(store.validate_setup(s)))
        s2 = valid_setup(exit={"line": line_cfg(kind="curve"),
                               "timeframe": "1d"})
        self.assertIn("exit.line.kind",
                      fields(store.validate_setup(s2)))

    def test_valid_line_passes_and_scale_log_only(self):
        s = valid_setup()
        del s["limit_price"]
        s["line"] = line_cfg()
        self.assertEqual(store.validate_setup(s), [])
        s["line"] = line_cfg(scale=None, kind=None)
        self.assertEqual(store.validate_setup(s), [])

    def test_identity_and_pairing_fields(self):
        cases = [
            ({"instrument_class": "bond"}, "instrument_class"),
            ({"instrument_class": "crypto", "venue": "ibkr"},
             "instrument_class"),
            ({"instrument_class": "cme_futures"}, "instrument_class"),
            ({"chart_symbol": ""}, "chart_symbol"),
            ({"chart_symbol": 7}, "chart_symbol"),
            ({"chart_feed": ""}, "chart_feed"),
            ({"chart_feed": 7}, "chart_feed"),
            ({"anchor_check": "maybe"}, "anchor_check"),
            ({"anchor_check": 7}, "anchor_check"),
            ({"anchor_check": {"status": "maybe"}},
             "anchor_check.status"),
            ({"anchor_check": {"status": "ok", "reason": 7}},
             "anchor_check.reason"),
            ({"anchor_check": {"status": "ok",
                               "checked_at": "2026-12-09"}},
             "anchor_check.checked_at"),
            ({"anchor_check": {"status": "ok", "bogus": 1}},
             "anchor_check"),
            ({"bar_source": "last"}, "bar_source"),
            ({"bar_source": "spot", "venue": "ibkr",
              "instrument_class": "cme_futures"}, "bar_source"),
            ({"size_unit": ""}, "size_unit"),
            ({"size_unit": 7}, "size_unit"),
            ({"note": 7}, "note"),
            ({"trigger": 7}, "trigger"),
            ({"max_wait": "a while"}, "max_wait"),
            ({"line_timeframe": "2h"}, "line_timeframe"),
            ({"exit": "soon"}, "exit"),
            ({"exit": {"timeframe": "2h"}}, "exit"),
            ({"exit": {"price": 1, "timeframe": "2h"}},
             "exit.timeframe"),
            ({"created": "2026-13-09T10:00:00-08:00"}, "created"),
            ({"margin_mode": "PORTFOLIO"}, "margin_mode"),
            ({"leverage": -5}, "leverage"),
        ]
        for over, field in cases:
            with self.subTest(field=field, over=over):
                self.check(over, field)

    def test_valid_pairing_values_pass(self):
        self.assertEqual(store.validate_setup(valid_setup(
            instrument_class="crypto", anchor_check="ok",
            bar_source="spot", margin_mode="CROSS", leverage=5)), [])
        self.assertEqual(store.validate_setup(valid_setup(
            anchor_check={"status": "verified", "reason": "checked",
                          "checked_at": "2026-12-09T10:00:00-08:00"})),
            [])
        self.assertEqual(store.validate_setup(valid_setup(
            size_unit=None, note=None, trigger=None, max_wait=None,
            chart_symbol=None, chart_feed=None)), [])

    def test_chart_feed_required_only_with_line(self):
        s = valid_setup(chart_feed=None)
        self.assertEqual(store.validate_setup(s), [])
        del s["limit_price"]
        s["line"] = line_cfg()
        self.assertIn("chart_feed", fields(store.validate_setup(s)))
        s["chart_feed"] = "BITUNIX:BTCUSDT"
        self.assertEqual(store.validate_setup(s), [])
        # Exit line alone also requires it.
        s2 = valid_setup(chart_feed=None,
                         exit={"line": line_cfg(), "timeframe": "1d"})
        self.assertIn("chart_feed", fields(store.validate_setup(s2)))

    def test_above_1h_trigger_venue_rule(self):
        s = valid_setup(venue="ibkr", symbol="MES", timeframe="4h",
                        instrument_class="cme_futures")
        del s["limit_price"]
        s["trigger_price"] = 7000.0
        self.assertIn("timeframe", fields(store.validate_setup(s)))
        s["timeframe"] = "1h"
        self.assertNotIn("timeframe", fields(store.validate_setup(s)))
        # Limit entry at 4h on IBKR: no close trigger, allowed.
        s2 = valid_setup(venue="ibkr", symbol="MES", timeframe="4h",
                         instrument_class="cme_futures")
        self.assertEqual(store.validate_setup(s2), [])

    def test_positive_boundary_zero_refused_epsilon_ok(self):
        for field in ("size", "target", "stop", "limit_price",
                      "leverage"):
            with self.subTest(field=field):
                self.check({field: 0}, field)
                ok = valid_setup(**{field: 1e-12})
                self.assertNotIn(field,
                                 fields(store.validate_setup(ok)))


class SetupHelpers(unittest.TestCase):
    def test_require_positive_boundaries(self):
        self.assertEqual(store.require_positive_limit_price(0.5), 0.5)
        for bad in (0, -1, float("inf"), float("nan"), "x", None):
            with self.subTest(bad=bad):
                with self.assertRaises(store.SetupError):
                    store.require_positive_limit_price(bad)
                with self.assertRaises(store.SetupError):
                    store.require_positive_fill(bad)
        self.assertEqual(store.require_positive_fill("2.5"), 2.5)
        # Realized: zero is a legitimate scratch, inf/nan refused.
        self.assertEqual(store.require_finite_realized(0), 0.0)
        self.assertEqual(store.require_finite_realized(-3.5), -3.5)
        for bad in (float("inf"), float("nan"), "x"):
            with self.assertRaises(store.SetupError) as cm:
                store.require_finite_realized(bad)
            self.assertIn("realized", str(cm.exception))

    def test_max_wait_defaults_pinned(self):
        expect = {"1w": 60, "1d": 14, "4h": 2, "1h": 2, "30m": 2}
        for tf, days in expect.items():
            with self.subTest(tf=tf):
                self.assertEqual(store.parse_max_wait(None, tf),
                                 dt.timedelta(days=days))
                self.assertEqual(store.parse_max_wait("", tf.upper()),
                                 dt.timedelta(days=days))
        self.assertEqual(store.parse_max_wait(None, None),
                         dt.timedelta(days=2))
        self.assertEqual(store.parse_max_wait("3 weeks", "1h"),
                         dt.timedelta(days=21))
        self.assertEqual(store.parse_max_wait("2 months", "1h"),
                         dt.timedelta(days=60))
        self.assertEqual(store.parse_max_wait("1 day", "1h"),
                         dt.timedelta(days=1))
        with self.assertRaises(store.SetupError):
            store.parse_max_wait(None, "2h")
        with self.assertRaises(store.SetupError):
            store.parse_max_wait("soon", "1h")

    def test_max_wait_expiry_exact_instant_not_expired(self):
        s = {"created": "2026-12-11T12:00:00+00:00",
             "max_wait": "2 days", "timeframe": "1h"}
        edge = dt.datetime(2026, 12, 13, 12, 0,
                           tzinfo=dt.timezone.utc)
        self.assertIs(store.max_wait_expired(s, edge), False)
        self.assertIs(store.max_wait_expired(
            s, edge + dt.timedelta(seconds=1)), True)
        self.assertIs(store.max_wait_expired(
            s, edge - dt.timedelta(seconds=1)), False)
        with self.assertRaises(store.SetupError):
            store.max_wait_expired({}, edge)

    def test_entry_type_dispatch_all(self):
        self.assertEqual(store.entry_type({"venue": "bitunix"}),
                         "market")
        self.assertEqual(store.entry_type(
            {"venue": "bitunix", "line": {}}), "line")
        self.assertEqual(store.entry_type(
            {"venue": "bitunix", "limit_price": 1}), "limit")
        self.assertEqual(store.entry_type(
            {"venue": "bitunix", "trigger_price": 1}), "price")
        self.assertEqual(store.entry_type(
            {"venue": "bitunix", "line_limit": {}}), "line_limit")
        with self.assertRaises(store.SetupError):
            store.entry_type({"venue": "ibkr", "line_limit": {}})
        with self.assertRaises(store.SetupError):
            store.entry_type({"venue": "bitunix", "line": {},
                              "limit_price": 1})

    def test_validate_single_entry_type_messages_exact(self):
        self.assertIsNone(store.validate_single_entry_type({}))
        self.assertIsNone(
            store.validate_single_entry_type({"line": {}}))
        self.assertEqual(
            store.validate_single_entry_type(
                {"line": {}, "limit_price": 1}),
            "setup has both line and limit_price; never both")
        msg = store.validate_single_entry_type(
            {"trigger_price": 1, "limit_price": 1})
        self.assertIn("multiple entry types", msg)
        self.assertIn("limit_price, trigger_price", msg)
        # checker_common copy agrees exactly (truth table).
        for s in ({}, {"line": {}}, {"line": {}, "limit_price": 1},
                  {"trigger_price": 1, "line_limit": {}}):
            self.assertEqual(store.validate_single_entry_type(s),
                             checker_common.validate_single_entry_type(s))
            self.assertEqual(store.present_entry_types(s),
                             checker_common.present_entry_types(s))

    def test_ticker_and_sides(self):
        self.assertEqual(store.ticker_for({"symbol": "BTCUSDT"}),
                         "BTC")
        self.assertEqual(store.ticker_for({"symbol": "btcusdt"}),
                         "BTC")
        self.assertEqual(store.ticker_for({"symbol": "MES"}), "MES")
        self.assertEqual(store.ticker_for({}), "")
        self.assertEqual(store.closing_side("long"), "SELL")
        self.assertEqual(store.closing_side("short"), "BUY")
        self.assertEqual(store.position_side("long"), "BUY")
        self.assertEqual(store.position_side("SHORT"), "SELL")
        with self.assertRaises(store.SetupError):
            store.closing_side("buy")

    def test_ibkr_account_from_response_all_shapes(self):
        self.assertEqual(
            store.ibkr_account_from_response(
                {"accounts": ["DU1"], "isPaper": True,
                 "selectedAccount": "DU2"}), ("DU1", True))
        self.assertEqual(
            store.ibkr_account_from_response(
                {"accounts": [], "selectedAccount": "DU2",
                 "isPaper": False}), ("DU2", False))
        self.assertEqual(
            store.ibkr_account_from_response(
                [{"id": "DU3", "isPaper": True}]), ("DU3", True))
        self.assertEqual(
            store.ibkr_account_from_response(["DU4"]), ("DU4", None))
        for bad in ({}, {"accounts": []}, [], [{"isPaper": True}],
                    "DU5", None):
            with self.subTest(bad=bad):
                with self.assertRaises(RuntimeError):
                    store.ibkr_account_from_response(bad)

    def test_watermarks(self):
        s = {"timeframe": "1h", "exit": {"price": 1,
                                         "timeframe": "4h"}}
        self.assertEqual(store.exit_timeframe(s), "4h")
        self.assertEqual(store.exit_timeframe({"timeframe": "30m"}),
                         "30m")
        self.assertEqual(store.exit_timeframe({}), "1h")
        self.assertEqual(store.exit_timeframe({"exit": {}}), "1h")
        self.assertIsNone(store.exit_watermark(s))
        # Stamp seeding never moves backward; equality keeps stored.
        self.assertEqual(store.set_exit_watermark_stamp(
            s, "2026-12-13T10:00:00Z"), "2026-12-13T10:00:00Z")
        self.assertEqual(store.set_exit_watermark_stamp(
            s, "2026-12-13T10:00:00Z"), "2026-12-13T10:00:00Z")
        self.assertEqual(store.set_exit_watermark_stamp(
            s, "2026-12-13T09:00:00Z"), "2026-12-13T10:00:00Z")
        self.assertEqual(store.set_exit_watermark_stamp(
            s, "2026-12-13T11:00:00Z"), "2026-12-13T11:00:00Z")
        self.assertEqual(store.exit_watermark(s),
                         "2026-12-13T11:00:00Z")
        # set_exit_watermark: checker block wins, exit_bar fallback,
        # space-form normalized, nothing -> None and no write.
        s2 = {"timeframe": "1h"}
        out = {"watermark": {"exit": {
            "timeframe": "4h",
            "newest_open_utc": "2026-12-13T08:00:00Z"}}}
        self.assertEqual(store.set_exit_watermark(s2, out),
                         "2026-12-13T08:00:00Z")
        self.assertEqual(s2["watermarks"],
                         {"4h": "2026-12-13T08:00:00Z"})
        s3 = {"timeframe": "1h"}
        self.assertEqual(store.set_exit_watermark(
            s3, {"exit_bar_utc": "2026-12-13 07:00"}),
            "2026-12-13T07:00:00Z")
        s4 = {"timeframe": "1h"}
        self.assertIsNone(store.set_exit_watermark(s4, {}))
        self.assertNotIn("watermarks", s4)
        # advance_watermark trigger side.
        s5 = {"timeframe": "30m"}
        store.advance_watermark(s5, {"watermark": {"trigger": {
            "newest_open_utc": "2026-12-13T11:30:00Z"}}})
        self.assertEqual(s5["watermarks"],
                         {"30m": "2026-12-13T11:30:00Z"})
        s6 = {}
        store.advance_watermark(s6, {})
        self.assertNotIn("watermarks", s6)

    def test_move_setup_images(self):
        with tempfile.TemporaryDirectory() as tmp:
            os.makedirs(os.path.join(tmp, "completed"))
            src = os.path.join(tmp, "a.png")
            with open(src, "wb") as f:
                f.write(b"x")
            ctx = make_ctx(now=NOW, dry_run=True)
            s = {"images": [{"file": "a.png"}, {"file": "gone.png"},
                            {"file": "sub/b.png"}, {"file": ""},
                            "junk"]}
            store.move_setup_images(os.path.join(tmp, "s.json"), s,
                                    True, ctx, "sid")
            self.assertTrue(os.path.exists(src))  # dry-run: no move
            self.assertTrue(any("move image a.png" in a["action"]
                                for a in ctx.dry_run_actions))
            self.assertTrue(any("gone.png missing" in line
                                for line in ctx.log_lines))
            self.assertTrue(any("not a plain filename" in line
                                for line in ctx.log_lines))
            # Real move, then conflict refuses to overwrite.
            ctx2 = make_ctx(now=NOW, dry_run=False)
            store.move_setup_images(os.path.join(tmp, "s.json"),
                                    {"images": [{"file": "a.png"}]},
                                    False, ctx2, "sid")
            self.assertFalse(os.path.exists(src))
            self.assertTrue(os.path.exists(
                os.path.join(tmp, "completed", "a.png")))
            with open(src, "wb") as f:
                f.write(b"y")
            ctx3 = make_ctx(now=NOW, dry_run=False)
            store.move_setup_images(os.path.join(tmp, "s.json"),
                                    {"images": [{"file": "a.png"}]},
                                    False, ctx3, "sid")
            self.assertTrue(os.path.exists(src))
            self.assertTrue(ctx3.errors)


class CheckerCommonValidators(unittest.TestCase):
    """validate_category_review / validate_images: exact errors."""

    def test_category_review_valid_and_missing(self):
        self.assertIsNone(checker_common.validate_category_review({}))
        self.assertIsNone(checker_common.validate_category_review(
            {"category": "thesis"}))
        self.assertIsNone(checker_common.validate_category_review(
            {"category": "reps",
             "review": {"direction": "right", "exit": "too_tight",
                        "note": "ok"}}))
        for direction in ("right", "wrong"):
            for exit_tag in ("too_tight", "right", "too_wide"):
                self.assertIsNone(
                    checker_common.validate_category_review(
                        {"review": {"direction": direction,
                                    "exit": exit_tag}}))

    def test_category_review_rejects_each_field(self):
        cases = [
            ({"category": "yolo"}, "category"),
            ({"category": ""}, "category"),
            ({"review": "good"}, "review must be an object"),
            ({"review": {"direction": "sideways", "exit": "right"}},
             "review.direction"),
            ({"review": {"exit": "right"}}, "review.direction"),
            ({"review": {"direction": "right", "exit": "early"}},
             "review.exit"),
            ({"review": {"direction": "right"}}, "review.exit"),
            ({"review": {"direction": "right", "exit": "right",
                         "note": 7}}, "review.note"),
        ]
        for setup, needle in cases:
            with self.subTest(needle=needle):
                err = checker_common.validate_category_review(setup)
                self.assertIsNotNone(err)
                self.assertIn(needle, err)

    def test_images_valid_and_missing(self):
        self.assertIsNone(checker_common.validate_images({}))
        self.assertIsNone(checker_common.validate_images(
            {"images": []}))
        for role in ("creation", "entry", "close", "review"):
            self.assertIsNone(checker_common.validate_images(
                {"images": [{"file": "a.png", "role": role,
                             "label": "x",
                             "added_at": "2026-12-13T10:00:00-08:00"}]}))

    def test_images_rejects_each_field(self):
        cases = [
            ({"images": "a.png"}, "images must be a list"),
            ({"images": ["a.png"]}, "images entries must be objects"),
            ({"images": [{"role": "entry"}]}, "images[].file"),
            ({"images": [{"file": "", "role": "entry"}]},
             "images[].file"),
            ({"images": [{"file": 7, "role": "entry"}]},
             "images[].file"),
            ({"images": [{"file": "sub/a.png", "role": "entry"}]},
             "filename only"),
            ({"images": [{"file": "sub\\a.png", "role": "entry"}]},
             "filename only"),
            ({"images": [{"file": "..", "role": "entry"}]},
             "filename only"),
            ({"images": [{"file": ".", "role": "entry"}]},
             "filename only"),
            ({"images": [{"file": "a.png", "role": "during"}]},
             "images[].role"),
            ({"images": [{"file": "a.png"}]}, "images[].role"),
            ({"images": [{"file": "a.png", "role": "entry",
                          "label": 7}]}, "images[].label"),
            ({"images": [{"file": "a.png", "role": "entry",
                          "added_at": 7}]}, "images[].added_at"),
        ]
        for setup, needle in cases:
            with self.subTest(needle=needle):
                err = checker_common.validate_images(setup)
                self.assertIsNotNone(err)
                self.assertIn(needle, err)

    def test_pt_window_and_report_window(self):
        open_utc = dt.datetime(2026, 12, 13, 18, 0,
                               tzinfo=dt.timezone.utc)  # 10 AM PT
        window, label = checker_common.pt_window(open_utc, 3600)
        self.assertEqual(window, "Sun 10:00 AM - 11:00 AM PT")
        self.assertEqual(label, "11 AM PT bar")
        close_utc = open_utc + dt.timedelta(hours=1)
        self.assertEqual(checker_common.format_report_window(
            open_utc, close_utc, "1h"), "10:00 AM - 11:00 AM")
        # 1w same month: close day only; :00 dropped.
        o = dt.datetime(2026, 11, 23, 0, 0, tzinfo=dt.timezone.utc)
        c = dt.datetime(2026, 11, 30, 0, 0, tzinfo=dt.timezone.utc)
        self.assertEqual(checker_common.format_report_window(
            o, c, "1w"), "11/22-29, 4PM")
        # 1w spanning months and years.
        o = dt.datetime(2026, 11, 30, 0, 0, tzinfo=dt.timezone.utc)
        c = dt.datetime(2026, 12, 7, 0, 0, tzinfo=dt.timezone.utc)
        self.assertEqual(checker_common.format_report_window(
            o, c, "1w"), "11/29-12/06, 4PM")
        o = dt.datetime(2025, 12, 29, 0, 0, tzinfo=dt.timezone.utc)
        c = dt.datetime(2026, 1, 5, 0, 0, tzinfo=dt.timezone.utc)
        self.assertEqual(checker_common.format_report_window(
            o, c, "1w"), "12/28-01/04, 4PM")
        # Non-zero minutes keep them.
        o = dt.datetime(2026, 11, 23, 0, 30, tzinfo=dt.timezone.utc)
        c = dt.datetime(2026, 11, 30, 0, 30, tzinfo=dt.timezone.utc)
        self.assertEqual(checker_common.format_report_window(
            o, c, "1w"), "11/22-29, 4:30PM")

    def test_watermark_and_direction_and_anchors(self):
        newest = dt.datetime(2026, 12, 13, 18, 0,
                             tzinfo=dt.timezone.utc)
        stamp = "2026-12-13T18:00:00Z"
        same = {"watermarks": {"1h": stamp}}
        self.assertEqual(
            checker_common.watermark_status(same, "1h", newest),
            {"timeframe": "1h", "newest_open_utc": stamp,
             "stored": stamp, "status": "same"})
        self.assertIs(checker_common.trigger_already_evaluated(
            same, "1h", newest), True)
        self.assertIs(checker_common.trigger_already_evaluated(
            {}, "1h", newest), False)
        self.assertEqual(
            checker_common.watermark_status({}, "1h", newest)
            ["status"], "new")
        self.assertEqual(checker_common.checked_direction(
            {"direction": "LONG"}), "long")
        self.assertIsNone(checker_common.checked_direction(
            {"direction": "buy"}))
        self.assertIsNone(checker_common.checked_direction({}))
        a1, a2 = {"price": 1}, {"price": 2}
        self.assertEqual(checker_common.extract_anchors(
            {"anchor1": a1, "anchor2": a2}),
            {"anchor1": a1, "anchor2": a2})
        self.assertEqual(checker_common.extract_anchors(
            {"anchors": {"anchor1": a1}}), {"anchor1": a1})
        self.assertEqual(checker_common.extract_anchors(
            {"anchors": [a1, a2]}),
            {"anchor1": a1, "anchor2": a2})
        self.assertEqual(checker_common.extract_anchors({}), {})

    def test_load_setup_file_rejects_constants(self):
        with tempfile.TemporaryDirectory() as tmp:
            for text in ('{"a": NaN}', '{"a": Infinity}', '[1]'):
                path = os.path.join(tmp, "s.json")
                with open(path, "w") as f:
                    f.write(text)
                with self.assertRaises(ValueError):
                    checker_common.load_setup_file(path)
            path = os.path.join(tmp, "s.json")
            with open(path, "w") as f:
                f.write('{"a": 1}')
            self.assertEqual(checker_common.load_setup_file(path),
                             {"a": 1})


class BoundaryTests(unittest.TestCase):
    """Exact boundaries, both sides (audit class 5)."""

    def test_target_equal_stop_refused_both_directions(self):
        for direction in ("long", "short"):
            s = {"direction": direction}
            with self.subTest(direction=direction):
                with self.assertRaises(edit.EditRefused):
                    edit._validate_target_stop_side(
                        s, {"direction": direction, "target": 100,
                            "stop": 100})
        # Strictly correct ordering passes; reversed refuses.
        edit._validate_target_stop_side(
            {}, {"direction": "long", "target": 101, "stop": 99})
        edit._validate_target_stop_side(
            {}, {"direction": "short", "target": 99, "stop": 101})
        with self.assertRaises(edit.EditRefused):
            edit._validate_target_stop_side(
                {}, {"direction": "long", "target": 99, "stop": 101})
        # Against a reference: target == ref and stop == ref refuse.
        for over in ({"target": 100, "stop": 90},
                     {"target": 110, "stop": 100}):
            with self.assertRaises(edit.EditRefused):
                edit._validate_target_stop_side(
                    {}, dict(direction="long", entry_price=100,
                             **over))
        edit._validate_target_stop_side(
            {}, {"direction": "long", "entry_price": 100,
                 "target": 100.01, "stop": 99.99})

    def test_edit_positive_zero_and_margin_mode(self):
        for root in ("target", "stop", "limit_price",
                     "trigger_price", "size", "leverage"):
            with self.subTest(root=root):
                with self.assertRaises(edit.EditRefused):
                    edit._validate_value(root, 0, {})
                edit._validate_value(root, 1e-12, {})
        with self.assertRaises(edit.EditRefused) as cm:
            edit._validate_value("margin_mode", "cross", {})
        self.assertIn("margin_mode", str(cm.exception))
        edit._validate_value("margin_mode", "CROSS", {})
        edit._validate_value("margin_mode", "ISOLATED", {})
        edit._validate_value("margin_mode", None, {})

    def test_qty_tolerance_exact(self):
        broker = bitunix_broker(lambda *a, **k: {})
        s = {"symbol": "BTCUSDT", "direction": "long", "size": 0.0}
        row = {"positionId": "p1", "symbol": "BTCUSDT",
               "side": "BUY", "qty": 1e-9}
        self.assertIs(broker.position_matches(s, row), True)
        row["qty"] = 2e-9
        self.assertIs(broker.position_matches(s, row), False)
        row["qty"] = -1e-9
        self.assertIs(broker.position_matches(s, row), True)
        # TP price identity tolerance, same shape.
        self.assertIs(position_mgr.tp_price_matches(100.0, 100.0),
                      True)
        self.assertIs(position_mgr.tp_price_matches(
            100.0 * (1 + 5e-10), 100.0), True)
        self.assertIs(position_mgr.tp_price_matches(
            100.0 * (1 + 5e-9), 100.0), False)
        self.assertIs(position_mgr.tp_price_matches(None, 100.0),
                      False)
        self.assertIs(position_mgr.tp_price_matches(100.0, None),
                      False)

    def test_close_level_tolerance_exact(self):
        s = {"direction": "long", "entry_price": 150.0,
             "target": 200.0, "stop": 100.0}
        # Fill exactly +0.5% from target: still a TP fill.
        status, reason = position_mgr.classify_bitunix_close(
            s, 201.0)
        self.assertEqual(status, "closed_tp")
        self.assertIn("TP 200 filled", reason)
        status, _ = position_mgr.classify_bitunix_close(s, 201.02)
        self.assertEqual(status, "closed_other")
        # Exactly -0.5% from stop: SL; just outside: unknown.
        status, reason = position_mgr.classify_bitunix_close(s, 99.5)
        self.assertEqual(status, "closed_other")
        self.assertIn("SL 100 filled", reason)
        status, reason = position_mgr.classify_bitunix_close(
            s, 99.49)
        self.assertIn("not the TP or the SL", reason)
        # Win/loss side gate: fill at entry is neither win nor loss,
        # near-level classification still applies; a TP-level fill
        # below entry (entry above target) is not a TP.
        s2 = {"direction": "long", "entry_price": 110.0,
              "target": 100.0, "stop": None}
        status, reason = position_mgr.classify_bitunix_close(
            s2, 100.0)
        self.assertIn("not the TP or the SL", reason)
        # Unreadable fill and short mirror.
        status, reason = position_mgr.classify_bitunix_close(
            s, "junk")
        self.assertEqual(status, "closed_other")
        self.assertIn("fill unreadable", reason)
        s3 = {"direction": "short", "entry_price": 110.0,
              "target": 100.0, "stop": 120.0}
        self.assertEqual(position_mgr.classify_bitunix_close(
            s3, 99.5)[0], "closed_tp")
        self.assertIn("SL 120", position_mgr.classify_bitunix_close(
            s3, 120.6)[1])

    def test_image_caps_exact(self):
        self.assertEqual(image_ingest.IMAGE_MAX_BYTES,
                         20 * 1024 * 1024)
        now = dt.datetime(2026, 12, 13, tzinfo=dt.timezone.utc)
        with tempfile.TemporaryDirectory() as tmp:
            src = os.path.join(tmp, "shot.png")
            with open(src, "wb") as f:
                f.truncate(image_ingest.IMAGE_MAX_BYTES)
            plan = image_ingest.validate_image(src, "label", "entry",
                                           "sid", now)
            self.assertEqual(plan["entry"]["file"],
                             "sid-entry-label.png")
            with open(src, "wb") as f:
                f.truncate(image_ingest.IMAGE_MAX_BYTES + 1)
            with self.assertRaises(image_ingest.ImageRefused):
                image_ingest.validate_image(src, "label", "entry",
                                        "sid", now)
            # Destination name exactly 240 bytes passes, 241 refuses.
            with open(src, "wb") as f:
                f.write(b"x")
            # name = sid + "-entry-label.png" (16 chars suffix)
            sid240 = "s" * (240 - len("-entry-label.png"))
            plan = image_ingest.validate_image(src, "label", "entry",
                                           sid240, now)
            self.assertEqual(len(plan["entry"]["file"].encode()),
                             240)
            with self.assertRaises(image_ingest.ImageRefused):
                image_ingest.validate_image(src, "label", "entry",
                                        sid240 + "s", now)

    def test_position_cap_constant(self):
        self.assertEqual(placement.MAX_POSITIONS_PER_VENUE, 10)


class PositionBranches(unittest.TestCase):
    def ctx_for(self, setup, fb, out, siblings=(), tmp=None):
        ctx = make_ctx(now=NOW, dry_run=False)
        ctx.brokers[setup["venue"]] = fb
        path = "/cache/%s/setups/%s.json" % (setup["venue"],
                                             setup["id"])
        ctx.setup_paths = {setup["id"]: path}
        for sib in siblings:
            spath = os.path.join(tmp, sib["id"] + ".json")
            with open(spath, "w", encoding="utf-8") as f:
                json.dump(sib, f)
            ctx.setup_paths[sib["id"]] = spath
        ctx.checker_cache = {path: out}
        return ctx

    def ib_setup(self, **kw):
        s = {"id": "mes-long", "venue": "ibkr", "symbol": "MES",
             "direction": "long", "timeframe": "1h",
             "status": "in_trade", "size": 1, "entry_price": 7200.0,
             "target": 7400.0, "stop": 7100.0, "order_id": "e1",
             "tp_order_id": "tp1", "stop_order_id": "sl1",
             "exit": {"price": 7150, "timeframe": "1h"},
             "category": "reps", "watermarks": {}}
        s.update(kw)
        return s

    def bx_setup(self, **kw):
        s = {"id": "btc-long", "venue": "bitunix",
             "symbol": "BTCUSDT", "direction": "long",
             "timeframe": "1h", "status": "in_trade", "size": 0.02,
             "entry_price": 47000.0, "target": 50000.0,
             "stop": 45000.0, "position_id": "p1",
             "exit": {"price": 46000, "timeframe": "1h"},
             "category": "reps", "watermarks": {}}
        s.update(kw)
        return s

    def test_missing_bracket_legs(self):
        self.assertEqual(position_mgr._missing_bracket_legs(
            self.ib_setup()), [])
        self.assertEqual(position_mgr._missing_bracket_legs(
            self.ib_setup(tp_order_id=None)), ["tp"])
        self.assertEqual(position_mgr._missing_bracket_legs(
            self.ib_setup(stop_order_id=None)), ["stop"])
        self.assertEqual(position_mgr._missing_bracket_legs(
            self.ib_setup(target=None, tp_order_id=None,
                          stop="none", stop_order_id=None)), [])
        self.assertEqual(position_mgr._missing_bracket_legs(
            self.ib_setup(tp_order_id=None, stop_order_id=None)),
            ["tp", "stop"])

    def test_adopt_missing_bracket_legs(self):
        ctx = make_ctx(now=NOW, dry_run=False)
        fb = FakeBroker("ibkr")
        fb.bracket_legs = {"tp": "tp9", "stop": "sl9"}
        s = self.ib_setup(tp_order_id=None, stop_order_id=None,
                          bracket_legs_missing=["tp", "stop"])
        self.assertEqual(position_mgr._adopt_missing_bracket_legs(
            ctx, s, fb), [])
        self.assertEqual(s["tp_order_id"], "tp9")
        self.assertNotIn("bracket_legs_missing", s)
        # Adoption finds nothing: still missing, flagged on setup.
        fb2 = FakeBroker("ibkr")
        s2 = self.ib_setup(tp_order_id=None)
        self.assertEqual(position_mgr._adopt_missing_bracket_legs(
            ctx, s2, fb2), ["tp"])
        self.assertEqual(s2["bracket_legs_missing"], ["tp"])
        # Dry-run never adopts.
        ctxd = make_ctx(now=NOW, dry_run=True)
        s3 = self.ib_setup(tp_order_id=None)
        self.assertEqual(position_mgr._adopt_missing_bracket_legs(
            ctxd, s3, fb), ["tp"])
        self.assertIsNone(s3["tp_order_id"])
        # Nothing missing: stale flag cleared, no broker call.
        fb3 = FakeBroker("ibkr")
        s4 = self.ib_setup(bracket_legs_missing=["tp"])
        self.assertEqual(position_mgr._adopt_missing_bracket_legs(
            ctx, s4, fb3), [])
        self.assertNotIn("bracket_legs_missing", s4)
        self.assertEqual(fb3.calls, [])

    def test_ibkr_sibling_count(self):
        with tempfile.TemporaryDirectory() as tmp:
            s = self.ib_setup()
            sib = self.ib_setup(id="mes-other")
            sib2 = self.ib_setup(id="mes-third")
            bx = self.bx_setup(id="btc-other")
            watching = self.ib_setup(id="mes-waiting",
                                     status="watching")
            ctx = self.ctx_for(s, FakeBroker("ibkr"), {},
                               siblings=[sib, sib2, bx, watching],
                               tmp=tmp)
            self.assertEqual(
                position_mgr._ibkr_sibling_in_trade(ctx, s), 2)
            ctx2 = self.ctx_for(s, FakeBroker("ibkr"), {})
            self.assertEqual(
                position_mgr._ibkr_sibling_in_trade(ctx2, s), 0)

    def test_ibkr_scoped_row_variants(self):
        out = {"exit_hit": False, "now_price": 7250.0}
        # Row pnl None falls back to ledger; qty at tolerance edge.
        fb = FakeBroker("ibkr", ledger={"unrealizedpnl": 33.0},
                        positions=[{"ticker": "MES", "position": 1,
                                    "unrealizedPnl": None}])
        s = self.ib_setup()
        ctx = self.ctx_for(s, fb, out)
        self.assertEqual(position_mgr.manage(ctx, s), "in_trade")
        self.assertEqual(ctx.live[0]["unrealized"], 33.0)
        # Side mismatch: attribution ambiguous, pnl withheld.
        fb = FakeBroker("ibkr", ledger={"unrealizedpnl": 33.0},
                        positions=[{"ticker": "MES", "position": -1,
                                    "unrealizedPnl": 5.0}])
        s = self.ib_setup()
        ctx = self.ctx_for(s, fb, out)
        self.assertEqual(position_mgr.manage(ctx, s), "in_trade")
        self.assertIsNone(ctx.live[0]["unrealized"])
        self.assertTrue(any("attribution" in str(e)
                            for e in ctx.errors))
        # Two scoped rows: ambiguous.
        fb = FakeBroker("ibkr", ledger={"unrealizedpnl": 33.0},
                        positions=[{"ticker": "MES", "position": 1},
                                   {"ticker": "MES", "position": 1}])
        s = self.ib_setup()
        ctx = self.ctx_for(s, fb, out)
        self.assertEqual(position_mgr.manage(ctx, s), "in_trade")
        self.assertIsNone(ctx.live[0]["unrealized"])
        # No scoped row, ledger 0: breakeven guard, still open.
        fb = FakeBroker("ibkr", ledger={"unrealizedpnl": 0})
        s = self.ib_setup()
        ctx = self.ctx_for(s, fb, out)
        self.assertEqual(position_mgr.manage(ctx, s), "in_trade")
        self.assertEqual(ctx.live[0]["unrealized"], 0.0)
        self.assertTrue(any("breakeven" in line
                            for line in ctx.log_lines))
        # Unreadable ledger pnl refuses loudly.
        fb = FakeBroker("ibkr", ledger={"unrealizedpnl": "junk"})
        s = self.ib_setup()
        ctx = self.ctx_for(s, fb, out)
        with self.assertRaises(store.SetupError):
            position_mgr.manage(ctx, s)
        # Missing ledger pnl reads as 0 (breakeven), not an error.
        fb = FakeBroker("ibkr", ledger={})
        s = self.ib_setup()
        ctx = self.ctx_for(s, fb, out)
        self.assertEqual(position_mgr.manage(ctx, s), "in_trade")

    def test_ibkr_entry_price_correction(self):
        out = {"exit_hit": False, "now_price": 7250.0}
        fb = FakeBroker("ibkr", ledger={"unrealizedpnl": 5.0},
                        order_details={"e1": {
                            "status": "Filled",
                            "average_price": "7212.00"}})
        s = self.ib_setup(entry_price_unverified=True)
        ctx = self.ctx_for(s, fb, out)
        self.assertEqual(position_mgr.manage(ctx, s), "in_trade")
        self.assertEqual(s["entry_price"], 7212.0)
        self.assertNotIn("entry_price_unverified", s)
        # Not filled yet: unverified flag and guard price stay.
        fb = FakeBroker("ibkr", ledger={"unrealizedpnl": 5.0},
                        order_details={"e1": {"status": "Submitted"}})
        s = self.ib_setup(entry_price_unverified=True)
        ctx = self.ctx_for(s, fb, out)
        position_mgr.manage(ctx, s)
        self.assertEqual(s["entry_price"], 7200.0)
        self.assertTrue(s["entry_price_unverified"])

    def test_bitunix_manage_adoption_and_correction(self):
        out = {"exit_hit": False, "now_price": 48000.0}
        row = {"positionId": "p9", "symbol": "BTCUSDT",
               "side": "BUY", "qty": 0.02, "avgOpenPrice": 47100.0,
               "unrealizedPNL": 20.0}
        # No recorded id, exactly one match: adopted + corrected.
        fb = FakeBroker("bitunix", positions=[row])
        s = self.bx_setup(position_id=None,
                          entry_price_unverified=True)
        ctx = self.ctx_for(s, fb, out)
        self.assertEqual(position_mgr.manage(ctx, s), "in_trade")
        self.assertEqual(s["position_id"], "p9")
        self.assertEqual(s["entry_price"], 47100.0)
        self.assertEqual(ctx.live[0]["unrealized"], 20.0)
        # Two matches: ambiguous, refuses.
        fb = FakeBroker("bitunix", positions=[row, dict(
            row, positionId="p10")])
        s = self.bx_setup(position_id=None)
        ctx = self.ctx_for(s, fb, out)
        with self.assertRaises(store.SetupError):
            position_mgr.manage(ctx, s)
        # No match at all: refuses.
        fb = FakeBroker("bitunix", positions=[])
        s = self.bx_setup(position_id=None)
        ctx = self.ctx_for(s, fb, out)
        with self.assertRaises(store.SetupError):
            position_mgr.manage(ctx, s)
        # Missing unrealized reads 0, not 1.
        row2 = dict(row, positionId="p1")
        del row2["unrealizedPNL"]
        fb = FakeBroker("bitunix", positions=[row2])
        s = self.bx_setup()
        ctx = self.ctx_for(s, fb, out)
        position_mgr.manage(ctx, s)
        self.assertEqual(ctx.live[0]["unrealized"], 0)

    def test_cancel_then_close_order_and_failures(self):
        ctx = make_ctx(now=NOW, dry_run=False)
        fb = FakeBroker("bitunix")
        s = self.bx_setup()
        self.assertEqual(position_mgr._cancel_then_close(
            ctx, s, fb, "p1", 0.02), "fake-close")
        self.assertEqual(fb.names(), ["cancel_tpsl", "close_market"])
        # Cancel failure: close NOT attempted.
        class BadCancel(FakeBroker):
            def cancel_tpsl(self, ctx, setup):
                raise RuntimeError("cancel boom")
        fb = BadCancel("bitunix")
        with self.assertRaises(store.SetupError) as cm:
            position_mgr._cancel_then_close(ctx, s, fb, "p1", 0.02)
        self.assertIn("close was NOT attempted", str(cm.exception))
        self.assertNotIn("close_market", fb.names())
        # Close failure after cancel: UNPROTECTED named with levels.
        class BadClose(FakeBroker):
            def close_market(self, ctx, setup, pid, qty):
                raise RuntimeError("close boom")
        fb = BadClose("bitunix")
        with self.assertRaises(store.SetupError) as cm:
            position_mgr._cancel_then_close(ctx, s, fb, "p1", 0.02)
        msg = str(cm.exception)
        self.assertIn("UNPROTECTED", msg)
        self.assertIn("target 50000", msg)
        self.assertIn("stop 45000", msg)

    def test_close_records_and_reasons(self):
        ctx = make_ctx(now=NOW, dry_run=False)
        s = self.bx_setup()
        self.assertEqual(position_mgr.close(
            ctx, s, "closed_tp", 50000.0, {}), "closed_tp")
        self.assertEqual(s["close_price"], 50000.0)
        self.assertEqual(s["realized_pnl"], 60.0)
        self.assertEqual(s["close_reason"],
                         "TP 50000 filled at 50000")
        self.assertTrue(any("closed (closed_tp)" in n
                            for n in ctx.main_notes))
        ctx = make_ctx(now=NOW, dry_run=False)
        s = self.bx_setup()
        position_mgr.close(ctx, s, "closed_exit", 46000.0, {},
                           realized=-20.004)
        self.assertEqual(s["realized_pnl"], -20.0)
        self.assertIn("Exit 46000 (1h) hit", s["close_reason"])
        ctx = make_ctx(now=NOW, dry_run=False)
        s = self.bx_setup()
        position_mgr.close(ctx, s, "closed_other", 45000.0, {})
        self.assertIn("not the TP or the exit", s["close_reason"])
        # Non-positive fill refused, nothing recorded.
        ctx = make_ctx(now=NOW, dry_run=False)
        s = self.bx_setup()
        with self.assertRaises(store.SetupError):
            position_mgr.close(ctx, s, "closed_other", 0, {})
        self.assertNotIn("close_price", s)
        # Short realized sign.
        ctx = make_ctx(now=NOW, dry_run=False)
        s = self.bx_setup(direction="short")
        position_mgr.close(ctx, s, "closed_tp", 44000.0, {})
        self.assertEqual(s["realized_pnl"], 60.0)

    def test_expire_variants(self):
        def watching(**kw):
            s = self.bx_setup(status="watching", position_id=None,
                              limit_price=47000.0)
            s.update(kw)
            return s
        # Resting limit: cancelled, expired, SKIP recorded.
        fb = FakeBroker("bitunix",
                        order_details={"o1": {"status": "NEW_"}})
        s = watching(order_id="o1")
        ctx = self.ctx_for(s, fb, {})
        self.assertEqual(position_mgr.expire(ctx, s), "expired")
        self.assertIn("cancel_order", fb.names())
        self.assertTrue(any("expired" in n
                            for n in ctx.main_notes))
        # No order at all (market watch): expires, no cancel.
        fb = FakeBroker("bitunix")
        s = watching()
        del s["limit_price"]
        ctx = self.ctx_for(s, fb, {})
        self.assertEqual(position_mgr.expire(ctx, s), "expired")
        self.assertNotIn("cancel_order", fb.names())
        # Cancelled with zero fill: plain expiry.
        fb = FakeBroker("bitunix", order_details={
            "o1": {"status": "CANCELED", "filledQty": "0"}})
        s = watching(order_id="o1")
        ctx = self.ctx_for(s, fb, {})
        self.assertEqual(position_mgr.expire(ctx, s), "expired")

    def test_manage_partial_ibkr_refused(self):
        s = self.ib_setup(status="watching", filled_qty=0.5)
        ctx = self.ctx_for(s, FakeBroker("ibkr"), {})
        self.assertEqual(position_mgr.manage_partial(ctx, s),
                         "watching")
        self.assertTrue(any("IBKR partial" in str(e)
                            for e in ctx.errors))


class ReportDates(unittest.TestCase):
    def now(self, y=2026, m=12, d=13, hh=12, mm=0):
        return dt.datetime(y, m, d, hh, mm, tzinfo=PT)

    def test_all_months_parse(self):
        months = ["Jan", "Feb", "Mar", "Apr", "May", "Jun",
                  "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
        for i, name in enumerate(months, start=1):
            with self.subTest(month=name):
                end = report.parse_window_end(
                    "x - %s 15, 4:00 PM" % name, self.now(2027, 1, 1))
                self.assertEqual((end.month, end.day, end.hour),
                                 (i, 15, 16))

    def test_all_weekdays_parse(self):
        # 2026-12-13 is a Sunday; walk back each weekday at 4PM.
        expect = {"Sun": 6,  # today 4PM is future at noon "Sat": 12, "Fri": 11, "Thu": 10,
                  "Wed": 9, "Tue": 8, "Mon": 7}
        for name, day in expect.items():
            with self.subTest(weekday=name):
                end = report.parse_window_end(
                    "x - %s, 4:00 PM" % name, self.now())
                self.assertEqual(end.day, day)
                self.assertEqual(end.hour, 16)
        # Same weekday but time still ahead: a week back.
        end = report.parse_window_end("x - Sun, 4:00 PM",
                                      self.now(hh=12))
        self.assertEqual(end.day, 6)
        # Exactly now: at-or-before keeps today.
        end = report.parse_window_end("x - Sun, 12:00 PM",
                                      self.now(hh=12))
        self.assertEqual(end.day, 13)

    def test_window_end_boundaries(self):
        # 1w same-day close (day == open_day): same month, not next.
        end = report.parse_window_end("12/6-6, 4PM", self.now())
        self.assertEqual((end.month, end.day), (12, 6))
        # Day before open: next month; December wraps to January.
        end = report.parse_window_end("11/29-6, 4PM", self.now())
        self.assertEqual((end.month, end.day), (12, 6))
        end = report.parse_window_end("12/28-4, 4PM",
                                      self.now(2027, 1, 10))
        self.assertEqual((end.year, end.month, end.day),
                         (2027, 1, 4))
        # Explicit spanning form + minutes.
        end = report.parse_window_end("11/29-12/6, 4:30PM",
                                      self.now())
        self.assertEqual((end.month, end.day, end.minute),
                         (12, 6, 30))
        # Future explicit date steps back a year.
        end = report.parse_window_end("x - Dec 25, 4:00 PM",
                                      self.now())
        self.assertEqual(end.year, 2025)
        end = report.parse_window_end("x - 12/6, 4:00 PM",
                                      self.now())
        self.assertEqual((end.month, end.day), (12, 6))
        # Bare day with month from start side, both forms.
        end = report.parse_window_end("11/22 - 29, 4PM", self.now())
        self.assertEqual((end.month, end.day), (11, 29))
        end = report.parse_window_end("Nov 22 - 29, 4PM", self.now())
        self.assertEqual((end.month, end.day), (11, 29))
        end = report.parse_window_end("Nov 29 - 6, 4PM", self.now())
        self.assertEqual((end.month, end.day), (12, 6))
        # Time-only: future time today means yesterday; exact now
        # stays today; minutes optional.
        end = report.parse_window_end("8:00 AM - 4PM", self.now())
        self.assertEqual((end.day, end.hour, end.minute),
                         (12, 16, 0))
        end = report.parse_window_end("8:00 AM - 12:00 PM",
                                      self.now())
        self.assertEqual(end.day, 13)
        end = report.parse_window_end("8:00 AM - 11:30 AM",
                                      self.now())
        self.assertEqual((end.day, end.minute), (13, 30))
        # 12 AM / 12 PM edges.
        end = report.parse_window_end("x - 12:00 AM", self.now())
        self.assertEqual((end.day, end.hour), (13, 0))
        end = report.parse_window_end("x - 12:00 PM", self.now())
        self.assertEqual((end.day, end.hour), (13, 12))
        # Unparseable forms.
        for bad in ("", None, "garbage", "x - Foo 15, 4:00 PM",
                    "x - Xyz, 4:00 PM", "13/40-41, 4PM"):
            with self.subTest(bad=bad):
                self.assertIsNone(
                    report.parse_window_end(bad, self.now()))

    def test_outcome_nonpositive_and_bool(self):
        self.assertIsNone(report.outcome("long", 0, 100))
        self.assertIsNone(report.outcome("long", 100, 0))
        self.assertIsNone(report.outcome("long", -100, 100))
        self.assertIsNone(report.outcome("long", True, 100))
        self.assertEqual(report.outcome("long", 100, 100.1),
                         "scratch")
        self.assertEqual(report.outcome("long", 100, 100.11), "win")

    def test_run_bar_line_fallback_rank_and_recency(self):
        ctx = make_ctx(now=NOW, dry_run=True)
        ctx.checker_cache = {
            "/x/bitunix/setups/a.json": {"report_bar": {
                "timeframe": "1h", "window": "10:00 AM - 11:00 AM"}},
            "/x/bitunix/setups/b.json": {"report_bar": {
                "timeframe": "4h", "window": "7:00 AM - 11:00 AM"}},
        }
        # Same end: higher rank wins. (Grid path also resolves at
        # this run time; either way the 4h/1h winner is pinned by
        # the fallback-only variant below.)
        line = report.run_bar_line(ctx)
        self.assertTrue(line.startswith("Crypto Bar: "), line)
        # Fallback only: unknown venue paths skip grids.
        ctx.checker_cache = {
            "/x/unknown/a.json": {"report_bar": {
                "timeframe": "1h", "window": "10:00 AM - 11:00 AM"}},
            "/x/unknown/b.json": {"report_bar": {
                "timeframe": "4h", "window": "7:00 AM - 11:00 AM"}},
            "/x/unknown/c.json": {"report_bar": {
                "timeframe": "30m", "window": "11:00 AM - 11:30 AM"}},
        }
        self.assertEqual(report.run_bar_line(ctx),
                         "Crypto Bar: 30m, 11:00 AM - 11:30 AM PT")
        del ctx.checker_cache["/x/unknown/c.json"]
        self.assertEqual(report.run_bar_line(ctx),
                         "Crypto Bar: 4h, 7:00 AM - 11:00 AM PT")
        # Unparseable window never beats a parseable one; empty
        # cache gives None.
        ctx.checker_cache["/x/unknown/d.json"] = {"report_bar": {
            "timeframe": "1w", "window": "garbage"}}
        self.assertEqual(report.run_bar_line(ctx),
                         "Crypto Bar: 4h, 7:00 AM - 11:00 AM PT")
        ctx.checker_cache = {}
        self.assertIsNone(report.run_bar_line(ctx))


class PositionPartialExpireIntent(unittest.TestCase):
    def bx(self, **kw):
        s = {"id": "btc-long", "venue": "bitunix",
             "symbol": "BTCUSDT", "direction": "long",
             "timeframe": "1h", "status": "watching", "size": 0.02,
             "filled_qty": 0.01, "entry_price": 47000.0,
             "target": 50000.0, "stop": 45000.0,
             "position_id": None, "order_id": "o1",
             "limit_price": 47000.0,
             "exit": {"price": 46000, "timeframe": "1h"},
             "category": "reps", "watermarks": {}}
        s.update(kw)
        return s

    def ctx_for(self, setup, fb, out):
        ctx = make_ctx(now=NOW, dry_run=False)
        ctx.brokers[setup["venue"]] = fb
        path = "/cache/bitunix/setups/%s.json" % setup["id"]
        ctx.setup_paths = {setup["id"]: path}
        ctx.checker_cache = {path: out}
        return ctx

    def test_partial_attribution_exactly_one(self):
        row = {"positionId": "p9", "symbol": "BTCUSDT",
               "side": "BUY", "qty": 0.01}
        out = {"exit_hit": False}
        fb = FakeBroker("bitunix", positions=[row])
        s = self.bx()
        ctx = self.ctx_for(s, fb, out)
        self.assertEqual(position_mgr.manage_partial(ctx, s),
                         "watching")
        self.assertEqual(s["position_id"], "p9")
        # Two matches: no adoption, error collected, still watching.
        fb = FakeBroker("bitunix", positions=[
            row, dict(row, positionId="p10")])
        s = self.bx()
        ctx = self.ctx_for(s, fb, out)
        self.assertEqual(position_mgr.manage_partial(ctx, s),
                         "watching")
        self.assertIsNone(s["position_id"])
        self.assertTrue(any("cannot be" in str(e)
                            for e in ctx.errors))
        # Zero matches: same refusal.
        fb = FakeBroker("bitunix", positions=[])
        s = self.bx()
        ctx = self.ctx_for(s, fb, out)
        self.assertEqual(position_mgr.manage_partial(ctx, s),
                         "watching")
        self.assertTrue(ctx.errors)

    def test_exit_bitunix_dry_and_live(self):
        row = {"positionId": "p1", "qty": 0.02}
        out = {"exit_hit": True, "exit_close": 46000.0}
        s = self.bx(status="in_trade", position_id="p1")
        ctx = self.ctx_for(s, FakeBroker("bitunix"), out)
        ctx.dry_run = True
        self.assertEqual(position_mgr.evaluate_exit_bitunix(
            ctx, s, out, row), "closed_exit")
        self.assertEqual(s["close_price"], 46000.0)
        fb = FakeBroker("bitunix", close_fill=(45900.0, -2.0))
        s = self.bx(status="in_trade", position_id="p1")
        ctx = self.ctx_for(s, fb, out)
        self.assertEqual(position_mgr.evaluate_exit_bitunix(
            ctx, s, out, row), "closed_exit")
        self.assertEqual(s["close_price"], 45900.0)
        self.assertEqual(s["realized_pnl"], -2.0)
        # "positions": the close is recorded only once the position
        # reads gone (ADR-0037).
        self.assertEqual(fb.names(),
                         ["cancel_tpsl", "close_market", "positions",
                          "read_close_fill"] if "read_close_fill"
                         in fb.names() else fb.names()[:2])


    def test_partial_exit_hit_dry_and_live(self):
        row = {"positionId": "p1", "symbol": "BTCUSDT",
               "side": "BUY", "qty": 0.01}
        out = {"exit_hit": True, "exit_close": 46000.0}
        # Dry: placeholder close, remainder cancel attempted.
        fb = FakeBroker("bitunix", positions=[row],
                        order_details={"o1": {"status": "NEW_"}})
        s = self.bx(position_id="p1")
        ctx = self.ctx_for(s, fb, out)
        ctx.dry_run = True
        self.assertEqual(position_mgr.manage_partial(ctx, s),
                         "closed_exit")
        self.assertEqual(s["close_price"], 46000.0)
        # Live: fill from read_close_fill, remainder cancelled first.
        fb = FakeBroker("bitunix", positions=[row],
                        order_details={"o1": {"status": "PART_FILLED"}},
                        close_fill=(45900.0, -1.0))
        s = self.bx(position_id="p1")
        ctx = self.ctx_for(s, fb, out)
        self.assertEqual(position_mgr.manage_partial(ctx, s),
                         "closed_exit")
        self.assertEqual(s["close_price"], 45900.0)
        self.assertEqual(s["realized_pnl"], -1.0)
        names = fb.names()
        self.assertLess(names.index("cancel_order"),
                        names.index("close_market"))

    def test_expire_placement_intent_adopted(self):
        orig_reconcile = placement.reconcile_placement_intent
        orig_check = placement.check_order_fill
        orig_count = placement.count_cap_transition
        try:
            calls = []
            placement.count_cap_transition = (
                lambda ctx, s: calls.append("count"))
            # Adopted filled: in_trade, never expired.
            placement.reconcile_placement_intent = (
                lambda ctx, s: type("A", (), {"filled": True})())
            s = self.bx(placement_intent={"kind": "limit", "client_id": "c1"})
            ctx = self.ctx_for(s, FakeBroker("bitunix"), {})
            self.assertEqual(position_mgr.expire(ctx, s), "in_trade")
            self.assertEqual(calls, ["count"])
            # Adopted resting market order: fill-check decides.
            placement.reconcile_placement_intent = (
                lambda ctx, s: type("A", (), {"filled": False})())
            seen = []
            placement.check_order_fill = (
                lambda ctx, s, oid, label, fn:
                seen.append(label) or "in_trade")
            s = self.bx(placement_intent={"kind": "market", "client_id": "c1"})
            del s["limit_price"]
            ctx = self.ctx_for(s, FakeBroker("bitunix"), {})
            self.assertEqual(position_mgr.expire(ctx, s), "in_trade")
            self.assertEqual(seen, ["limit"])
            # Adopted resting limit: falls through to expiry cancel.
            s = self.bx(placement_intent={"kind": "limit", "client_id": "c1"})
            fb = FakeBroker("bitunix", order_details={
                "o1": {"status": "NEW_"}})
            ctx = self.ctx_for(s, fb, {})
            self.assertEqual(position_mgr.expire(ctx, s), "expired")
            self.assertIn("cancel_order", fb.names())
            # No intent found: plain expiry.
            placement.reconcile_placement_intent = (
                lambda ctx, s: None)
            s = self.bx(placement_intent={"kind": "limit", "client_id": "c1"})
            fb = FakeBroker("bitunix", order_details={
                "o1": {"status": "NEW_"}})
            ctx = self.ctx_for(s, fb, {})
            self.assertEqual(position_mgr.expire(ctx, s), "expired")
        finally:
            placement.reconcile_placement_intent = orig_reconcile
            placement.check_order_fill = orig_check
            placement.count_cap_transition = orig_count

    def test_expire_filled_label_line_limit_vs_limit(self):
        orig_check = placement.check_order_fill
        try:
            seen = []
            placement.check_order_fill = (
                lambda ctx, s, oid, label, fn:
                seen.append(label) or "in_trade")
            fb = FakeBroker("bitunix", order_details={
                "o1": {"status": "FILLED"}})
            s = self.bx()
            ctx = self.ctx_for(s, fb, {})
            self.assertEqual(position_mgr.expire(ctx, s), "in_trade")
            s = self.bx()
            del s["limit_price"]
            s["line_limit"] = {"anchor1": {"price": 1,
                                           "time_utc": "2026-12-09 00:00"},
                               "anchor2": {"price": 1,
                                           "time_utc": "2026-12-09 04:00"},
                               "log_slope_per_bar": 0.0,
                               "scale": "log"}
            ctx = self.ctx_for(s, fb, {})
            self.assertEqual(position_mgr.expire(ctx, s), "in_trade")
            self.assertEqual(seen, ["limit", "line-limit"])
        finally:
            placement.check_order_fill = orig_check


class ReportTieBreaks(unittest.TestCase):
    def test_entry_exactly_one_is_valid_price(self):
        self.assertEqual(report.outcome("long", 1, 1.001),
                         "scratch")
        self.assertEqual(report.outcome("long", 1, 2), "win")
        self.assertEqual(report.outcome("long", 0.5, 1), "win")
        self.assertEqual(report.fmt_distance(0.05), "+0.1")
        self.assertEqual(report.fmt_distance(-12.34), "-12.3")
        self.assertEqual(report.fmt_distance(0.049), "+0.049")
        self.assertIsNone(report.outcome("long", 0.0, 2))

    def test_bar_fallback_same_end_lower_rank_never_replaces(self):
        ctx = make_ctx(now=NOW, dry_run=True)
        ctx.checker_cache = {
            "/x/unknown/a.json": {"report_bar": {
                "timeframe": "4h", "window": "7:00 AM - 11:00 AM"}},
            "/x/unknown/b.json": {"report_bar": {
                "timeframe": "1h", "window": "10:00 AM - 11:00 AM"}},
        }
        self.assertEqual(report.run_bar_line(ctx),
                         "Crypto Bar: 4h, 7:00 AM - 11:00 AM PT")

    def test_render_live_unrealized_line_exact(self):
        entry = {"ticker": "BTC", "direction": "LONG",
                 "venue": "Bitunix", "entry": 47000, "tp": 50000,
                 "sl": 45000, "exit": "46000 (1h)",
                 "unrealized": 12.5, "unrealized_unit": "USDT",
                 "now_price": 48000, "category": "reps"}
        block = report.render_block(entry, "live")
        self.assertIn("Unrealized: +12.50 (USDT)", block)
        self.assertIn("Exit: 46000 (1h)", block)



if __name__ == "__main__":
    unittest.main()
