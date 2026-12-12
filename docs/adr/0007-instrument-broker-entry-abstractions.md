# ADR-0007: Instrument, Broker, and Entry abstractions; checker dispatch by instrument
Date: 2026-12-10 · Status: accepted · Backfilled 2026-12-12.

## Context
Two venues with different bar grids, order mechanics, and entry behaviors were growing venue-conditional branches through the checkers and monitor. Equities and options are plausible futures, but no instrument has been chosen, and their bar grids are unverified (ADR-0005).

## Decision
Three abstractions, one axis each. Instrument owns market facts: bar grid, day close, session, bar fetching, symbol resolution, tick size, supported close-trigger timeframes, units, and the instrument's checker path, so checker dispatch follows the instrument, not the venue string. Broker owns execution: place, cancel (verified by re-read), TP/SL, close, positions, close-fill reading, account-state enforcement. Entry owns placement strategy behind one interface (watch, place, adjust, detect fill), with trigger, plain-limit, and line-limit strategies distinct. Equities/options instrument classes are built only when an instrument is actually chosen; the dispatch point already exists.

## Alternatives discarded
- One checker script per venue with venue branches inside: timeframe quirks belong to the instrument, order mechanics to the broker; mixing axes duplicates both.
- Building equities/options classes speculatively: unverified grids and mechanics would be fiction with tests around it.
- Merging entry types into one mechanism: limits snipe a price, market entries get in on a close; shared helpers yes, merged mechanism no.

## Tradeoffs accepted
- More modules and indirection for two venues, one of which is paused and paper.
- Some venue branching remains where venues genuinely differ (close reconciliation, order status words).

## Consequences
- The monitor slimmed to an orchestrator over components; behavior pinned by goldens through the refactor.
- A future sequential entry pipeline is a sequence of Entry stages; the single-entry rule is a schema property, replaceable without rewriting detection.
- Adding an instrument is a new Instrument (and Broker if mechanics differ), not surgery across checkers.
