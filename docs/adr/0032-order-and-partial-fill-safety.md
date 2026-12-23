# ADR-0032: Unresolved orders settle first; a partial is never a full entry or an archive
Date: 2026-12-22 · Status: accepted, partial-handling half superseded by ADR-0038 (2026-12-22: the first partial fill is the whole trade, no remainder is placed again and there is no separate partial exit; the intent, order-status and never-archive decisions stand)

## Context
A code reading on Dec 22, 2026 found four paths where a live order or
position could be lost or mishandled. None was seen live; each was
reproduced by a failing test first.

1. A market entry whose response was lost was only looked for when the
   trigger fired again. On `no_trigger` the setup went back to
   watching; on `past_target` it was archived, possibly over a live
   position. ADR-0016 reconciles the intent inside the placement
   paths, which those verdicts never reach.
2. Order statuses were compared inline in about ten places and
   disagreed: `REJECTED` was gone before a re-place but still resting
   in fill detection and expiry, and an unrecognized status read as
   resting in one place and gone in another.
3. A move whose cancel worked and whose re-place was rejected leaves a
   partial position with no resting order. A line limit then counted
   as fully entered, a plain limit never re-placed, and `max_wait`
   archived either with the partial open.
4. A partial exit read the quantity, then cancelled the remainder. A
   fill in between left a leftover position without its TP/SL.

## Decision
```
process_setup(waiting setup):
  if placement_intent (Bitunix), also when bars are stale:
    unclear                     -> NEEDS AGENT, stop, intent kept
    filled                      -> fill recorded, in_trade
    resting limit               -> order_id recorded, continue
    absent                      -> intent cleared, continue
    market order, still working -> NEEDS AGENT, stop, intent kept
  expiry -> repair -> entry
  # a pending entry move (unexpired) settles its own intent in repair

order_state(detail, venue) -> resting | partial | filled | gone | unknown
  REJECTED is gone; unknown stops loudly, never a guess

partial held, no live order:
  venue position != recorded fill -> NEEDS AGENT, nothing placed
  before max_wait                 -> place(size - filled)
  at max_wait                     -> NEEDS AGENT every run, watching;
                                     its exit is still evaluated
  any no-entry outcome            -> refused, never archived

partial exit hit:
  cancel remainder -> re-read position -> cancel TP/SL -> close that
```

A cancel that fails because the order had just filled or gone away
re-reads the order and proceeds; still live or unknown stops before
TP/SL is touched. Expiry and the past-target close re-read the order
after their own cancel, for the same race.

This extends ADR-0016, which keeps reconciling inside the placement
paths for direct callers (creation placement, edit repair). An intent
found definitively absent by the gate is cleared rather than reused,
so a later entry takes a fresh `clientId`.

## Alternatives considered
- Reconcile inside each verdict (`no_trigger`, `past_target`, expiry):
  three copies, and the next new verdict forgets it again.
- Treat an unknown status as resting: safe against a double order, but
  watches a dead order silently until `max_wait`.
- Auto-close a partial at `max_wait`: a market close of a live position
  the user has not approved.

## Recorded order before intent
When a setup has both an `order_id` and an intent, the recorded order is
read first. A replacement is placed only after the recorded order's
cancel is verified, so a recorded order that filled or still rests
proves the replacement was never placed. Filled: its fill is recorded
and the intent clears. Without this the fill looked like an ambiguous
replacement and wedged the setup in watching (found in review).

## Tradeoffs accepted
- Bitunix's reply for a `clientId` it does not know, on order detail,
  is still unverified. Only an explicit not-found error reads as
  absent. If the venue answers any other way, every lost response
  stays NEEDS AGENT until a human settles it, now on every run rather
  than only when the trigger fires.
  Code 20007 is one of those other answers since ADR-0035 (2026-12-22).
- The status table holds only statuses with evidence in this repo. A
  status we have not met stops that setup, which blocks its fill
  detection until the table is extended.
- One more order read per expiry or past-target cancel, and one more
  position read per partial exit.

## Consequences
- `execution/tests/test_order_safety.py` pins all of it; six incident
  entries revert each fix.
- Still open: a line-limit move sizes its replacement from the fill
  read before the cancel, so a fill in that gap can over-place by the
  same amount.
  Closed by ADR-0034 (2026-12-22).
