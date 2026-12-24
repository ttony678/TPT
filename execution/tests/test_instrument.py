#!/usr/bin/env python3
"""Instrument abstraction unit tests (Dec 10, 2026).

Pins lib/instrument.py: the bar grid (crypto UTC vs CME ET session),
the day close (UTC midnight vs settlement), the session (24/7 vs CME
Globex hours), the instrument_for factory (crypto spot/perp, CME MES,
and its three refusals), supported timeframes, labels/units, the
shared Line ray math, and the CME settlement/session-close offsets the
IBKR checker routes through. Also the monitor's use of the instrument:
checker selection, venue label and units, venue validation, and the
supported-timeframe lookup.

All fetches are faked (an injected feed); no network.
"""
import datetime as dt
import json
import os
import subprocess
import sys
import tempfile
import unittest
import unittest.mock as mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _harness import EXECUTION_DIR, _CHECKER_PATHS, load_checker, load_monitor, make_ctx

sys.path.insert(0, os.path.join(EXECUTION_DIR, "..", "lib"))
import instrument  # noqa: E402

BITUNIX = load_checker("bitunix")
IBKR = load_checker("ibkr")
monitor = load_monitor()
import checker as checker_runner  # noqa: E402  (lib/checker.py)
import setup as store  # noqa: E402  (lib/setup.py, the Store + Setup)

UTC = dt.timezone.utc
ET = instrument.ET


def utc(*a):
    return dt.datetime(*a, tzinfo=UTC)


def et(*a):
    return dt.datetime(*a, tzinfo=ET)


class TestFactory(unittest.TestCase):
    def test_crypto_spot_default(self):
        inst = instrument.instrument_for(
            {"venue": "bitunix", "symbol": "BTCUSDT"})
        self.assertIsInstance(inst, instrument.CryptoInstrument)
        self.assertEqual((inst.venue, inst.symbol, inst.bar_source),
                         ("bitunix", "BTCUSDT", "spot"))

    def test_crypto_perp(self):
        inst = instrument.instrument_for(
            {"venue": "bitunix", "symbol": "XAGUSDT", "bar_source": "perp"})
        self.assertIsInstance(inst, instrument.CryptoInstrument)
        self.assertEqual(inst.bar_source, "perp")
        self.assertEqual(inst.chart_feed(), "BITUNIX:XAGUSDT.P")

    def test_cme_mes(self):
        inst = instrument.instrument_for({"venue": "ibkr", "symbol": "MES"})
        self.assertIsInstance(inst, instrument.CMEInstrument)
        self.assertEqual((inst.venue, inst.symbol, inst.bar_source),
                         ("ibkr", "MES", None))

    def test_unknown_venue_error(self):
        with self.assertRaises(instrument.InstrumentError) as cm:
            instrument.instrument_for({"venue": "kraken", "symbol": "BTC"})
        self.assertIn("unrecognized venue", str(cm.exception))

    def test_missing_venue_error(self):
        with self.assertRaises(instrument.InstrumentError):
            instrument.instrument_for({"symbol": "BTCUSDT"})

    def test_non_cme_ibkr_symbol_error(self):
        for sym in ("AAPL", "SPY", "MCL"):
            with self.subTest(symbol=sym):
                with self.assertRaises(instrument.InstrumentError) as cm:
                    instrument.instrument_for({"venue": "ibkr", "symbol": sym})
                self.assertIn("not a supported CME future", str(cm.exception))

    def test_unsupported_bar_source_error(self):
        with self.assertRaises(instrument.InstrumentError) as cm:
            instrument.instrument_for(
                {"venue": "bitunix", "symbol": "BTCUSDT", "bar_source": "mark"})
        self.assertEqual(str(cm.exception),
                         "bar_source 'mark' not supported (spot, perp)")

    def test_bar_source_on_ibkr_error(self):
        with self.assertRaises(instrument.InstrumentError):
            instrument.instrument_for(
                {"venue": "ibkr", "symbol": "MES", "bar_source": "spot"})

    def test_dispatch_on_instrument_class(self):
        crypto = instrument.instrument_for(
            {"venue": "bitunix", "symbol": "BTCUSDT",
             "instrument_class": "crypto"})
        self.assertIsInstance(crypto, instrument.CryptoInstrument)
        cme = instrument.instrument_for(
            {"venue": "ibkr", "symbol": "MES",
             "instrument_class": "cme_futures"})
        self.assertIsInstance(cme, instrument.CMEInstrument)
        # Capability flags ride the instrument, not the venue.
        self.assertTrue(type(crypto).hedge_mode())
        self.assertFalse(type(crypto).bracket_legs())
        self.assertFalse(type(cme).hedge_mode())
        self.assertTrue(type(cme).bracket_legs())
        self.assertEqual(type(cme).trigger_timeframes(),
                         frozenset(("30m", "1h")))
        self.assertIn("4h", type(crypto).trigger_timeframes())

    def test_us_equity_refused_any_symbol(self):
        # AAPL and MES-as-equity both refuse as unbuilt equity;
        # neither falls through to the CME grid.
        for sym in ("AAPL", "MES"):
            with self.subTest(symbol=sym):
                with self.assertRaises(
                        instrument.InstrumentError) as cm:
                    instrument.instrument_for(
                        {"venue": "ibkr", "symbol": sym,
                         "instrument_class": "us_equity"})
                self.assertIn("us_equity", str(cm.exception))
                self.assertIn("not built", str(cm.exception))

    def test_venue_class_mismatch_refused(self):
        for setup in (
                {"venue": "bitunix", "symbol": "BTCUSDT",
                 "instrument_class": "cme_futures"},
                {"venue": "ibkr", "symbol": "MES",
                 "instrument_class": "crypto"},
                {"venue": "bitunix", "symbol": "AAPL",
                 "instrument_class": "us_equity"}):
            with self.subTest(setup=setup):
                with self.assertRaises(
                        instrument.InstrumentError) as cm:
                    instrument.instrument_for(setup)
                self.assertIn("does not trade on venue",
                              str(cm.exception))

    def test_unknown_instrument_class_refused(self):
        with self.assertRaises(instrument.InstrumentError) as cm:
            instrument.instrument_for(
                {"venue": "ibkr", "symbol": "MES",
                 "instrument_class": "bond"})
        self.assertIn("unrecognized instrument_class",
                      str(cm.exception))

    def test_instrument_error_is_value_error(self):
        # The checkers' bar_source refusal catches ValueError.
        self.assertTrue(issubclass(instrument.InstrumentError, ValueError))


class TestCryptoGrid(unittest.TestCase):
    def setUp(self):
        self.i = instrument.CryptoInstrument("BTCUSDT")

    def test_epoch_aligned_opens(self):
        t = utc(2026, 12, 9, 18, 47)
        self.assertEqual(self.i.current_bar_open(t, "30m"), utc(2026, 12, 9, 18, 30))
        self.assertEqual(self.i.current_bar_open(t, "1h"), utc(2026, 12, 9, 18, 0))
        self.assertEqual(self.i.current_bar_open(t, "4h"), utc(2026, 12, 9, 16, 0))
        self.assertEqual(self.i.current_bar_open(t, "1d"), utc(2026, 12, 9, 0, 0))

    def test_1w_opens_monday_utc(self):
        # Wed Dec 9 2026 -> Monday Dec 7 00:00 UTC.
        self.assertEqual(self.i.current_bar_open(utc(2026, 12, 9, 18, 1), "1w"),
                         utc(2026, 12, 7))
        self.assertEqual(self.i.current_bar_open(utc(2026, 12, 7), "1w"),
                         utc(2026, 12, 7))

    def test_stable_within_bar_steps_on_new_bar(self):
        opens = {self.i.current_bar_open(utc(2026, 12, 9, 16) + dt.timedelta(minutes=m), "4h")
                 for m in range(0, 240, 7)}
        self.assertEqual(opens, {utc(2026, 12, 9, 16)})
        self.assertEqual(self.i.current_bar_open(utc(2026, 12, 9, 20), "4h"),
                         utc(2026, 12, 9, 20))

    def test_bar_close(self):
        o = utc(2026, 12, 9, 16)
        self.assertEqual(self.i.bar_close(o, "30m"), utc(2026, 12, 9, 16, 30))
        self.assertEqual(self.i.bar_close(o, "4h"), utc(2026, 12, 9, 20))
        self.assertEqual(self.i.bar_close(utc(2026, 12, 7), "1w"), utc(2026, 12, 14))

    def test_day_close_utc_midnight(self):
        self.assertEqual(self.i.day_close(dt.date(2026, 12, 9)), utc(2026, 12, 10))

    def test_always_in_session(self):
        for t in (utc(2026, 12, 12, 3), utc(2026, 12, 13, 22), utc(2026, 12, 9, 22)):
            self.assertTrue(self.i.is_in_session(t))

    def test_report_bar_hierarchy(self):
        self.assertEqual(self.i.report_bar_for_close(utc(2026, 12, 7))[0], "1w")
        self.assertEqual(self.i.report_bar_for_close(utc(2026, 12, 9))[0], "1d")
        self.assertEqual(self.i.report_bar_for_close(utc(2026, 12, 9, 8))[0], "4h")
        self.assertEqual(self.i.report_bar_for_close(utc(2026, 12, 9, 9))[0], "1h")
        self.assertEqual(self.i.report_bar_for_close(utc(2026, 12, 9, 9, 30))[0], "30m")

    def test_grid_label(self):
        self.assertEqual(self.i.grid_label("4h"), "crypto / UTC")


class TestCMEGrid(unittest.TestCase):
    def setUp(self):
        self.i = instrument.CMEInstrument("MES")

    def test_4h_buckets_session_anchored(self):
        # Buckets start 18, 22, 2, 6, 10, 14 ET.
        cases = [(et(2026, 12, 9, 18, 5), et(2026, 12, 9, 18)),
                 (et(2026, 12, 9, 23, 59), et(2026, 12, 9, 22)),
                 (et(2026, 12, 10, 1, 0), et(2026, 12, 9, 22)),
                 (et(2026, 12, 10, 2, 0), et(2026, 12, 10, 2)),
                 (et(2026, 12, 10, 9, 59), et(2026, 12, 10, 6)),
                 (et(2026, 12, 10, 13, 0), et(2026, 12, 10, 10)),
                 (et(2026, 12, 10, 16, 30), et(2026, 12, 10, 14))]
        for instant, start in cases:
            with self.subTest(instant=instant):
                self.assertEqual(self.i.current_bar_open(instant, "4h"),
                                 start.astimezone(UTC))

    def test_4h_not_epoch_aligned(self):
        # 18:00 ET = 23:00 UTC: a UTC-epoch 4h grid would say 20:00 UTC.
        t = et(2026, 12, 9, 19)
        self.assertNotEqual(self.i.current_bar_open(t, "4h"),
                            instrument.CryptoInstrument("X").current_bar_open(t, "4h"))

    def test_1d_opens_at_6pm_et(self):
        self.assertEqual(self.i.current_bar_open(et(2026, 12, 9, 13), "1d"),
                         et(2026, 12, 8, 18).astimezone(UTC))
        self.assertEqual(self.i.current_bar_open(et(2026, 12, 9, 18, 1), "1d"),
                         et(2026, 12, 9, 18).astimezone(UTC))

    def test_14h_bucket_closes_at_halt(self):
        o = et(2026, 12, 9, 14).astimezone(UTC)
        self.assertEqual(self.i.bar_close(o, "4h"), et(2026, 12, 9, 17).astimezone(UTC))
        o = et(2026, 12, 9, 10).astimezone(UTC)
        self.assertEqual(self.i.bar_close(o, "4h"), et(2026, 12, 9, 14).astimezone(UTC))

    def test_1d_bar_close_is_session_end(self):
        o = et(2026, 12, 8, 18).astimezone(UTC)
        self.assertEqual(self.i.bar_close(o, "1d"), et(2026, 12, 9, 17).astimezone(UTC))
        self.assertEqual(self.i.session_close_after_open(o), self.i.bar_close(o, "1d"))

    def test_day_close_is_settlement(self):
        self.assertEqual(self.i.day_close(dt.date(2026, 12, 9)),
                         et(2026, 12, 9, 16).astimezone(UTC))
        self.assertEqual(self.i.settlement_hour_et(), 16)

    def test_settlement_after_open_matches_old_offset(self):
        # The IBKR checker used open + 22h (settlement) and open + 23h
        # (session end); the instrument must reproduce both exactly.
        o = utc(2026, 12, 8, 23)
        self.assertEqual(self.i.settlement_after_open(o), o + dt.timedelta(hours=22))
        self.assertEqual(self.i.session_close_after_open(o), o + dt.timedelta(hours=23))
        self.assertEqual(self.i.settlement_after_open(o),
                         self.i.day_close(dt.date(2026, 12, 9)))

    def test_1w_not_built(self):
        with self.assertRaises(instrument.InstrumentError):
            self.i.current_bar_open(utc(2026, 12, 9), "1w")

    def test_session_hours(self):
        self.assertTrue(self.i.is_in_session(et(2026, 12, 9, 13)))       # Wed
        self.assertFalse(self.i.is_in_session(et(2026, 12, 9, 17, 30)))  # halt
        self.assertTrue(self.i.is_in_session(et(2026, 12, 9, 18)))
        self.assertFalse(self.i.is_in_session(et(2026, 12, 11, 17, 1)))  # Fri close
        self.assertFalse(self.i.is_in_session(et(2026, 12, 12, 12)))     # Sat
        self.assertFalse(self.i.is_in_session(et(2026, 12, 13, 17)))     # Sun pre-open
        self.assertTrue(self.i.is_in_session(et(2026, 12, 13, 18)))      # Sun open

    def test_report_bar_hierarchy(self):
        self.assertEqual(self.i.report_bar_for_close(et(2026, 12, 11, 17).astimezone(UTC))[0], "1w")
        self.assertEqual(self.i.report_bar_for_close(et(2026, 12, 9, 17).astimezone(UTC))[0], "1d")
        self.assertEqual(self.i.report_bar_for_close(et(2026, 12, 9, 14).astimezone(UTC))[0], "4h")
        self.assertEqual(self.i.report_bar_for_close(et(2026, 12, 9, 15).astimezone(UTC))[0], "1h")

    def test_grid_labels(self):
        self.assertEqual(self.i.grid_label("1h"), "cme_futures / 18:00 ET anchor")
        self.assertEqual(self.i.grid_label("30m"), "cme_futures / 30m clock grid")


class TestPropertiesAndData(unittest.TestCase):
    def test_supported_timeframes(self):
        crypto = instrument.CryptoInstrument.supported_timeframes()
        self.assertEqual(crypto, {"30m", "1h", "4h", "1d", "1w"})
        cme = instrument.CMEInstrument.supported_timeframes()
        self.assertEqual(cme, {"30m", "1h"})
        for tf in ("4h", "1d", "1w"):
            self.assertNotIn(tf, cme)

    def test_units_and_labels(self):
        c = instrument.CryptoInstrument("BTCUSDT")
        m = instrument.CMEInstrument("MES")
        self.assertEqual((c.realized_unit(), c.venue_label()), ("USDT", "Bitunix"))
        self.assertEqual((m.realized_unit(), m.venue_label()), ("paper", "IBKR"))
        self.assertEqual(m.tick_size(), 0.25)

    def test_checker_paths(self):
        self.assertEqual(os.path.realpath(instrument.CryptoInstrument.checker_path()),
                         os.path.realpath(_CHECKER_PATHS["bitunix"]))
        self.assertEqual(os.path.realpath(instrument.CMEInstrument.checker_path()),
                         os.path.realpath(_CHECKER_PATHS["ibkr"]))

    def test_crypto_fetch_routes_by_bar_source(self):
        calls = []

        # Real bars: fetch_bars normalizes whatever the feed returns
        # (ADR-0031), so sentinel strings are refused, not routed.
        bar = {"open_utc": dt.datetime(2026, 12, 9, 12,
                                       tzinfo=dt.timezone.utc),
               "open": 1.0, "high": 1.0, "low": 1.0, "close": 1.0}

        class Feed:
            @staticmethod
            def spot_bars(sym, tf, limit=10, end_time_s=None):
                calls.append(("spot", sym, tf, limit, end_time_s))
                return [dict(bar)]

            @staticmethod
            def perp_bars(sym, tf, limit=10, end_time_s=None):
                calls.append(("perp", sym, tf, limit, end_time_s))
                return [dict(bar)]

            spot_last_price = staticmethod(lambda sym: 1.0)
            perp_last_price = staticmethod(lambda sym: 2.0)

        spot = instrument.CryptoInstrument("BTCUSDT", "spot", feed=Feed)
        perp = instrument.CryptoInstrument("XAGUSDT", "perp", feed=Feed)
        self.assertEqual(spot.fetch_bars("1h", limit=3, end_time_s=9),
                         [bar])
        self.assertEqual(perp.fetch_bars("4h"), [bar])
        self.assertEqual((spot.last_price(), perp.last_price()), (1.0, 2.0))
        self.assertEqual(calls, [("spot", "BTCUSDT", "1h", 3, 9),
                                 ("perp", "XAGUSDT", "4h", 10, None)])
        self.assertEqual(spot.resolve_symbol(), "BTCUSDT")
        self.assertEqual(spot.chart_feed(), "BITUNIX:BTCUSDT")

    def test_cme_resolve_and_fetch(self):
        class Feed:
            resolve_front_month = staticmethod(lambda sym: (123, 5.0))
            fetch_1h_bars = staticmethod(lambda conid, **k: ([conid], 7.5))
            fetch_30m_bars = staticmethod(lambda conid, **k: ([], None))
            fetch_1d_bars = staticmethod(lambda conid, **k: ([], None, None))

        m = instrument.CMEInstrument("MES", feed=Feed)
        self.assertEqual(m.resolve_symbol(), (123, 5.0))
        self.assertEqual(m.fetch_bars("1h"), ([123], 7.5))
        self.assertEqual(m.last_price(), 7.5)
        with self.assertRaises(instrument.InstrumentError):
            m.fetch_bars("4h")

    def test_resolve_front_month_logic(self):
        def get(path):
            if path.startswith("/iserver/secdef/search"):
                return [{"symbol": "MES", "conid": 1, "sections": [
                    {"secType": "FUT", "exchange": "CME", "months": "DEC26;MAR27"}]}]
            if "month=DEC26" in path:
                return [{"conid": 10, "maturityDate": "20261218", "multiplier": "5"}]
            return [{"conid": 11, "maturityDate": "20270319", "multiplier": "5"}]
        self.assertEqual(instrument.resolve_front_month("MES", get=get, today="20261210"),
                         (10, 5.0))
        self.assertEqual(instrument.resolve_front_month("MES", get=get, today="20261219"),
                         (11, 5.0))


class TestSharedLine(unittest.TestCase):
    def test_bitunix_line_is_the_shared_line(self):
        self.assertIs(BITUNIX.Line, instrument.Line)

    def test_value_at_and_value_at_bars_agree(self):
        cfg = {"anchor2": {"price": 100.0, "time_utc": "2026-12-09 00:00"},
               "log_slope_per_bar": 0.01}
        ray = instrument.Line.from_cfg(cfg)
        self.assertEqual(ray.value_at(3600, utc(2026, 12, 9, 5)), ray.value_at_bars(5.0))
        self.assertEqual(BITUNIX.line_value_at_instant(cfg, 3600, utc(2026, 12, 9, 5)),
                         ray.value_at_bars(5.0))

    def test_ibkr_line_value_at_uses_bar_index(self):
        # Bars skip the halt hour: counting printed bars, not hours.
        cfg = {"anchor2": {"price": 100.0, "time_utc": "2026-12-09 20:00"},
               "log_slope_per_bar": 0.01}
        opens = [utc(2026, 12, 9, 20), utc(2026, 12, 9, 21), utc(2026, 12, 9, 23),
                 utc(2026, 12, 10, 0)]
        bars = [{"open_ts": int(o.timestamp())} for o in opens]
        ray = instrument.Line.from_cfg(cfg)
        # At 23:00 UTC: 2 printed bars after the anchor (21, 23), f=0.
        self.assertEqual(IBKR.line_value_at(cfg, bars, "1h", utc(2026, 12, 9, 23)),
                         ray.value_at_bars(2))


class TestCheckerGridPins(unittest.TestCase):
    """The checkers answer the grid through their instrument."""

    def test_bitunix_checker_grid(self):
        self.assertEqual(BITUNIX.current_bar_open(utc(2026, 12, 9, 18, 1), "4h"),
                         utc(2026, 12, 9, 16))
        self.assertEqual(BITUNIX.resolve_report_bar_btc(utc(2026, 12, 10)),
                         ("1d", utc(2026, 12, 9), utc(2026, 12, 10)))
        self.assertEqual(BITUNIX._GRID.grid_label(), "crypto / UTC")

    def test_ibkr_checker_grid(self):
        self.assertIs(IBKR.four_h_bucket_start, instrument.four_h_bucket_start)
        close = et(2026, 12, 9, 17).astimezone(UTC)
        self.assertEqual(IBKR.resolve_report_bar_mes(close),
                         ("1d", et(2026, 12, 8, 18).astimezone(UTC), close))
        self.assertEqual(IBKR.bar_identity_30m({"open_ts": 0})["grid"],
                         "cme_futures / 30m clock grid")
        self.assertEqual(IBKR.bar_identity_1h({"open_ts": 0})["grid"],
                         "cme_futures / 18:00 ET anchor")

    def test_ibkr_checker_routes_fetches_through_patched_gateway(self):
        # The checker's fetch functions delegate to the instrument with
        # the checker's own (patchable) gateway_get and clock.
        now_ms = int(utc(2026, 12, 9, 18).timestamp() * 1000)
        rows = [{"t": now_ms - 7200000, "o": 1, "h": 2, "l": 0.5, "c": 1.5},
                {"t": now_ms - 3600000, "o": 1.5, "h": 2, "l": 1, "c": 1.75},
                {"t": now_ms, "o": 1.75, "h": 2, "l": 1, "c": 1.8}]
        with mock.patch.object(IBKR, "gateway_get", lambda p: {"data": rows}), \
                mock.patch.object(IBKR, "_now_utc", lambda: utc(2026, 12, 9, 18, 30)):
            bars, now_price = IBKR.fetch_1h_bars(1)
        self.assertEqual(len(bars), 2)
        self.assertEqual(now_price, 1.8)


class TestMonitorUsesInstrument(unittest.TestCase):
    """Checker dispatch goes through the setup's Instrument
    (instrument_for), never the venue string, so a venue hosting a
    second instrument class later dispatches by instrument."""

    def _write_setup(self, setup):
        f = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False)
        json.dump(setup, f)
        f.close()
        self.addCleanup(os.unlink, f.name)
        return f.name

    def test_checker_selection_by_instrument(self):
        # Each setup resolves to its instrument class, whose
        # checker_path is the checker that runs for it.
        crypto = instrument.instrument_for(
            {"venue": "bitunix", "symbol": "BTCUSDT"})
        cme = instrument.instrument_for({"venue": "ibkr", "symbol": "MES"})
        self.assertEqual(type(crypto).checker_path(),
                         instrument.CryptoInstrument.checker_path())
        self.assertEqual(type(cme).checker_path(),
                         instrument.CMEInstrument.checker_path())
        self.assertEqual(
            os.path.realpath(type(cme).checker_path()),
            os.path.realpath(_CHECKER_PATHS["ibkr"]))
        self.assertEqual(
            os.path.realpath(type(crypto).checker_path()),
            os.path.realpath(_CHECKER_PATHS["bitunix"]))

    def test_run_checker_invokes_instrument_checker(self):
        seen = []

        def fake_run(cmd, **kw):
            seen.append(cmd)
            return subprocess.CompletedProcess(cmd, 0, '{"status": "no_trigger"}', "")

        ibkr_path = self._write_setup(
            {"id": "m1", "venue": "ibkr", "symbol": "MES"})
        bitunix_path = self._write_setup(
            {"id": "m2", "venue": "bitunix", "symbol": "BTCUSDT"})
        # No checker mock is passed (run_checker's checker_mock
        # defaults to None, Dec 10), so the real subprocess path runs.
        with mock.patch.object(checker_runner.subprocess, "run", fake_run):
            out = checker_runner.run_checker(ibkr_path)
            self.assertEqual(out["status"], "no_trigger")
            out = checker_runner.run_checker(bitunix_path)
            self.assertEqual(out["status"], "no_trigger")
            checker_runner.run_checker(bitunix_path, anchor_check=True)
        self.assertEqual(seen[0][1], instrument.CMEInstrument.checker_path())
        self.assertEqual(seen[0][2], ibkr_path)
        self.assertEqual(seen[1][1], instrument.CryptoInstrument.checker_path())
        self.assertEqual(seen[1][2], bitunix_path)
        self.assertEqual(seen[2][1:3], [instrument.CryptoInstrument.checker_path(),
                                        "--anchor-check"])

    def test_run_checker_unknown_venue_raises_no_subprocess(self):
        path = self._write_setup(
            {"id": "x", "venue": "kraken", "symbol": "BTCUSDT"})
        with mock.patch.object(checker_runner.subprocess, "run") as run:
            with self.assertRaises(instrument.InstrumentError):
                checker_runner.run_checker(path)
        run.assert_not_called()

    def test_run_checker_non_cme_ibkr_symbol_raises_no_subprocess(self):
        path = self._write_setup(
            {"id": "x", "venue": "ibkr", "symbol": "SPY"})
        with mock.patch.object(checker_runner.subprocess, "run") as run:
            with self.assertRaises(instrument.InstrumentError):
                checker_runner.run_checker(path)
        run.assert_not_called()

    def test_run_checker_cached_reuses_result_within_run(self):
        path = self._write_setup(
            {"id": "m1", "venue": "bitunix", "symbol": "BTCUSDT"})
        ctx = make_ctx()
        ctx.setup_paths = {"m1": path}
        ctx.checker_cache = {}
        ctx.checker_mock = None
        calls = []

        def fake_run(cmd, **kw):
            calls.append(cmd)
            return subprocess.CompletedProcess(cmd, 0, '{"status": "no_trigger"}', "")

        with mock.patch.object(checker_runner.subprocess, "run", fake_run):
            first = checker_runner.run_checker_cached(ctx, "m1")
            second = checker_runner.run_checker_cached(ctx, "m1")
        self.assertEqual(first, {"status": "no_trigger"})
        self.assertIs(second, first)
        self.assertEqual(len(calls), 1)

    def test_venue_label_and_units(self):
        self.assertEqual(instrument.venue_label("ibkr"), "IBKR")
        self.assertEqual(instrument.venue_label("bitunix"), "Bitunix")
        self.assertEqual(instrument.realized_unit("ibkr"), "paper")
        self.assertEqual(instrument.realized_unit("bitunix"), "USDT")

    def test_supported_timeframes(self):
        self.assertIn("4h", instrument.CryptoInstrument.supported_timeframes())
        self.assertIn("1w", instrument.CryptoInstrument.supported_timeframes())
        self.assertEqual(instrument.CMEInstrument.supported_timeframes(),
                         {"30m", "1h"})

    def test_unknown_venue_refused_with_existing_wording(self):
        ctx = make_ctx()
        with self.assertRaises(store.SetupError) as cm:
            monitor.process_setup(ctx, {"id": "x", "venue": "kraken",
                                        "status": "watching"}, "/tmp/x.json")
        self.assertEqual(str(cm.exception), "unrecognized venue: 'kraken'")

class TestQuotePrecision(unittest.TestCase):
    """Dec 15, 2026: quotePrecision from trading_pairs, cached,
    fail loud when unreadable (never a guessed 4)."""

    def setUp(self):
        instrument._QUOTE_PRECISION_CACHE.clear()

    def tearDown(self):
        instrument._QUOTE_PRECISION_CACHE.clear()

    def test_parses_and_caches(self):
        calls = []
        def get(url):
            calls.append(url)
            return {"code": 0, "data": [
                {"symbol": "LTCUSDT", "quotePrecision": 2},
                {"symbol": "BTCUSDT", "quotePrecision": 1}]}
        self.assertEqual(
            instrument.quote_precision("LTCUSDT", get=get), 2)
        self.assertEqual(
            instrument.quote_precision("LTCUSDT", get=get), 2)
        self.assertEqual(len(calls), 1)
        self.assertIn("trading_pairs", calls[0])

    def test_missing_symbol_raises(self):
        with self.assertRaises(RuntimeError):
            instrument.quote_precision(
                "LTCUSDT", get=lambda url: {"code": 0, "data": []})

    def test_missing_field_raises(self):
        with self.assertRaises(RuntimeError):
            instrument.quote_precision(
                "LTCUSDT",
                get=lambda url: {"code": 0, "data": [
                    {"symbol": "LTCUSDT"}]})

    def test_error_code_raises(self):
        with self.assertRaises(RuntimeError):
            instrument.quote_precision(
                "LTCUSDT",
                get=lambda url: {"code": 10002, "data": []})


class PublishLagSynthesisTests(unittest.TestCase):
    """Dec 22, 2026: spot 4h history lagged the close ~14 min while
    the 30m sub-bars were complete. fetch_bars aggregates the missing
    newest closed bar from complete same-source 30m sub-bars only."""

    def _feed(self, native, subs, calls):
        class Feed:
            @staticmethod
            def spot_bars(sym, tf, limit=10, end_time_s=None):
                calls.append(("spot", tf, limit, end_time_s))
                return list(subs if tf == "30m" else native)

            @staticmethod
            def perp_bars(sym, tf, limit=10, end_time_s=None):
                calls.append(("perp", tf, limit, end_time_s))
                return list(subs if tf == "30m" else native)

            spot_last_price = staticmethod(lambda sym: 1.0)
            perp_last_price = staticmethod(lambda sym: 2.0)
        return Feed

    def _setup(self, missing_sub=None, gap_bars=1):
        inst = instrument.CryptoInstrument("ETHUSDT", "spot")
        expected = inst.newest_closed_bar_open(
            dt.datetime.now(UTC), "4h")
        native = [{"open_utc": expected - dt.timedelta(hours=4 * gap_bars),
                   "open": 1.0, "high": 2.0, "low": 0.5, "close": 1.5}]
        subs = []
        for i in range(8):
            if i == missing_sub:
                continue
            subs.append({
                "open_utc": expected + dt.timedelta(minutes=30 * i),
                "open": 100.0 + i, "high": 110.0 + i,
                "low": 90.0 + i, "close": 105.0 + i})
        return expected, native, list(reversed(subs))

    def test_missing_newest_closed_bar_aggregated_from_30m(self):
        expected, native, subs = self._setup()
        calls = []
        inst = instrument.CryptoInstrument(
            "ETHUSDT", "spot", feed=self._feed(native, subs, calls))
        bars = inst.fetch_bars("4h", limit=10)
        self.assertEqual(bars[0], {
            "open_utc": expected, "open": 100.0, "high": 117.0,
            "low": 90.0, "close": 112.0})
        self.assertEqual(bars[1:], native)
        self.assertEqual(calls[1], ("spot", "30m", 10, None))

    def test_incomplete_sub_bars_return_native_untouched(self):
        _expected, native, subs = self._setup(missing_sub=3)
        inst = instrument.CryptoInstrument(
            "ETHUSDT", "spot", feed=self._feed(native, subs, []))
        self.assertEqual(inst.fetch_bars("4h"), native)

    def test_deeper_gap_not_synthesized(self):
        _expected, native, subs = self._setup(gap_bars=2)
        calls = []
        inst = instrument.CryptoInstrument(
            "ETHUSDT", "spot", feed=self._feed(native, subs, calls))
        self.assertEqual(inst.fetch_bars("4h"), native)
        self.assertEqual(len(calls), 1)

    def test_bounded_fetch_not_synthesized(self):
        _expected, native, subs = self._setup()
        calls = []
        inst = instrument.CryptoInstrument(
            "ETHUSDT", "spot", feed=self._feed(native, subs, calls))
        self.assertEqual(
            inst.fetch_bars("4h", limit=5, end_time_s=123), native)
        self.assertEqual(len(calls), 1)

    def test_perp_synthesizes_from_perp_sub_bars_only(self):
        expected, native, subs = self._setup()
        calls = []
        inst = instrument.CryptoInstrument(
            "ETHUSDT", "perp", feed=self._feed(native, subs, calls))
        bars = inst.fetch_bars("4h")
        self.assertEqual(bars[0]["open_utc"], expected)
        self.assertTrue(all(c[0] == "perp" for c in calls))



class TestHttpGetJsonRetry(unittest.TestCase):
    """Fetch connection-drop retry (Dec 22, 2026): shared
    2/4/8 backoff rungs, connection drops only; HTTP status
    and bad payload never retry."""

    def _run(self, outcomes):
        import http.client
        import io
        import urllib.error
        calls, sleeps = [], []

        def fake_urlopen(req, timeout=None):
            calls.append(req)
            out = outcomes[len(calls) - 1]
            if isinstance(out, Exception):
                raise out
            if isinstance(out, tuple):
                body, headers = out
                resp = io.BytesIO(body)
                resp.headers = headers
                return resp
            return io.BytesIO(out)

        with mock.patch.object(instrument.urllib.request, "urlopen",
                               fake_urlopen), \
                mock.patch.object(instrument, "_fetch_retry_sleep",
                                  sleeps.append):
            try:
                return instrument.http_get_json("https://x.test/k"), calls, sleeps
            except Exception as e:  # noqa: BLE001 - asserted by caller
                return e, calls, sleeps

    def test_drops_retry_on_shared_backoff_then_succeed(self):
        import http.client
        out, calls, sleeps = self._run([
            http.client.RemoteDisconnected("closed"),
            http.client.IncompleteRead(b"partial"),
            b'{"ok": true}',
        ])
        self.assertEqual(out, {"ok": True})
        self.assertEqual(len(calls), 3)
        self.assertEqual(sleeps, [2, 4])
        self.assertEqual(instrument.FETCH_RETRY_DELAYS, (2, 4, 8))
        self.assertEqual(instrument.BACKOFF_DELAYS, (2, 4, 8, 16, 32))

    def test_exhausted_drops_raise_with_attempt_count(self):
        out, calls, sleeps = self._run(
            [ConnectionResetError("reset")] * 4)
        self.assertIsInstance(out, RuntimeError)
        self.assertIn("after 4 attempts", str(out))
        self.assertEqual(len(calls), 4)
        self.assertEqual(sleeps, [2, 4, 8])

    def test_http_status_and_bad_payload_never_retry(self):
        import urllib.error
        http_err = urllib.error.HTTPError(
            "https://x.test/k", 503, "down", None, None)
        out, calls, sleeps = self._run([http_err])
        self.assertIs(out, http_err)
        self.assertEqual((len(calls), sleeps), (1, []))
        out, calls, sleeps = self._run([b"not json"])
        self.assertIsInstance(out, ValueError)
        self.assertEqual((len(calls), sleeps), (1, []))

    def test_gzip_headers_and_gunzip(self):
        import gzip
        body = gzip.compress(b'{"ok": true}')
        out, calls, sleeps = self._run([(body, {"Content-Encoding": "gzip"})])
        self.assertEqual(out, {"ok": True})
        self.assertEqual(calls[0].get_header("Accept-encoding"), "gzip")
        self.assertEqual(calls[0].get_header("Accept"), "application/json")
        self.assertEqual(sleeps, [])

    def test_salvage_complete_incomplete_read(self):
        import gzip
        import http.client
        for partial in (b'{"ok": true}', gzip.compress(b'{"ok": true}')):
            out, calls, sleeps = self._run([http.client.IncompleteRead(partial)])
            self.assertEqual(out, {"ok": True})
            self.assertEqual((len(calls), sleeps), (1, []))

    def test_truncated_incomplete_read_retries(self):
        import http.client
        out, calls, sleeps = self._run([
            http.client.IncompleteRead(b'{"ok": tr'),
            b'{"ok": true}'])
        self.assertEqual(out, {"ok": True})
        self.assertEqual(sleeps, [2])

    def test_cloudflare_challenge_403_retries_other_403_raises(self):
        import io
        import urllib.error
        challenge = urllib.error.HTTPError(
            "https://x.test/k", 403, "Forbidden",
            {"Server": "cloudflare", "Content-Type": "text/html"},
            io.BytesIO(b"<title>Just a moment...</title>"))
        out, calls, sleeps = self._run([challenge, b'{"ok": true}'])
        self.assertEqual(out, {"ok": True})
        self.assertEqual(sleeps, [2])
        plain = urllib.error.HTTPError(
            "https://x.test/k", 403, "Forbidden",
            {"Content-Type": "application/json"},
            io.BytesIO(b'{"code":"403"}'))
        out, calls, sleeps = self._run([plain])
        self.assertIs(out, plain)
        self.assertEqual((len(calls), sleeps), (1, []))


if __name__ == "__main__":
    unittest.main()
