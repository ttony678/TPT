# ADR-0012: Level abstraction for trigger and exit evaluation
Date: 2026-12-11 · Status: accepted · Backfilled 2026-12-12.

## Context
A price trigger (close versus fixed price), a line trigger (close versus trend-line value at that bar), and a future indicator trigger (close versus a moving average) are the same shape: did the closed bar cross the level. Each checker branch computed its own level inline, so an indicator level would have meant surgery in every branch of both checkers.

## Decision
Trigger, exit, and line-limit levels come from a level source (`lib/level.py`) behind one per-bar interface: `value_at(bar, bars)` and `current_value(bar, bars)`, with callers always passing the fetched bar series oldest-first. Implementations today are fixed-price and trend-line levels, preserving each venue's bar-counting conventions exactly. An indicator level implements the same interface by locating the bar in the series and averaging closes ending there; no evaluation caller changes. The indicator itself is not built and must not be designed out.

## Alternatives discarded
- Adding indicator branches beside price/line branches in both checkers: multiplies the cross-comparison logic and its edge cases.
- Building the indicator now: not requested; the abstraction is the commitment, the feature waits for a setup that needs it.

## Tradeoffs accepted
- The interface carries the bar series even for levels that ignore it, because an indicator needs history, not just an instant.
- Building the indicator later still needs fetch sizing (period plus blind gap, within the fetch cap) and a fail-closed rule: insufficient history means no value and no trigger, never a partial average.

## Consequences
- Behavior-preserving refactor pinned by byte-identical goldens.
- Exit walks over missed bars and line-limit pricing read levels the same way triggers do.
- Anchor verification (ADR-0004) is the model for verifying an indicator level against the chart.
