# ADR-0034: One order-submit path; a move sizes its replacement after the cancel
Date: 2026-12-22 · Status: accepted, remainder sizing superseded by ADR-0038 (2026-12-22: a fill found after the cancel becomes the trade, no replacement is sent; the one submit path stands), extended by ADR-0040 (the guards and the cancel share one path too)

## Context
`place`, `move_limit` and `replace_limit` each saved a placement intent,
called the venue, and settled the reply. The three copies were the same
except for how they worded a failure, which fields a failure cleared,
and what they recorded on success, so every ADR-0016 or ADR-0032 rule
had to be kept true in three places.

Merging them surfaced two defects in the line-limit move, both
reproduced by a failing test first; neither was seen live:

1. The replacement was sized from the fill read before the cancel. A
   fill in between was placed again (left open by ADR-0032).
2. The intent was saved before the cancel, still beside the old
   `order_id` and without that order's fill in `filled_qty_base`. A run
   that died before recording the replacement left a file the next run
   archived as `trigger_failed`, stopped on every run, or adopted while
   forgetting the earlier fill.

## Decision
```
submit_order(setup, kind, price):      # price None = market
  qty = size - filled; base = filled
  save intent -> call venue
    accepted        -> record order_id, clear intent
    duplicate       -> adopt the existing order; not findable: NEEDS AGENT
    clear rejection -> clear intent, count attempt
    unclear         -> keep intent, count attempt, never archive

place / move_limit / replace_limit = own guards + submit_order + own records

move_limit, resting order:
  save intent -> cancel, verified gone
  read the order's fill again
    unreadable            -> NEEDS AGENT, nothing sent, intent cleared
    grew, position differs -> NEEDS AGENT, nothing sent, intent cleared
    complete              -> in_trade, nothing sent
    grew                  -> record the partial position
  drop the old order_id -> submit_order    # one save: base, qty, no old id
```

The old `order_id` goes in the same save that moves its fill into the
base. Kept, the next run would read the same fill from both.

Quantities sent for a remainder are rounded to 9 decimals; the raw
subtraction could send 0.005000000000000001.

## Alternatives considered
- Merge the guards too: they differ on purpose (a move expects its old
  order to exist and needs no cap slot; a re-place checks the cap).
- Re-read inside `submit_order`: only a move has just cancelled an order.
- On an unreadable fill, place the pre-cancel remainder: a guess with
  real size behind it.

## Tradeoffs accepted
- One more order read per move, and one more position read when the fill
  grew.
- A cancelled Bitunix order whose detail carries no `tradeQty` now stops
  the move. ADR-0016 verified the field live on a filled order, not on a
  cancelled one.
- When a move stops this way, the next run takes a filled part in trade
  as it stands and does not place the rest.
- IBKR's `filled` field is unproven live, so an unreadable one keeps the
  pre-cancel read there. IBKR moves with bracket legs are refused anyway.

## Consequences
- `execution/tests/test_submit_path.py` holds every caller against every
  venue reply, recorded from the three copies before they merged. A
  changed fixture is a changed order path and needs a reason.
- New entry order kinds add guards and call `submit_order`; nothing else
  may call the Broker's `place_market` or `place_limit`.
- Still open: a cancelled order whose fill stays unreadable on the next
  run is treated as unfilled when no earlier fill is recorded
  (`_cancelled_partial_status`), so the setup can archive.
