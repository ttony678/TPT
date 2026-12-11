# Design: splitting the monitor god object into components and workflows

Date: Dec 10, 2026. Status: design only, nothing built. Written by Mumu at the user's
request ("design the different workflows... we need to divide it into components/actions").

## 1. The problem, concretely

`bin/monitor.py` is 2,761 lines. Four abstractions already live in `lib/` and are
done (Instrument 791 lines, Broker 757, Entry 282, Venue 221). What is still
inside the monitor, by responsibility cluster:

| Cluster | Approx. lines | What it does |
|---|---|---|
| Run orchestration | ~350 | `RunContext`, `run()`, `main()`, `discover_setups`, `process_setup` |
| Setup store + schema helpers | ~250 | `load/save/move_setup`, images, `entry_type`, `validate_single_entry_type`, `direction_of`, `stop_of`, `parse_max_wait`, `max_wait_expired`, sides, `ticker_for` |
| Checker invocation | ~100 | `run_checker`, `run_checker_cached`, `newest_closed_bar`, `interval_seconds_for` |
| Health | ~200 | `VenueStatus`, `check_connectivity`, `classify_down_error`, `read_bitunix_defaults`, `read_previous_venue_status` |
| Entry orchestration (guards + fill) | ~450 | `run_entry_guards`, `record_placement_failure`, `record_entry_fill`, `detect_limit_fill`, `placement_guard_passes`, `check_idempotency`, `pairing_check`, `split_entry_result`, plus the `do_entry` / `process_limit_watching` / `process_line_limit_watching` adapters |
| In-trade + exits + close | ~450 | `process_in_trade`, `evaluate_exit_ibkr`, `evaluate_exit_bitunix`, `close_setup`, `classify_bitunix_close`, `set_exit_watermark`, `advance_watermark` |
| Reporting | ~600 | `render_block`, `render_report`, `heartbeat_line`, `run_bar_line`, `format_bar_window`, bar resolution (`_resolve_bar_btc/mes`, `_venue_for_path`), text helpers (`trigger_text`, `exit_text`, `skip_trigger_text`), `collect_error`, `collect_skip`, `thesis_exit_too_tight` |
| Label wrappers | ~40 | `instrument_class_for`, `checker_for`, `venue_label`, `realized_unit`, `supported_timeframes` (thin wrappers over the instrument; they do not belong in the monitor) |

That is the god object: one file owns the run loop, the setup record, the
checker call, venue health, placement, fills, exits, closes, and the report.
A bug in any one of those touches the file everything else runs through, and
the creation flow (Trade Assistant) cannot reuse any of it, which is why the
XRP line limit waited for the next monitor run instead of placing at creation.

Design principle for the split: **the monitor decides, components execute.**
The monitor keeps only the run loop and the per-setup dispatch. Every
side-effecting workflow (place an order, detect a fill, close a position,
render a report, move a file) lives in exactly one component with one
interface, and the creation flow can call the same components the monitor
calls. No component reaches into another's state; they communicate through
the setup dict and explicit return values, the way the checker already does
through its JSON output.

## 2. The component map

| Component | File | Owns | Interface (sketch) | Called by |
|---|---|---|---|---|
| Orchestrator | `bin/monitor.py` (slimmed) | Run loop, per-setup dispatch, collecting report entries, writing the handoff | `run(now, dry_run, ...)`, `process_setup(ctx, setup, path)` as a dispatcher | cron |
| Store + Setup | `lib/setup.py` | The setup file: schema helpers, load/save/move, images, watermarks, runtime fields | `load_setup`, `save_setup`, `move_to_completed`, `entry_type`, `validate_single_entry_type`, `direction_of`, `stop_of`, `max_wait_expired`, `set_exit_watermark` | Orchestrator, Placement, Position, Creation |
| Checker runner | `lib/checker.py` | Invoking the checker subprocess, caching per run, mock injection | `run_checker(venue, path, checker_mock=None)`, `run_checker_cached(ctx, venue, sid)` | Orchestrator |
| Health | `lib/health.py` | Venue status, connectivity check at run start, defaults | `check_connectivity(now, setup_files, ...)`, `VenueStatus` | Orchestrator |
| Placement | `lib/placement.py` + `bin/place.py` | The placement path: guards, account state, placing one order, recording it, placement-failure handling, fill detection | `place(ctx, setup, checker_out, price)` -> result; `detect_fill(ctx, setup, oid, checker_out, label)`; `record_fill(...)` | Orchestrator (via Entry), Creation (`bin/place.py`) |
| Entry | `lib/entry.py` (exists, retargeted) | The entry strategy: which price, when to place/move, what the trigger is | `entry_for(setup).watch(ctx, setup, checker_out)` | Orchestrator |
| Position | `lib/position.py` | The in-trade lifecycle: evaluating exits (via Exit), closing, close reconciliation, expiry cancel | `manage(ctx, setup, checker_out)`, `close(ctx, setup, ...)` | Orchestrator |
| Exit | `lib/exit.py` | The exit conditions: TP, SL, line exit, price exit evaluation | `evaluate_exit(ctx, setup, checker_out, position)` -> hit / no-hit + which leg | Position |
| Reporter | `lib/report.py` | All report rendering: blocks, state lines, Bar line, heartbeat | `render_report(ctx)`, `render_block(entry, kind)`, `heartbeat_line(ctx)` | Orchestrator |
| Instrument / Broker / Venue | `lib/` (exist) | Unchanged | Unchanged | Placement, Position, Checker runner |

Notes on the boundaries:

- **Entry vs Placement.** Entry keeps the strategy: which price to place at
  (fixed `limit_price`, the checker's `line_limit_price`, a market order on a
  trigger), when to place or move, and what counts as a fill. Placement owns
  the guarded single-order execution: the entry guards (idempotency, pairing,
  placement guard, position cap, account state), the Broker call, recording
  the order id and price, and the failure path (retry counting,
  `trigger_failed`). Entry calls Placement; Entry never touches the Broker
  directly again. The monitor's `do_entry` / `process_limit_watching` /
  `process_line_limit_watching` adapters disappear entirely.
- **Placement vs Position.** Placement opens positions; Position closes them.
  Fill detection belongs to Placement because it completes the order lifecycle
  (place -> watch -> fill). Close reconciliation (fill price, realized P&L,
  TP vs SL classification) belongs to Position because it completes the trade
  lifecycle. The two meet at the setup dict: Placement writes `order_id` /
  `entry_price` / `position_id` / `in_trade`; Position reads them.
- **Reporter is a pure extraction.** The report format is frozen by the user's
  rule, so Reporter takes the run's collected entries and returns the exact
  same string the monitor renders today. No wording change, no new lines.
  Golden tests pin the output before the move.
- **The label wrappers** (`venue_label`, `realized_unit`,
  `supported_timeframes`, `checker_for`, `instrument_class_for`) move to the
  instrument module or to Reporter, wherever they are used. They are one-line
  delegations today and do not belong in the orchestrator.

## 3. The workflows

Each workflow is one job, with the components it touches in order. W3 is new;
the rest are the monitor's current jobs, re-homed.

### W1. Evaluate a setup (per setup, per run)
Orchestrator -> Checker runner -> `check_setup.py` subprocess -> JSON out.
Unchanged in behavior. The runner owns the subprocess call, the per-run cache,
and mock injection. The orchestrator only reads the JSON.

### W2. Place a market entry (trigger fires)
Orchestrator -> Entry (`TriggerEntry`: the trigger fired, place a market
order) -> Placement (`place`: guards, account state, `Broker.place_market`,
record order id) -> Store (persist). Runs inside the same monitor run that
detected the trigger, so the order goes in the moment the trigger is seen.
**This answers the immediacy question:** pulling placement out of the monitor
does not slow market entries down. The monitor still detects the trigger on
its poll and calls Placement right then, in the same run. Placement is where
the code lives, not when it runs. The 30-minute poll latency is unchanged and
is a property of the cron, not of the placement code.

### W3. Place a limit at creation (NEW, fixes the XRP gap)
Creation (Trade Assistant) -> Checker runner (for a line limit only: run the
checker once to get `line_limit_price`; a plain limit's price is already in
the setup) -> Placement via `bin/place.py` (`place`: same guards, account
state, `Broker.place_limit`, record order id and price) -> Store. The order
goes in at creation, not on the next monitor run. This is the path the skill
doc already promises ("placed at creation") but no code implements today.
`bin/place.py` mirrors the checker pattern: a thin CLI over the lib module,
so the creation flow invokes it the same way the monitor invokes the checker
(as a subprocess). It honors `--dry-run` and takes the same `--mock-venue`
style flags the monitor takes for tests.

### W4. Place / move a line limit (bar roll)
Monitor run -> Checker runner (`line_limit_price` at the new bar) ->
Entry (`LineLimitEntry`: compare to the stored price; if it differs, move) ->
Placement (cancel the old order, place the new one at the new price, record)
-> Store. If the re-place fails after a successful cancel, Placement clears
the order id and stored price so the next run retries from scratch (current
behavior, preserved).

### W5. Detect a fill
Monitor run -> Placement (`detect_fill`: order status via Broker, position
match by side + qty) -> if filled, `record_fill` (entry price from the
position, `position_id`, actual leverage/margin mode, seed the exit
watermark) -> Store -> status becomes `in_trade`. Covers plain limits,
line limits, and market entries. An unreadable fill keeps the guard price
with `entry_price_unverified` instead of raising (current behavior).

### W6. Manage an in-trade position / exit
Monitor run -> Checker runner (exit evaluation) -> Position (evaluate TP, SL,
line exit, price exit; if one hit, close via Broker) -> Position reconciles
the close (fill price and realized from exchange history, TP vs SL by fill
vs levels with the 0.5% tolerance) -> Store (status, close, realized) ->
Store archives the setup to `completed/` with its images. The exit
*conditions* (TP, SL, line, price) live in `lib/exit.py` (split out in this
round, the user's decision Dec 10, 2026); Position calls Exit to evaluate and
acts on the result.

### W7. Expire (max wait)
Monitor run -> Orchestrator checks `max_wait_expired` (Store) -> if expired,
Position cancels any open order (via Broker) -> Store archives the setup as
`expired`. Same lifecycle as today, just owned by Position/Store instead of
inline in the monitor.

### W8. Report
Orchestrator collects entries throughout the run (waiting, live, skip, error)
-> Reporter renders the report, the Bar line, and the heartbeat line ->
Orchestrator writes `last-run.json`. Reporter is pure: same input, same
string. The silence rule and the 20:01 heartbeat are unchanged.

### W9. Health check (run start)
Run start -> Health (`check_connectivity`: Bitunix reachable, IBKR paused /
expired / offline) -> Orchestrator decides whether to proceed, skip IBKR
setups, or report the venue down. Unchanged behavior; IBKR stays paused
through the ignore flag.

### W10. Archive
Terminal status (closed, expired, `trigger_failed`, `closed_past_target`) ->
Store moves the setup JSON and its images to `completed/`. Called from W6
and W7. The monitor never deletes a setup file.

## 4. The Placement path in detail

This is the piece the user named. It is the only genuinely new component; the
rest are extractions.

```
place(ctx, setup, checker_out, price) -> PlacementResult
  1. run_entry_guards(ctx, setup, checker_out)   # idempotency, pairing,
     # placement guard, position cap, account state (ensure_account).
     # Any guard failure returns a refused/skip/close result, it never places.
  2. broker = ctx.broker_for(setup)
  3. order = broker.place_market(...) or broker.place_limit(price, ...)
     # market for trigger entries, limit for plain/line-limit entries.
  4. record order_id, price, and (for line limits) line_limit_price on the
     setup; reset entry_attempts on success.
  5. on failure: record_placement_failure (retry counting; 3 failures ->
     trigger_failed), return the failure result.
```

Callers and their price source:

| Caller | Entry type | Price source |
|---|---|---|
| Orchestrator via `TriggerEntry` | market (line / price trigger) | no price; market order |
| Creation via `bin/place.py` | plain limit | `setup["limit_price"]` |
| Creation via `bin/place.py` | line limit | checker `line_limit_price` (one checker run at creation) |
| Orchestrator via `LineLimitEntry` | line limit, first placement | checker `line_limit_price` |
| Orchestrator via `LineLimitEntry` | line limit, bar-roll move | checker `line_limit_price`; Placement cancels then re-places |

Invariants, all preserved from today:
- Guards run before every placement, including the line-limit move and the
  creation path. No path places an order without them.
- Account state (`ensure_account`) runs before every new-position placement,
  so the user's 5x Cross default is honored whenever the setup declares nothing.
  This also closes the Dec 9 open item: creation-time placement enforces the
  default exactly like the monitor retry path does, because it is the same code.
- Dry-run places nothing and records what it would have done.
- A limit reaching the market-entry path raises loudly instead of placing a
  market order for a snipe (the Dec 9 item-8 guard, preserved).
- Tests inject a fake Broker through the run context; Placement takes the
  Broker from `ctx`, never from a module global. `bin/place.py` takes the same
  mock flags as the monitor for its own tests.

## 5. What the monitor becomes

`bin/monitor.py` keeps: `RunContext`, `run()`, `main()`, `discover_setups`,
and `process_setup` as a dispatcher:

```
process_setup(ctx, setup, path):
    checker_out = CheckerRunner.run_cached(ctx, venue, sid)
    if setup is watching and entry pending: Entry.watch(...)   # -> Placement
    elif setup is in_trade: Position.manage(...)                # -> close
    elif max wait expired: Position.expire(...)                 # -> archive
    collect the report entry for this setup
```

Everything else moves out. Target size is a few hundred lines, most of it the
run loop and the dispatcher. The monitor no longer knows how to place an
order, detect a fill, evaluate an exit, reconcile a close, or render a line
of the report. It knows *when* to ask for each of those.

## 6. Migration order

Each step is independently reviewable, keeps the suite green, deletes no
tests, and changes no behavior. Suggested order, smallest blast radius first:

1. **Store + Setup** (`lib/setup.py`): pure extraction of the setup helpers
   and persistence. Tests retarget to import from `setup`, not `monitor`.
2. **Reporter** (`lib/report.py`): pure extraction, pinned by golden tests on
   the current report output before the move.
3. **Health** (`lib/health.py`): pure extraction.
4. **Placement** (`lib/placement.py` + `bin/place.py`): the new component.
   Entry retargets to call it; the monitor's `do_entry` /
   `process_limit_watching` / `process_line_limit_watching` adapters are
   deleted. Creation path wired: Trade Assistant uses `bin/place.py` at
   setup creation. This is the only step with a user-visible behavior change,
   and it is the intended one: limit orders go in at creation.
5. **Exit** (`lib/exit.py`): the exit conditions (TP, SL, line exit, price
   exit) extracted into their own component. Position calls it.
6. **Position** (`lib/position.py`): in-trade, exits (via Exit), close,
   reconcile, expiry.
7. **Checker runner** (`lib/checker.py`): thin extraction.
8. **Monitor slimming**: delete the dead code, leaving the orchestrator.
   Verify the suite, the report goldens, and a dry-run end to end.

Each step goes through the usual flow: build in the workspace, suite green,
PR to TPT, squash merge. Per the user's decision Dec 10, 2026, all steps go into
**one PR total**, not one PR per step.

## 7. Constraints (standing)

- No behavior change except W3 (placement at creation), which is the intended
  fix. Every other workflow must produce the same orders, the same fills, and
  the same report as today.
- No tests deleted. Retarget, never remove. The suite is 376 tests across 19
  files as of Dec 10 evening; it must stay green at every step.
- The monitor report format is frozen. Any future change to it comes as at
  least three options with the user's word; this design changes none of it.
- Setup files are the source of truth and are never deleted. The monitor
  never touches live trading state except through Broker/Placement, and the
  build touches no live state at all.
- IBKR stays paused through the ignore flag. Nothing in this split re-enables
  it or changes its handling.
- No development work Monday-Friday 08:00-18:00 PST.
- Nothing committed to the workspace repo or pushed to TPT from this design
  step; the build goes through branches and squash PRs when the user approves it.

## 8. Decisions (recorded Dec 10, 2026, 20:45 PT, the user's word)

1. **Build order.** Approved as written in §6 (with Exit inserted as its own
   step between Placement and Position).
2. **Placement as module + CLI.** Module + CLI (`lib/placement.py` plus a
   thin `bin/place.py`), mirroring the checker pattern.
3. **Creation places directly.** Trade Assistant calls `bin/place.py` at
   creation. It does not ask the monitor.
4. **Position vs Exit.** Split Exit out in this round.
5. **Batching.** One PR total for the whole split.
