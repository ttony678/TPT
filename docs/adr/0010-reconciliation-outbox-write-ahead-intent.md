# ADR-0010: Reconciliation for trading, outbox for publishing, write-ahead intent for multi-step venue operations
Date: 2026-12-11 · Status: accepted · Backfilled 2026-12-12.

## Context
Local state changes and venue side effects can never be one transaction, so intent and outcome can diverge: a crash between cancelling a resting TP and placing its replacement leaves a position unprotected with nothing recording that a repair is owed. The question was whether trading state should move into SQLite with a transactional outbox.

## Decision
Three mechanisms, each where it fits. Trading aligns by reconciliation: the venue is queryable, so the setup file is truth for intent and the venue is truth for what happened; idempotency checks before placing, closes read from exchange fills, cancels verified by re-read. Publishing aligns by outbox: a chat channel cannot be queried for "did I post this", so intent is recorded in SQLite and delivered with dedup and claim-before-send. Multi-step venue operations record write-ahead intent as `pending_op` in the setup file itself before step one; the monitor's next run converges it against the venue or flags NEEDS AGENT. No wholesale move of setup state into SQLite.

## Alternatives discarded
- SQLite as the setup state store: trades away file-as-contract inspectability (ADR-0001) for atomicity that atomic file writes already provide locally.
- Outbox relay for order placement: without venue-side idempotency keys, a retried placement still needs the pre-placement venue check, so the outbox buys nothing over the guards, and it cannot see manual interventions, partial fills, or venue-side events that reconciliation catches.
- `pending_op` in the outbox database: the trading core must not depend on the publishing add-on (ADR-0006).

## Tradeoffs accepted
- Reconciliation converges on the next run, not instantly; a divergence can persist up to one monitor interval.
- Every multi-step venue operation must be designed with its repair path, not just its happy path.

## Consequences
- Atomic state writes (temp file, fsync, rename) are the local half of the story.
- TP/SL moves, limit moves, and resting-entry re-places all ride `pending_op`; future multi-step operations (for example attach-after-entry) reuse the same record.
