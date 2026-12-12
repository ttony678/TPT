# ADR-0002: Deterministic polling monitor on a 30-minute cron
Date: 2026-11 · Status: accepted · Backfilled 2026-12-12.

## Context
Triggers and exits are candle-close conditions on 30m to 1W timeframes. The system must evaluate them unattended, survive the assistant not being in a conversation, and behave identically on every run.

## Decision
A deterministic monitor script runs on a cron every 30 minutes, one minute past the bar close so the exchange has finalized the closed bar. Each run checks venue connectivity first, evaluates triggers and exits on closed bars only (never live prices), places or closes through the venue pipes, reconciles closes from exchange history, and writes a report plus a machine handoff. A run lock guarantees one run at a time. Per-setup watermarks record the last bar evaluated: exits walk every missed bar in order, entries evaluate the newest closed bar only.

## Alternatives discarded
- Streaming/websocket evaluation: more moving parts, a long-lived process to keep alive, and no benefit when the decision points are candle closes.
- Tick/live-price triggers: the user's conditions are close-based; a wick through a level is not a signal.
- The assistant polling in chat: not unattended, not deterministic.

## Tradeoffs accepted
- Up to 30 minutes of latency between a bar close and the run that acts on it; acceptable because evaluation is close-based and the shortest timeframe is 30m.
- Blind windows exist: while a feed is unreachable or stale, that timeframe trades nothing and blindness is reported loudly. Entries do not catch up after a blind window; a trigger that fires and passes while blind is a missed entry. Exits do catch up via the missed-bar walk, with the fetch widened to cover the gap (capped, then NEEDS AGENT rather than advancing past unevaluated bars).

## Consequences
- Silence is meaningful: nothing watching, in trade, or wrong means no report, plus a daily heartbeat.
- "Cannot fetch" is never treated as a close, a trigger, or a no-trigger.
- Resting TP/SL orders on the venue protect open positions between runs and while blind.
