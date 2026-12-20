# ADR-0024: Single-setup manual market close is a CLI, closed_manual
Date: 2026-12-20 · Status: accepted

## Context
Market entry has a sanctioned create/place path; manual market
exit did not. Manual closes happened ad hoc (XRP Dec 10 and
Dec 14, 2026; LTC Dec 16; BTC Dec 20 closed 46500, +1.64 USDT
and reconciled closed_other), hand-driving broker calls under
the lock, once by first editing the exit to force a close. The
owner named the gap Dec 20, 2026: "Seems like a gap. We can
market in. I'm sure we've done market out before." The
multi-position kill switch (ADR-0003) remains unbuilt; this is
the one-setup case only.

## Decision
`execution/close_setup.py` closes one in-trade Bitunix setup at
market on the owner's word. It takes the monitor run lock
before reading the setup and holds it across validate, venue
close, verify, writeback, and archive. Guards fail closed
before any venue write: setup validates, status in_trade (a
watching partial refuses, resting remainder), no
pending_op/placement intent, recorded position_id, exactly one
venue position with that id matching symbol, side, and filled
quantity, and pending TP/SL rows scoped to that position
matching declared levels and quantity (unattributed rows,
drift, or a declared leg with no resting row refuse; the
opposite hedge leg is never touched, never a symbol-wide
cancel). It persists `close_intent` kind `manual` with the
owner's reason before cancelling (refusing if the intent
cannot persist, unlike the risk-reducing exit close), cancels
the scoped TP/SL, market-closes the exact quantity bound to
positionId, verifies the position is gone, reads fill and
venue realized from history, records the new terminal status
`closed_manual`, archives to completed/, and queues the outbox
transition handoff so the exit publishes like a monitor close.
Dry-run reads venue state and reports the exact actions.

A failure after submission (ambiguous response, history lag,
verify read) keeps the manual intent and reports
pending_reconciliation. Re-running the CLI with the position
gone reconciles from history; the monitor's history reconcile
also attributes a manual intent as closed_manual, ahead of
TP/SL proximity (the intent is proof of submission; proximity
would re-attribute a manual fill near a level to the leg).
No path submits a second close blind.

## Alternatives discarded
- Reusing closed_other with a manual close_reason: the status
  is the attribution everywhere (journal, outbox, review);
  a reason string alone leaves manual closes indistinguishable
  from stop fills and unknown closes in every status-keyed
  surface.
- Building the kill switch (close all / close venue) in the
  same change: multi-position semantics (partial failures,
  ordering, IBKR) are their own design; the one-setup CLI is
  the building block, not the switch.
- IBKR support in v1: paused/paper, bracket close unproven
  live, no close intent on that venue (ADR-0022 limitation).
  Refused loudly until the Gateway rebuild proves it.
- Letting the next monitor run publish/archive (leave the
  terminal file at the top level): the CLI already holds the
  lock and the facts; queueing the transition itself keeps
  publishing timely and deduped downstream.

## Tradeoffs accepted
- A declared TP/SL leg with no resting row refuses the close
  (protection unknown). A prior close intent on file waives
  that one check, so a retry after a partway cancel is not
  trapped by its own progress.
- The unprotected window between TP/SL cancel and market close
  is the same as the exit close (documented limitation); a
  failed close names the stripped levels and keeps the intent.
- closed_manual is a new status every status-keyed surface
  must know: terminal set, journal/outbox closed-with-position,
  exit reason wording. The suite pins each.

## Consequences
- "Close out X" in Trade Assistant runs one CLI; hand-driven
  broker closes and exit-edit workarounds are retired.
- Manual closes are attributable in the record, journal, and
  published exit, distinct from TP, exit, and stop.
