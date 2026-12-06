# Trading test matrix (Nov 26, 2026)

Permutations: 2 entry types (market, limit) × 4 TP/SL combos (no TP and no SL, TP only, SL only, TP+SL) = 8 cells per venue, 16 total. "TP, SL, or both" covers 3 permutations (TP only, SL only, TP+SL).

Source: the setup files in `~/workspace/custom-connectors/custom.bitunix/setups/` and `~/workspace/custom-connectors/custom.ibkr/setups/` (active + completed). A cell counts as covered only if the order was actually placed and resolved (entered, filled, or closed). Past-target / trigger_failed / discarded / still-watching do not count.

## The matrix

| Permutation | Bitunix | IBKR |
|---|---|---|
| Market, no TP and no SL | ✅ BTC after-entry (market in bare, TP+SL attached after) | ❌ |
| Market, TP only | ✅ BTC tp60600 (closed_tp), BTC short tp59400 (closed_tp), ETH tp1720 (closed_exit) | ✅ MES tp7225 (closed_tp) |
| Market, SL only | ✅ ETH sl1670 (closed_other) | ❌ |
| Market, TP+SL | ✅ BTC stop100 (closed_tp), ETH short tp1680/sl1700 (closed_other), BTC after-entry (attached after, closed_other) | ✅ MES tp7175 (closed_tp), MES tp7212 (closed_tp) |
| Limit, no TP and no SL | ✅ ADA limit01490 (closed_exit) | ❌ |
| Limit, TP only | ✅ BTC limit60600 (closed_tp) | ❌ (MES #2 limit 7250 / TP 7225 queued, not placed) |
| Limit, SL only | ❌ | ❌ |
| Limit, TP+SL | ✅ ADA limit0148 (closed_other) | ❌ |

**Covered: 9 of 16. Uncovered: 7 of 16.**

Uncovered cells:
- Market, no TP and no SL: IBKR
- Market, SL only: IBKR
- Limit, no TP and no SL: IBKR
- Limit, TP only: IBKR
- Limit, SL only: both venues
- Limit, TP+SL: IBKR

## Notes

- **Price entries (`trigger_price`) and line triggers place market orders at entry**, so they exercise the market-order placement path too. Bitunix price entries: BTC tp61000 (TP, closed), BTC short tp60200 (TP+SL, closed), LTC tp44 (TP, closed_tp), XRP tp098 (TP, closed_tp +8.89, Nov 27), BTC entry60500 (no TP and no SL, closed_exit +0.36, Nov 27), LTC tp43.60 (TP, past-target, never entered). Line: BTC 1h downtrend (TP, closed_exit, parked, do not re-flag), LTC short tp41.08 (TP, entered Nov 27 on a 30m close below the rising ray, closed_exit -0.11 on the 1h close above 44.50, Nov 27). These are not listed in the matrix rows above because the trigger evaluation is a separate test from the order placement.
- **Exit-test round complete (Nov 27, all successes).** Market/limit entry mixed with a trigger exit: BTC hard case (price entry, no TP/SL, closed_exit +0.36), ETH market+exit (closed_exit +0.24), ADA limit+exit (closed_exit +0.00). XRP 1d price entry + TP (closed_tp +8.89). LTC line trigger + exit (closed_exit -0.11; the exit the user added in the morning fired the same afternoon). All five resolved and passed; the ADA limit+exit is what covers the Limit/no-TP-and-no-SL Bitunix cell above.
- **IBKR is paused until Monday** (ignore-ibkr flag). All IBKR cells except market TP-only and market TP+SL are uncovered, and the queued MES #2 (limit, TP only) and MES #3 (price entry, TP+SL) are waiting on IBKR's return.
- **MES tp7228** (market, TP+SL) was trigger_failed on a 403, so it does not count as covered; the cell is covered by MES tp7175 and tp7212.
- **MES tp7199** (market, TP only) was closed_past_target, so it does not count; the cell is covered by MES tp7225.

## No-TP setups are normal trading (Nov 26, the user's correction)

A setup with no target (no TP) is normal trading, not an edge case. Sometimes there is no TP and that is fine. The checker must handle target=None as a first-class condition. It did not: the past-target check compared the close to `target=None`, raising TypeError and stopping the setup with NEEDS AGENT. The bug was in the Bitunix checker in all four past-target comparisons (price long/short, line long/short) and the same bug class exists in the IBKR checker (six places: line long/short, price long/short in two code paths). Fix: guard with `target is not None`; no target means no past-target. Bitunix fixed Nov 26 (commit f31be1d, verified live on the BTC hard case + a no-target line test). IBKR fixed Nov 26 in the follow-up build (prompt `trading-no-target-unit-test-prompt-20261126.md`): all six IBKR past-target comparisons guarded, and unit tests for both checkers live at `tests/test_checkers_no_target.py` (31 tests, all passing). The no-TP rows in the matrix (market no TP and no SL, market SL only, limit no TP and no SL, limit SL only) depend on this working.
