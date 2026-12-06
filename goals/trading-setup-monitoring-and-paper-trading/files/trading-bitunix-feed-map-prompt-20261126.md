# Prompt: Bitunix checker chart_feed map is missing non-BTC cryptos (Nov 26, 2026)

## Background

The user created a line-trigger LTC short setup Nov 26 20:15 PT (`ltc-short-tp41.08-20261126.json`): 30m close below the rising ray, TP 41.08, no SL. Creating it exposed a gap in the Bitunix checker: `CHART_FEED_FOR_SYMBOL` in `custom.bitunix/bin/check_setup.py` only maps `BTCUSDT` to `BITUNIX:BTCUSDT`. LTCUSDT, ETHUSDT, ADAUSDT, and XRPUSDT are all missing, so a line-trigger setup for any non-BTC crypto gets `anchor_refused` with "unknown chart_feed for symbol ..." and can never arm. The pairing check runs in the monitor's entry flow (`do_entry`, step 2), so the setup watches fine until the trigger fires, then it would refuse to arm and report an ERROR. The anchors themselves are verified: both match exact OHLC values on Bitunix spot 30m bars to the cent (anchor1 41.41 = low of the 2026-11-25T17:30Z bar; anchor2 42.87 = low of the 2026-11-26T15:00Z bar, 43 bars apart).

## The change

In `custom.bitunix/bin/check_setup.py`, extend `CHART_FEED_FOR_SYMBOL` with the four traded cryptos, each mapping to its Bitunix spot feed the same way BTCUSDT does:

```python
CHART_FEED_FOR_SYMBOL = {
    "BTCUSDT": "BITUNIX:BTCUSDT",
    "ETHUSDT": "BITUNIX:ETHUSDT",
    "ADAUSDT": "BITUNIX:ADAUSDT",
    "XRPUSDT": "BITUNIX:XRPUSDT",
    "LTCUSDT": "BITUNIX:LTCUSDT",
}
```

No other code change. No skill change (the skill already says `chart_feed` is the exact TradingView feed string; this just makes the checker know the feeds it already describes).

## Verification (avoid regressions)

Report the check count with FAILURES: none. Do not tell the user it is done until these pass:

1. **`check_setup.py --anchor-check` on the new LTC setup** (`~/workspace/custom-connectors/custom.bitunix/setups/ltc-short-tp41.08-20261126.json`): returns `anchor_ok`, with both anchors matched (anchor1 41.41 on `low`, anchor2 42.87 on `low`). This is the live proof the fix unblocks the setup.
2. **Map coverage for the other three symbols:** confirm each of ETHUSDT, ADAUSDT, XRPUSDT resolves to its `BITUNIX:` feed (a direct map lookup or an anchor-check run against a scratch setup is fine; do not place any order and do not modify any live setup file).
3. **No regression:** the 31 unit tests in `~/workspace/goals/trading-setup-monitoring-and-paper-trading/tests/test_checkers_no_target.py` still pass (`python3 tests/test_checkers_no_target.py` from the goal dir). A live dry-run of the monitor (`--out-dir`, never plain `--dry-run`) shows the LTC setup watching with no pairing error.
4. **No setup files modified** by the build (the LTC setup file is the Trader agent's; the build only touches the checker).

## Files

- `~/workspace/custom-connectors/custom.bitunix/bin/check_setup.py` (the `CHART_FEED_FOR_SYMBOL` dict only)
- `~/workspace/goals/trading-setup-monitoring-and-paper-trading/files/trading-skill-reference.md` (verification-log row)
