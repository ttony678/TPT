# ADR-0022: Exit-close intent for attribution; per-action run logging
Date: 2026-12-18 · Status: accepted

## Context
Dec 18, 2026, 16:01 PT: an ETH short's daily exit fired, the monitor submitted the market close, and the history read missed the just-closed position (9 rows returned). The run log recorded only the NEEDS AGENT outcome, so it could not distinguish "monitor closed it, then history lookup failed" from "monitor arrived and found it already flat". The 16:31 reconcile recorded the close at the right price and P&L but as `closed_other`, not an exit close, because nothing on file said the monitor had submitted the exit. ADR-0016 deliberately gave close orders no intent record: duplicate protection did not need one, since a lost-response close reconciles from history before any second close. That reasoning was correct about duplicates and missed attribution.

## Decision
A Bitunix exit close persists a `close_intent` record in the setup file before the TP/SL cancel and market close (kind, position, quantity, submitted time), gains the venue order id on submission, and is cleared only when the close is recorded, the cancel fails, the venue definitively rejects the close, or a later run finds the position still open. An ambiguous submission failure or a history miss keeps it. History reconcile classification is: TP/SL fill by level proximity first, then a persisted close intent, then a complete checker `exit_hit`, else `closed_other`. IBKR gets no close intent (paused, paper, documented limitation stands).

The monitor run log records actions, not only outcomes: every trigger and exit evaluation with its verdict and the close/level judged, every entry and close submission with the venue response and order id or the failure, position checks, and every history reconcile attempt with row count, reported total, and found/missing result. An absent history total logs as pagination unverified; a reported total above the rows returned already wedged loudly before this change, which is what makes the Dec 18 miss API lag rather than truncation.

## Alternatives discarded
- Checker `exit_hit` alone as the reconcile attribution: covers the incident, but it is inference about a bar, not proof of submission; a manual close after the exit bar would inherit the exit's attribution with nothing distinguishing it. Kept as the fallback behind the intent, where the watermark never advanced past the hit.
- Logging only, no intent: makes the next incident readable but leaves the recorded status wrong, which is the part that feeds the journal and review.
- A `placement_intent` for closes with a clientId: solves a duplicate problem closes do not have (bound to `positionId`, position existence checked first) and would tangle two lifecycles, the same reason ADR-0016 kept placement intent separate from `pending_op`.

## Tradeoffs accepted
- One more monitor-owned runtime field, with a stale-intent clearing rule (position confirmed open on a later run) that must stay correct.
- Run logs grow by a few lines per setup per run; they are local state, never published.
- A manual close between an exit submission's ambiguous failure and the next run still attributes to the exit; the intent cannot tell whose close filled, only that the monitor's was submitted.

## Consequences
- ADR-0016's "close orders deliberately get no intent record" is superseded in this one respect; its placement-idempotency decision stands.
- A close is accountable from the run log alone: evaluation, submission, venue order id, history rows and total, classification.
- `close_intent` is monitor-owned in the edit CLI, like `placement_intent`.
