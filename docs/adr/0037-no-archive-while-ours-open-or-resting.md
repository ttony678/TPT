# ADR-0037: No archive while any of ours is open or resting; a completed partial records its full size
Date: 2026-12-22 · Status: accepted, extended by ADR-0038 (2026-12-22: an open recorded partial goes in trade instead of keeping the "unchanged path", and a pending_op no longer delays settling a gone one)

## Context
The Dec 22 simplification audit found two bugs on the fake venue
(ADR-0035). Neither was seen live; each was reproduced by a failing
test first (`execution/tests/test_e2e_partials.py`).

1. A 0.02 limit fills 0.008. The TP closes that part while 0.012
   keeps resting. With no candle exit the setup kept watching with no
   error; with one it flagged "cannot be attributed" but left the
   0.012 resting. When the 0.012 filled as a new position, the run
   took the old position's history row for the close and archived,
   so the candle exit never ran on the 0.012. A line limit also
   moved and re-placed the remainder after the part had closed.
2. A partial that later filled completely kept `filled_qty` at the
   partial (0.008), because only a fill across replaced orders was
   accumulated. `close.py` then refused the trade.

A third gap from the brief (workflow 3): an exit close that fills
short was recorded from the history row alone. If Bitunix lists a
row for a position only partly closed, the setup archived with the
rest open and its TP/SL already cancelled.

## Decision
```
waiting setup with a recorded partial (filled_qty > 0, position_id),
before expiry, fill detection, move or placement; not while a
pending_op is set (its repair owns the order):
  positions unreadable       -> NEEDS AGENT, stop
  recorded position open     -> unchanged path
  recorded position gone     -> reconcile_bitunix_close (below)

reconcile_bitunix_close (also in trade, also while blind):
  if a partial was recorded (filled_qty or filled_qty_base):
    read our entry order; resting/partial -> cancel, read again
    unreadable, unknown, still live      -> NEEDS AGENT, stop
    filled = base + its tradeQty
  else filled = recorded quantity (no read; one-go fills unchanged)
  ... TP still pending / history row checks as before ...
  filled == recorded                         -> archive
  filled == history row maxQty               -> archive, record filled
  otherwise                                  -> NEEDS AGENT, stop

exit close (in trade, and on a partial):
  cancel TP/SL -> market close -> read the position again
    still open or unreadable -> NEEDS AGENT, stop; exit retries
    gone                     -> read fill from history, archive

full fill of the order holding a recorded partial:
  filled_qty = base + tradeQty      # was: left at the partial
```

A stop is the existing SetupError: the file is left as it was, the
setup is listed in the run's errors with NEEDS AGENT, and nothing is
placed for it that run. The next run starts over from venue state,
so once the rest is cancelled no new entry follows, and the close
archives on the run where history and quantities agree.

This extends ADR-0032 ("a partial is never an archive") to the case
where the partial's own position closed. The quantity check only
runs once the recorded position is gone, so a mismatch never stops
the exit check on a position we know is open (brief invariant I7).

## Alternatives considered
- Compare against the history row's `maxQty` alone: that field is
  read in this repo but not verified live; a different meaning would
  flag every close. It only widens acceptance here.
- Adopt the unseen 0.012 as the trade: that is the partial-becomes-
  the-trade change (backlog item 3), which needs its own record.
- Re-read the order on every close, one-go fills included: a one-go
  fill cannot leave a rest, and it costs a read per close.

## Tradeoffs accepted
- History can lag, so a partial's real close may show NEEDS AGENT for
  a run or more before it archives.
- A remainder that filled as a separate position is flagged, not
  managed: its own TP/SL protects it, the candle exit does not, until
  a human settles it. The run's errors carry it; the report format is
  frozen and lists no block for it.
- A cancelled Bitunix order with no readable `tradeQty` now holds a
  gone partial in NEEDS AGENT (ADR-0034 verified the field live on a
  filled order only).
- A partial recorded without a `position_id` is not covered: it was
  already flagged or left watching, never archived by this path.
- One more order read per close of a recorded partial; one more
  position read per exit close. A position read that lags a real
  close flags for one run and then reconciles from history.

## Consequences
- `execution/tests/test_e2e_partials.py` holds the scenarios; five
  incident entries revert each fix.
- The fake venue can fill a close short (`close_fraction`) and,
  as an assumed worst case, list it in history; the shared
  `FakeBroker` drops a position on close, as the venue does.
- Unknown live: whether Bitunix keeps the remainder resting after the
  TP fires, whether history lists a partly closed position, what
  `maxQty` means on a history row, and whether a cancelled order
  reports `tradeQty`.
