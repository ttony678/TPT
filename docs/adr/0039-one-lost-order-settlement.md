# ADR-0039: One function settles a lost order
Date: 2026-12-22 · Status: accepted

Restates where ADR-0016's reconcile lives and extends ADR-0032's check
at the start of each setup to every other caller. No behavior changes.

## Context
A Bitunix entry order is sent only after a `placement_intent` is saved
(ADR-0016). An intent still on file later is a lost order: it may rest,
have filled, or never have arrived. The venue lookup was already one
function, but eight places met its answer: the monitor's check, and
seven more that each carried their own handling of it. `place.py` and
the edit CLI never run the monitor's check, so their copies were the
only guard against a second order there. A fix to one copy did not
reach the others.

## Decision
```
settle(setup)                       # reconcile_placement_intent
  no intent, dry run, not Bitunix   -> nothing to settle
  recorded order filled or resting  -> the lost one was never sent
  look the clientId up, then the positions
    found filled   -> found, .filled   fill recorded here
    found resting  -> found            order_id recorded
    absent         -> None             intent kept: a resend reuses its
                                       clientId
    unclear        -> raise NEEDS AGENT, intent kept
                      (20007, unreadable, empty, unknown status, other
                       quantity or side, two positions that fit)

take(setup, found)                  # take_settled_order
  attempts = 0, hold the cap slot
  filled  -> in_trade
  resting -> watching; a line limit keeps the price it rests at

caller:
  found = settle(setup)             # unclear leaves here: nothing is
                                    # sent, nothing is archived
  if found: act on it
  else:     go on (send, conclude, expire)
```
`found` also carries the kind and price of the intent it settled, so
callers do not read them from the intent.

| Place | Before (3b85a91) | After | What it does with the answer |
|---|---|---|---|
| Monitor, start of each setup (`resolve_placement_intent`; from `monitor.py:404` and `position.py:759`) | `placement.py:706-748` | `placement.py:733` | take; absent clears the intent |
| `place` (the only look `place.py` has) | `placement.py:2265-2305` | `placement.py:2291` | take; absent sends |
| `move_limit` | `placement.py:2443-2473` | `placement.py:2439` | take a fill or a replacement; a resting entry becomes the order to move |
| `replace_limit` | `placement.py:2634-2655` | `placement.py:2607` | take; absent sends |
| `submit_order`, on a duplicate reply (30042) | `placement.py:2202-2215` | `placement.py:2229` | take a fill; a resting order is recorded as the one sent; absent raises |
| `check_order_fill`, recorded order is gone | `placement.py:2869-2885` | `placement.py:2835` | fill-check the found order instead |
| `expire` | `position.py:1081-1102` | `position.py:1084` | the monitor's check, not a copy |
| An edit's repair, `_repair_entry_move` (monitor and edit CLI) | `edit.py:1066-1102` | `edit.py:1073` | a found replacement is the move, done; a found entry is then repaired |

Differences kept, because removing one changes what a run does:
- Only the monitor's check clears an absent intent. The senders are
  about to send again and need its clientId.
- The monitor's check, `place` and `replace_limit` record the
  same-direction claim. The move, the repair, the fill check and the
  duplicate reply do not.
- The repair and the fill check do not reset `entry_attempts`.

The last two look accidental rather than chosen. They are left for the
one-ensure-order step, which reworks these callers.

Not lost entry orders, so not included:
- **IBKR** writes no intent and has no lookup by our own id. An unclear
  IBKR placement stops with NEEDS AGENT, as before. The settlement
  returns "nothing to settle" for it, and the shared callers keep
  working for both venues.
- **Closes** use `close_intent` and the position history (ADR-0022).
- Cancelling the rest of a partial and `close.py` refuse while an intent
  is on file. They settle nothing.
- **`pending_op`** says what an edit wanted, not what was sent. Its
  repair calls the settlement first.

## Evidence that nothing changed
New logic normally runs log-only beside the old before it replaces it.
For a refactor the comparison was made in tests instead:
1. The first commit adds only tests. With `lib/` untouched it records 22
   ways to meet a lost order against 15 venue answers, plus 3 more
   about the old order where one was being replaced: 357 snapshots.
   Each holds the result, setup in memory and on file, every venue call
   in order with its clientId, cap slots, claims, notes, errors and log.
2. The callers were switched in a later commit. All 357 snapshots
   match, and the fixture is byte-identical to the one recorded.
3. The matrix covers found filled, resting, partial (still working or
   gone), absent, 20007, unreadable, empty, unknown status, and another
   quantity, price or side. Intents have the shape written today; one
   caller is an old file with a partial.

`place()` and `expire()` lost a branch for "market order adopted but
not filled". The settlement never returns that: it returns filled,
returns None, or raises. One sub-case that faked it was removed from
`test_expire_placement_intent_adopted`.

## Alternatives considered
- Run the monitor's whole check from `place.py` and the edit CLI, then
  drop the looks inside the senders: a later caller could then send
  without looking. Looking right before sending is what makes it safe.
- Ship old and new side by side, log-only: two live copies of the code
  that guards against double orders, to learn what the snapshots
  already show.
- Clear an absent intent everywhere: simpler, but a resend would take a
  new clientId and lose the venue's duplicate check on it.

## Tradeoffs accepted
- The snapshots pin log wording and call order, so a deliberate change
  re-records them and has to be read as a diff.
- Known gaps found on the way are the same before and after, and are
  not fixed here:
  - A partial from an old file whose recorded order cannot be read: the
    raw error leaves the settlement, so that run does not check the
    position's exit.
  - A price edited while the order is lost: the order is adopted at its
    old price, the file shows the new one, and nothing flags it.
  - A move that stopped after the cancel and before the replacement was
    sent, with the replacement definitely absent, can end
    `trigger_failed`.

## Consequences
- `execution/tests/test_lost_orders.py` fails when another function
  looks up a clientId, sends an entry order, or calls the settlement.
  It also states the rules across the callers: look before sending, send
  nothing and archive nothing when unclear, never more than the setup's
  size.
- `test_e2e_orders.py` covers `place.py`, the edit CLI and the monitor
  on the fake venue. Four incident entries each remove one caller's
  look.
- Unknown live, assumed on the fake venue: what a lookup by clientId
  answers for an order that never arrived (if always 20007, it stays
  NEEDS AGENT until a human settles it), and whether 30042 is returned
  while the first order still rests.
