# ADR-0040: One path for every entry order
Date: 2026-12-22 · Status: accepted

Extends ADR-0034, which merged how an order is sent and kept the guards
apart. Its reason still holds (they differ on purpose), so the
differences stay, as rows of one table. No behavior changes.

## Context
A first order, a line limit's move, a plain limit's re-place and an
edit's repair each ran their own guards and their own cancel, re-read
and send. Six of the guards existed two or three times. A new rule
had to be added in each, and nothing showed which differences were meant.

## Decision
```
ensure_order(setup, kind, price):
  a move, and the order already rests as wanted -> done
  settle a lost earlier order (ADR-0039)
    found                      -> that is the order, done
    unclear                    -> NEEDS AGENT, nothing sent
  for guard in GUARDS[kind]:   # any stop: nothing sent
  a move: save intent -> cancel, verified -> read the fill again
    any fill                   -> that is the trade, nothing sent
    unreadable                 -> NEEDS AGENT, nothing sent
  submit_order, once (ADR-0034)
  record it

place(price)       = ensure_order(market | limit | line_limit)
move_limit(price)  = ensure_order(move_limit)
replace_limit()    = ensure_order(replace_limit, limit_price)
```
The three names only say which order is wanted.

| Way in | Before (4d60ae6) | After |
|---|---|---|
| Trigger or market entry | `entry.py:123` -> `placement.py:2254` | `entry.py:123` -> `place` |
| First limit or line limit, `place.py` | `place.py:284` -> `placement.py:2254` | `place.py:284` -> `place` |
| Line limit with no order, monitor | `entry.py:319` -> `placement.py:2254` | `entry.py:316` -> `place` |
| Plain limit with no order, monitor | `entry.py:186` -> `placement.py:2574` | `entry.py:183` -> `replace_limit` |
| Line moved | match `entry.py:327`, then `entry.py:335` -> `placement.py:2382` | `entry.py:327` -> `move_limit`, match included |
| Edit, an order rests | `edit.py:1113` -> `placement.py:2382` | `edit.py:1121` -> `move_limit` |
| Edit, plain limit, no order | `edit.py:1120` -> `placement.py:2574` | `edit.py:1116` -> `replace_limit` |
| Edit, line limit, no order | `edit.py:1127` -> `placement.py:2382` | `edit.py:1121` -> `move_limit` |

The brief named four paths. The line limit re-placed by the monitor and
the edit of a line limit with no order were not in it. Market entries
already shared `place`; they differ in three guards, the price judged, and reading the
fill after the send, so they are a row like the others.

## Guards that differ on purpose
| Guard | market | first limit | re-place | move | Why |
|---|---|---|---|---|---|
| Trigger timeframe | yes | - | - | - | only a close trigger has one |
| Own order exists | in trade | in trade | leave it | expected; filled: in trade | a re-place meets a live order its fill check watches; a move is about that order |
| Line pairing | yes | yes | yes | yes | |
| Market closed | yes | - | - | - | a limit has no trigger event (IBKR) |
| Already filled | - | - | - | that is the trade | only a move has an order that can have filled |
| Target | current price | limit price | limit price | limit price, cancels first | a limit fills at its own price; nothing may rest on a closed setup |
| Same direction | yes | yes | yes | - | a move's order already holds the direction |
| Position cap | yes | yes | yes | - | and its slot |
| Account state | last | last | last | before the target | before its live order is touched |
| Setup is a trigger entry | yes | - | - | - | a limit never becomes a market order |

`submit_order` refuses any setup with a fill on file, whatever the kind.

Also different, and kept:
- **Already rests as wanted** is asked of the line's move only. An edit
  never matches: what changed is the TP/SL on the resting order, and its
  price does not show that.
- **Same-direction claim** (ADR-0039 left it open): deliberate. It covers
  a setup whose file does not show an order yet. A move's file does,
  before and after, and the file locks the direction by itself
  (`DirectionClaimTests`). The same holds for an order found by the
  repair, the fill check or a duplicate reply: it is on file before the
  next setup runs.
- **`entry_attempts`**: every way into `ensure_order` resets it when an
  order is found. The repair and the fill check still do not, which
  looks accidental: the README counts attempts per trigger event, and
  a found order means the last attempt worked. Resetting it there would
  let a setup try longer before `trigger_failed`, so it is a behavior
  change and is left as it was.

## IBKR
Shares the path. It writes no intent, so the settlement has nothing to
do, and its bracket refusals run before anything is cancelled, as
before. No IBKR code was removed.

## Evidence that nothing changed
New order logic normally runs log-only beside the old. As in ADR-0039
the comparison was made in tests, so no half-switched state exists.
1. The first commit adds only a recording, with `lib/` untouched: 12
   ways in on Bitunix and 6 on IBKR against up to 50 situations, 450
   snapshots. Each holds the verdict, the setup in memory and on file,
   every venue call in order, cap, claims, notes, report items, errors
   and log. Runs killed around a cancel or a send are included, with
   the file they left, so the next run is a run on an old file.
2. Each caller moved in its own commit. After each one the 450
   snapshots, the 357 of ADR-0039 and the 64 of ADR-0034 matched. The
   last two files are byte-identical. In the first one, ten IBKR
   move snapshots were taken again, on the old code, because the
   recording had called it with "line-limit" wording production never
   uses there.
3. Every ordered pair of situations (13,332 runs) was run on the old and
   the new tree after each commit: identical output. Not kept as a test;
   it needs both trees.
4. 21 deliberate breaks (a guard dropped, a failed cancel ignored, the
   intent saved late) each fail the suite.

One value differs and nothing reads it: `PlacementResult.current` of a
move that is past the target and stops at its cancel is now the price
it judged, not None.

## Alternatives considered
- One guard list for all: a move would be refused by the cap its own
  order fills, and a first order would skip checks it needs.
- Work the kind out from the setup: the callers know it, and a wrong
  guess picks the wrong guards.
- Remove `place`, `move_limit` and `replace_limit`: about 80 test calls
  would change in the same step that has to prove nothing changed.

## Known gaps, unchanged
Found while recording. Each breaks a rule elsewhere in the docs, and
fixing it changes behavior, so each needs its own decision. The first
two are named in `test_ensure_order.py` (`KNOWN_GAPS`, `NOT_REFUSED`),
which fails when one is fixed.
1. **A cancelled order whose fill cannot be read is archived.** ADR-0034
   left this open for the next run. An edit's repair does it in the same
   run: the repair stops with NEEDS AGENT, then the fill check reads the
   order as cancelled and unfilled. A past-target cancel does it too.
   If something had filled, the position would have no candle exit.
2. **A line limit whose edit lost its order is placed without the cap
   and same-direction checks.** It takes the move's row but holds
   neither. It needs an edit whose new order was rejected, then a slot
   or direction taken by another setup.
3. A run that dies between a move's cancel and its send ends
   `trigger_failed` on the next run (ADR-0039).

## Consequences
- A new rule for entry orders is one guard and its place in `GUARDS`.
- `test_lost_orders.py` fails when anything else sends an entry order or
  runs the guards.
- The code is shorter by far less than the audit's estimate of 340
  lines: ADR-0034, ADR-0038 and ADR-0039 had already removed most of it.
- Unknown live, unchanged: whether a cancelled Bitunix order reports
  `tradeQty`, and whether 30042 is returned while the first order rests.
