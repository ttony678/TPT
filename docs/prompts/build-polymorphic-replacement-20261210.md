# Build brief: polymorphic replacement logic for limit entries

The user's decision, Dec 10, 2026, 22:24 PT (Trade Builder chat): replacement needs
dedicated logic, polymorphic by entry type. The first-placement guards
(`run_entry_guards`) cannot be reused as-is on a replacement. A plain-limit
replacement is different from a line-limit replacement: the line limit needs
extra calculation (the new line value) and TP guards measured on the new limit
price.

## Background: why the first-placement guards fail on a replacement

Verified against `lib/placement.py` (Dec 10, 2026). `run_entry_guards` runs, in
order: idempotency, pairing, market-close (trigger only), placement guard,
position cap, account state.

- Idempotency (`check_idempotency`) returns True when the setup's own order is
  resting on the exchange (Bitunix status NEW_, PART_FILLED, or FILLED). A
  line-limit move happens precisely because an order is already resting, so
  the as-written guard would report every move as "already placed" and no
  move would ever happen. The limit would go stale at the old line value.
- Position cap counts in-trade positions per venue. A move opens no new
  position, but at 10/10 the cap guard would still refuse it.
- Placement guard (`placement_guard_passes`) compares the CURRENT price to the
  target. A limit fills at the LIMIT price, not the current price. If price
  drifts below the TP while the line is still above it, the guard would close
  the setup as past-target even though a fill at the line value is still a
  valid entry.

## The design

Replacement is a polymorphic operation on the Entry abstraction
(`lib/entry.py`): each limit entry type defines its own replacement, with its
own guard set. Trigger entries have no replacement; they place once when the
trigger fires. Shared across both replacement types: the cancel, verify, and
re-place mechanics, and the placement-failure counting (3 strikes, same as
today).

### Line-limit replacement (the bar-roll move)

Replaces the current `move_limit` behavior. Triggered when a new bar opens and
the checker's `line_limit_price` differs from the stored one.

- Extra calculation: the new line value comes from the checker
  (`line_limit_price` at the new bar's open), as today.
- TP guard: compare the NEW LIMIT PRICE to the target, not the current price.
  Long: new price >= target refuses. Short: new price <= target refuses.
  On refusal the setup ends past-target (`closed_past_target`) and no stale
  order is left resting: cancel the old order as part of closing it.
- Idempotency: the as-written check does NOT apply. The old order existing is
  expected. Instead, verify the old order's state before touching it: if it
  already filled, the setup is in_trade and no move happens; if it is gone,
  place from scratch.
- Cap: no cap check. A move opens no new position.
- Account state: `ensure_account` before touching the live order, as today.
- Cancel the old order, verify the cancel, place the new order at the new
  price, record `order_id` and `line_limit_price`, reset `entry_attempts`.
- If the re-place fails after a successful cancel, clear `order_id` and
  `line_limit_price` and count it as a placement failure, as today.

### Plain-limit replacement (re-place after the order is gone)

The retry / re-place path for a plain limit (`limit_price` fixed). Applies
when a watching plain-limit setup has no live order (creation placement
failed, or the order was cancelled/rejected and the setup is being re-armed
from scratch).

- No line calculation. The price is the fixed `limit_price`.
- TP guard: compare the FIXED LIMIT PRICE to the target, not the current
  price. Long: limit price >= target refuses. Short: limit price <= target
  refuses. On refusal the setup ends past-target.
- Idempotency, adapted: refuse only if a live order is actually still
  resting (order_detail status NEW_ / PART_FILLED / FILLED). If no live
  order exists, proceed.
- Cap: applies. A plain-limit replacement is a new placement and needs a
  slot (10 per venue).
- Account state: `ensure_account` before placing, as today.
- Place the limit, record `order_id`. Failure counting as today.

## What must not change

- `run_entry_guards` first-placement behavior is untouched. Trigger entries,
  market entries, and the creation-time placement (`bin/place.py`) keep
  their current guards.
- No setup schema change. No monitor report format change. No change to the
  exit, fill detection, max-wait expiry, or watermark behavior.
- No live orders placed or cancelled during verification.

## Verification (required)

New or extended tests, one per case below (use the existing test harness and
mocked venue/checker; do not place live orders):

Line-limit move:
1. Resting order (NEW_) does NOT block the move (the idempotency
   false-refusal case, XRP example: limit resting at 0.7832, line moves to
   0.7810, the move proceeds).
2. New line value past the TP refuses: setup closes past-target and the old
   order is cancelled, none left resting.
3. Current price past the TP but the new line value still valid: the move
   proceeds (placement-guard price-mismatch case: current 0.7650, TP 0.767,
   new line value 0.7810, short).
4. Venue at cap (10/10): the move proceeds (no cap check on a move).
5. Old order already filled: no move, the setup is in_trade.

Plain-limit replacement:
6. No live order: proceeds, with the cap and TP guard on the fixed price.
7. A live order still resting: refused (adapted idempotency).
8. Fixed limit price past the TP: refused, setup closes past-target.

Suite: full suite green (baseline 440 tests across 23 files), zero tests
deleted. Dry-run the monitor path if feasible. Report the new test names and
the suite result.

## Scope and rules

- This build only. No other behavior changes, no live orders touched, no
  setup files changed.
- Work in the live tree (`~/workspace`). Do NOT commit in `~/workspace` or
  `~/tpt`. Leave the change uncommitted and report back. A TPT PR is a
  separate step after the user's word.
- Report back: what changed (files + the new replacement shape), the new
  tests, and the suite result.
