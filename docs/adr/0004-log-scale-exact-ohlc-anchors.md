# ADR-0004: Log scale always; anchors are exact OHLC values
Date: 2026-11-25 · Status: accepted · Backfilled 2026-12-12.

## Context
Trend-line triggers and exits are rays drawn on a chart. The checker must compute the same line value the user sees, on instruments with non-trading hours (daily halts, weekends, holidays) as well as 24/7 crypto.

## Decision
Line scale is always `log`, never linear. Anchors are timestamp plus price, placed with chart magnets, so each anchor price is an exact OHLC value on its own bar by construction. The pairing guard verifies both anchors (entry line and exit line) against the declared chart feed, to the cent at or above $0.01 and magnitude-aware precision below it; a mismatch refuses to arm. The slope is per bar index and the checker counts actual bars that printed, not timestamp hours, so non-trading hours never enter the math. If the anchor is older than the longest fetchable history, the checker errors loudly rather than counting from a truncated history.

## Alternatives discarded
- Linear scale: does not match how the user draws or how percentage moves compound.
- Timestamp-hour slope counting: verified wrong live on a futures ray (154 timestamp hours vs 102 actual bars, a 126-point line error).
- Encoding the trading calendar analytically: brittle across holidays and schedule changes; counting returned bars skips non-trading hours automatically.
- Trusting anchors without verification: one mistyped anchor silently trades a different line than the one drawn.

## Tradeoffs accepted
- Setups need a screenshot with exact ray coordinates and a declared chart feed; creation is not free-form.
- Very old anchors can make a setup unevaluable until history reaches them, which fails loudly instead of approximating.

## Consequences
- Line decoupling is well-defined: the line lives on its own timeframe, the trigger fires on its timeframe's closes, and the value at a trigger close is interpolated along the ray.
- Anchor verification is the model for future level sources: an indicator level should likewise be checked against a value read off the chart (ADR-0012).
