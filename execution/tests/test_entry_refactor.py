#!/usr/bin/env python3
"""Unit tests for the Dec 9 entry-flow refactor (items 1, 2, 3).

Item 1: one shared entry-guard helper (run_entry_guards) and one
shared placement-failure helper (record_placement_failure) for the
three entry flows (do_entry, plain-limit retry, line-limit retry).
  - Parity test: the same four scenarios (cap reached, past target,
    pairing refused, third placement failure) run through all three
    entry flows, asserting the same SKIP/ERROR/status results.
  - The plain-limit retry now runs the guards it previously skipped
    (deliberate behavior change): the parity test's plain-limit cases
    prove it respects the cap, the placement guard, and pairing.
  - Unit tests for record_placement_failure: attempt counting,
    terminal vs retryable, last_entry_attempt, label text, current.

Item 2: one shared fill-detection helper (detect_limit_fill) for
limit and line-limit entries, handing off to record_entry_fill.
  - A fill matches the correct position by side + qty (not
    positions[0]) and records the position's leverage/margin mode.
  - A fill that cannot be read keeps the guard price with the
    entry_price_unverified marker instead of raising.
  - The IBKR limit fill no longer sets setup["status"] directly.

Item 3: all line math routes through line_value_at_instant, backed
by the parsed Line class (Line.from_cfg / value_at).
  - Direct tests for Line parsing and value_at.
  - The decoupled forming-line evaluation now uses _utcnow() (not
    dt.datetime.now() inline), so it is deterministic in tests.
  - The trigger/exit result behavior is covered by the existing
    suite (test_checkers_no_target, test_line_wait_branch, etc.),
    which must still pass unchanged after the consolidation.

All exchange calls are mocked/faked; no real orders, no live state.

Run from the trading goal dir:
    python3 tests/test_entry_refactor.py
"""
import datetime as dt
import importlib.util
import json
import math
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _harness import (FakeBroker, bitunix_broker, inject_broker,
                      load_checker, load_monitor, make_ctx)

monitor = load_monitor()
import placement  # noqa: E402  (lib/placement.py)
import setup as store  # noqa: E402  (lib/setup.py, the Store + Setup)
import entry  # noqa: E402  (Dec 10 Entry abstraction; lib/ on sys.path via monitor)
BITUNIX = load_checker("bitunix")


def utc(y, m, d, hh, mm):
    return dt.datetime(y, m, d, hh, mm, tzinfo=dt.timezone.utc)


VENUE_ACCOUNT = {
    "GET /api/v1/futures/account": {
        "code": 0, "data": {"marginCoin": "USDT", "marginMode": "CROSS",
                            "leverage": 5}},
    "GET /iserver/accounts": {
        "accounts": ["DUA190049"], "isPaper": True,
        "selectedAccount": "DUA190049"},
}


def flat_line(price=47000.0):
    return {"kind": "ray", "scale": "log",
            "anchor1": {"price": price, "time_utc": "2026-12-09 00:00"},
            "anchor2": {"price": price, "time_utc": "2026-12-09 04:00"},
            "log_slope_per_bar": 0.0, "anchor_kind": "low"}


def line_setup(**overrides):
    """A long BTC line-trigger setup (for do_entry)."""
    setup = {
        "id": "btc-long-line", "venue": "bitunix", "symbol": "BTCUSDT",
        "direction": "long", "timeframe": "4h", "line_timeframe": "4h",
        "line": flat_line(), "chart_feed": "BITUNIX:BTCUSDT",
        "status": "watching", "target": 50000,
        "exit": {"price": 46000, "timeframe": "1d"},
        "stop": "none", "size": 0.02, "size_unit": "BTC",
        "created": "2026-12-09T10:00:00-08:00",
        "max_wait": "2 days", "category": "reps",
    }
    setup.update(overrides)
    return setup


def limit_setup(**overrides):
    """A plain limit setup with no order yet (retry path)."""
    setup = {
        "id": "btc-long-limit", "venue": "bitunix", "symbol": "BTCUSDT",
        "direction": "long", "timeframe": "4h",
        "limit_price": 47000.0,
        "chart_feed": None, "anchor_check": "not_applicable",
        "status": "watching", "target": 50000,
        "exit": {"price": 46000, "timeframe": "1d"},
        "stop": "none", "size": 0.02, "size_unit": "BTC",
        "created": "2026-12-09T10:00:00-08:00",
        "max_wait": "2 days", "category": "reps",
    }
    setup.update(overrides)
    return setup


def ll_setup(**overrides):
    """A line-limit setup with no order yet (retry path)."""
    setup = {
        "id": "btc-long-ll", "venue": "bitunix", "symbol": "BTCUSDT",
        "direction": "long", "timeframe": "4h", "line_timeframe": "4h",
        "line_limit": flat_line(), "chart_feed": "BITUNIX:BTCUSDT",
        "status": "watching", "target": 50000,
        "exit": {"price": 46000, "timeframe": "1d"},
        "stop": "none", "size": 0.02, "size_unit": "BTC",
        "created": "2026-12-09T10:00:00-08:00",
        "max_wait": "2 days", "category": "reps",
    }
    setup.update(overrides)
    return setup


def checker_out(status, now_price, line_limit_price=None):
    # Candle contract (ADR-0031): now_price carries a fresh asof;
    # the placement guard refuses a missing/stale one.
    out = {"status": status, "now_price": now_price,
           "now_price_asof": dt.datetime.now(dt.timezone.utc).strftime(
                        "%Y-%m-%dT%H:%M:%SZ"),
           "close": now_price,
           "watermark": {
               "trigger": {"stored": None,
                           "newest_open_utc": "2026-12-09T08:00:00Z"},
               "exit": {"stored": None,
                        "newest_open_utc": "2026-12-09T00:00:00Z"}},
           "exit_bar_utc": "2026-12-09 00:00"}
    if line_limit_price is not None:
        out["line_limit_price"] = line_limit_price
    return out


# ---------------------------------------------------------------- Parity

class EntryParityTest(unittest.TestCase):
    """The same scenario through do_entry, the plain-limit retry, and
    the line-limit retry, asserting the same SKIP/ERROR/status."""

    def run_one(self, kind, scenario):
        """Run the monitor once with a single setup of entry kind
        `kind` ("line", "limit", "line_limit") under `scenario`
        ("cap", "past_target", "pairing", "third_failure"). Returns
        (handoff, report, changed, actions). Each run gets a fresh
        temp setup dir so runs are isolated."""
        if kind == "line":
            setup = line_setup()
            now_price = 48000.0
            mock = {setup["id"]: checker_out("trigger", now_price)}
        elif kind == "limit":
            setup = limit_setup()
            now_price = 48000.0
            mock = {setup["id"]: checker_out("no_trigger", now_price)}
        else:
            setup = ll_setup()
            now_price = 48000.0
            mock = {setup["id"]: checker_out("no_trigger", now_price,
                                              line_limit_price=47000.0)}
        if scenario == "past_target":
            now_price = 50100.0
            mock[setup["id"]]["now_price"] = now_price
            mock[setup["id"]]["close"] = now_price
            if kind == "line_limit":
                # Batch E item 13: the limit guard measures the
                # limit price, so past-target means the line
                # value itself is beyond the target.
                mock[setup["id"]]["line_limit_price"] = now_price
        anchor = ("anchor_refused" if scenario == "pairing"
                  else "anchor_ok")
        mock[setup["id"] + ":anchor-check"] = {"status": anchor}
        if scenario == "third_failure":
            setup["entry_attempts"] = 2
        old_max = placement.MAX_POSITIONS_PER_VENUE
        old_brokers = monitor._BROKER_MOCK
        try:
            if scenario == "cap":
                # Force the cap with no in-trade setups to write: any
                # placement is at cap when the cap is 0.
                placement.MAX_POSITIONS_PER_VENUE = 0
            if scenario == "third_failure":
                # Every placement fails (Broker migration: a fake
                # Broker on the run's context, not a patched wrapper).
                monitor._BROKER_MOCK = {
                    "bitunix": FakeBroker("bitunix", place_error="boom")}
            if scenario == "account_state":
                # The account-state read fails: every flow's step 6
                # raises SetupError before any placement.
                def _down(method, path, params=None, data=None,
                          timeout=30):
                    if "get_leverage_margin_mode" in path:
                        raise RuntimeError("signer down")
                    return {"code": 0, "data": {}}
                # The real BitunixBroker on the failing transport.
                monitor._BROKER_MOCK = {"bitunix": bitunix_broker(_down)}
            with tempfile.TemporaryDirectory() as tmp:
                setup_dir = os.path.join(tmp, "setups")
                out_dir = os.path.join(tmp, "out")
                bitunix_dir = os.path.join(setup_dir, "bitunix", "setups")
                ibkr_dir = os.path.join(setup_dir, "ibkr", "setups")
                os.makedirs(bitunix_dir)
                os.makedirs(ibkr_dir)
                with open(os.path.join(bitunix_dir, setup["id"] + ".json"),
                          "w", encoding="utf-8") as f:
                    json.dump(setup, f)
                handoff = monitor.run(
                    utc(2026, 12, 9, 18, 1), dry_run=True,
                    setup_dir=setup_dir, out_dir=out_dir,
                    ignore_ibkr_file=os.path.join(tmp, "no-such-flag"),
                    bitunix_defaults_file=os.path.join(tmp,
                                                       "no-such-defaults"),
                    # Per-run mocks (Dec 10), carried on the RunContext.
                    checker_mock=mock, venue_mock=dict(VENUE_ACCOUNT))
        finally:
            placement.MAX_POSITIONS_PER_VENUE = old_max
            monitor._BROKER_MOCK = old_brokers
        report = handoff["report"] or ""
        changed = [(c["setup_id"], c["old_status"], c["new_status"])
                   for c in handoff["setups_changed"]]
        actions = [a["action"] for a in handoff["dry_run_actions"]]
        return handoff, report, changed, actions, setup["id"]

    def assert_no_placement(self, actions):
        placed = [a for a in actions if a.startswith("place ")]
        self.assertEqual(placed, [])

    def test_cap_reached_parity(self):
        # All three flows skip at the cap, stay watching, place nothing.
        for kind in ("line", "limit", "line_limit"):
            with self.subTest(kind=kind):
                _, report, changed, actions, sid = self.run_one(kind, "cap")
                self.assertEqual(changed, [])
                self.assertIn("**SKIP:** BTC long", report)
                self.assertIn("At cap", report)
                self.assert_no_placement(actions)

    def test_past_target_parity(self):
        # Line flow closes past target on current price; the
        # line-limit closes because its limit price is beyond the
        # target (Batch E item 13: every limit guard measures the
        # limit price). The plain-limit replacement does NOT: its
        # fixed limit price (47000) is still valid though current
        # is 50100, so the retry places and stays watching.
        for kind in ("line", "line_limit"):
            with self.subTest(kind=kind):
                _, report, changed, actions, sid = self.run_one(
                    kind, "past_target")
                self.assertIn((sid, "watching", "closed_past_target"),
                              changed)
                self.assertIn("**SKIP:** BTC long", report)
                self.assertIn("TP exceeded", report)
                self.assert_no_placement(actions)
        _, report, changed, actions, sid = self.run_one(
            "limit", "past_target")
        self.assertEqual(changed, [])
        self.assertNotIn("TP exceeded", report)
        placed = [a for a in actions if a.startswith("place limit order")]
        self.assertEqual(len(placed), 1)
        self.assertIn("@ 47000.0 GTC", placed[0])

    def test_pairing_refused_parity(self):
        # Line and line-limit flows stay watching with an ERROR item,
        # place nothing. The plain-limit replacement does NOT run the
        # pairing check (a no-line limit setup has nothing to verify;
        # the real checker returns anchor_ok for it), so the retry
        # places and the setup stays watching (Dec 10, polymorphic
        # replacement).
        for kind in ("line", "line_limit"):
            with self.subTest(kind=kind):
                _, report, changed, actions, sid = self.run_one(
                    kind, "pairing")
                self.assertEqual(changed, [])
                self.assertIn("**ERROR:** BTC long", report)
                self.assert_no_placement(actions)
        _, report, changed, actions, sid = self.run_one(
            "limit", "pairing")
        self.assertEqual(changed, [])
        self.assertNotIn("**ERROR:** BTC long", report)
        placed = [a for a in actions if a.startswith("place limit order")]
        self.assertEqual(len(placed), 1)
        self.assertIn("@ 47000.0 GTC", placed[0])

    def test_third_failure_parity(self):
        # All three flows give up after the 3rd placement failure.
        for kind in ("line", "limit", "line_limit"):
            with self.subTest(kind=kind):
                _, report, changed, actions, sid = self.run_one(
                    kind, "third_failure")
                self.assertIn((sid, "watching", "trigger_failed"), changed)
                self.assertIn("**SKIP:** BTC long", report)
                self.assertIn("Entry failed", report)
                self.assert_no_placement(actions)

    def test_account_state_failure_parity(self):
        # The account-state read fails (step 6): all three flows stop
        # the setup with the same per-setup error, unchanged, placing
        # nothing. (Item 11: the parity scenario the item-1 test did
        # not cover.)
        for kind in ("line", "limit", "line_limit"):
            with self.subTest(kind=kind):
                handoff, report, changed, actions, sid = self.run_one(
                    kind, "account_state")
                self.assertEqual(changed, [])
                self.assertEqual(len(handoff["errors"]), 1)
                self.assertEqual(handoff["errors"][0]["setup_id"], sid)
                self.assertEqual(handoff["errors"][0]["what"],
                                 "setup stopped")
                self.assertIn("could not read leverage/margin mode",
                              handoff["errors"][0]["detail"])
                self.assert_no_placement(actions)


# ---------------------------------------------------------------- Helpers

def fake_ctx(**overrides):
    """A real RunContext for the helper unit tests (no monitor.run)."""
    return make_ctx(dry_run=False, **overrides)


def fill_setup(**overrides):
    setup = {
        "id": "btc-long-limit", "venue": "bitunix", "symbol": "BTCUSDT",
        "direction": "long", "timeframe": "4h", "limit_price": 47000.0,
        "status": "watching", "target": 50000,
        "exit": {"price": 46000, "timeframe": "1d"},
        "stop": "none", "size": 0.02,
    }
    setup.update(overrides)
    return setup


def fill_checker_out(close=48000.0):
    return {"status": "no_trigger", "close": close, "now_price": close,
            "watermark": {
                "exit": {"stored": None,
                         "newest_open_utc": "2026-12-09T00:00:00Z"}},
            "exit_bar_utc": "2026-12-09 00:00"}


class RecordPlacementFailureTest(unittest.TestCase):
    def test_retryable_failure(self):
        ctx = fake_ctx()
        setup = fill_setup()
        status = placement.record_placement_failure(
            ctx, setup, RuntimeError("boom"), "limit placement", "watching")
        self.assertEqual(status, "watching")
        self.assertEqual(setup["entry_attempts"], 1)
        self.assertEqual(setup["last_entry_error"], "boom")
        self.assertEqual(setup["last_entry_attempt"], 1)
        self.assertIn("btc-long-limit limit placement failed (attempt 1 of 3)",
                      ctx.main_notes)
        self.assertEqual(len(ctx.error_items), 1)
        self.assertTrue(ctx.error_items[0]["reason"].startswith(
            "Limit placement failed (attempt 1 of 3)"))
        self.assertEqual(ctx.skipped, [])

    def test_third_failure_terminal(self):
        ctx = fake_ctx()
        setup = fill_setup(entry_attempts=2)
        status = placement.record_placement_failure(
            ctx, setup, RuntimeError("boom"), "line-limit placement",
            "watching")
        self.assertEqual(status, "trigger_failed")
        self.assertEqual(setup["entry_attempts"], 3)
        self.assertEqual(setup["last_entry_attempt"], 3)
        self.assertIn("btc-long-limit line-limit placement failed "
                      "(attempt 3 of 3)", ctx.main_notes)
        self.assertEqual(len(ctx.skipped), 1)
        self.assertEqual(ctx.skipped[0]["reason"], "Entry failed: boom")
        self.assertEqual(ctx.error_items, [])

    def test_trigger_label_and_current(self):
        # do_entry's label ("entry") and its placement-guard current.
        ctx = fake_ctx()
        setup = fill_setup()
        status = placement.record_placement_failure(
            ctx, setup, RuntimeError("boom"), "entry", "trigger_retry",
            current=48000.0)
        self.assertEqual(status, "trigger_retry")
        self.assertEqual(len(ctx.error_items), 1)
        self.assertTrue(ctx.error_items[0]["reason"].startswith(
            "Entry failed (attempt 1 of 3)"))
        self.assertEqual(ctx.error_items[0]["current"], 48000.0)
        self.assertIn("btc-long-limit entry failed (attempt 1 of 3)",
                      ctx.main_notes)


class DetectLimitFillTest(unittest.TestCase):
    def test_bitunix_matches_side_and_qty_not_positions_zero(self):
        # Three positions: wrong side, wrong qty, then the match. The
        # old code took positions[0]; the fill must record the match.
        ctx = fake_ctx()
        setup = fill_setup()
        positions = [
            {"positionId": "pos-wrong-side", "avgOpenPrice": 99999.0,
             "qty": "0.02", "side": "SELL"},
            {"positionId": "pos-wrong-qty", "avgOpenPrice": 88888.0,
             "qty": "0.05", "side": "BUY"},
            {"positionId": "pos-right", "avgOpenPrice": 47000.0,
             "qty": "0.02", "side": "BUY", "leverage": 50,
             "marginMode": "CROSS"},
        ]
        inject_broker(ctx, FakeBroker("bitunix", positions=positions))
        status = placement.detect_fill(
            ctx, setup, "ord-1", fill_checker_out(), "limit")
        self.assertEqual(status, "in_trade")
        self.assertEqual(setup["entry_price"], 47000.0)
        self.assertEqual(setup["position_id"], "pos-right")
        self.assertEqual(setup["position_leverage"], 50)
        self.assertEqual(setup["position_margin_mode"], "CROSS")
        self.assertNotIn("entry_price_unverified", setup)
        self.assertEqual(ctx.in_trade_count["bitunix"], 1)
        self.assertIn("btc-long-limit limit filled @ 47000.0",
                      ctx.main_notes)

    def test_bitunix_unreadable_fill_marks_unverified_not_raise(self):
        # No matching position: keep the guard price, mark unverified,
        # still in_trade (the old code raised SetupError here).
        ctx = fake_ctx()
        setup = fill_setup()
        inject_broker(ctx, FakeBroker("bitunix", positions=[
            {"positionId": "pos-other", "avgOpenPrice": 99999.0,
             "qty": "0.05", "side": "SELL"}]))
        status = placement.detect_fill(
            ctx, setup, "ord-1", fill_checker_out(), "limit")
        self.assertEqual(status, "in_trade")
        self.assertEqual(setup["entry_price"], 48000.0)
        self.assertTrue(setup["entry_price_unverified"])
        self.assertNotIn("position_id", setup)

    def test_ibkr_fill_records_price_without_direct_status_set(self):
        # The IBKR limit fill used to set setup["status"] = "in_trade"
        # directly; the helper returns "in_trade" and leaves the setup
        # dict's status alone (the run loop persists the return value).
        ctx = fake_ctx()
        setup = fill_setup(venue="ibkr")
        inject_broker(ctx, FakeBroker("ibkr", order_details={
            "ord-9": {"status": "Filled", "average_price": "47100.0"}}))
        status = placement.detect_fill(
            ctx, setup, "ord-9", fill_checker_out(), "limit")
        self.assertEqual(status, "in_trade")
        self.assertEqual(setup["entry_price"], 47100.0)
        self.assertEqual(setup["status"], "watching")
        self.assertNotIn("entry_price_unverified", setup)
        self.assertIn("btc-long-limit limit filled @ 47100.0",
                      ctx.main_notes)


# ---------------------------------------------------------------- Line math

def run_checker(setup, patches=None):
    """Run the Bitunix checker's main() on `setup` with `patches`
    applied (module attribute -> replacement). Returns the parsed
    JSON output. Raises AssertionError if main() exits with an error."""
    import contextlib
    import io
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
        json.dump(setup, f)
        path = f.name
    saved_argv = sys.argv
    saved = {}
    try:
        for name, fn in (patches or {}).items():
            saved[name] = getattr(BITUNIX, name)
            setattr(BITUNIX, name, fn)
        sys.argv = ["check_setup.py", path]
        buf = io.StringIO()
        try:
            with contextlib.redirect_stdout(buf):
                BITUNIX.main()
        except SystemExit as e:
            raise AssertionError(
                "checker exited (%s); output: %s" % (e.code, buf.getvalue()))
        return json.loads(buf.getvalue())
    finally:
        for name, fn in saved.items():
            setattr(BITUNIX, name, fn)
        sys.argv = saved_argv
        os.unlink(path)


class TestLineMathRouting(unittest.TestCase):
    def test_line_from_cfg_parses_once(self):
        cfg = {"anchor2": {"price": 47000.0,
                           "time_utc": "2026-12-09 04:00"},
               "log_slope_per_bar": 0.001}
        line = BITUNIX.Line.from_cfg(cfg)
        self.assertEqual(line.a2_price, 47000.0)
        self.assertEqual(line.a2_time, utc(2026, 12, 9, 4, 0))
        self.assertEqual(line.slope, 0.001)
        # 3 line bars after anchor2 (4h bars): 47000 * exp(0.003).
        self.assertAlmostEqual(
            line.value_at(4 * 3600, utc(2026, 12, 9, 16, 0)),
            47000.0 * math.exp(0.003), places=6)

    def test_line_value_at_instant_delegates_to_line(self):
        cfg = {"anchor2": {"price": 47000.0,
                           "time_utc": "2026-12-09 04:00"},
               "log_slope_per_bar": 0.001}
        instant = utc(2026, 12, 9, 18, 1)
        self.assertAlmostEqual(
            BITUNIX.line_value_at_instant(cfg, 4 * 3600, instant),
            BITUNIX.Line.from_cfg(cfg).value_at(4 * 3600, instant),
            places=9)
        self.assertAlmostEqual(
            BITUNIX.line_value_at_instant(cfg, 4 * 3600, instant),
            47000.0 * math.exp(0.001 * (14 * 3600 + 60) / (4 * 3600)),
            places=6)

    def test_decoupled_forming_line_uses_utcnow(self):
        # A decoupled line trigger (4h trigger, 1h line): the forming
        # bar's line value is the ray at "now" in line bars. Patching
        # _utcnow must control it (the old code called
        # dt.datetime.now() inline here, so it was not deterministic).
        setup = {
            "id": "btc-long-decoupled", "symbol": "BTCUSDT",
            "venue": "bitunix", "direction": "long",
            "timeframe": "4h", "line_timeframe": "1h",
            "chart_feed": "BITUNIX:BTCUSDT",
            "line": {"kind": "ray", "scale": "log",
                     "anchor1": {"price": 47000.0,
                                 "time_utc": "2026-12-09 00:00"},
                     "anchor2": {"price": 47000.0,
                                 "time_utc": "2026-12-09 04:00"},
                     "log_slope_per_bar": 0.001},
            "target": 50000, "stop": "none", "size": 0.02,
            "exit": {"price": 46000, "timeframe": "1d"},
            "created": "2026-12-09T10:00:00-08:00", "category": "reps",
        }
        base = dt.datetime(2026, 12, 9, 8, 0, tzinfo=dt.timezone.utc)
        bars = [{"open_utc": base - dt.timedelta(hours=4 * i),
                 "open": 48000.0, "high": 48100.0, "low": 47900.0,
                 "close": 48000.0} for i in range(3)]
        daily = [{"open_utc": dt.datetime(2026, 12, 8, tzinfo=dt.timezone.utc)
                  - dt.timedelta(days=i),
                  "open": 48000.0, "high": 48100.0, "low": 47900.0,
                  "close": 48000.0} for i in range(3)]
        patches = {
            "fetch_bars": lambda s, tf, src="spot", limit=10,
            end_time_s=None: daily if tf == "1d" else bars,
            "last_price_for_source": lambda s, src: 48050.0,
            "_utcnow": lambda: utc(2026, 12, 9, 18, 1),
        }
        out = run_checker(setup, patches)
        # "now" is 18:01 UTC; anchor2 is 04:00; 1h bars: N = 14 + 1/60.
        expected = round(
            47000.0 * math.exp(0.001 * (14 * 3600 + 60) / 3600), 1)
        self.assertEqual(out.get("forming_bar_line"), expected)


class DoEntryGuardTest(unittest.TestCase):
    """do_entry refuses a limit setup (item 8): the limit branches
    were unreachable because process_setup routes limit setups to
    the limit flows, so they were replaced by a SetupError guard
    instead of a market order for a snipe."""

    def test_do_entry_refuses_limit_setup(self):
        setup = limit_setup()
        ctx = monitor.RunContext(utc(2026, 12, 9, 18, 1), dry_run=True)
        ctx.bitunix_defaults = {}
        ctx.ibkr_paused = False
        # Per-run mocks on the RunContext (Dec 10).
        ctx.checker_mock = {
            setup["id"] + ":anchor-check": {"status": "anchor_ok"}}
        ctx.venue_mock = dict(VENUE_ACCOUNT)
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, setup["id"] + ".json")
            with open(path, "w", encoding="utf-8") as f:
                json.dump(setup, f)
            ctx.setup_paths = {setup["id"]: path}
            with self.assertRaises(store.SetupError) as cm:
                entry.TriggerEntry().place(ctx, setup,
                                 checker_out("no_trigger", 48000.0))
        self.assertIn("limit entries route to the limit flows",
                      str(cm.exception))
        # No order was placed and the setup is unchanged.
        self.assertNotIn("order_id", setup)
        self.assertEqual(setup["status"], "watching")


class _PositionsSigner:
    """Fake bitunix_signer for the idempotency guard: returns canned
    positions for get_pending_positions and a canned order status for
    get_order_detail."""

    def __init__(self, positions=None, order_status="NEW_"):
        self.positions = list(positions or [])
        self.order_status = order_status
        self.calls = []

    def __call__(self, method, path, params=None, data=None, timeout=30):
        self.calls.append((method, path))
        if "get_pending_positions" in path:
            return {"code": 0, "data": list(self.positions)}
        if "get_order_detail" in path:
            return {"code": 0, "data": {"status": self.order_status}}
        if "get_leverage_margin_mode" in path:
            return {"code": 0,
                    "data": {"marginMode": "CROSS", "leverage": 5}}
        return {"code": 0, "data": {}}


class IdempotencyGuardTest(unittest.TestCase):
    """Direct unit tests for the idempotency early return in
    run_entry_guards (item 11): a setup that already has its own
    position or a live order is treated as placed ("in_trade")
    without placing anything. The guard is shared, so one test at
    the helper level covers all three flows."""

    def run_guards(self, setup, signer):
        # The pairing step runs the anchor check for a limit setup, so
        # the mock and the setup path are provided even though the
        # idempotency tests return before reaching it.
        ctx = fake_ctx()
        # The real BitunixBroker on the fake signer, on the context.
        inject_broker(ctx, bitunix_broker(signer))
        # The run's checker mock, on the RunContext (Dec 10).
        ctx.checker_mock = {
            setup["id"] + ":anchor-check": {"status": "anchor_ok"}}
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, setup["id"] + ".json")
            with open(path, "w", encoding="utf-8") as f:
                json.dump(setup, f)
            ctx.setup_paths = {setup["id"]: path}
            # The guards take the wanted order since ADR-0040, and leave
            # the price they judged on it.
            want = placement.Wanted(setup, "limit", 48000.0)
            status = placement.run_entry_guards(
                ctx, setup, checker_out("no_trigger", 48000.0), want)
            return status, want.current

    def test_position_id_match_returns_in_trade(self):
        setup = limit_setup(position_id="pos-1")
        signer = _PositionsSigner([{"positionId": "pos-1", "side": "BUY",
                                    "qty": "0.02"}])
        status, current = self.run_guards(setup, signer)
        self.assertEqual(status, "in_trade")
        self.assertIsNone(current)
        self.assertEqual([c for c in signer.calls if c[0] == "POST"], [])

    def test_live_order_id_returns_in_trade(self):
        setup = limit_setup(order_id="ord-1")
        signer = _PositionsSigner(order_status="NEW_")
        status, current = self.run_guards(setup, signer)
        self.assertEqual(status, "in_trade")
        self.assertIsNone(current)
        self.assertEqual([c for c in signer.calls if c[0] == "POST"], [])

    def test_other_setup_position_does_not_block(self):
        # A position on the same symbol belonging to another setup
        # (a different positionId) does NOT establish a duplicate.
        setup = limit_setup(position_id="pos-1")
        signer = _PositionsSigner([{"positionId": "pos-9", "side": "BUY",
                                    "qty": "0.02"}])
        status, current = self.run_guards(setup, signer)
        # Not a duplicate: the guards pass (None) and the account
        # state read ran (the signer was consulted for the order
        # detail, then the placement guard, cap, and account state).
        self.assertIsNone(status)
        self.assertEqual(current, 48000.0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
