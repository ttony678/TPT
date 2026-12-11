# Build prompt: Instrument abstraction for the trading core

## Goal

Introduce an `Instrument` abstraction that encapsulates everything the system
needs to know about a tradable market (venue, bar grid, day close, session,
bar fetching, symbol resolution, tick size, supported timeframes, units), so
the checker and monitor ask the instrument for these properties instead of
branching on the venue string. This cleans the code and makes IBKR (and any
future instrument) easier to implement later: adding an instrument means
defining its properties in one place, not adding branches everywhere.

## Current state (verified Dec 10, 2026)

- No instrument abstraction exists. Venue differences are handled by:
  - Separate checker files: `bitunix/bin/check_setup.py` (1,258 lines,
    UTC grid) and `ibkr/bin/check_setup.py` (1,703 lines, ET session
    grid).
  - ~35 `venue ==` / `venue !=` / `venue in` branches in
    `monitor/monitor.py`
    (3,598 lines), including checker selection, IBKR-paused handling,
    entry/exit flow branches, and report rendering (venue label, USDT vs
    paper units).
  - Rules in `skill.md` (e.g. above-1h close
    triggers are Bitunix-only because IBKR 4h+ bar alignment is unsolved).
- Instrument properties today (the facts the abstraction must capture):
  - **Crypto (Bitunix)**: venue `bitunix`; 24/7 on a fixed UTC grid
    (30m/1h/4h/1d epoch-aligned, 1d closes 00:00 UTC, 1w closes Monday
    00:00 UTC); 1d closes are predictable UTC midnight; bar source spot or
    perp (different hosts, interval formats, success codes); symbol resolves
    directly (`BITUNIX:{symbol}` via `chart_feed_for_symbol`); units USDT.
  - **CME futures (IBKR, e.g. MES)**: venue `ibkr`; ET session grid anchored
    to the 6pm ET session start (4h bars at 6pm, 10pm, 2am, 6am, 10am, 2pm
    ET; native bar=4h does NOT align, so 4h is aggregated from 1h bars);
    1d bars are session-aligned and the close is the SETTLEMENT (MES 4:00 PM
    ET, crude 2:30 PM ET), not the 5:00 PM ET session close; 1d close is
    5pm ET, 1w close is Friday 5pm ET; 1w is NOT built (weekly bars are
    calendar-aligned, not session-aligned); symbol resolves via
    `resolve_front_month` to (conid, multiplier) for CME FUT; units paper.
  - **Stocks (IBKR)**: mentioned in the skill doc but the checker is
    CME-only for conid resolution (MCL/SIC not usable). Stocks are NOT in
    scope for this build; the factory must raise a clear error for a
    non-CME IBKR symbol rather than silently mis-resolving it.
- The monitor runs each checker as a SUBPROCESS (it does not import the
  checker as a module). The checker and monitor communicate via the setup
  JSON and the checker JSON output. Any shared module must be importable by
  a checker running as a standalone subprocess AND by the monitor.
- The setup schema already carries `venue`, `symbol`, and optional
  `bar_source`. The abstraction resolves a setup dict to an Instrument; it
  does not change the setup schema.
- Entry intentions (must be preserved, never conflated):
  - LIMITS (`limit_price`, `line_limit`) are SNIPING an entry at a specific
    price (a fixed level, or the line). The entry must happen at the
    intended price, never at a market price.
  - MARKET ENTRIES (`trigger_price` / line close triggers, `do_entry`) are
    to GET IN QUICKLY on a close over a condition.
  - A future PIPELINE of sequential conditions (e.g. a close over a trend,
    then a line limit on the same line) is sequential stages, not two entry
    types at once. The abstraction must not make that impossible: entry
    types stay distinct, and the single-entry validation stays a property
    of the current single-stage schema.
- Prior refactors (Dec 9, 2026) that this build must NOT undo:
  - Shared entry guards (`run_entry_guards`), placement-failure helper
    (`record_placement_failure`), shared fill detection
    (`detect_limit_fill`, fills match by side+qty, not `positions[0]`),
    line math through `line_value_at_instant` via the `Line` class.
  - Line-limit bar-only adjustment: the limit price is the line's value at
    the current (forming) bar and moves only on a new bar.
  - Test suite is 266 tests across 15 files, all passing. DO NOT delete any
    test. Adjust/retarget tests as needed but keep every test case.

## Design: the Instrument abstraction

### Module location and imports

- New file:
  `~/workspace/monitor/lib/instrument.py`
  (create the `lib/` directory under the trading goal).
- It must be importable by BOTH checkers (running as standalone
  subprocesses) AND by the monitor. Derive the path from the importing
  file's own location (`__file__`), NOT a hard-coded absolute path, so it
  works in the live workspace and in a friend's clone (TPT clean layout).
  Each checker inserts the lib directory into `sys.path` at the top of the
  file before importing `instrument`. The monitor imports it from the same
  goal tree.
- No new dependencies. Standard library only (the checkers and monitor are
  stdlib-only today; keep it that way).

### The Instrument interface

A single `Instrument` base (or a small class hierarchy) exposing the
properties the checker and monitor currently re-derive from the venue
string. Method names below are the REQUIRED interface; implement them
exactly (tests will pin them).

```python
class Instrument:
    venue: str            # "bitunix" | "ibkr"
    symbol: str           # e.g. "BTCUSDT", "MES"
    bar_source: str | None  # "spot" | "perp" (Bitunix only); None for IBKR

    # --- Bar grid ---
    def current_bar_open(self, instant, timeframe) -> datetime:
        """Open of the bar containing `instant`, on this instrument's grid.
        Crypto: UTC grid (epoch-aligned; 1d at midnight UTC; 1w Monday
        00:00 UTC). CME: ET session grid (anchored to 6pm ET session
        start). Must be stable while a bar is forming and step only when a
        new bar opens (this is what the line-limit bar-only adjustment
        depends on)."""

    def bar_close(self, open_dt, timeframe) -> datetime:
        """Close of the bar starting at `open_dt`."""

    def day_close(self, date) -> datetime:
        """When the 1d bar closes for this instrument on `date`.
        Crypto: UTC midnight. CME futures: the settlement time for the
        symbol (MES 4:00 PM ET, crude 2:30 PM ET)."""

    # --- Session ---
    def is_in_session(self, instant) -> bool:
        """Crypto: always True (24/7). IBKR: whether `instant` is within
        the session (outsideRth considered)."""

    # --- Bars ---
    def fetch_bars(self, timeframe, limit=10, end_time_s=None):
        """Fetch bars for this instrument. Bitunix: spot or perp API
        (per `bar_source`). IBKR: gateway marketdata history by conid.
        Returns bars in the same shape the checkers already produce."""

    def last_price(self) -> float:
        """Last price. Bitunix: spot/perp last price (per `bar_source`).
        IBKR: gateway last."""

    def resolve_symbol(self):
        """Bitunix: the symbol itself (and the chart feed
        `BITUNIX:{symbol}`). IBKR: (conid, multiplier) via the existing
        `resolve_front_month` logic."""

    # --- Properties ---
    def tick_size(self) -> float:
        """Price rounding for this instrument."""

    def supported_timeframes(self) -> set:
        """Timeframes this instrument supports for close triggers.
        Crypto: {30m, 1h, 4h, 1d, 1w}. CME: {30m, 1h} for close triggers
        (4h+ close triggers are NOT supported; the setup workflow must
        refuse them, as today). 1w is not built for CME."""

    def realized_unit(self) -> str:
        """'USDT' (Bitunix) or 'paper' (IBKR)."""

    def venue_label(self) -> str:
        """'Bitunix' or 'IBKR' (for the report)."""

    def grid_label(self) -> str:
        """'crypto / UTC' or 'CME / ET session' (for bar_identity)."""

    def checker_path(self) -> str:
        """Filesystem path of this instrument's checker script."""

    # --- Line math (shared) ---
    # The existing `Line` class / `line_value_at_instant` (Bitunix
    # checker) is the single line-math path. Do NOT duplicate it. The
    # IBKR checker's `line_value_at` (which takes line_bars) must be
    # routed through the same ray math, with the instrument supplying the
    # bar-counting (its grid) and the line supplying the anchors/slope.
    # If routing the IBKR line math through the shared path is not
    # safely doable in this build, leave the IBKR line math as-is and
    # report it explicitly as not done (do not force it).
```

### Subclasses / variants

- `CryptoInstrument` (Bitunix): UTC grid, 24/7, day close UTC midnight,
  bar_source spot/perp, symbol direct, units USDT.
- `CMEInstrument` (IBKR futures, e.g. MES): ET session grid, day close =
  settlement (per-symbol settlement time), 1w not built, conid resolution
  via `resolve_front_month`, units paper.
- `StockInstrument`: NOT in scope. Do not build it. The factory must raise
  a clear error for an IBKR symbol that is not a CME future rather than
  silently mis-resolving it.

### Factory

```python
def instrument_for(setup) -> Instrument:
    """Resolve a setup dict to its Instrument.
    Based on setup['venue'], setup['symbol'], setup.get('bar_source').
    Raises a clear error (ValueError/SetupError, matching the caller's
    convention) for an unknown venue, an unsupported bar_source, or an
    IBKR symbol that is not a CME future."""
```

## Scope: what to change, what NOT to change

### DO (in scope)

1. Create `lib/instrument.py` with the interface above, the two concrete
   instruments (`CryptoInstrument`, `CMEInstrument`), and `instrument_for`.
2. Refactor the BITUNIX checker to use the instrument for: the bar grid
   (`current_bar_open`, `bar_close`), the day close, `bar_identity`'s grid
   label, the report-bar hierarchy/close times, `chart_feed_for_symbol`,
   `bar_source_for`, `fetch_bars`, and `last_price_for_source`. The
   checker's JSON output must be IDENTICAL (same fields, same values) for
   the same inputs. Existing Bitunix checker tests must still pass.
3. Refactor the IBKR checker to use the instrument for: the ET session
   grid (4h aggregation from 1h bars, session-anchored), the settlement
   day close, `resolve_front_month`, and the bar fetches. The checker's
   JSON output must be IDENTICAL for the same inputs. Existing IBKR
   checker tests must still pass. (The IBKR checker is currently PAUSED
   via the ignore-ibkr flag and has no live setups; do not change its
   behavior, only route its grid/day-close/symbol logic through the
   instrument.)
4. Refactor the MONITOR to use the instrument for: checker selection
   (replace the `IBKR_CHECKER if venue == "ibkr" else BITUNIX_CHECKER`
   branch with the instrument's `checker_path()`), setup validation
   (venue + supported timeframes via the instrument; keep the existing
   error wording where a test pins it), and report rendering (venue label
   and realized/unrealized units via the instrument). The monitor's report
   output must be IDENTICAL for the same inputs.
5. Update `skill.md` ONLY where a documented
   rule changes (e.g. if a venue-branch rule is now expressed through the
   instrument). Add a short section documenting the Instrument abstraction
   (what it owns, the two concrete instruments, and that a future pipeline
   of sequential conditions and a future Broker/execution abstraction build
   on it). Do not rewrite the skill doc.
6. Add tests:
   - Instrument unit tests: grid (crypto UTC vs CME session), day close
     (UTC midnight vs settlement), session (24/7 vs session hours),
     `instrument_for` factory (crypto spot, crypto perp, CME MES, unknown
     venue error, non-CME IBKR symbol error, unsupported bar_source
     error), supported timeframes (crypto includes 4h/1d/1w; CME excludes
     4h+ for close triggers and 1w).
   - Checker parity tests: the Bitunix and IBKR checkers produce IDENTICAL
     JSON output before and after the refactor for the same setup/bars
     (use the existing test fixtures; add a test that pins the bar grid
     and day close for each instrument).
   - Monitor tests: checker selection via the instrument, venue label and
     units via the instrument, and the supported-timeframe validation.

### DO NOT (out of scope)

- Do NOT change the ORDER-EXECUTION venue wrappers (`bitunix_*` /
  `ibkr_*` in monitor.py: signer, gateway, positions, order detail,
  history positions, TP/SL attach, account state). Those are the
  execution (Broker) side. A Broker/execution abstraction is a FUTURE
  step, not this build. The monitor's entry/exit flow branches
  (`do_entry`, `process_limit_watching`, `process_line_limit_watching`,
  close paths) stay as-is except where they call the instrument for
  checker selection, validation, or report labels.
- Do NOT change the setup schema (no new fields, no removed fields).
- Do NOT change any entry/exit behavior: limits still snipe at the
  intended price, market entries still get in quickly on a close, the
  line-limit still adjusts only on a new bar, the plain-limit retry still
  runs the entry guards, fills still match by side+qty.
- Do NOT change the monitor report format (the periodic message format
  never changes without the user's word).
- Do NOT touch the journal/outbox/TPT code, the Discord/Telegram
  publishers, or the sync jobs.
- Do NOT change the IBKR paused state (the ignore-ibkr flag stays set;
  IBKR is not being re-enabled by this build).
- Do NOT delete any test. Adjust/retarget tests as needed but keep every
  test case (baseline 266 tests across 15 files).
- Do NOT commit anything. Do NOT push to TPT. Leave the working tree
  uncommitted for review.

## Constraints

- Code-only build. Do NOT create any setup file, do NOT place any real
  order, do NOT touch live trading state (no setup JSON, no hidden_files
  runtime state, no outbox DB).
- All exchange calls in tests must be mocked/faked. No live network calls
  in tests.
- Standard library only. No new dependencies.
- The full trading-core test suite must pass:
  `python3 tests/test_*.py` from
  `~/workspace/monitor/`
  (baseline 266 tests, 15 files, all OK). Report the final count.
- The checkers run as subprocesses; verify the instrument import works
  when a checker is invoked as a standalone script (not just when imported
  by a test). Add a test that runs each checker as a subprocess (the way
  the monitor does) and asserts it produces valid JSON output.
- The line-limit bar-only adjustment must keep working: the instrument's
  `current_bar_open` must be stable within a bar and step only on a new
  bar (the existing line-limit stability/step tests must still pass).
- If any part of the scope proves unsafe (e.g. routing the IBKR line math
  through the shared ray path, or a monitor branch that cannot be replaced
  without changing behavior), do NOT force it: leave that part as-is and
  report it explicitly as not done, with the reason.

## Deliverable

Report back:
- The instrument module (file path, classes, factory) and how the import
  works for a checker run as a subprocess and for the monitor.
- What was refactored per checker and in the monitor (which branches were
  replaced, which were left as-is and why).
- Test results (final count, all pre-existing tests still passing, none
  deleted, new instrument/parity tests listed).
- Any behavior change (there should be none; report any explicitly).
- Anything not done (with the reason), especially the IBKR line-math
  routing if it was left as-is, and any execution-side branch that stays
  venue-based pending the future Broker abstraction.
