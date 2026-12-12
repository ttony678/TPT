# ADR-0011: Agent boundary: mutations go through CLIs
Date: 2026-12-11 · Status: accepted · Backfilled 2026-12-12.

## Context
Agents were editing live setup JSON files directly. An edit during a monitor run could be silently overwritten by the run's write-back, and a target edit changed the file but not the resting order. Nothing enforced lock discipline, field ownership, or verification on the agent side.

## Decision
Standing rule: do not mutate files unless absolutely necessary. Agents read freely and write their own artifacts (docs, drafts, analysis), but any mutation of shared runtime state or venue state goes through a CLI that locks, validates, executes, and reports. The assistant supplies intent; deterministic code enforces invariants. Direct writes are the narrow exception: creating a new setup file (a create/validate CLI is queued) and decorating a completed setup. If no CLI covers a needed mutation, stop and ask the user rather than writing the file. `execution/edit_setup.py` is the working example: run lock, field classification (monitor-owned and identity fields refused, nothing applied on refusal), venue side executed and verified, old-to-new reported.

## Alternatives discarded
- Direct writes with discipline: discipline is not a mechanism; the lost-update and divergence failures happened under exactly that regime.
- Per-setup locks: cap counting and same-direction claims span setups, so the run is the unit that must be atomic; one run lock covers monitor, placement, and edits.
- Monitor-side field-ownership merge as the primary fix: protects against any writer but adds merge machinery; the CLI covers every writer that actually exists.

## Tradeoffs accepted
- More CLIs to build and maintain; each new mutation surface needs one before agents may use it.
- Nothing technically prevents a direct write (agents and monitor share a user); enforcement is the skill rule plus reconciliation catching divergence loudly within one run.

## Consequences
- Creation-time placement, setup edits, and deploy pulls all take the same run lock.
- New agent capabilities are designed as intent-in, JSON-result-out CLIs with refusals that name the field and why.
