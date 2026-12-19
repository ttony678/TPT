#!/usr/bin/env python3
"""Origin field + succinct trigger wording (Tony, Dec 18, 2026).

Origin: a setup field `origin`, "user" (default, absent means
user so legacy files are unaffected) or "ai" for a suggested
trade being tried. Create intent accepts it, the edit CLI can
set/unset it (terminal setups included: attribution decoration),
validation fails loud on any other value, and display shows
"From: AI" only when ai (monitor report blocks here; the journal
chip/terms and digest wording are pinned in
journal/tests/test_lib.py).

Trigger wording: a waiting line setup renders succinctly,
"1d close under uptrend" / "1d close over downtrend", trend
word from the line slope (rising = uptrend, falling =
downtrend), computed always (the authored `trigger` text no
longer overrides the WAIT line). A flat line (slope 0) reads
"close over/under the line". Exit wording joined it later the
same evening (Dec 18, 2026, 11:21 PM PT): "close above
downtrend" / "close below uptrend" by exit-line slope
(exit_text), pinned here and in test_exit_text.py.

The trend-word vectors below are IDENTICAL to the journal copy
in journal/tests/test_lib.py (lib/report.py and journal/lib.py
carry duplicate helpers; change both or neither).

Run: python3 tests/test_origin_trigger_wording.py
"""
import datetime as dt
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _harness import load_lib, load_monitor, make_ctx  # noqa: E402

load_monitor()
import create_setup  # noqa: E402
import edit_setup  # noqa: E402
import report as reporter  # noqa: E402  (lib/report.py)
store = load_lib("setup")
edit_ops = load_lib("edit")
checker_common = load_lib("checker_common")

NOW = dt.datetime(2026, 12, 18, 14, 1, tzinfo=dt.timezone.utc)

RISING = {"kind": "ray", "scale": "log",
          "anchor1": {"price": 31.16, "time_utc": "2026-12-05 00:00"},
          "anchor2": {"price": 39.69, "time_utc": "2026-12-17 00:00"},
          "log_slope_per_bar": 0.02, "anchor_kind": "low"}
FALLING = {"kind": "ray", "scale": "log",
           "anchor1": {"price": 72.28, "time_utc": "2026-10-04 00:00"},
           "anchor2": {"price": 42.93, "time_utc": "2026-12-16 00:00"},
           "log_slope_per_bar": -0.01, "anchor_kind": "high"}
FLAT = {"kind": "horizontal", "scale": "log",
        "anchor1": {"price": 40.0, "time_utc": "2026-12-05 00:00"},
        "anchor2": {"price": 40.0, "time_utc": "2026-12-17 00:00"},
        "log_slope_per_bar": 0.0}


def line_setup(direction="short", line=None, **overrides):
    setup = {
        "id": "ltc-short-1d-20261218", "venue": "bitunix",
        "symbol": "LTCUSDT", "instrument_class": "crypto",
        "chart_symbol": "LTCUSDT", "chart_feed": "BITUNIX:LTCUSDT",
        "anchor_check": "ok", "direction": direction,
        "timeframe": "1d", "line_timeframe": "1d",
        "line": line if line is not None else dict(RISING),
        "target": 38.5, "stop": "none", "size": 24.14,
        "size_unit": "LTC", "category": "reps",
        "status": "watching",
        "created": "2026-12-18T06:00:00-08:00", "max_wait": "2 weeks",
    }
    setup.update(overrides)
    return setup


def intent(**overrides):
    setup = {
        "id": "eth-long-1d-20261218", "symbol": "ETHUSDT",
        "venue": "bitunix", "instrument_class": "crypto",
        "chart_symbol": "ETHUSDT", "chart_feed": None,
        "anchor_check": "not_applicable", "timeframe": "1d",
        "direction": "long", "category": "reps",
        "trigger_price": 1430.0, "target": 1490.0, "stop": "none",
        "size": 0.017, "size_unit": "ETH", "max_wait": "2 weeks",
    }
    setup.update(overrides)
    return setup


class TestOriginValidation(unittest.TestCase):
    def test_absent_and_null_are_user_default(self):
        for setup in (line_setup(), line_setup(origin=None),
                      line_setup(origin="user")):
            self.assertEqual(store.validate_setup(setup), [])
            self.assertEqual(store.origin_of(setup), "user")

    def test_ai_valid(self):
        setup = line_setup(origin="ai")
        self.assertEqual(store.validate_setup(setup), [])
        self.assertEqual(store.origin_of(setup), "ai")

    def test_invalid_origin_refused_everywhere(self):
        for bad in ("AI", "User", "bot", "", 1, True, ["ai"]):
            with self.subTest(origin=bad):
                errors = store.validate_setup(line_setup(origin=bad))
                self.assertIn("origin", [e["field"] for e in errors])
                with self.assertRaises(store.SetupError):
                    store.origin_of(line_setup(origin=bad))
                self.assertIsNotNone(
                    checker_common.validate_category_review(
                        {"origin": bad}))

    def test_checker_accepts_absent_user_ai(self):
        for setup in ({}, {"origin": None}, {"origin": "user"},
                      {"origin": "ai"}):
            self.assertIsNone(
                checker_common.validate_category_review(setup))


class TestOriginCreateEdit(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="origin-")
        self.root = self.tmp.name
        os.makedirs(os.path.join(self.root, "data", "state"))

    def tearDown(self):
        self.tmp.cleanup()

    def create(self, setup):
        return create_setup.create_setup(
            setup, now=NOW, repo_root=self.root, place=False,
            lock_timeout=0.2)

    def test_create_intent_ai_round_trip(self):
        code, out = self.create(intent(origin="ai"))
        self.assertEqual((code, out["result"]), (0, "created"), out)
        saved = store.load_setup(out["path"])
        self.assertEqual(saved["origin"], "ai")
        self.assertEqual(store.origin_of(saved), "ai")

    def test_create_absent_origin_writes_no_field(self):
        code, out = self.create(intent())
        self.assertEqual((code, out["result"]), (0, "created"), out)
        with open(out["path"], encoding="utf-8") as f:
            saved = json.load(f)
        self.assertNotIn("origin", saved)
        self.assertEqual(store.origin_of(saved), "user")

    def test_create_invalid_origin_refused_nothing_written(self):
        code, out = self.create(intent(origin="suggested"))
        self.assertEqual((code, out["result"], out["saved"]),
                         (1, "refused", False), out)
        self.assertIn("origin", [e["field"] for e in out["errors"]])
        self.assertFalse(os.path.exists(os.path.join(
            self.root, "data", "setups", "bitunix",
            "eth-long-1d-20261218.json")))

    def test_edit_cli_sets_and_unsets_origin(self):
        code, out = self.create(intent())
        self.assertEqual(code, 0, out)
        path = out["path"]
        lock_dir = os.path.join(self.root, "data", "state")
        code, out = edit_setup.edit_setup(
            path, [("origin", "ai")], [], now=NOW,
            lock_dir=lock_dir, lock_timeout=0.2)
        self.assertEqual(code, 0, out)
        self.assertEqual(store.load_setup(path)["origin"], "ai")
        code, out = edit_setup.edit_setup(
            path, [], ["origin"], now=NOW,
            lock_dir=lock_dir, lock_timeout=0.2)
        self.assertEqual(code, 0, out)
        self.assertNotIn("origin", store.load_setup(path))

    def test_edit_invalid_origin_refused(self):
        with self.assertRaises(edit_ops.EditRefused):
            edit_ops.apply_edits(line_setup(), [("origin", "AI")], [])

    def test_edit_origin_on_terminal_setup(self):
        # Attribution decoration: a closed suggested trade can
        # still be tagged after the fact.
        closed = line_setup(status="closed_tp")
        new_setup, changes = edit_ops.apply_edits(
            closed, [("origin", "ai")], [])
        self.assertEqual(new_setup["origin"], "ai")
        self.assertEqual(changes[0]["field"], "origin")


class TestTriggerWording(unittest.TestCase):
    # IDENTICAL vectors pin journal/lib.py in
    # journal/tests/test_lib.py.
    VECTORS = (
        # (direction, line, expected trigger text)
        ("short", RISING, "1d close under uptrend"),
        ("long", FALLING, "1d close over downtrend"),
        ("long", RISING, "1d close over uptrend"),
        ("short", FALLING, "1d close under downtrend"),
        ("short", FLAT, "1d close under the line"),
        ("long", FLAT, "1d close over the line"),
    )

    def test_trigger_text_vectors(self):
        for direction, line, want in self.VECTORS:
            with self.subTest(direction=direction, want=want):
                setup = line_setup(direction=direction,
                                   line=dict(line))
                self.assertEqual(reporter.skip_trigger_text(setup),
                                 want)

    def test_trend_word_anchor_fallback_and_unreadable(self):
        no_slope = {"anchor1": {"price": 10.0},
                    "anchor2": {"price": 12.0}}
        self.assertEqual(reporter.line_trend_word(no_slope),
                         "uptrend")
        self.assertEqual(reporter.line_trend_word(
            {"anchor1": {"price": 12.0},
             "anchor2": {"price": 10.0}}), "downtrend")
        self.assertEqual(reporter.line_trend_word(
            {"anchor1": {"price": 10.0},
             "anchor2": {"price": 10.0}}), "the line")
        self.assertEqual(reporter.line_trend_word(None), "the line")
        self.assertEqual(reporter.line_trend_word({}), "the line")
        self.assertEqual(reporter.line_trend_word(
            {"log_slope_per_bar": float("nan")}), "the line")
        # A raw invalid dict must not crash display.
        self.assertEqual(reporter.line_trend_word(
            {"anchor1": "bogus", "anchor2": 12}), "the line")

    def test_waiting_trigger_computed_not_authored(self):
        # The authored verbose text stays in the file; the WAIT
        # entry renders the computed succinct wording.
        setup = line_setup(
            trigger="1d close under the trend line",
            origin="ai")
        ctx = make_ctx(NOW)
        reporter.collect_waiting(ctx, setup, "bitunix", "x.json")
        self.assertEqual(len(ctx.waiting), 1)
        self.assertEqual(ctx.waiting[0]["trigger"],
                         "1d close under uptrend")
        self.assertEqual(ctx.waiting[0]["origin"], "ai")
        block = reporter.render_block(ctx.waiting[0], "wait")
        self.assertEqual(ctx.waiting[0]["trigger_anchors"],
                         "2026-12-05 -> 2026-12-17 L+")
        self.assertIn("Trigger: 1d close under uptrend\n"
                      "         2026-12-05 -> 2026-12-17 L+", block)
        self.assertIn("From: AI", block)

    def test_exit_wording_trend_by_slope(self):
        # Dec 18, 2026, 11:21 PM PT: exit noun is the trend
        # from the exit line slope; anchor pair unchanged.
        for direction, line, want, pair in (
                ("long", RISING, "1d close below uptrend",
                 "2026-12-05 -> 2026-12-17 L+"),
                ("short", FALLING, "1d close above downtrend",
                 "2026-10-04 -> 2026-12-16 H-")):
            setup = line_setup(
                direction=direction,
                exit={"line": dict(line), "timeframe": "1d"})
            self.assertEqual(reporter.exit_text(setup), want)
            self.assertEqual(reporter.exit_anchor_pair(setup), pair)


class TestOriginDisplay(unittest.TestCase):
    def entry(self, **overrides):
        e = {"ticker": "ETHUSDT", "direction": "LONG",
             "venue": "Bitunix", "setup_id": "eth-long",
             "wait_kind": "price", "limit": 1430.0,
             "trigger": "1d close above 1430", "tp": 1490.0,
             "exit": None, "now_price": 1440.0,
             "entry": 1430.0, "close": 1490.0, "realized": 1.0,
             "realized_unit": "USDT", "target": 1490.0,
             "current": 1440.0, "reason": "Expired",
             "unrealized": 0.5, "unrealized_unit": "USDT",
             "sl": None, "unverified": False, "leverage": 5}
        e.update(overrides)
        return e

    def test_from_ai_shown_every_block_kind(self):
        for kind in ("wait", "live", "exit", "skip", "error"):
            with self.subTest(kind=kind):
                block = reporter.render_block(
                    self.entry(origin="ai"), kind)
                lines = block.splitlines()
                self.assertEqual(lines[1], "From: AI", block)
                self.assertEqual(block.count("From: AI"), 1)

    def test_from_ai_hidden_for_user_and_absent(self):
        for origin in (None, "user"):
            for kind in ("wait", "live", "exit", "skip", "error"):
                with self.subTest(origin=origin, kind=kind):
                    block = reporter.render_block(
                        self.entry(origin=origin), kind)
                    self.assertNotIn("From:", block)
        # Absent key entirely (hand-built/legacy entry) too.
        e = self.entry()
        self.assertNotIn("origin", e)
        self.assertNotIn("From:",
                         reporter.render_block(e, "wait"))

    def test_collectors_carry_origin(self):
        setup = line_setup(origin="ai", status="in_trade",
                           entry_price=40.0)
        ctx = make_ctx(NOW)
        reporter.collect_live(ctx, setup, "bitunix",
                              {"now_price": 41.0}, 0.5)
        reporter.collect_entered(ctx, setup, "bitunix", "x.json")
        reporter.collect_exit(ctx, setup, 38.5, 1.0, {},
                              "closed_tp")
        reporter.collect_skip(ctx, setup, "Expired")
        reporter.collect_error(ctx, setup, "boom")
        reporter.collect_unverified_live(ctx, setup, "bitunix",
                                         "x.json")
        for entries in (ctx.live, ctx.exits, ctx.skipped,
                        ctx.error_items):
            for e in entries:
                self.assertEqual(e.get("origin"), "ai", e)


if __name__ == "__main__":
    unittest.main(verbosity=2)
