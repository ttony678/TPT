# ADR-0044: Missed triggers catch up when still valid

Date: 2026-12-25 · Status: accepted

## Context

Exits already walked every missed bar after the watermark, but
entry triggers evaluated only the creation bar and the newest
closed bar. A trigger that fired and retraced while the monitor
was down or the feed was blind was lost, and the no-trigger
watermark advance sealed the loss. PRODUCT named this as the gap
between the set-and-forget promise and the code. The owner picked
the semantics Dec 25, 2026: catch-up entry when still valid.

## Decision

Entry evaluation is the trigger-side twin of the exit walk. The
checker walks every unevaluated closed bar oldest-first, from the
stored trigger watermark or, on a first run, from the creation
bar. The first triggering bar wins; past-target is still judged
only on the newest close and the placement guard's fresh price
(Dec 22, 2026 ETH rule). A hit that closed before the newest bar
and at/after creation is a missed trigger: the checker reports
`catch_up` with `trigger_hit_bar`, `trigger_hit_close_utc`, and
`trigger_level`, and the monitor names it in the report (a
`Catch-up:` line on the LIVE block when it enters late, the
SKIP/ERROR reason otherwise), in the main notes, the run log,
and a handoff `catch_up` outcome list.

Validity applies to every stale hit, creation bar included: a
setup created after its trigger bar closed and then blind through
the stop does not enter on recovery. A hit invalidated by the
stop does not consume a later fresh trigger (the walk resumes
after the invalidation bar), an IBKR session-end hit yields to a
later ordinary trigger, and past-target never overrides an
invalidation (a stopped-out would-have trade is consumed, not a
mental winner).

A missed trigger enters late only while the setup is still
valid: newest close and fresh current price not past target, no
stop close crossed and no exit hit at/after the trigger bar
(the exit walk starts at the trigger close for this check),
fresh current price not at/beyond the stop (a catch-up-scoped
placement guard), and every existing placement guard passes.
Retracing back across the trigger level does not by itself
invalidate, matching the creation-bar precedent. An intermediate
bar reaching the target likewise does not consume the trigger
when the newest close and fresh price are back inside it, and
stop invalidation is judged on closes, not wicks: validity is
about whether the setup's terms still hold at recovery, not
about reconstructing the would-have trade's P&L. IBKR setups
skipped while the venue is paused catch up on unpause under the
same validity rules. An invalidated
missed trigger is reported, consumed, and the setup keeps
watching for a future trigger. Guard refusals keep the existing
watermark-advance semantics and name the consumed trigger;
genuine placement failures keep the same hit for bounded retry.
An IBKR hit that closed at the session end still requires
manual entry, whenever discovered.

Max wait is judged by trigger time. A hit that closed at/before
`created + max_wait` enters (or closes past-target as the mental
winner) on the first evaluating run after the deadline; a hit
after the deadline, or an invalidated in-window hit, expires
with the missed trigger named. While blind past max_wait, a
line/price trigger setup defers expiry until the feed returns,
because no resting order exists to strand and expiring blind
would seal an unproven walk; limit, line-limit, and market
entries keep expiry-first.

Coverage must reach the first unevaluated bar. Bitunix widens
the trigger fetch by the watermark/creation gap, capped at the
500-bar API limit; IBKR uses its covering fetch. Unprovable
coverage reports `trigger_evaluation_incomplete` (and the exit
twin for the catch-up exit check), flags NEEDS AGENT, and never
advances the watermark past unevaluated bars.

## Alternatives discarded

- Report-only missed triggers: names the loss but keeps it; the
  owner picked late entry when still valid.
- Requiring the newest close to still trigger: a retrace back
  across the level after a valid close is the creation-bar case
  the system already enters; stop/exit invalidation is the
  validity boundary, not the retrace.
- Hard wall-clock max_wait: an outage spanning the deadline
  would lose a trigger that fired inside the window, which is
  the exact failure catch-up exists to fix.
- Holding the watermark at the hit bar through guard refusals:
  refires a stale trigger until the guard clears and breaks the
  cap/lockout semantics; consumption is loud instead.

## Tradeoffs accepted

- A late entry fills at the recovery price, not the trigger
  close; the report says entered late and names the hit.
- A blind trigger setup past max_wait stays watching with
  feed-down reporting until the feed returns or the owner
  cancels it; it cannot expire unproven.
- Coverage beyond the fetch cap (Bitunix 500 bars, IBKR covering
  history) wedges loudly NEEDS AGENT rather than entering from a
  partial walk; past max_wait, impossible trigger coverage
  (span beyond the cap, IBKR anchor older than the longest
  fetchable history, unparseable watermark) expires loudly
  with the missed trigger unprovable instead of wedging forever.
  A persistent deterministic checker failure past max_wait still
  wedges NEEDS AGENT (fail closed; the owner cancels).
- Re-arming a trigger_failed setup replays its hit subject to
  the same validity checks; the watermark is not seeded on
  re-arm.

## Consequences

- PRODUCT retires the no-catch-up follow-up sentence; README
  known limitations drop the blind-window and IBKR creation-bar
  entries.
- Report goldens for ordinary runs are unchanged; only a
  catch-up LIVE block carries the extra line.
