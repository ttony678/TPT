# Prompt: derive the Bitunix chart feed from the symbol (Nov 26, 2026)

## Background

The user's word Nov 26 20:27, sequenced after the header-leverage work: the Bitunix checker's `CHART_FEED_FOR_SYMBOL` map has to be edited in code every time a new ticker is added, which is why LTC needed a build (the map only knew BTCUSDT until the feed-map fix, committed 851c659). The feed for a Bitunix spot symbol is always `BITUNIX:{symbol}`, so the checker can compute it from the symbol instead of looking it up. Then any new USDT ticker works with zero code changes: create the setup file and it arms.

## The change

In `~/workspace/custom-connectors/custom.bitunix/bin/check_setup.py`, the pairing check (`anchor_check`, line ~335) currently resolves the expected feed with `CHART_FEED_FOR_SYMBOL.get(symbol)` and returns `anchor_refused` ("unknown chart_feed") when the symbol is not in the map. Change the resolution to derive it: the expected feed is the override map's entry when present, otherwise `BITUNIX:{symbol}`. Keep `CHART_FEED_FOR_SYMBOL` as the override map only, for the rare case where a symbol's feed breaks the pattern (it still holds the five traded symbols, unchanged). The `anchor_refused` path for an unknown chart_feed goes away for Bitunix spot symbols, since the feed is now always derivable; a setup whose `chart_feed` does not match the derived feed still gets `anchor_refused` with the existing mismatch reason. No other behavior changes: the anchor-price verification, the pairing rule, and the entry flow are untouched. No setup files are modified.

## Verification (avoid regressions)

Report the check count with FAILURES: none. Do not tell the user it is done until these pass:

1. **Derivation unit tests:** a symbol not in the map (e.g. SOLUSDT, DOGEUSDT) resolves to `BITUNIX:SOLUSDT` / `BITUNIX:DOGEUSDT` and passes the pairing check when the setup's `chart_feed` matches; the five existing symbols (BTC/ETH/ADA/XRP/LTCUSDT) resolve to exactly their current feeds; an override entry in the map wins over the derivation when one is present; a setup whose `chart_feed` differs from the derived feed still gets `anchor_refused` with the mismatch reason.
2. **Live check:** `--anchor-check` on the LTC setup (`ltc-short-tp41.08-20261126.json`) still returns `anchor_ok` (both anchors on low), and a checker run for a hypothetical SOLUSDT setup (a throwaway setup file, never placed) resolves the feed without `anchor_refused`. Delete the throwaway setup file after the check.
3. **No regression:** the 31 unit tests in `~/workspace/goals/trading-setup-monitoring-and-paper-trading/tests/test_checkers_no_target.py` still pass, and the 15 leverage-default tests and 12 header tests still pass. A live dry-run (`--out-dir`) is clean: no errors, the LTC setup watching, no setup files modified.

## Files

- `~/workspace/custom-connectors/custom.bitunix/bin/check_setup.py` (feed resolution in the pairing check only)
- `~/workspace/goals/trading-setup-monitoring-and-paper-trading/tests/` (new derivation tests, or extend the existing checker test file)
- `~/workspace/goals/trading-setup-monitoring-and-paper-trading/files/trading-skill-reference.md` (verification-log row)
