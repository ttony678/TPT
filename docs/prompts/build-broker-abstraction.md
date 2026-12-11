# Build prompt: Broker abstraction for the trading core

## Goal

Introduce a `Broker` abstraction that encapsulates everything the system
needs to execute orders (placing, cancelling, reading positions and fills,
attaching TP/SL, enforcing account state), so the monitor's entry/exit flows
call the Broker instead of branching on venue. This is the execution-side
counterpart to the `Instrument` abstraction (Dec 10, 2026, which owns the
market-data side: bar grid, day close, session, bar fetching, symbol
resolution). Together, Instrument + Broker complete the venue split: a setup
resolves to an Instrument (for bars) AND a Broker (for execution). This
makes IBKR execution easier to implement later (a new Broker implementation
instead of new venue branches), and it is the primitive the future Entry
abstraction will call (Entry strategies place orders through the Broker).

## Current state (verified Dec 10, 2026)

- The `Instrument` abstraction exists at
  `monitor/lib/instrument.py`
  (Instrument base, CryptoInstrument, CMEInstrument, `instrument_for`,
  shared `Line`). The checkers and monitor resolve setups through it for
  bars, grid, day close, and report labels/units.
- The EXECUTION side is still venue-based. There is no Broker abstraction.
  Venue differences are handled by:
  - Module-level wrappers in `monitor.py` (3,598 lines):
    `ibkr_gateway`, `ibkr_gateway_post_with_reply`, `bitunix_signer`,
    `ibkr_account_from_response`, `ibkr_account_id`, `ibkr_ledger`,
    `ibkr_order_status`, `bitunix_positions`, `bitunix_order_detail`,
    `bitunix_pending_tpsl`, `bitunix_history_positions`.
  - Venue-specific placement functions: `place_ibkr_bracket` (1139),
    `place_bitunix_market` (1257), `place_bitunix_limit` (1293, price is a
    required argument since the Dec 9 refactor).
  - Venue-specific closes: `close_ibkr_market` (1336),
    `close_bitunix_market` (1366).
  - Venue-specific cancels: `cancel_ibkr_order` (1389),
    `cancel_bitunix_order` (1404), `cancel_ibkr_tp` (1420),
    `cancel_bitunix_tpsl` (1430).
  - Venue-specific account state: `ensure_bitunix_account` (1904, enforces
    the 5x Cross default before every new-position placement);
    `ibkr_account_id` / `ibkr_ledger` for IBKR (paper account).
  - Venue-specific position/fill reading:
    `_bitunix_position_matches` (1570),
    `_find_bitunix_position_for_entry` (1591, matches by side+qty, not
    `positions[0]`),
    `record_entry_fill` (1606, records leverage/margin mode on fills),
    `read_bitunix_close_fill` (2278),
    `read_ibkr_close_fill` (2311, attempts=3).
  - Venue branches in the entry/exit flows: `do_entry` (1845),
    `process_limit_watching` (1963), `process_line_limit_watching`
    (2039), `process_in_trade` (2146), `evaluate_exit_bitunix` (2374),
    and the close paths.
  - Transport: `bitunix_signer` (SSH to hobby-vm `/opt/bitunix/bitunix.py`)
    and `ibkr_gateway` (SSH to hobby-vm gateway).
- The entry/exit flows call these venue-specific functions directly, so
  adding a venue (or changing an execution path) means touching every flow.
  ~89 test references patch `monitor.bitunix_*` / `monitor.ibkr_*`
  attributes, which is why the earlier venue-wrapper module split was
  deemed too risky (the mocks would stop working). This build MUST solve
  the mock problem (see "Tests" below); it is the hard part of this build.
- Entry intentions (must be preserved, never conflated):
  - LIMITS (`limit_price`, `line_limit`) are SNIPING an entry at a specific
    price (a fixed level, or the line). The entry must happen at the
    intended price, never at a market price. A limit reaching the market
    path must stop loudly (the `do_entry` SetupError guard for limits,
    added Dec 9, must be preserved).
  - MARKET ENTRIES (`trigger_price` / line close triggers, `do_entry`) are
    to GET IN QUICKLY on a close over a condition.
  - A future PIPELINE of sequential conditions (e.g. a close over a trend,
    then a line limit on the same line) is sequential stages, not two entry
    types at once. Entry types stay distinct. The Broker is the execution
    primitive the future Entry abstraction will call; it must not assume a
    setup has exactly one entry mechanism.
- IBKR is PAUSED (the ignore-ibkr flag has been set since Nov 26, 2026).
  The monitor skips all IBKR flows when paused. The Broker must NOT
  re-enable IBKR. IBKR execution paths are untested live (TP/SL attach,
  bracket, close reconciliation) and stay that way in this build.
- Prior refactors (Dec 9-10, 2026) that this build must NOT undo:
  - Shared entry guards (`run_entry_guards`), placement-failure helper
    (`record_placement_failure`), shared fill detection
    (`detect_limit_fill`, fills match by side+qty, not `positions[0]`),
    line math through `line_value_at_instant` via the shared `Line`.
  - Line-limit bar-only adjustment: the limit price is the line's value at
    the current (forming) bar and moves only on a new bar.
  - Account-state enforcement: `ensure_bitunix_account` is called before
    EVERY new-position placement (trigger, plain limit, line limit). The
    refactor must not drop a call site.
  - Close reconciliation: close price and realized come from the exchange
    fill (Bitunix history positions `closePrice` + `realizedPNL`), never
    the run-time spot close; TP vs SL classified by fill vs levels with
    0.5% tolerance.
  - Test suite is 320 tests across 17 files, all passing. DO NOT delete
    any test. Adjust/retarget tests as needed but keep every test case.

## Design: the Broker abstraction

### Module location and imports

- New file:
  `~/workspace/monitor/lib/broker.py`
  (alongside `lib/instrument.py`).
- The monitor imports it from the same goal tree (it already imports
  `instrument` from `lib/`). The checkers do NOT need the Broker (they
  only evaluate bars; they never place orders). Only the monitor uses it.
- No new dependencies. Standard library only.

### The Broker interface

A single `Broker` base (or a small class hierarchy) exposing the execution
operations the monitor's entry/exit flows currently perform via
venue-specific functions. Method names below are the REQUIRED interface;
implement them exactly (tests will pin them).

```python
class Broker:
    venue: str  # "bitunix" | "ibkr"

    # --- Orders ---
    def place_market(self, ctx, setup) -> order_id:
        """Place a market entry order. Bitunix: place_bitunix_market.
        IBKR: place_ibkr_bracket with a market entry type."""

    def place_limit(self, ctx, setup, price) -> order_id:
        """Place a limit entry order at `price`. `price` is REQUIRED (no
        default to setup['limit_price']; that was the footgun fixed Dec 9).
        Bitunix: place_bitunix_limit. IBKR: the IBKR limit placement
        (bracket with a limit entry type, as today)."""

    def cancel_order(self, ctx, setup, order_id, reason) -> bool:
        """Cancel an open order. Bitunix: cancel_bitunix_order. IBKR:
        cancel_ibkr_order (needs the account id; the Broker resolves it
        internally)."""

    def cancel_tpsl(self, ctx, setup) -> None:
        """Cancel the TP/SL attached to a position. Bitunix:
        cancel_bitunix_tpsl. IBKR: cancel_ibkr_tp."""

    def close_market(self, ctx, setup, position_id, qty) -> order_id:
        """Close a position at market. Bitunix: close_bitunix_market.
        IBKR: close_ibkr_market."""

    # --- Positions ---
    def positions(self, symbol=None) -> list[Position]:
        """Read open positions, as unified Position objects. Bitunix:
        bitunix_positions. IBKR: ibkr_ledger (and/or orders)."""

    def find_position_for_entry(self, setup) -> Position | None:
        """Find the position matching a setup's entry, by side+qty (NOT
        positions[0]). Bitunix: _find_bitunix_position_for_entry. IBKR:
        the IBKR equivalent (ledger/orders matching)."""

    def order_detail(self, order_id):
        """Read an order's status/detail. Bitunix: bitunix_order_detail.
        IBKR: ibkr_order_status."""

    # --- Fills ---
    def read_close_fill(self, ctx, setup, close_order_id):
        """Read a close fill (close price + realized P&L) from the
        exchange. Bitunix: read_bitunix_close_fill (history positions).
        IBKR: read_ibkr_close_fill (attempts=3). Returns
        (close_price, realized) in the same shape the monitor already
        uses."""

    # --- Account state ---
    def ensure_account(self, ctx, setup) -> None:
        """Enforce the account state before a new position. Bitunix:
        ensure_bitunix_account (the 5x Cross default; setup-level wins
        per field; missing/unparseable defaults mean no change). IBKR:
        the IBKR account check (paper account; currently no leverage
        enforcement equivalent, so this is the paper-account readiness
        check as today, not a new enforcement). Must be called before
        EVERY new-position placement (trigger, plain limit, line limit)."""

    def account_id(self, ctx):
        """The account id for this venue. IBKR: ibkr_account_id().
        Bitunix: None (no account id; the signer uses the API key)."""
```

### Position (the unified return type)

```python
class Position:
    """A unified position object, returned by Broker.positions() and
    Broker.find_position_for_entry(). Replaces the venue-specific
    position dicts and the LIVE block's per-venue field reading.
    Fields: symbol, venue, side ('long'/'short'), qty, entry_price
    (avgOpenPrice), current_price (when available), unrealized,
    leverage, margin_mode, position_id.
    Bitunix: built from the positions API row. IBKR: built from the
    ledger/orders row."""
```

### Subclasses

- `BitunixBroker`: signer-based (SSH to hobby-vm), positionId binding,
  HEDGE mode, TP/SL via `tpPrice`/`slPrice` fields on the order, account
  state via `ensure_bitunix_account` (5x Cross default), close fill via
  history positions (`closePrice` + `realizedPNL`).
- `IBKRBroker`: gateway-based (SSH to hobby-vm gateway), isSingleGroup /
  bracket, paper account, TP/SL via bracket, account via
  `ibkr_account_id` / `ibkr_ledger`, close fill via `read_ibkr_close_fill`.
  IBKR is PAUSED: the Broker must respect the paused flag (when paused,
  IBKR flows are skipped upstream by the monitor; the Broker must not
  place IBKR orders when paused, and must not re-enable IBKR).

### Factory

```python
def broker_for(setup, instrument=None) -> Broker:
    """Resolve a setup dict (and optionally its Instrument) to its Broker.
    Bitunix -> BitunixBroker. IBKR -> IBKRBroker. Raises a clear error
    for an unknown venue. The Broker may take the Instrument as a
    constructor argument (for symbol resolution / tick size); do not
    duplicate the Instrument's symbol logic inside the Broker."""
```

### How the monitor uses the Broker (testability)

- The monitor's `RunContext` (ctx) carries the Broker (or a broker
  factory). The entry/exit flows call `ctx.broker` (or a
  `broker_for_setup(ctx, setup)` helper on the context), NOT module-level
  `bitunix_*` / `ibkr_*` functions and NOT `if venue == ...` branches for
  execution.
- Tests inject a fake Broker into the ctx (a `FakeBroker` / recording
  Broker in the test harness). This replaces the ~89 `mock.patch.object
  (monitor, "bitunix_*")` / `(monitor, "ibkr_*")` patches. Migrating those
  mocks is REQUIRED and is the hard part of this build; see "Tests".
- The module-level `bitunix_*` / `ibkr_*` wrapper functions may remain as
  thin adapters (used by the Broker implementations) or be moved into the
  Broker classes. Either is fine, but the monitor's FLOWS must not call
  them directly anymore; they must go through the Broker. Do not leave a
  flow calling a venue wrapper directly (that would defeat the
  abstraction).

## Scope: what to change, what NOT to change

### DO (in scope)

1. Create `lib/broker.py` with the interface above, the `Position` class,
   the two concrete Brokers (`BitunixBroker`, `IBKRBroker`), and
   `broker_for`.
2. Refactor the MONITOR to use the Broker for: order placement
   (`place_market`, `place_limit`), cancellation (`cancel_order`,
   `cancel_tpsl`), closes (`close_market`), position reading
   (`positions`, `find_position_for_entry`, `order_detail`), fill reading
   (`read_close_fill`), and account state (`ensure_account`,
   `account_id`). Replace the venue branches in `do_entry`,
   `process_limit_watching`, `process_line_limit_watching`,
   `process_in_trade`, `evaluate_exit_bitunix`, and the close paths with
   Broker calls. The monitor's report output and the setups' behavior must
   be IDENTICAL for the same inputs.
3. Wire the Broker through the `RunContext` (ctx) so tests can inject a
   fake Broker. Add a `FakeBroker` / recording Broker to the test harness
   (`tests/_harness.py`) for tests to use.
4. Migrate the ~89 test references that patch `monitor.bitunix_*` /
   `monitor.ibkr_*` to inject a fake Broker (or patch the Broker's
   methods) instead. NO test may be deleted; retarget them. If a test
   cannot be migrated cleanly, report it explicitly as not done (do not
   delete it and do not leave it patching a function the flows no longer
   call).
5. Update `skill.md` ONLY where a documented
   rule changes (e.g. if an execution rule is now expressed through the
   Broker). Add a short section documenting the Broker abstraction (what
   it owns, the two concrete Brokers, that it works alongside the
   Instrument, and that the future Entry abstraction will call it). Do not
   rewrite the skill doc.
6. Add tests:
   - Broker unit tests: place market/limit, cancel, cancel TP/SL, close,
     positions, find_position_for_entry (side+qty matching, not
     positions[0]), order_detail, read_close_fill (Bitunix history and
     IBKR), ensure_account (Bitunix 5x Cross default enforced, setup-level
     wins, IBKR paper check), account_id. All with mocked transport (no
     live network, no SSH).
   - Flow parity tests: the monitor's entry/exit flows produce IDENTICAL
     results through the Broker (same SKIP/ERROR/status, same fills, same
     LIVE/CLOSE blocks) as before. Use the existing flow test scenarios;
     add a test that the plain-limit retry, the line-limit retry, and
     do_entry all call `ensure_account` before placing (the account-state
     call sites must not be dropped).
   - A test that a limit reaching the market path stops loudly (the
     `do_entry` SetupError guard for limits is preserved through the
     Broker).
   - A test that the Broker respects the IBKR paused flag (no IBKR order
     is placed when paused).

### DO NOT (out of scope)

- Do NOT change the INSTRUMENT abstraction (it owns the market-data side;
  the Broker works alongside it). Do not move bar/grid/day-close logic
  into the Broker.
- Do NOT build the ENTRY abstraction (the entry-type strategies). That is
  the NEXT build after Broker. The Broker is the execution primitive Entry
  will call; do not design Entry here.
- Do NOT change the setup schema (no new fields, no removed fields).
- Do NOT change any entry/exit behavior: limits still snipe at the
  intended price, market entries still get in quickly on a close, the
  line-limit still adjusts only on a new bar, the plain-limit retry still
  runs the entry guards, fills still match by side+qty and record
  leverage/margin mode, close reconciliation still uses the exchange fill
  (never the run-time spot close) with 0.5% TP/SL tolerance.
- Do NOT change the monitor report format (the periodic message format
  never changes without the user's word).
- Do NOT re-enable IBKR (the ignore-ibkr flag stays set; IBKR flows stay
  skipped when paused).
- Do NOT touch the journal/outbox/TPT code, the Discord/Telegram
  publishers, or the sync jobs.
- Do NOT delete any test. Adjust/retarget tests as needed but keep every
  test case (baseline 320 tests across 17 files).
- Do NOT commit anything. Do NOT push to TPT. Leave the working tree
  uncommitted for review.

## Constraints

- Code-only build. Do NOT create any setup file, do NOT place any real
  order, do NOT touch live trading state (no setup JSON, no hidden_files
  runtime state, no outbox DB).
- All exchange calls in tests must be mocked/faked. No live network calls,
  no SSH, in tests. Use the fake Broker in the harness.
- Standard library only. No new dependencies.
- The full trading-core test suite must pass:
  `python3 tests/test_*.py` from
  `~/workspace/monitor/`
  (baseline 320 tests, 17 files, all OK). Report the final count.
- The monitor runs from the live workspace working tree every 30 minutes.
  The refactor must be behavior-preserving. The dry-run mode must keep
  working exactly as today (dry-run place/cancel return early without
  calling the exchange); add or keep a test proving dry-run placement
  still returns early.
- If any part of the scope proves unsafe (e.g. a flow branch that cannot
  be replaced without changing behavior, or a test that cannot be migrated
  to the fake Broker), do NOT force it: leave that part as-is and report
  it explicitly as not done, with the reason.

## Deliverable

Report back:
- The Broker module (file path, classes, factory, Position) and how the
  monitor wires it through the RunContext.
- What was refactored in the monitor (which flows/branches were replaced
  with Broker calls, which venue wrappers remain as thin adapters and
  where they live).
- The test migration (how many `monitor.bitunix_*` / `monitor.ibkr_*`
  patches were migrated to the fake Broker, which tests were retargeted,
  and any test that could not be migrated and why).
- Test results (final count, all pre-existing tests still passing, none
  deleted, new Broker/parity tests listed).
- Any behavior change (there should be none; report any explicitly).
- Anything not done (with the reason), especially any flow branch left
  venue-based or any test left patching a venue wrapper.
