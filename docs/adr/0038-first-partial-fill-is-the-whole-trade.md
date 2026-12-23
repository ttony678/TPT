# ADR-0038: The first partial fill is the whole trade
Date: 2026-12-22 · Status: accepted

Supersedes the parts of ADR-0032 that keep a partial as an unfinished
entry ("partial held, no live order" and "partial exit hit"), the
remainder sizing in ADR-0034, and the partial-exit row of ADR-0033.

## Context
A partly filled limit was half entry and half position. The filled
part had its own exit manager while the setup still read `watching`;
the rest moved with the line, was re-placed at `size - filled`, and
was accumulated across orders (`filled_qty_base`). Every later step
(expiry, moves, edits, closes, the close CLI) needed a second version
for that state, and most bugs found in the Dec 22 audits were in it
(ADR-0032, ADR-0034, ADR-0037). The owner decided: what filled first is
the trade, even when it is tiny.

## Decision
```
any run sees part of a Bitunix entry filled (limit, line limit, or a
market order still working):
  save what filled so far                      # a crash loses nothing
  cancel the rest; read the order again        # a fill in between counts
    unreadable, unknown, still live, no fill quantity
                                 -> NEEDS AGENT, stop, stays watching
  find the position
    open, matches what filled    -> in_trade, filled_qty = what filled
    closed already               -> settle and archive now (ADR-0037)
    cannot be matched            -> NEEDS AGENT, stop, stays watching
  TP/SL resting at another quantity -> re-placed at what filled
  from here the normal in-trade path owns it

waiting setup with a fill already on file (written before this, or by
a run that stopped above), before expiry, repair and any entry:
  settle a leftover placement intent, then the same steps
  then the pending edit's TP/SL, then its exit, in the same run
  entry unclear but its position is open -> NEEDS AGENT, stays
      watching, and its exit is still checked

recorded position open, quantity differs from what filled:
  flagged NEEDS AGENT, in_trade anyway; its exit runs, and the
  quantities must agree before it is archived

submit_order: refuses any setup with a fill on file

close.py, filled < size: the entry order must be off the exchange and
  have filled exactly what the setup records; else refused
```
`filled_qty` below `size` on an in-trade setup is now normal. Nothing
writes `filled_qty_base`; it is still read, for files that carry it.

IBKR keeps its old handling: a partial is recorded, stays `watching`,
and flags NEEDS AGENT when an exit is configured. Its TP and stop are
separate full-size orders, so cancelling the rest of the entry is not
safe there until that is proven.

## Alternatives considered
- Keep filling the remainder: more of the wanted size, at the cost of
  the state above. Rejected by the owner.
- A minimum size below which a partial is closed instead: a market
  close nobody asked for, and a threshold to tune. Rejected.
- Go in trade first and cancel later: a remainder could then fill
  behind a trade whose quantity is already recorded.
- Stop before the exit check when the entry is unclear (ADR-0032's
  "still live stops before TP/SL is touched"): it leaves a position we
  know is open without its candle exit because of an order that is not
  part of it. The close now goes ahead and only the archive waits.

## Tradeoffs accepted
- The trade can be smaller than asked for, down to one lot.
- Fills can still land between two polls; this shortens the partial
  window to one poll, it does not remove it.
- If the exit closes the position while the cancel of the rest keeps
  failing, that rest can fill as a new position with only its TP/SL.
  The setup is not archived and flags NEEDS AGENT every run until the
  order is off and the quantities agree.
- A cancelled Bitunix order with no readable `tradeQty` and no fill on
  file still reads as unfilled (ADR-0034's open item, unchanged).
- A trade's margin in the journal stays the margin it was sized with,
  so a small fill of a real trade is not mistaken for a test trade.

## Consequences
- `execution/tests/test_partial_is_trade.py` holds the scenarios,
  old files included; five incident entries revert each part and three
  whose code is gone are retired (listed in `evals/incidents.py`).
- Removed: the separate partial exit, remainder sizing and re-placing,
  and the rules that let a partial place again.
- Unknown live, assumed on the fake venue: whether a cancelled order
  reports `tradeQty`; how the attached TP/SL is sized after a partial
  fill and a cancel, as one row or several, and whether it survives
  the cancel; whether a market order ever reads `PART_FILLED`; what
  `ctime` and `maxQty` mean on a history row.
