# ADR-0023: User-stated order prices tick-round favorable-side at create/edit
Date: 2026-12-20 · Status: accepted

## Context
Computed line-limit prices round nearest to the venue
quotePrecision (Dec 15, 2026, after a 4-decimal LTC price was
rejected code 10002), but user-stated plain limit/TP/SL prices
were exact levels and never rounded. On Dec 19, 2026 a BTC long
TP was stated 47442.56 while BTCUSDT quotePrecision is 1 (tick
0.1): an off-grid order price the venue cannot rest as stated.
The owner decided Dec 20, 2026 (decision-mining proposal 7,
modified): stated prices round to the tick, at most one tick,
never worse across the level, and the confirmation shows the
placed price; more than one tick fails loud and asks.

## Decision
The create and edit CLIs normalize stated plain limit/TP/SL
prices favorable-side (`lib/instrument.py`
`normalize_stated_prices`): buy-side floors, sell-side ceils
(plain limit long floor / short ceil; TP long ceil / short
floor; SL long ceil / short floor), Decimal math, one-tick
guard naming stated, tick, and would-be placed. Bitunix tick is
10^-quotePrecision, cached and fail-loud; IBKR uses the known
CME instrument tick (MES 0.25) and refuses an unknown symbol
rather than guessing. The stored setup equals the placed price;
both CLIs report `price_adjustments` and a stated -> placed
note. Computed line-limit prices keep nearest rounding;
close-based trigger/exit/anchor levels are not order prices and
never tick-round.

## Alternatives discarded
- Nearest rounding for stated prices: can move a level worse
  across what the user stated (a long TP rounding down, a long
  SL rounding down away from protection is fine, but a short
  SL rounding down tightens past the stated invalidation).
  Favorable-side is never worse by construction.
- Rounding at broker placement as a backstop: the venue level
  would disagree with the setup file, drifting reconcile,
  pending_op fragments, placement guards, bracket-leg adoption,
  and close classification, all of which read the file level.
  Legacy off-tick levels are fixed by editing them through the
  edit CLI, which normalizes and moves the resting order.
- Refusing every off-tick stated price: correct but friction
  the owner explicitly traded away for a sub-tick favorable
  move with the placed price shown back.

## Tradeoffs accepted
- Creation/edit of a non-integral Bitunix stated price now
  depends on the public trading_pairs read; unreadable
  precision refuses loudly instead of guessing. All-integral
  stated prices sit on every decimal grid and skip the lookup.
- The one-tick guard is defensive: a favorable grid move is
  mathematically under one tick, so it fires only if the tick
  source or grid assumption is wrong. That is the point.
- A legacy off-tick file still places as stored until edited
  (stated limitation, README Known limitations).

## Consequences
- Setup files written by the CLIs always carry on-tick stated
  order prices; the confirmation is the audit trail for any
  stated -> placed move.
- A new venue or instrument needs a known tick source before
  stated prices can be created or edited on it; unknown ticks
  fail loud at the CLI, never at the venue.
