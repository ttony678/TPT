# Build prompt: Entry abstraction for the trading core

## Goal

Introduce an `Entry` abstraction that encapsulates each entry type's
placement, adjustment, and fill logic behind one interface, so the monitor
routes a watching setup to its Entry strategy instead of branching on entry
type. This is the third abstraction after Instrument (Dec 10, market-data
side) and Broker (Dec 10, execution side). It is the one that makes the
future PIPELINE possible: a pipeline is a sequence of Entry stages, so the
Entry strategies must be composable classes behind one interface. This build
does NOT implement the pipeline schema (no multi-stage setup, no new fields);
it only makes the pipeline possible.

## Current state (verified Dec 10, 2026)

- The `Instrument` abstraction exists at
  `monitor/lib/instrument.py`
  (bar grid, day close, session, bar fetching, symbol resolution).
- The `Broker` abstraction exists at
  `monitor/lib/broker.py`
  (Broker base, BitunixBroker, IBKRBroker, `broker_for`, Position;
  the monitor's flows call the Broker via the RunContext). Suite is
  361 tests across 18 files, all passing.
- The ENTRY side is still three separate flow functions in `monitor.py`,
  dispatched by `process_setup` (2142) branching on `entry_type(setup)`:
  - `do_entry` (1583): close triggers (line and trigger_price). Runs the
    entry guards, places a MARKET order via the Broker, records the fill.
    The limit guard (1607) now correctly checks
    `etype not in ("line", "price")` (fixed Dec 10 07:44; it previously
    checked the field name "trigger_price" and broke trigger_price
    entries).
  - `process_limit_watching` (1644): plain limit (`limit_price`). If no
    order yet, runs the guards and places the limit via the Broker. If an
    order is open, checks for a fill (shared `detect_limit_fill`).
  - `process_line_limit_watching` (1716): line limit (`line_limit`). If
    no order yet, runs the guards and places the limit at the line's
    value at the current bar via the Broker. If an order is open, compares
    the checker's new `line_limit_price` to the stored one (both rounded
    to 4 decimals) and, if it differs, cancels and replaces it (the
    account-state check runs BEFORE the cancel); checks for a fill.
  - `process_setup` (2142) routes: etype "limit" to
    `process_limit_watching`, "line_limit" to
    `process_line_limit_watching`, and line/price/market to the checker,
    then `do_entry` on a "trigger" verdict, "closed_past_target" on
    "past_target", "watching" on "no_trigger" (resetting entry_attempts
    when coming from trigger_retry).
  - Max-wait expiry in `process_setup` cancels an open limit/line-limit
    order via the Broker before collecting the "Expired" SKIP.
- Shared helpers (Dec 9 refactor, already shared across the three flows):
  `run_entry_guards` (1440), `record_placement_failure` (1531),
  `detect_limit_fill` (1406, fills match by side+qty, not positions[0],
  and record leverage/margin mode). These stay shared; the Entry
  strategies call them.
- Entry-type dispatch: `present_entry_types` (791) +
  `validate_single_entry_type` (798) + `entry_type` (843) in the monitor
  (and the same pair in both checkers). `entry_type` returns "line" |
  "line_limit" | "limit" | "price" | "market". The single-entry rule
  (at most one of line, line_limit, limit_price, trigger_price) is a
  property of the current single-stage schema; a future sequential-
  conditions pipeline (e.g. a close over a trend, then a line limit on
  the same line) would replace the validation, not the detection.
- Entry intentions (must be preserved, never conflated):
  - LIMITS (`limit_price`, `line_limit`) are SNIPING an entry at a
    specific price (a fixed level, or the line). The entry must happen
    at the intended price, never at a market price. A limit reaching the
    market path must stop loudly (the `do_entry` SetupError guard).
  - MARKET ENTRIES (`trigger_price` / line close triggers, `do_entry`)
    are to GET IN QUICKLY on a close over a condition.
  - A future PIPELINE of sequential conditions is sequential stages,
    not two entry types at once. Entry types stay distinct.
- Line-limit bar-only adjustment: the limit price is the line's value at
  the current (forming) bar and moves only on a new bar (4h = at most
  once per 4h bar, every 8 monitor polls).
- Account-state enforcement: `ensure_account` (via the Broker) is called
  before EVERY new-position placement (trigger, plain limit, line limit)
  and before a line-limit cancel+replace. The refactor must not drop a
  call site.
- Close/fill reading goes through the Broker (`positions`,
  `find_position_for_entry`, `order_detail`). Fills match by side+qty
  and record leverage/margin mode.
- The monitor report format is frozen (never changes without the user's
  word). The checker output shape is unchanged.

## Design: the Entry abstraction

### Module location and imports

- New file:
  `~/workspace/monitor/lib/entry.py`
  (alongside `lib/instrument.py` and `lib/broker.py`).
- The monitor imports it from the same goal tree. The checkers do NOT
  need the Entry abstraction (they only evaluate bars and report a
  trigger verdict; they never place orders). Only the monitor uses it.
- No new dependencies. Standard library only. The Entry strategies call
  the Broker (for placement/cancel/positions/fills/account) and the
  shared helpers (`run_entry_guards`, `record_placement_failure`,
  `detect_limit_fill`); they do not call the old venue helpers directly
  and do not duplicate the Broker's logic.

### The Entry interface

A single `Entry` base (or a small class hierarchy) exposing the
per-run entry behavior the monitor currently performs via three separate
flow functions. Method names below are the REQUIRED interface;
implement them exactly (tests will pin them).

```python
class Entry:
    """One way a setup gets into a position. Each entry type is a class
    behind this interface. The monitor routes a watching setup to its
    Entry instead of branching on entry type. An Entry is composable:
    a future pipeline is a sequence of Entry stages, so the interface
    must not assume a setup has exactly one entry mechanism."""
    entry_type: str  # "line" | "price" | "limit" | "line_limit"

    def watch(self, ctx, setup, checker_out=None) -> str:
        """One run's evaluation for a watching/trigger_retry setup.
        Places the order (or adjusts it), detects a fill, and returns
        the new status ("watching", "trigger_retry", "in_trade",
        "closed_past_target", "trigger_failed", "expired", ...).
        For close-trigger entries (line/price), checker_out is the
        checker's verdict (trigger/no_trigger/past_target). For limit
        entries, checker_out carries the line_limit_price (line_limit)
        or is unused (plain limit)."""

    def place(self, ctx, setup, checker_out=None) -> str:
        """Place the entry order. Close triggers place a MARKET order
        via the Broker; limit entries place a LIMIT at the intended
        price (the fixed limit_price, or the line's value at the
        current bar). Runs the entry guards first, enforces the
        account state before placing, and records placement failures
        (3 attempts, then trigger_failed)."""

    def adjust(self, ctx, setup, checker_out) -> str:
        """Adjust an open limit order. Line-limit only: if the
        checker's new line_limit_price differs from the stored one
        (both rounded to 4 decimals), cancel and replace it (the
        account-state check runs BEFORE the cancel). For other entry
        types this is a no-op (there is no open order to adjust)."""

    def detect_fill(self, ctx, setup, checker_out) -> str:
        """Detect whether the entry order filled (via the Broker's
        positions/order_detail, matching by side+qty, recording
        leverage/margin mode). Returns "in_trade" on a fill,
        "watching"/"trigger_retry" otherwise, "trigger_failed" if the
        order was CANCELED on the exchange."""
```

### Concrete strategies

- `TriggerEntry` (entry types "line" and "price"): a close trigger.
  `watch` runs the checker verdict: "trigger" calls `place` (a market
  order via the Broker); "past_target" returns "closed_past_target";
  "no_trigger" returns "watching" (resetting entry_attempts when coming
  from trigger_retry). `place` runs the guards, enforces the account
  state, places the market order, and records the fill. The limit guard
  (a limit entry must never reach the market path) stays: it checks
  `etype not in ("line", "price")` and raises SetupError. `adjust` is a
  no-op. `detect_fill` is not used for a market entry (the fill is
  recorded from the position at placement time, as today).
- `PlainLimitEntry` (entry type "limit"): `watch` with no order yet
  calls `place` (a limit at `setup["limit_price"]` via the Broker);
  with an order open, calls `detect_fill`. `place` runs the guards
  (including the account state) and places the limit. `adjust` is a
  no-op (a plain limit never moves). `detect_fill` uses the shared
  fill detection (side+qty, leverage/margin mode recorded).
- `LineLimitEntry` (entry type "line_limit"): `watch` with no order yet
  calls `place` (a limit at the checker's `line_limit_price`, the line's
  value at the current bar); with an order open, calls `adjust` (cancel
  +replace when the line value changed, account check before the
  cancel) and then `detect_fill`. `place` runs the guards and places
  the limit at the line value. `adjust` rounds both sides to 4 decimals
  before comparing, and a re-place failure counts toward the 3-attempt
  exhaustion (via `record_placement_failure`).

### Factory

```python
def entry_for(setup) -> Entry:
    """Resolve a setup dict to its Entry strategy. "line" and "price"
    -> TriggerEntry. "limit" -> PlainLimitEntry. "line_limit" ->
    LineLimitEntry. Raises a clear error for an unknown entry type.
    Uses entry_type(setup) (the existing dispatch), so the
    single-entry validation stays in one place."""
```

### How the monitor uses the Entry (testability)

- `process_setup` routes a watching/trigger_retry setup to
  `entry_for(setup).watch(ctx, setup, checker_out)` instead of
  branching on `etype` and calling `do_entry` /
  `process_limit_watching` / `process_line_limit_watching` directly.
  The checker is still run by `process_setup` for close-trigger entries
  (line/price/market) before calling the Entry's `watch`, as today;
  limit entries do not run the checker (as today).
- The max-wait expiry cancel in `process_setup` stays where it is
  (it cancels an open limit/line-limit order via the Broker before the
  "Expired" SKIP); it does not move into the Entry strategies.
- The old flow functions (`do_entry`, `process_limit_watching`,
  `process_line_limit_watching`) are removed or become thin adapters
  that delegate to the Entry strategies. Either is fine, but the
  monitor's routing must go through the Entry; do not leave a flow
  calling the old function directly while another path uses the Entry
  (that would defeat the abstraction). Tests that call the old flow
  functions directly must be retargeted to the Entry strategies; NO
  test may be deleted.
- Tests inject a fake Broker into the ctx (the existing `FakeBroker`
  in `tests/_harness.py`), as the Broker build established. Entry
  tests use the same fake Broker; do not add a second fake.

### The pipeline (future, NOT built now)

- A pipeline is a sequence of Entry stages (e.g. stage 1: a close over
  a trend line; stage 2: a line limit on the same line). The Entry
  interface is composable so a future `PipelineEntry` can hold a list
  of Entry stages and advance when a stage completes. This build does
  NOT implement the pipeline: no new setup fields, no multi-stage
  validation, no change to `validate_single_entry_type`, no change to
  the setup schema. The single-entry rule stays as-is. The build only
  makes the pipeline possible by making each entry type a class behind
  one interface. If any part of the design would make a pipeline
  impossible (e.g. an Entry that assumes it is the setup's only entry
  mechanism), report it explicitly as a design gap instead of building
  around it.

## Scope: what to change, what NOT to change

### DO (in scope)

1. Create `lib/entry.py` with the interface above, the three concrete
   strategies (`TriggerEntry`, `PlainLimitEntry`, `LineLimitEntry`),
   and `entry_for`.
2. Refactor the MONITOR so `process_setup` routes watching setups
   through the Entry (`entry_for(setup).watch(...)`), replacing the
   `etype` branches and the direct `do_entry` /
   `process_limit_watching` / `process_line_limit_watching` calls. The
   strategies call the Broker and the shared helpers
   (`run_entry_guards`, `record_placement_failure`,
   `detect_limit_fill`); they do not call the old venue helpers
   directly. The monitor's report output and the setups' behavior must
   be IDENTICAL for the same inputs.
3. Retarget the tests that call the old flow functions directly to the
   Entry strategies. NO test may be deleted; retarget them. If a test
   cannot be retargeted cleanly, report it explicitly as not done (do
   not delete it and do not leave it calling a removed function).
4. Update `skill.md` ONLY where a documented
   rule changes (e.g. if an entry-flow rule is now expressed through
   the Entry). Add a short section documenting the Entry abstraction
   (what it owns, the three strategies, that it calls the Broker, and
   that a future pipeline is a sequence of Entry stages, not built in
   this build). Do not rewrite the skill doc.
5. Add tests:
   - Entry unit tests: each strategy's `watch`/`place`/`adjust`/
     `detect_fill` (trigger entry places a market order and refuses a
     limit; plain limit places at the fixed price and never moves;
     line limit places at the line value, adjusts only on a new bar
     (both sides rounded to 4 decimals), and a re-place failure counts
     toward the 3-attempt exhaustion).
   - Flow parity tests: the monitor's entry flows produce IDENTICAL
     results through the Entry (same SKIP/ERROR/status, same fills, same
     LIVE/WAIT blocks) as before. Use the existing flow test scenarios.
   - A test that the account-state check runs before every placement
     (all three strategies) and before a line-limit cancel+replace.
   - A test that a limit reaching the market path stops loudly (the
     `do_entry` SetupError guard, now inside TriggerEntry, still
     rejects "limit" and "line_limit").
   - A test that a trigger_price setup enters through the Entry (the
     Dec 10 bug is fixed and must not regress: entry_type "price" is
     allowed by the guard).

### DO NOT (out of scope)

- Do NOT change the INSTRUMENT or BROKER abstractions. The Entry
  strategies call the Broker; they do not change it.
- Do NOT implement the PIPELINE (multi-stage setup, new fields, or a
  change to `validate_single_entry_type`). The single-entry rule stays.
  The build only makes the pipeline possible.
- Do NOT change the setup schema (no new fields, no removed fields).
- Do NOT change any entry/exit behavior: limits still snipe at the
  intended price, market entries still get in quickly on a close, the
  line-limit still adjusts only on a new bar, the plain-limit retry
  still runs the entry guards, fills still match by side+qty and record
  leverage/margin mode, close reconciliation is untouched.
- Do NOT change the monitor report format (the periodic message format
  never changes without the user's word).
- Do NOT change the checker (it still evaluates bars and reports a
  trigger verdict; it does not place orders).
- Do NOT touch the journal/outbox/TPT code, the Discord/Telegram
  publishers, or the sync jobs.
- Do NOT delete any test. Adjust/retarget tests as needed but keep every
  test case (baseline 361 tests across 18 files).
- Do NOT commit anything. Do NOT push to TPT. Leave the working tree
  uncommitted for review.

## Constraints

- Code-only build. Do NOT create any setup file, do NOT place any real
  order, do NOT touch live trading state (no setup JSON, no hidden_files
  runtime state, no outbox DB).
- All exchange calls in tests must be mocked/faked. No live network calls,
  no SSH, in tests. Use the existing `FakeBroker` in the harness.
- Standard library only. No new dependencies.
- The full trading-core test suite must pass:
  `python3 tests/test_*.py` from
  `~/workspace/monitor/`
  (baseline 361 tests, 18 files, all OK). Report the final count.
- The monitor runs from the live workspace working tree every 30 minutes.
  The refactor must be behavior-preserving. The dry-run mode must keep
  working exactly as today (dry-run place/cancel return early without
  calling the exchange); add or keep a test proving dry-run placement
  still returns early.
- WORK-HOURS: no code changes Monday to Friday, 08:00 to 18:00 PST. The
  build starts before 08:00. Build in a SCRATCH COPY and swap into the
  live tree ONLY if the full suite passes before 08:00. If the suite
  does not pass before 08:00, do NOT swap anything in; leave the scratch
  work intact and report exactly what is done and what remains, so it
  can be swapped in after 18:00 or the next morning. Never swap code
  into the live tree during the no-dev window.
- If any part of the scope proves unsafe (e.g. a flow branch that cannot
  be replaced without changing behavior, or a test that cannot be
  retargeted to the Entry), do NOT force it: leave that part as-is and
  report it explicitly as not done, with the reason.

## Deliverable

Report back:
- The Entry module (file path, classes, factory) and how the monitor
  routes through it.
- What was refactored in the monitor (which flows/branches were replaced
  with Entry calls, whether the old flow functions were removed or kept
  as thin adapters).
- The test retargeting (which tests that called the old flow functions
  were retargeted to the Entry, and any test that could not be
  retargeted and why).
- Test results (final count, all pre-existing tests still passing, none
  deleted, new Entry/parity tests listed).
- Any behavior change (there should be none; report any explicitly).
- Whether the work was swapped into the live tree before 08:00 or is
  still in scratch (and where the scratch copy lives).
- Anything not done (with the reason), especially any flow branch left
  unrefactored, any design gap that would block a future pipeline, or
  any test left calling a removed function.
