# ADR-0043: Manual close-all kill switch is a CLI, Bitunix v1

Date: 2026-12-25 · Status: accepted

## Context

ADR-0003 set the semantics (manual only, no daily loss limit, no
loss-based trigger) with the close-all execution path unbuilt;
ADR-0024 built the one-setup close and left the multi-position
switch separate. The owner commissioned the switch Dec 25, 2026
(backlog 1.4) with scope picked: positions and resting entries,
setups archived, manual only.

## Decision

`execution/kill_switch.py` is the one sanctioned close-all path.
Dry-run is the default listing; execution requires the exact
confirmation phrase `--confirm "CLOSE ALL"`. It holds the monitor
run lock across validate, execute, and verify, and validates
everything before any write: every active setup file parses and
validates, ids/position/order attribution is unique, and every
venue row (position, resting entry order, TP/SL leg) attributes
to exactly one active setup. Any ambiguity (unattributed row,
pending_op/placement intent, watching partial fill, duplicate,
invalid file) refuses the whole run with nothing sent. Resting
entries cancel first (verified, fill-after-cancel checked, setup
archived `discarded` as kill-switch cancelled), then each
in-trade setup closes exactly like `close.py` (manual close
intent persisted first, scoped TP/SL cancel, exact-quantity
market close bound to positionId, verify gone, fill/realized
from history, `closed_manual`, archive, outbox handoff). A
partway failure is reported per setup (`partial`, exit 2) and
the rest still execute (a failed resting-entry cancel does not
stop position closes; getting flat wins, and the final re-read
names anything still resting); nothing retries blind, and a
re-run re-validates from venue state, reconciling a kept manual
intent from history. Deliberate difference from `close.py`:
bracket drift or a missing declared TP/SL leg is noted in the
report, not a refusal, because the legs are scoped to the
positionId and refusing would strand a possibly naked position
(a definitive close rejection strips the legs and clears the
intent, so the re-run must still be able to close). Two ordinary
between-runs states refuse with the remedy named: a position
already closed by TP/SL (monitor reconciles next run) and a
limit that filled unprocessed, which reads as an unattributed
position (run the monitor once, then retry). A final venue re-read names anything still open
or resting. Bitunix only in v1: any active IBKR setup refuses
the whole run loudly (paused/paper, bracket close unproven
live, ADR-0024's stance), so `close ibkr` has no execution path
until the Gateway rebuild proves one. This supersedes the
not-yet-built claim in ADR-0003 and ADR-0024; ADR-0003's manual
only / no loss limit decision stands unchanged.

## Alternatives discarded

- Closing what can be attributed and skipping unattributed
  rows: a kill switch that reports success while an unknown
  position or resting order survives is worse than a loud
  refusal; the exchange UI is the path for unknown rows
  (INCIDENT.md).
- Stopping at the first partway failure: the point is to get
  flat; remaining setups still execute and every failure is
  named in the JSON report.
- A new `cancelled` terminal status for watching setups:
  `discarded` is the existing never-entered terminal status
  every surface already knows; the close reason carries
  "Kill switch cancelled".
- IBKR support in v1: same reasoning as ADR-0024.

## Tradeoffs accepted

- One ambiguous row blocks the whole switch. Under a compromise
  the incident procedure (revoke key, exchange UI) remains the
  path; the switch serves the reachable-owner case.
- The account-wide resting-order read
  (`get_pending_orders` without a symbol) is unproven live; the
  proven shape is symbol-scoped. A venue error there fails the
  run closed with nothing sent, never a guessed partial read.
- TP/SL legs are read per known symbol (active setups, open
  positions, resting orders); an orphan leg on an unknown
  symbol with no position is not seen. It cannot open exposure
  on its own (legs bind to a position), and its position, if
  any, refuses the run as unattributed.
- The unprotected window between TP/SL cancel and market close
  is the same as the exit/manual close (ADR-0024).

## Consequences

- "Close all" in Trade Assistant runs one CLI: dry-run listing
  first, then the confirmed run; hand-driven broker closes stay
  retired.
- PRODUCT/DESIGN/SECURITY/INCIDENT exclusions retire the
  no-kill-switch claim; the no-loss-limit stance is unchanged
  and still the owner's call to revisit.
