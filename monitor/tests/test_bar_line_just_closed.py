"""Unit tests for the Bar line showing the candle that just closed (Nov 27).

At the 22:01 PT run the monitor reported the LTC 4h setup as WAIT with
`Bar: 4h, 4:00 PM - 8:00 PM PT`, but no 4h bar closed at 10 PM. The
last 4h bar closed at 8 PM; the candle that just closed at 10 PM was
the 1h bar (9-10 PM). The user: "the Bar section was supposed to be
accurate about the type of candle that just closed."

The fix (Nov 27): run_bar_line computes the Bar line from the run time
and the bar grids, not from any setup's timeframe. The run's close
instant is the minute just before the run (:00 for a :01 run, :30 for a
:31 run). The most significant timeframe whose bar closed at that
instant wins, across the crypto UTC grid and the CME ET session grid
(hierarchy 1w > 1d > 4h > 1h > 30m). A stale report_bar from a
longer-timeframe setup can no longer win.

Run from the trading goal dir:
    python3 tests/test_bar_line_just_closed.py
"""
import datetime as dt
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _harness import load_monitor, make_ctx

monitor = load_monitor()
import report  # noqa: E402  (lib/report.py, the Reporter)
import setup as store  # noqa: E402  (lib/setup.py, the Store + Setup)


def fake_ctx(now_utc, checker_cache=None):
    # A real RunContext (a superset of the old SimpleNamespace fake);
    # run_bar_line only reads now and checker_cache.
    return make_ctx(now_utc, checker_cache=checker_cache or {})


def utc(y, m, d, hh, mm):
    return dt.datetime(y, m, d, hh, mm, tzinfo=dt.timezone.utc)


# The stale 4h report_bar the LTC setup returned at the 22:01 run: its
# last closed 4h bar (4-8 PM PT). The grid computation must ignore it.
# The path is a Bitunix path, so the crypto grid is consulted.
STALE_4H_CACHE = {
    "/fake/bitunix/setups/ltc.json": {"report_bar": {"timeframe": "4h",
                                      "window": "4:00 PM - 8:00 PM"}},
}

# An IBKR path in the cache, so the CME grid is consulted. Combined
# with STALE_4H_CACHE, both grids count.
BOTH_VENUES_CACHE = dict(STALE_4H_CACHE)
BOTH_VENUES_CACHE.update({
    "/fake/ibkr/setups/mes.json": {"report_bar": {"timeframe": "1h",
                                      "window": "10:00 PM - 11:00 PM"}},
})

# Only an IBKR path, so only the CME grid counts.
IBKR_ONLY_CACHE = {
    "/fake/ibkr/setups/mes.json": {"report_bar": {"timeframe": "1h",
                                      "window": "10:00 PM - 11:00 PM"}},
}


class BarLineJustClosedTests(unittest.TestCase):
    def test_2201_pt_is_1h_not_4h(self):
        # The 22:01 case: close instant 22:00 PT. The 1h bar (9-10 PM)
        # just closed; the 4h bar did not (last 4h close was 8 PM).
        ctx = fake_ctx(utc(2026, 11, 28, 6, 1), STALE_4H_CACHE)
        self.assertEqual(report.run_bar_line(ctx),
                         "Crypto Bar: 1h, 9:00 PM - 10:00 PM PT")

    def test_2231_pt_is_30m(self):
        # Close instant 22:30 PT. Only the 30m bar closed at :30.
        ctx = fake_ctx(utc(2026, 11, 28, 6, 31), STALE_4H_CACHE)
        self.assertEqual(report.run_bar_line(ctx),
                         "Crypto Bar: 30m, 10:00 PM - 10:30 PM PT")

    def test_0001_pt_is_4h(self):
        # Close instant 00:00 PT (08:00 UTC). The 4h bar closed at
        # midnight, outranking the 1h bar that also closed then.
        ctx = fake_ctx(utc(2026, 11, 28, 8, 1), STALE_4H_CACHE)
        self.assertEqual(report.run_bar_line(ctx),
                         "Crypto Bar: 4h, 8:00 PM - 12:00 AM PT")

    def test_1601_pt_is_1d(self):
        # Close instant 16:00 PT (00:00 UTC). The 1d bar closed at 4 PM
        # PT, outranking 4h/1h/30m.
        ctx = fake_ctx(utc(2026, 11, 28, 0, 1), STALE_4H_CACHE)
        self.assertEqual(report.run_bar_line(ctx),
                         "Crypto Bar: 1d, 4:00 PM - 4:00 PM PT")

    def test_1w_monday_midnight_utc(self):
        # Close instant 16:00 PT Sunday (00:00 UTC Monday). The 1w bar
        # closed, outranking 1d/4h/1h/30m. Numeric dates, time once.
        ctx = fake_ctx(utc(2026, 11, 30, 0, 1), STALE_4H_CACHE)
        self.assertEqual(report.run_bar_line(ctx),
                         "Crypto Bar: 1w, 11/22-29, 4PM PT")

    def test_cme_4h_beats_crypto_1h(self):
        # Close instant 11:00 PT (19:00 UTC = 14:00 ET). Crypto says 1h
        # (19:00 UTC is not a crypto 4h close), CME says 4h (14:00 ET
        # is a CME 4h close, bucket 10:00-14:00 ET). 4h wins. Both
        # venues are in the run, so both grids count.
        ctx = fake_ctx(utc(2026, 11, 27, 19, 1), BOTH_VENUES_CACHE)
        self.assertEqual(report.run_bar_line(ctx),
                         "Crypto Bar: 4h, 7:00 AM - 11:00 AM PT")

    def test_cme_1w_friday_1700_et(self):
        # Close instant 14:00 PT Friday (22:00 UTC = 17:00 ET). Crypto
        # says 1h, CME says 1w: Friday 17:00 ET is the weekly close,
        # not just a daily close. 1w wins. Both venues in the run.
        # The CME 1w opens 3 PM PT and closes 2 PM PT; the time shown
        # is the close time.
        ctx = fake_ctx(utc(2026, 11, 27, 22, 1), BOTH_VENUES_CACHE)
        self.assertEqual(report.run_bar_line(ctx),
                         "Crypto Bar: 1w, 11/23-27, 2PM PT")

    def test_cme_1d_beats_crypto_1h(self):
        # Close instant 14:00 PT Thursday (22:00 UTC = 17:00 ET).
        # Crypto says 1h, CME says 1d (17:00 ET settlement; Thursday,
        # so not the weekly close). 1d wins. Both venues in the run.
        ctx = fake_ctx(utc(2026, 11, 26, 22, 1), BOTH_VENUES_CACHE)
        self.assertEqual(report.run_bar_line(ctx),
                         "Crypto Bar: 1d, 3:00 PM - 2:00 PM PT")

    def test_stale_report_bar_never_wins(self):
        # Even with ONLY the stale 4h report_bar in the cache and no
        # other setup, the Bar line comes from the grid, not the setup.
        # At 22:01 PT the grid says 1h, so the stale 4h must not appear.
        ctx = fake_ctx(utc(2026, 11, 28, 6, 1), STALE_4H_CACHE)
        line = report.run_bar_line(ctx)
        self.assertNotIn("4h", line)
        self.assertIn("1h", line)

    def test_fallback_to_report_bars_when_grid_unavailable(self):
        # If the grid resolution fails (both resolvers raise), fall back
        # to picking among the checkers' report_bars rather than
        # emitting a wrong Bar line.
        saved_btc = report._resolve_bar_btc
        saved_mes = report._resolve_bar_mes
        try:
            report._resolve_bar_btc = lambda c: (_ for _ in ()).throw(
                RuntimeError("no grid"))
            report._resolve_bar_mes = lambda c: (_ for _ in ()).throw(
                RuntimeError("no grid"))
            ctx = fake_ctx(utc(2026, 11, 28, 6, 1), STALE_4H_CACHE)
            self.assertEqual(report.run_bar_line(ctx),
                             "Crypto Bar: 4h, 4:00 PM - 8:00 PM PT")
        finally:
            report._resolve_bar_btc = saved_btc
            report._resolve_bar_mes = saved_mes

    def test_no_bar_no_line(self):
        # No grid bar (impossible in practice) and no report_bar:
        # no Bar line at all.
        saved_btc = report._resolve_bar_btc
        saved_mes = report._resolve_bar_mes
        try:
            report._resolve_bar_btc = lambda c: (_ for _ in ()).throw(
                RuntimeError("no grid"))
            report._resolve_bar_mes = lambda c: (_ for _ in ()).throw(
                RuntimeError("no grid"))
            ctx = fake_ctx(utc(2026, 11, 28, 6, 1), {})
            self.assertIsNone(report.run_bar_line(ctx))
        finally:
            report._resolve_bar_btc = saved_btc
            report._resolve_bar_mes = saved_mes


class BarLineVenueScopeTests(unittest.TestCase):
    """The Bar line only consults the grids for venues with setups in
    the run (Nov 27). At the 23:01 run the only setup was the
    crypto LTC long and IBKR was paused, so the CME 4h bar (7-11 PM PT)
    that closed at 02:00 ET must not win; the crypto 1h bar (10-11 PM
    PT) is the Bar line."""

    def test_2301_pt_crypto_only_is_1h(self):
        # The 23:01 case: close instant 23:00 PT (07:00 UTC = 02:00
        # ET). Crypto says 1h (10-11 PM PT); CME would say 4h (7-11 PM
        # PT), but only a crypto setup is in the run, so the CME grid
        # is not consulted. IBKR paused means no IBKR setups, so the
        # CME grid never contributes.
        ctx = fake_ctx(utc(2026, 11, 28, 7, 1), STALE_4H_CACHE)
        self.assertEqual(report.run_bar_line(ctx),
                         "Crypto Bar: 1h, 10:00 PM - 11:00 PM PT")

    def test_2301_pt_ibkr_only_is_cme_4h(self):
        # Same close instant, but only an IBKR setup is in the run:
        # only the CME grid counts, and its 4h bar (7-11 PM PT) wins.
        ctx = fake_ctx(utc(2026, 11, 28, 7, 1), IBKR_ONLY_CACHE)
        self.assertEqual(report.run_bar_line(ctx),
                         "Crypto Bar: 4h, 7:00 PM - 11:00 PM PT")

    def test_2301_pt_both_venues_cme_4h_wins(self):
        # Both venues in the run: both grids count, and the most
        # significant timeframe wins. CME 4h outranks crypto 1h.
        ctx = fake_ctx(utc(2026, 11, 28, 7, 1), BOTH_VENUES_CACHE)
        self.assertEqual(report.run_bar_line(ctx),
                         "Crypto Bar: 4h, 7:00 PM - 11:00 PM PT")

    def test_0001_pt_both_venues_crypto_4h_wins(self):
        # Both venues in the run, crypto wins: close instant 00:00 PT
        # (08:00 UTC). Crypto says 4h (8 PM-midnight), CME says 1h
        # (03:00 ET). 4h wins.
        ctx = fake_ctx(utc(2026, 11, 28, 8, 1), BOTH_VENUES_CACHE)
        self.assertEqual(report.run_bar_line(ctx),
                         "Crypto Bar: 4h, 8:00 PM - 12:00 AM PT")

    def test_unrecognized_path_falls_back_to_report_bars(self):
        # A checker-cache path with no recognizable venue consults no
        # grid, so the Bar line falls back to the report_bars.
        ctx = fake_ctx(utc(2026, 11, 28, 6, 1), {
            "/fake/unknown/ltc.json": {"report_bar": {"timeframe": "4h",
                                          "window": "4:00 PM - 8:00 PM"}},
        })
        self.assertEqual(report.run_bar_line(ctx),
                         "Crypto Bar: 4h, 4:00 PM - 8:00 PM PT")


class ParseWindowEndTests(unittest.TestCase):
    """parse_window_end on the day-less window format (day abbreviations
    dropped Nov 28, the user's word). The end is the most recent matching
    time at or before the run time, or the explicit date for 1w."""

    def _now_pt(self, y, m, d, hh, mm):
        return dt.datetime(y, m, d, hh, mm, tzinfo=store.PT)

    def test_same_day(self):
        now_pt = self._now_pt(2026, 11, 27, 22, 1)
        end = report.parse_window_end("9:00 PM - 10:00 PM", now_pt)
        self.assertEqual(end, self._now_pt(2026, 11, 27, 22, 0))

    def test_multi_day_end_today(self):
        # 1d bar, run after the 4 PM close: end is today 4 PM.
        now_pt = self._now_pt(2026, 11, 27, 16, 1)
        end = report.parse_window_end("4:00 PM - 4:00 PM", now_pt)
        self.assertEqual(end, self._now_pt(2026, 11, 27, 16, 0))

    def test_multi_day_end_yesterday(self):
        # Run before the 4 PM close: the most recent 4 PM is yesterday.
        now_pt = self._now_pt(2026, 11, 27, 15, 0)
        end = report.parse_window_end("4:00 PM - 4:00 PM", now_pt)
        self.assertEqual(end, self._now_pt(2026, 11, 26, 16, 0))

    def test_1w_explicit_date(self):
        now_pt = self._now_pt(2026, 11, 30, 0, 1)
        end = report.parse_window_end("11/22-29, 4PM", now_pt)
        self.assertEqual(end, self._now_pt(2026, 11, 29, 16, 0))

    def test_1w_spanning_months(self):
        # A week from Nov 29 to Dec 6: the close side carries its month.
        now_pt = self._now_pt(2026, 12, 7, 0, 1)
        end = report.parse_window_end("11/29-12/6, 4PM", now_pt)
        self.assertEqual(end, self._now_pt(2026, 12, 6, 16, 0))

    def test_1w_time_with_minutes(self):
        # Defensive: a 1w close with non-zero minutes keeps them.
        now_pt = self._now_pt(2026, 11, 30, 0, 1)
        end = report.parse_window_end("11/22-29, 4:30PM", now_pt)
        self.assertEqual(end, self._now_pt(2026, 11, 29, 16, 30))


if __name__ == "__main__":
    unittest.main(verbosity=2)
