#!/usr/bin/env python3
"""Candle contract tests (ADR-0031, Dec 22, 2026 audit batch 1).

Checker output conflated candle roles and caused the Dec 22 ETH
wrong-candle bugs: the health probe read the EVALUATED bar as the
newest closed bar, and past-target judged a prior close (1508.42)
against a trigger close (1453.01, target 1480.45). The contract
names every bar by role (evaluated_bar, newest_closed_bar,
recent_closed_bars oldest-first closed-only, exit_newest_bar,
exit_hit_bar, now_price + now_price_asof); legacy fields are derived
for compatibility. This file pins:

- placement guard: fresh now_price only, never the evaluated close;
  now_price None / missing asof / stale / future refuses loudly;
- watermarks monotonic in every setter: max(existing, stamp);
- crypto bar validation: forming dropped, ascending sorted,
  identical duplicates deduped, conflicting duplicates and off-grid
  opens refused (spot and perp parsing, fetch_bars any feed);
- checker fields carry the right roles (creation-bar trigger,
  exit hit vs newest, IBKR too);
- health identity reads newest_closed_bar, never evaluated_bar.

All exchange/gateway calls are faked; no network, no live state.

Run from the trading goal dir:
    python3 tests/test_candle_contract.py
"""
import datetime as dt
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _harness import load_checker, load_lib, load_monitor, run_checker

BITUNIX = load_checker("bitunix")
IBKR = load_checker("ibkr")
load_monitor()
import checker as checker_runner  # noqa: E402
import edit as edit_ops  # noqa: E402
import instrument  # noqa: E402
import placement  # noqa: E402
import setup as store  # noqa: E402

UTC = dt.timezone.utc


def utc(y, m, d, hh, mm=0):
    return dt.datetime(y, m, d, hh, mm, tzinfo=UTC)


def bar(open_utc, close):
    return {"open_utc": open_utc, "open": close, "high": close,
            "low": close, "close": close}


# ---------------------------------------------------------- placement guard

class TestPlacementGuardFreshNowPrice(unittest.TestCase):
    NOW = utc(2026, 12, 22, 8, 22)

    def setup(self, **kw):
        s = {"id": "eth-long", "venue": "bitunix", "symbol": "ETHUSDT",
             "direction": "long", "target": 1480.45}
        s.update(kw)
        return s

    def out(self, **kw):
        o = {"status": "trigger", "close": 1453.01,
             "evaluated_bar": {"timeframe": "4h",
                               "open_utc": "2026-12-22T04:00:00Z",
                               "close": 1453.01},
             "now_price": 1453.35,
             "now_price_asof": "2026-12-22T08:21:30Z"}
        o.update(kw)
        return o

    def test_now_price_none_refuses_never_evaluated_close(self):
        # The exact audit case: now_price unread, evaluated close
        # present and inside target. The guard must refuse, not
        # judge past-target on the candle close.
        with self.assertRaises(store.SetupError) as cm:
            placement.placement_guard_passes(
                self.setup(), self.out(now_price=None,
                                       now_price_asof=None),
                now=self.NOW)
        self.assertIn("no now_price", str(cm.exception))

    def test_now_price_none_refuses_even_without_target(self):
        with self.assertRaises(store.SetupError):
            placement.placement_guard_passes(
                self.setup(target=None),
                self.out(now_price=None, now_price_asof=None),
                now=self.NOW)

    def test_missing_asof_refuses(self):
        o = self.out()
        del o["now_price_asof"]
        with self.assertRaises(store.SetupError) as cm:
            placement.placement_guard_passes(self.setup(), o,
                                             now=self.NOW)
        self.assertIn("now_price_asof", str(cm.exception))

    def test_stale_now_price_refuses(self):
        with self.assertRaises(store.SetupError) as cm:
            placement.placement_guard_passes(
                self.setup(),
                self.out(now_price_asof="2026-12-22T08:00:00Z"),
                now=self.NOW)
        self.assertIn("stale", str(cm.exception))

    def test_future_asof_refuses(self):
        with self.assertRaises(store.SetupError):
            placement.placement_guard_passes(
                self.setup(),
                self.out(now_price_asof="2026-12-22T09:22:00Z"),
                now=self.NOW)

    def test_fresh_now_price_judges_target(self):
        passes, current = placement.placement_guard_passes(
            self.setup(), self.out(), now=self.NOW)
        self.assertTrue(passes)
        self.assertEqual(current, 1453.35)
        passes, current = placement.placement_guard_passes(
            self.setup(), self.out(now_price=1480.45), now=self.NOW)
        self.assertFalse(passes)
        self.assertEqual(current, 1480.45)


# --------------------------------------------------------------- watermarks

class TestWatermarkMonotonic(unittest.TestCase):
    def test_advance_watermark_never_regresses(self):
        s = {"timeframe": "4h",
             "watermarks": {"4h": "2026-12-22T04:00:00Z"}}
        stored = store.advance_watermark(s, {"watermark": {"trigger": {
            "timeframe": "4h",
            "newest_open_utc": "2026-12-22T00:00:00Z"}}})
        self.assertEqual(stored, "2026-12-22T04:00:00Z")
        self.assertEqual(s["watermarks"]["4h"], "2026-12-22T04:00:00Z")
        stored = store.advance_watermark(s, {"watermark": {"trigger": {
            "timeframe": "4h",
            "newest_open_utc": "2026-12-22T08:00:00Z"}}})
        self.assertEqual(stored, "2026-12-22T08:00:00Z")

    def test_advance_watermark_reads_contract_newest(self):
        s = {"timeframe": "4h", "watermarks": {}}
        stored = store.advance_watermark(s, {
            "evaluated_bar": {"open_utc": "2026-12-22T00:00:00Z"},
            "newest_closed_bar": {"open_utc": "2026-12-22T04:00:00Z"}})
        self.assertEqual(stored, "2026-12-22T04:00:00Z")

    def test_set_exit_watermark_never_regresses(self):
        s = {"timeframe": "4h", "exit": {"price": 1400, "timeframe": "4h"},
             "watermarks": {"4h": "2026-12-22T04:00:00Z"}}
        stored = store.set_exit_watermark(s, {"watermark": {"exit": {
            "timeframe": "4h",
            "newest_open_utc": "2026-12-22T00:00:00Z"}}})
        self.assertEqual(stored, "2026-12-22T04:00:00Z")
        self.assertEqual(s["watermarks"]["4h"], "2026-12-22T04:00:00Z")

    def test_set_exit_watermark_prefers_exit_newest_over_hit(self):
        # Legacy exit_bar_utc is the HIT bar for a price exit; the
        # watermark identity is exit_newest_bar.
        s = {"timeframe": "4h", "exit": {"price": 1400, "timeframe": "4h"},
             "watermarks": {}}
        stored = store.set_exit_watermark(s, {
            "exit_bar_utc": "2026-12-22 00:00",
            "exit_hit_bar": {"open_utc": "2026-12-22T00:00:00Z"},
            "exit_newest_bar": {"open_utc": "2026-12-22T04:00:00Z"}})
        self.assertEqual(stored, "2026-12-22T04:00:00Z")

    def test_set_exit_watermark_stamp_never_regresses(self):
        s = {"timeframe": "4h", "exit": {"price": 1400, "timeframe": "4h"},
             "watermarks": {"4h": "2026-12-22T04:00:00Z"}}
        self.assertEqual(
            store.set_exit_watermark_stamp(s, "2026-12-22T00:00:00Z"),
            "2026-12-22T04:00:00Z")
        self.assertEqual(s["watermarks"]["4h"], "2026-12-22T04:00:00Z")

    def test_unparseable_existing_watermark_refuses_loud(self):
        s = {"timeframe": "4h", "watermarks": {"4h": "not-a-stamp"}}
        with self.assertRaises(store.SetupError):
            store.advance_watermark(s, {"watermark": {"trigger": {
                "timeframe": "4h",
                "newest_open_utc": "2026-12-22T04:00:00Z"}}})
        self.assertEqual(s["watermarks"]["4h"], "not-a-stamp")

    def test_edit_seed_never_regresses(self):
        s = {"id": "x", "venue": "bitunix", "symbol": "ETHUSDT",
             "direction": "long", "status": "watching",
             "timeframe": "4h", "trigger_price": 1448.02,
             "watermarks": {"4h": "2026-12-22T08:00:00Z"}}
        new = dict(s, trigger_price=1450.0,
                   watermarks=dict(s["watermarks"]))
        notes = edit_ops.seed_edit_watermarks(
            s, new, {"trigger_price"}, utc(2026, 12, 22, 9, 0))
        self.assertEqual(new["watermarks"]["4h"],
                         "2026-12-22T08:00:00Z")
        self.assertEqual(notes, [])


# ------------------------------------------------------------ crypto bars

class TestCryptoBarValidation(unittest.TestCase):
    NOW = utc(2026, 12, 22, 9, 0)  # 08:00 4h bar still forming

    def test_forming_bar_dropped(self):
        bars = [bar(utc(2026, 12, 22, 8), 3.0),
                bar(utc(2026, 12, 22, 4), 2.0),
                bar(utc(2026, 12, 22, 0), 1.0)]
        out = instrument.normalize_crypto_bars(bars, "4h", now=self.NOW)
        self.assertEqual([b["close"] for b in out], [2.0, 1.0])

    def test_ascending_sorted_newest_first(self):
        bars = [bar(utc(2026, 12, 22, 0), 1.0),
                bar(utc(2026, 12, 22, 4), 2.0)]
        out = instrument.normalize_crypto_bars(bars, "4h", now=self.NOW)
        self.assertEqual([b["close"] for b in out], [2.0, 1.0])

    def test_identical_duplicate_deduped(self):
        bars = [bar(utc(2026, 12, 22, 4), 2.0),
                bar(utc(2026, 12, 22, 4), 2.0),
                bar(utc(2026, 12, 22, 0), 1.0)]
        out = instrument.normalize_crypto_bars(bars, "4h", now=self.NOW)
        self.assertEqual([b["close"] for b in out], [2.0, 1.0])

    def test_conflicting_duplicate_refused(self):
        bars = [bar(utc(2026, 12, 22, 4), 2.0),
                bar(utc(2026, 12, 22, 4), 2.5)]
        with self.assertRaises(RuntimeError) as cm:
            instrument.normalize_crypto_bars(bars, "4h", now=self.NOW)
        self.assertIn("conflicting", str(cm.exception))

    def test_off_grid_open_refused(self):
        bars = [bar(utc(2026, 12, 22, 4, 7), 2.0),
                bar(utc(2026, 12, 22, 0, 7), 1.0)]
        with self.assertRaises(RuntimeError) as cm:
            instrument.normalize_crypto_bars(bars, "4h", now=self.NOW)
        self.assertIn("off the UTC grid", str(cm.exception))

    def test_spot_parsing_normalizes(self):
        payload = {"code": "0", "data": [
            {"ts": "2026-12-22T00:00:00Z", "open": "1", "high": "1",
             "low": "1", "close": "1"},
            {"ts": "2026-12-22T08:00:00Z", "open": "3", "high": "3",
             "low": "3", "close": "3"},
            {"ts": "2026-12-22T04:00:00Z", "open": "2", "high": "2",
             "low": "2", "close": "2"},
            {"ts": "2026-12-22T04:00:00Z", "open": "2", "high": "2",
             "low": "2", "close": "2"},
        ]}
        out = instrument.spot_bars("ETHUSDT", "4h",
                                   get=lambda url: payload,
                                   now=self.NOW)
        self.assertEqual([b["close"] for b in out], [2.0, 1.0])

    def test_perp_parsing_normalizes(self):
        def row(h, c):
            t = utc(2026, 12, 22, h)
            return {"time": str(int(t.timestamp() * 1000)),
                    "open": str(c), "high": str(c), "low": str(c),
                    "close": str(c)}
        payload = {"code": 0, "data": [row(0, 1), row(8, 3), row(4, 2)]}
        out = instrument.perp_bars("XAGUSDT", "4h",
                                   get=lambda url: payload,
                                   now=self.NOW)
        self.assertEqual([b["close"] for b in out], [2.0, 1.0])

    def test_fetch_bars_normalizes_any_feed(self):
        class Feed:
            @staticmethod
            def spot_bars(sym, tf, limit=10, end_time_s=None):
                return [bar(utc(2026, 12, 22, 0), 1.0),
                        bar(utc(2026, 12, 22, 8), 3.0),
                        bar(utc(2026, 12, 22, 4), 2.0)]
            perp_bars = spot_bars
            spot_last_price = staticmethod(lambda sym: 1.0)
            perp_last_price = staticmethod(lambda sym: 1.0)
        inst = instrument.CryptoInstrument("ETHUSDT", "spot", feed=Feed)
        out = inst.fetch_bars("4h", now=self.NOW)
        self.assertEqual([b["close"] for b in out], [2.0, 1.0])

    def test_checker_refuses_off_grid_contiguous(self):
        cfg = BITUNIX.validate({
            "id": "t", "symbol": "ETHUSDT", "direction": "long",
            "timeframe": "4h", "trigger_price": 1448.02,
            "target": 1480.45})
        bars = [bar(utc(2026, 12, 22, 4, 7), 1453.01),
                bar(utc(2026, 12, 22, 0, 7), 1508.42)]
        with self.assertRaises(BITUNIX.CheckerError) as cm:
            BITUNIX.evaluate_entry(cfg, bars, 1453.35,
                                   utc(2026, 12, 22, 9, 0))
        self.assertIn("off the 4h UTC grid", cm.exception.reason)


# --------------------------------------------------------- checker roles

class TestBitunixCheckerRoles(unittest.TestCase):
    def eth_cfg(self, **kw):
        setup = {"id": "eth-long", "symbol": "ETHUSDT",
                 "direction": "long", "timeframe": "4h",
                 "trigger_price": 1448.02, "target": 1480.45,
                 "created": "2026-12-21T23:54:36-08:00"}
        setup.update(kw)
        return BITUNIX.validate(setup)

    def eth_bars(self):
        return [
            {"open_utc": utc(2026, 12, 22, 4), "open": 1508.42,
             "high": 1508.54, "low": 1446.56, "close": 1453.01},
            {"open_utc": utc(2026, 12, 22, 0), "open": 1490.0,
             "high": 1510.0, "low": 1485.0, "close": 1508.42},
            {"open_utc": utc(2026, 12, 21, 20), "open": 1470.0,
             "high": 1495.0, "low": 1465.0, "close": 1490.0},
        ]

    def test_roles_on_trigger(self):
        out, _ctx = BITUNIX.evaluate_entry(
            self.eth_cfg(), self.eth_bars(), 1453.35,
            utc(2026, 12, 22, 8, 22),
            now_price_asof=utc(2026, 12, 22, 8, 21))
        self.assertEqual(out["status"], "trigger")
        self.assertEqual(out["evaluated_bar"],
                         {"timeframe": "4h",
                          "open_utc": "2026-12-22T04:00:00Z",
                          "close": 1453.01})
        self.assertEqual(out["newest_closed_bar"],
                         out["evaluated_bar"])
        self.assertEqual(
            [b["open_utc"] for b in out["recent_closed_bars"]],
            ["2026-12-21T20:00:00Z", "2026-12-22T00:00:00Z",
             "2026-12-22T04:00:00Z"])  # oldest first, closed only
        self.assertEqual(out["now_price"], 1453.35)
        self.assertEqual(out["now_price_asof"],
                         "2026-12-22T08:21:00Z")
        # Legacy derived, unchanged shapes.
        self.assertEqual(out["closed_bar_utc"], "2026-12-22 04:00")
        self.assertEqual(out["close"], 1453.01)
        self.assertEqual(out["bar"]["open_utc"],
                         "2026-12-22T04:00:00Z")
        self.assertEqual(out["bars"][0]["open_utc"],
                         "2026-12-22T04:00:00Z")

    def test_evaluated_creation_bar_vs_newest(self):
        # Creation bar triggers, newest does not: evaluated is the
        # creation bar, newest/recent/health stay on the newest.
        cfg = BITUNIX.validate({
            "id": "t", "symbol": "BTCUSDT", "direction": "long",
            "timeframe": "1h", "trigger_price": 47500.0,
            "target": 50000, "created": "2026-12-09T17:30:00+00:00"})
        bars = [bar(utc(2026, 12, 9, 18), 47000.0),
                bar(utc(2026, 12, 9, 17), 47000.0),
                bar(utc(2026, 12, 9, 16), 48000.0)]
        out, _ctx = BITUNIX.evaluate_entry(cfg, bars, 47050.0,
                                           utc(2026, 12, 9, 19, 1))
        self.assertEqual(out["status"], "trigger")
        self.assertEqual(out["evaluated_bar"]["open_utc"],
                         "2026-12-09T16:00:00Z")
        self.assertEqual(out["newest_closed_bar"]["open_utc"],
                         "2026-12-09T18:00:00Z")
        self.assertEqual(out["recent_closed_bars"][-1]["open_utc"],
                         "2026-12-09T18:00:00Z")
        self.assertEqual(
            checker_runner.newest_closed_bar(out),
            utc(2026, 12, 9, 18))

    def test_now_price_none_asof_none(self):
        out, _ctx = BITUNIX.evaluate_entry(
            self.eth_cfg(), self.eth_bars(), None,
            utc(2026, 12, 22, 8, 22))
        self.assertIsNone(out["now_price"])
        self.assertIsNone(out["now_price_asof"])

    def test_exit_hit_vs_newest_roles_price(self):
        cfg = self.eth_cfg(
            exit={"price": 1460.0, "timeframe": "4h"},
            watermarks={"4h": "2026-12-21T20:00:00Z"})
        fields, _dt = BITUNIX.evaluate_exit(
            cfg, self.eth_bars(), utc(2026, 12, 22, 4), 1453.01,
            now=utc(2026, 12, 22, 8, 22))
        self.assertTrue(fields["exit_hit"])
        self.assertEqual(fields["exit_newest_bar"]["open_utc"],
                         "2026-12-22T04:00:00Z")
        self.assertEqual(fields["exit_newest_bar"]["close"], 1453.01)
        # First missed bar closing below 1460 is the newest here;
        # use a level the 00:00 bar also breaks to separate roles.
        cfg = self.eth_cfg(
            exit={"price": 1510.0, "timeframe": "4h"},
            watermarks={"4h": "2026-12-21T20:00:00Z"})
        fields, _dt = BITUNIX.evaluate_exit(
            cfg, self.eth_bars(), utc(2026, 12, 22, 4), 1453.01,
            now=utc(2026, 12, 22, 8, 22))
        self.assertTrue(fields["exit_hit"])
        self.assertEqual(fields["exit_hit_bar"]["open_utc"],
                         "2026-12-22T00:00:00Z")
        self.assertEqual(fields["exit_hit_bar"]["close"], 1508.42)
        self.assertEqual(fields["exit_newest_bar"]["open_utc"],
                         "2026-12-22T04:00:00Z")
        # Legacy price-exit fields still report the hit bar.
        self.assertEqual(fields["exit_bar_utc"], "2026-12-22 00:00")
        self.assertEqual(fields["exit_close"], 1508.42)

    def test_exit_no_hit_hit_bar_none(self):
        cfg = self.eth_cfg(
            exit={"price": 1400.0, "timeframe": "4h"},
            watermarks={"4h": "2026-12-21T20:00:00Z"})
        fields, _dt = BITUNIX.evaluate_exit(
            cfg, self.eth_bars(), utc(2026, 12, 22, 4), 1453.01,
            now=utc(2026, 12, 22, 8, 22))
        self.assertFalse(fields["exit_hit"])
        self.assertIsNone(fields["exit_hit_bar"])
        self.assertEqual(fields["exit_newest_bar"]["open_utc"],
                         "2026-12-22T04:00:00Z")


class TestIbkrCheckerRoles(unittest.TestCase):
    def run_ibkr(self, setup):
        start = utc(2026, 12, 9, 14)
        h1 = []
        for i in range(6):
            t = start + dt.timedelta(hours=i)
            c = 6800.0 + i
            h1.append({"open_ts": int(t.timestamp()), "open": c,
                       "high": c, "low": c, "close": c})
        patches = {
            "resolve_front_month": lambda symbol: (1, 5.0),
            "fetch_1h_bars": lambda conid, period="5d": (h1, 6805.5),
            "fetch_30m_bars": lambda conid, period="1d": ([], None),
            "fetch_1d_bars": lambda conid, period="1y": ([], None, None),
        }
        return run_checker(IBKR, setup, patches)

    def test_price_entry_roles_and_exit_roles(self):
        out = self.run_ibkr({
            "id": "mes-long", "symbol": "MES", "venue": "ibkr",
            "direction": "long", "timeframe": "1h",
            "trigger_price": 6804.0, "target": 7000,
            "chart_feed": "CME_MINI:MES1!",
            "exit": {"price": 6803.0, "timeframe": "1h"},
            "watermarks": {"1h": "2026-12-09T16:00:00Z"}})
        self.assertEqual(out["evaluated_bar"]["open_utc"],
                         "2026-12-09T19:00:00Z")
        self.assertEqual(out["newest_closed_bar"],
                         out["evaluated_bar"])
        self.assertEqual(
            [b["open_utc"] for b in out["recent_closed_bars"]],
            ["2026-12-09T17:00:00Z", "2026-12-09T18:00:00Z",
             "2026-12-09T19:00:00Z"])
        self.assertEqual(out["now_price"], 6805.5)
        self.assertIsNotNone(out["now_price_asof"])
        self.assertEqual(out["exit_newest_bar"]["open_utc"],
                         "2026-12-09T19:00:00Z")
        self.assertIsNone(out["exit_hit_bar"])
        self.assertFalse(out["exit_hit"])


# ------------------------------------------------------------------- health

class TestHealthNewestIdentity(unittest.TestCase):
    def test_newest_closed_bar_wins_over_evaluated(self):
        out = {
            "evaluated_bar": {"open_utc": "2026-12-22T00:00:00Z"},
            "newest_closed_bar": {"open_utc": "2026-12-22T04:00:00Z"},
            "closed_bar_utc": "2026-12-22 00:00",
            "bar": {"open_utc": "2026-12-22T04:00:00Z"},
        }
        self.assertEqual(checker_runner.newest_closed_bar(out),
                         utc(2026, 12, 22, 4))

    def test_contract_without_newest_never_evaluated(self):
        out = {"evaluated_bar": None, "newest_closed_bar": None,
               "closed_bar_utc": "2026-12-22 00:00"}
        self.assertIsNone(checker_runner.newest_closed_bar(out))

    def test_legacy_fallback_unchanged(self):
        out = {"closed_bar_utc": "2026-12-22 00:00",
               "bar": {"open_utc": "2026-12-22T04:00:00Z"}}
        self.assertEqual(checker_runner.newest_closed_bar(out),
                         utc(2026, 12, 22, 4))
        out = {"closed_bar_utc": "2026-12-22 00:00"}
        self.assertEqual(checker_runner.newest_closed_bar(out),
                         utc(2026, 12, 22, 0))


if __name__ == "__main__":
    unittest.main()
