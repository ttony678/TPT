"""Unit tests for the Bitunix checker perp bar source (Dec 2).

XAGUSDT has no Bitunix spot: the spot kline and last-price endpoints
both return {"code": "2", "msg": "result.parameter.error"}. A setup
that declares "bar_source": "perp" evaluates on the Bitunix futures
klines from the fapi host instead, the chart the user watches (TradingView
XAGUSDT.P). Spot is the rule; perp only for a setup that declares it,
with the user's approval. The source is never inferred, and never silently
falls back.

The fapi interval mapping was verified live Dec 2 (curl): string
intervals ("30m"/"1h"/"4h"/"1d"/"1w") return real bars, newest-first;
the spot numeric minutes (30/60/240/D/W) return empty data there.
The 1d bars below are the real Dec 2 / Dec 1 / Nov 30 closes from
that live check (Dec 2: O 43.00, H 45.01, L 42.32, C 44.31).

The main() tests run the checker's real main() in-process with the
fetch layer monkey-patched to canned bars (no live API), following the
pattern of tests/test_checkers_no_target.py. The no-fallback tests
patch the unused source's fetchers to raise, so a silent fallback
fails loudly.

Run from the trading goal dir:
    python3 tests/test_bitunix_perp_bars.py
"""
import contextlib
import datetime as dt
import importlib.util
import io
import json
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
BITUNIX_CHECKER = os.path.join(
    os.path.expanduser("~"), "workspace", "custom-connectors",
    "custom.bitunix", "bin", "check_setup.py")


def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


BITUNIX = load_module("bitunix_checker_perp", BITUNIX_CHECKER)

# Real fapi 1d bars for XAGUSDT, live Dec 2 (newest first).
FAPI_1D = {
    "code": 0, "msg": "Success",
    "data": [
        {"open": "43.00", "high": "45.01", "low": "42.32", "close": "44.31",
         "quoteVol": "26642711.80636", "baseVol": "606787.12",
         "time": "1796169600000"},   # Dec 2 00:00 UTC
        {"open": "43.03", "high": "44.58", "low": "42.67", "close": "43.00",
         "quoteVol": "28685261.24421", "baseVol": "658393.476",
         "time": "1796083200000"},   # Dec 1 00:00 UTC
        {"open": "44.43", "high": "45.09", "low": "42.79", "close": "43.03",
         "quoteVol": "22745795.74469", "baseVol": "519601.765",
         "time": "1795996800000"},   # Nov 30 00:00 UTC
    ],
}

FAPI_TICKERS = {
    "code": 0, "msg": "Success",
    "data": [
        {"symbol": "BTCUSDT", "lastPrice": "90000.0",
         "markPrice": "90010.0"},
        {"symbol": "XAGUSDT", "lastPrice": "45.45",
         "markPrice": "45.51", "open": "42.71", "last": "45.54",
         "quoteVol": "28039365.12206", "baseVol": "635332.271",
         "high": "45.74", "low": "42.32"},
    ],
}


def _fapi_bars(close="44.31"):
    """FAPI_1D with the newest bar's close replaced (for hit tests)."""
    payload = json.loads(json.dumps(FAPI_1D))
    payload["data"][0]["close"] = close
    return payload


def run_main(setup, patches=None):
    """Run the checker's main() on `setup` (a dict) with `patches`
    applied (module attribute name -> replacement). Returns
    (exit_code, parsed_json). Exit 0 is a normal run (main returns);
    exit 1 is err() (SystemExit)."""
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
        code = 0
        with contextlib.redirect_stdout(buf):
            try:
                BITUNIX.main()
            except SystemExit as e:
                code = e.code
        return code, json.loads(buf.getvalue())
    finally:
        for name, fn in saved.items():
            setattr(BITUNIX, name, fn)
        sys.argv = saved_argv
        os.unlink(path)


def run_anchor_check(setup, patches=None):
    """Run the checker's --anchor-check on `setup` (a dict). Returns
    (exit_code, parsed_json). Exit 0 is anchor_ok, 1 is anchor_refused."""
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
        json.dump(setup, f)
        path = f.name
    saved_argv = sys.argv
    saved = {}
    try:
        for name, fn in (patches or {}).items():
            saved[name] = getattr(BITUNIX, name)
            setattr(BITUNIX, name, fn)
        sys.argv = ["check_setup.py", "--anchor-check", path]
        buf = io.StringIO()
        code = None
        with contextlib.redirect_stdout(buf):
            try:
                BITUNIX.main()
            except SystemExit as e:
                code = e.code
        return code, json.loads(buf.getvalue())
    finally:
        for name, fn in saved.items():
            setattr(BITUNIX, name, fn)
        sys.argv = saved_argv
        os.unlink(path)


def _raise_spot(*args, **kwargs):
    raise AssertionError("spot fetch called on a perp setup")


def _raise_perp(*args, **kwargs):
    raise AssertionError("perp fetch called on a spot setup")


def perp_bars_from(payload):
    """A perp_bars replacement returning the bars in `payload`."""
    def _mock(symbol, timeframe, limit=10, end_time_s=None):
        bars = []
        for b in payload["data"]:
            t = dt.datetime.fromtimestamp(int(b["time"]) / 1000,
                                          tz=dt.timezone.utc)
            bars.append({"open_utc": t, "open": float(b["open"]),
                         "high": float(b["high"]), "low": float(b["low"]),
                         "close": float(b["close"])})
        return bars[:limit]
    return _mock


def xag_setup(**overrides):
    """The live XAG short's shape (market entry, in_trade, 1d), with
    the Trader agent's pending wiring applied: bar_source perp and the
    1d price exit at 45.00. Created Dec 2 13:19 PT, no watermarks."""
    setup = {
        "id": "xag-short-20261202", "symbol": "XAGUSDT",
        "direction": "short", "timeframe": "1d",
        "chart_feed": "BITUNIX:XAGUSDT.P",
        "bar_source": "perp",
        "target": 44.12, "status": "in_trade",
        "created": "2026-12-02T13:19:28-08:00",
        "watermarks": {},
        "exit": {"price": 45.00, "timeframe": "1d"},
    }
    setup.update(overrides)
    return setup


class TestPerpIntervals(unittest.TestCase):
    def test_mapping_is_string_intervals(self):
        # Verified live Dec 2: fapi takes "30m"/"1h"/"4h"/"1d"/"1w".
        # The spot numeric minutes (30/60/240/D/W) return empty data
        # on fapi, so the two mappings are kept separate.
        self.assertEqual(BITUNIX.PERP_INTERVALS, {
            "30m": "30m", "1h": "1h", "4h": "4h",
            "1d": "1d", "1w": "1w",
        })
        self.assertNotEqual(BITUNIX.PERP_INTERVALS["30m"],
                            BITUNIX.INTERVALS["30m"][0])
        self.assertNotEqual(BITUNIX.PERP_INTERVALS["1d"],
                            BITUNIX.INTERVALS["1d"][0])


class TestPerpBarsParsing(unittest.TestCase):
    def test_parses_newest_first_ms_timestamps_string_prices(self):
        seen = {}

        def fake_get(url):
            seen["url"] = url
            return json.loads(json.dumps(FAPI_1D))

        saved = BITUNIX.get
        try:
            BITUNIX.get = fake_get
            bars = BITUNIX.perp_bars("XAGUSDT", "1d", limit=3)
        finally:
            BITUNIX.get = saved
        self.assertIn("interval=1d", seen["url"])
        self.assertIn("symbol=XAGUSDT", seen["url"])
        self.assertEqual(len(bars), 3)
        # Newest first, ms epoch -> bar-open datetimes, strings -> floats.
        self.assertEqual(bars[0]["open_utc"],
                         dt.datetime(2026, 12, 2, 0, 0, tzinfo=dt.timezone.utc))
        self.assertEqual(bars[0]["close"], 44.31)
        self.assertEqual(bars[0]["high"], 45.01)
        self.assertEqual(bars[0]["low"], 42.32)
        self.assertEqual(bars[0]["open"], 43.00)
        self.assertEqual(bars[1]["close"], 43.00)
        self.assertEqual(bars[2]["close"], 43.03)
        for b in bars:
            self.assertIsInstance(b["close"], float)

    def test_end_time_converts_seconds_to_ms(self):
        seen = {}

        def fake_get(url):
            seen["url"] = url
            return json.loads(json.dumps(FAPI_1D))

        saved = BITUNIX.get
        try:
            BITUNIX.get = fake_get
            BITUNIX.perp_bars("XAGUSDT", "1d", limit=2,
                              end_time_s=1796169600)
        finally:
            BITUNIX.get = saved
        # endTime is ms on fapi (an exclusive upper bound), not seconds.
        self.assertIn("endTime=1796169600000", seen["url"])

    def test_nonzero_code_raises(self):
        def fake_get(url):
            return {"code": 1, "msg": "fail", "data": []}

        saved = BITUNIX.get
        try:
            BITUNIX.get = fake_get
            with self.assertRaises(RuntimeError) as ctx:
                BITUNIX.perp_bars("XAGUSDT", "1d")
        finally:
            BITUNIX.get = saved
        self.assertIn("perp kline error", str(ctx.exception))

    def test_empty_data_returns_empty(self):
        def fake_get(url):
            return {"code": 0, "msg": "Success", "data": []}

        saved = BITUNIX.get
        try:
            BITUNIX.get = fake_get
            self.assertEqual(BITUNIX.perp_bars("XAGUSDT", "30m"), [])
        finally:
            BITUNIX.get = saved


class TestPerpLastPrice(unittest.TestCase):
    def test_picks_symbol_row_from_tickers(self):
        saved = BITUNIX.get
        try:
            BITUNIX.get = lambda url: json.loads(json.dumps(FAPI_TICKERS))
            self.assertEqual(BITUNIX.perp_last_price("XAGUSDT"), 45.45)
            self.assertEqual(BITUNIX.perp_last_price("BTCUSDT"), 90000.0)
        finally:
            BITUNIX.get = saved

    def test_missing_symbol_raises(self):
        saved = BITUNIX.get
        try:
            BITUNIX.get = lambda url: json.loads(json.dumps(FAPI_TICKERS))
            with self.assertRaises(RuntimeError) as ctx:
                BITUNIX.perp_last_price("SOLUSDT")
        finally:
            BITUNIX.get = saved
        self.assertIn("no row for SOLUSDT", str(ctx.exception))


class TestPerpFeedDerivation(unittest.TestCase):
    def test_perp_feed_gets_dot_p(self):
        self.assertEqual(BITUNIX.chart_feed_for_symbol("XAGUSDT", "perp"),
                         "BITUNIX:XAGUSDT.P")
        self.assertEqual(BITUNIX.chart_feed_for_symbol("BTCUSDT", "perp"),
                         "BITUNIX:BTCUSDT.P")

    def test_spot_feed_unchanged(self):
        self.assertEqual(BITUNIX.chart_feed_for_symbol("XAGUSDT"),
                         "BITUNIX:XAGUSDT")
        self.assertEqual(BITUNIX.chart_feed_for_symbol("XAGUSDT", "spot"),
                         "BITUNIX:XAGUSDT")
        self.assertEqual(BITUNIX.chart_feed_for_symbol("BTCUSDT"),
                         "BITUNIX:BTCUSDT")


class TestMainPerp(unittest.TestCase):
    def test_xag_exit_not_hit_live_dec2_close(self):
        # The expected post-wiring result: Dec 2 perp close 44.31 vs
        # exit 45.00 (short) -> exit_hit false, no error.
        code, out = run_main(
            xag_setup(),
            {"perp_bars": perp_bars_from(FAPI_1D),
             "perp_last_price": lambda symbol: 45.45,
             "spot_bars": _raise_spot,
             "spot_last_price": _raise_spot})
        self.assertEqual(code, 0)
        self.assertEqual(out["status"], "no_trigger")
        self.assertEqual(out["price_source"], "bitunix_perp")
        self.assertEqual(out["exit_price"], 45.00)
        self.assertEqual(out["exit_close"], 44.31)
        self.assertFalse(out["exit_hit"])
        self.assertEqual(out["exit_bar_utc"], "2026-12-02 00:00")
        self.assertEqual(out["now_price"], 45.45)

    def test_xag_exit_hit_when_close_over_level(self):
        code, out = run_main(
            xag_setup(),
            {"perp_bars": perp_bars_from(_fapi_bars(close="45.20")),
             "perp_last_price": lambda symbol: 45.45,
             "spot_bars": _raise_spot,
             "spot_last_price": _raise_spot})
        self.assertEqual(code, 0)
        self.assertTrue(out["exit_hit"])
        self.assertEqual(out["exit_close"], 45.20)
        self.assertEqual(out["exit_bar_utc"], "2026-12-02 00:00")

    def test_perp_price_trigger_fires(self):
        # Short price entry: 1d close below 44.00 triggers. Created
        # after the newest bar's close, so the creation bar IS the
        # newest bar (no separate creation-bar evaluation).
        setup = xag_setup(trigger_price=44.00, target=None,
                          exit=None, status="watching",
                          created="2026-12-03T01:00:00+00:00")
        code, out = run_main(
            setup,
            {"perp_bars": perp_bars_from(_fapi_bars(close="43.50")),
             "perp_last_price": lambda symbol: 43.60,
             "spot_bars": _raise_spot,
             "spot_last_price": _raise_spot})
        self.assertEqual(code, 0)
        self.assertEqual(out["status"], "trigger")
        self.assertEqual(out["price_source"], "bitunix_perp")
        self.assertEqual(out["close"], 43.50)

    def test_spot_setup_never_touches_perp(self):
        def spot_bars_mock(symbol, timeframe, limit=10, end_time_s=None):
            base = dt.datetime(2026, 12, 2, 0, 0, tzinfo=dt.timezone.utc)
            return [{"open_utc": base, "open": 90000.0, "high": 90100.0,
                     "low": 89900.0, "close": 90050.0}]

        setup = {"id": "btc-test", "symbol": "BTCUSDT", "direction": "long",
                 "timeframe": "1h", "chart_feed": "BITUNIX:BTCUSDT",
                 "target": 91000, "created": "2026-12-02T01:00:00+00:00",
                 "watermarks": {}, "exit": None}
        code, out = run_main(
            setup,
            {"spot_bars": spot_bars_mock,
             "spot_last_price": lambda symbol: 90060.0,
             "perp_bars": _raise_perp,
             "perp_last_price": _raise_perp})
        self.assertEqual(code, 0)
        self.assertEqual(out["status"], "no_trigger")
        self.assertEqual(out["price_source"], "bitunix_spot")

    def test_invalid_bar_source_errors_loudly(self):
        code, out = run_main(
            xag_setup(bar_source="yahoo"),
            {"perp_bars": _raise_perp, "spot_bars": _raise_spot,
             "perp_last_price": _raise_perp,
             "spot_last_price": _raise_spot})
        self.assertEqual(code, 1)
        self.assertEqual(out["status"], "error")
        self.assertIn("bar_source", out["reason"])


class TestAnchorCheckPerp(unittest.TestCase):
    def line_setup(self, chart_feed):
        # Flat-line setup (both anchors at the same price, slope 0).
        # Anchor bars are 30m bars opening 08:00 and 08:30 UTC Nov 26,
        # each with low == anchor price.
        return {
            "id": "test-perp-anchor", "symbol": "XAGUSDT",
            "direction": "long", "timeframe": "30m",
            "chart_feed": chart_feed, "bar_source": "perp",
            "line": {"anchor1": {"price": 44.00,
                                 "time_utc": "2026-11-26 08:00"},
                     "anchor2": {"price": 44.00,
                                 "time_utc": "2026-11-26 08:30"},
                     "kind": "ray", "log_slope_per_bar": 0, "scale": "log"},
            "line_timeframe": "30m", "target": None,
            "created": "2026-11-26T09:45:00+00:00",
            "watermarks": {}, "exit": None,
        }

    def anchor_bars(self):
        base = dt.datetime(2026, 11, 26, 8, 0, tzinfo=dt.timezone.utc)
        bars = []
        for i in (0, 1):
            open_utc = base + dt.timedelta(minutes=30 * i)
            bars.append({"open_utc": open_utc, "open": 44.00,
                         "high": 44.00, "low": 44.00, "close": 44.00})
        return bars

    def test_perp_anchor_check_passes_on_dot_p_feed(self):
        def perp_mock(symbol, timeframe, limit=10, end_time_s=None):
            return self.anchor_bars()

        code, out = run_anchor_check(
            self.line_setup("BITUNIX:XAGUSDT.P"),
            {"perp_bars": perp_mock, "spot_bars": _raise_spot})
        self.assertEqual(code, 0)
        self.assertEqual(out["status"], "anchor_ok")

    def test_perp_anchor_check_refuses_spot_feed(self):
        # The setup says BITUNIX:XAGUSDT (no .P) but the perp bar source
        # is BITUNIX:XAGUSDT.P: pairing refused, no silent fallback.
        def perp_mock(symbol, timeframe, limit=10, end_time_s=None):
            return self.anchor_bars()

        code, out = run_anchor_check(
            self.line_setup("BITUNIX:XAGUSDT"),
            {"perp_bars": perp_mock, "spot_bars": _raise_spot})
        self.assertEqual(code, 1)
        self.assertEqual(out["status"], "anchor_refused")
        self.assertIn("chart_feed mismatch", out["reason"])
        self.assertIn("BITUNIX:XAGUSDT.P", out["reason"])

    def test_invalid_bar_source_refuses(self):
        code, out = run_anchor_check(
            self.line_setup("BITUNIX:XAGUSDT.P").copy()
            | {"bar_source": "yahoo"},
            {"perp_bars": _raise_perp, "spot_bars": _raise_spot})
        self.assertEqual(code, 1)
        self.assertEqual(out["status"], "anchor_refused")
        self.assertIn("bar_source", out["reason"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
