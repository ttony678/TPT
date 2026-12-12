# ADR-0006: Journal is a read-only mirror; publishing is a separate outbox add-on
Date: 2026-12-06 · Status: accepted · Backfilled 2026-12-12.

## Context
The user wants a public journal of trades and published entry/exit/digest messages. Both consume trading state; neither may endanger it. A mirror deployment should be able to run the trading core alone.

## Decision
The journal only reads copies of what already happened: setup files, images, and a mirror of the outbox database, synced on a schedule to the journal host. It never writes, never touches a setup file, never calls an exchange, and holds no secrets; its public URL is a deployment setting, not repo content. Publishing is a separate schedule-based outbox add-on on top of the trading core: a watcher turns monitor output into queued messages, a worker sends them with claim-before-send and dedup, a digest summarizes holdings and waiting setups. If the outbox vanished, the monitor would keep trading exactly as written; only messages, digest, and journal updates would stop.

## Alternatives discarded
- Journal with write paths (edit trades, retry buttons): a public app with write access to trading state is an unacceptable blast radius.
- Publishing inline in the monitor: couples order execution to message delivery failures and retries.
- The assistant posting messages from chat: not unattended, and dedup/retry state would live in conversation memory.

## Tradeoffs accepted
- Journal data is eventually consistent (sync cadence), and a waiting setup shows as never entered until it fills or archives.
- Published messages deliberately omit venue, size, and P&L; the journal keeps them.

## Consequences
- Trading core has no dependency on publishing or journal availability.
- The outbox database is the publishing intent log (ADR-0010); the journal mirrors it read-only.
- A mirror can skip the journal and publishing entirely.
