# ADR-0005: Above-1h close triggers are Bitunix-only
Date: 2026-11-27 · Status: accepted · Backfilled 2026-12-12.

## Context
Close triggers above 1H (4H, 1D, 1W) depend on how bars align to the grid the user charts on. Crypto trades 24/7 on a UTC grid, so alignment is exact. For futures and stocks it is unsolved how 4h+ bars align to the chart: the CME session grid versus the equities grid, and 23/5 equities hours.

## Decision
A trigger timeframe above 1H is allowed only on Bitunix. For IBKR futures and stocks the assistant refuses to construct such a setup, says why plainly, and offers the 1H or 30m version instead. 30m and 1H triggers are allowed on every venue. The rule applies to the trigger timeframe only; a line timeframe above 1H is fine when the trigger itself is 1H or 30m. The rule is encoded as each instrument's supported close-trigger timeframes (ADR-0007).

## Alternatives discarded
- Guessing a 4h grid for futures/stocks: a trigger evaluated on bars the user never saw is a different trade than the one drawn.
- Reusing the CME grid for equities bars: a 4h futures candle will almost certainly not align with a 4h equities candle.

## Tradeoffs accepted
- A whole class of setups the user might want on futures is refused until bar alignment is solved and verified against the chart.
- The refusal lives in the creation flow, so it must be maintained there and in the instrument definitions.

## Consequences
- Supported timeframes are a property of the instrument, enforced in one place.
- Equities/options instrument classes wait until an instrument is actually chosen and its grid verified (ADR-0007).
