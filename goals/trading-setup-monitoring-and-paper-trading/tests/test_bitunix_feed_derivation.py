"""Unit tests for deriving the Bitunix chart feed from the symbol (Nov 26).

The feed for a Bitunix spot symbol is always BITUNIX:{symbol}, so the
checker derives it (chart_feed_for_symbol) instead of looking it up.
CHART_FEED_FOR_SYMBOL is an override map only, for the rare symbol whose
feed breaks the pattern. Any new USDT ticker works with zero code changes:
create the setup file and it arms.

The anchor_check pairing tests run the checker's real main() in-process
with spot_bars monkey-patched to canned bars (no live API), following the
pattern of tests/test_checkers_no_target.py.

Run from the trading goal dir:
    python3 tests/test_bitunix_feed_derivation.py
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


BITUNIX = load_module("bitunix_checker", BITUNIX_CHECKER)


def run_anchor_check(setup, patches=None):
    """Run the checker's --anchor-check on `setup` (a dict) with `patches`
    applied (module attribute name -> replacement). Returns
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


# Flat-line setup (both anchors at the same price, slope 0), so the line
# value is the anchor price at every bar. The anchor bars are 30m bars
# opening 08:00 and 08:30 UTC on 2026-11-26, each with low == anchor price.
ANCHOR_PRICE = 100.0


def line_setup(symbol, chart_feed):
    return {
        "id": "test-feed-derivation", "symbol": symbol, "direction": "long",
        "timeframe": "30m", "chart_feed": chart_feed,
        "line": {"anchor1": {"price": ANCHOR_PRICE,
                             "time_utc": "2026-11-26 08:00"},
                 "anchor2": {"price": ANCHOR_PRICE,
                             "time_utc": "2026-11-26 08:30"},
                 "kind": "ray", "log_slope_per_bar": 0, "scale": "log"},
        "line_timeframe": "30m", "target": None,
        "created": "2026-11-26T09:45:00+00:00",
        "watermarks": {}, "exit": None,
    }


def anchor_bars(price=ANCHOR_PRICE):
    base = dt.datetime(2026, 11, 26, 8, 0, tzinfo=dt.timezone.utc)
    bars = []
    for i in (0, 1):
        open_utc = base + dt.timedelta(minutes=30 * i)
        bars.append({"open_utc": open_utc, "open": price, "high": price,
                     "low": price, "close": price})
    return bars


def spot_bars_mock(symbol, timeframe, limit=10, end_time_s=None):
    return anchor_bars()


class TestDerivation(unittest.TestCase):
    def test_unmapped_symbol_derives(self):
        self.assertEqual(BITUNIX.chart_feed_for_symbol("SOLUSDT"),
                         "BITUNIX:SOLUSDT")
        self.assertEqual(BITUNIX.chart_feed_for_symbol("DOGEUSDT"),
                         "BITUNIX:DOGEUSDT")

    def test_five_mapped_symbols_unchanged(self):
        for symbol in ("BTCUSDT", "ETHUSDT", "ADAUSDT", "XRPUSDT", "LTCUSDT"):
            self.assertEqual(BITUNIX.chart_feed_for_symbol(symbol),
                             "BITUNIX:%s" % symbol)

    def test_override_wins_over_derivation(self):
        # An override entry in the map wins over the derivation.
        saved = dict(BITUNIX.CHART_FEED_FOR_SYMBOL)
        try:
            BITUNIX.CHART_FEED_FOR_SYMBOL["SOLUSDT"] = "BITUNIX:SOLUSDT-ALT"
            self.assertEqual(BITUNIX.chart_feed_for_symbol("SOLUSDT"),
                             "BITUNIX:SOLUSDT-ALT")
        finally:
            BITUNIX.CHART_FEED_FOR_SYMBOL.clear()
            BITUNIX.CHART_FEED_FOR_SYMBOL.update(saved)
        # And the override is gone again afterwards.
        self.assertEqual(BITUNIX.chart_feed_for_symbol("SOLUSDT"),
                         "BITUNIX:SOLUSDT")


class TestPairingCheck(unittest.TestCase):
    def test_unmapped_symbol_passes_when_feed_matches(self):
        # SOLUSDT is not in the map; the derived feed BITUNIX:SOLUSDT
        # matches the setup's chart_feed, so the pairing check passes
        # and the anchors verify (both on low).
        code, out = run_anchor_check(
            line_setup("SOLUSDT", "BITUNIX:SOLUSDT"),
            {"spot_bars": spot_bars_mock})
        self.assertEqual(code, 0)
        self.assertEqual(out["status"], "anchor_ok")
        # The checker tries open, high, low, close in order; the mock bars
        # have all four equal to the anchor price, so both match on open.
        matched = [r["matched_field"] for r in out.get("anchors", [])]
        self.assertEqual(matched, ["open", "open"])

    def test_mapped_symbol_passes_when_feed_matches(self):
        code, out = run_anchor_check(
            line_setup("BTCUSDT", "BITUNIX:BTCUSDT"),
            {"spot_bars": spot_bars_mock})
        self.assertEqual(code, 0)
        self.assertEqual(out["status"], "anchor_ok")

    def test_mismatched_feed_still_refuses(self):
        # A setup whose chart_feed differs from the derived feed still
        # gets anchor_refused with the mismatch reason.
        code, out = run_anchor_check(
            line_setup("SOLUSDT", "BITUNIX:BTCUSDT"),
            {"spot_bars": spot_bars_mock})
        self.assertEqual(code, 1)
        self.assertEqual(out["status"], "anchor_refused")
        self.assertIn("chart_feed mismatch", out["reason"])
        self.assertIn("BITUNIX:BTCUSDT", out["reason"])
        self.assertIn("BITUNIX:SOLUSDT", out["reason"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
