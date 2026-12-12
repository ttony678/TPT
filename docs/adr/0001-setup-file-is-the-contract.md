# ADR-0001: The setup file is the contract; no LLM in the execution loop
Date: 2026-11 · Status: accepted · Backfilled 2026-12-12.

## Context
The user trades per-setup plans stated in chat: a symbol, direction, entry condition, target, optional stop and close-based exit, size, and category. Something has to turn those words into execution without re-deciding the trade at trigger time, possibly days later and unattended.

## Decision
One JSON setup file per trade is the contract and the pre-authorization. The assistant (LLM) does the fuzzy work once, at creation: asking for missing pieces, applying defaults, guarding against mistakes, and writing the file. Deterministic code executes the file exactly as written. The monitor never asks the assistant whether to enter or exit; it reads the file and the candles. If the assistant vanished, existing setups would keep trading exactly as written.

## Alternatives discarded
- An LLM evaluating triggers or exits at run time: non-deterministic, unauditable, and able to widen a trade's terms under pressure.
- A strategy/algorithm configuration instead of per-trade files: the user trades individual plans, not a system with parameters.
- State in a database as the contract: loses the inspectability of one human-readable file per trade that the user, the assistant, and the journal can all read.

## Tradeoffs accepted
- Every behavior must be expressible in the setup schema before it can trade; new setup shapes need schema and code work first.
- The file is also runtime state (status, order ids, watermarks), so user intent and execution state share one artifact and need field discipline (see ADR-0011).

## Consequences
- Entry types are expressed by which fields are present; there is no separate strategy flag.
- Safety invariants hang off the file: never invent a trade, never widen a setup's terms, never place a second order for a setup.
- The journal and publishing layers read copies of setup files; they never write them (ADR-0006).
