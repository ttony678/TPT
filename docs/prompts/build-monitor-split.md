# Build prompt: split the monitor god object into components and workflows

Read the design doc first, it is the spec:
`~/workspace/docs/prompts/design-monitor-split-workflows.md`

The user approved the design Dec 10, 2026 20:45 PT with these decisions (recorded
in §8 of the doc):
1. Migration order as written in §6, with Exit as its own step between
   Placement and Position.
2. Placement is module + CLI (`lib/placement.py` plus thin `bin/place.py`).
3. Creation places directly via `bin/place.py`; it does not ask the monitor.
4. Exit is split out in this round (`lib/exit.py`).
5. One PR total for the whole split (the PR itself is NOT part of this build;
   do not commit, push, or open a PR).

## What to build

Follow the migration order in §6 of the design doc:

1. **Store + Setup** (`lib/setup.py`): setup schema helpers and persistence
   (`load_setup`, `save_setup`, `move_to_completed`, images, watermarks,
   `entry_type`, `validate_single_entry_type`, `direction_of`, `stop_of`,
   `parse_max_wait`, `max_wait_expired`, sides, `ticker_for`).
2. **Reporter** (`lib/report.py`): all report rendering (`render_block`,
   `render_report`, `heartbeat_line`, `run_bar_line`, `format_bar_window`,
   bar resolution, text helpers, `collect_error`, `collect_skip`). Pure
   extraction. Pin the current report output with golden tests BEFORE moving
   it, so the move is provably byte-identical.
3. **Health** (`lib/health.py`): `VenueStatus`, `check_connectivity`,
   `classify_down_error`, `read_bitunix_defaults`,
   `read_previous_venue_status`.
4. **Placement** (`lib/placement.py` + `bin/place.py`): the new component.
   Owns the guarded single-order execution: entry guards (idempotency,
   pairing, placement guard, position cap, account state via
   `ensure_account`), the Broker call (`place_market` / `place_limit`),
   recording the order id and price, placement-failure handling (retry
   counting, `trigger_failed`), and fill detection (`detect_fill`,
   `record_fill`). Interface sketch is in §4 of the design doc. Entry
   retargets to call it; delete the monitor's `do_entry` /
   `process_limit_watching` / `process_line_limit_watching` adapters.
   `bin/place.py` is a thin CLI over the module (mirroring the checker
   pattern) so creation can invoke it as a subprocess: it takes a setup path
   and places the order, honoring `--dry-run` and the same mock flags the
   monitor takes for tests. For a line limit it runs the checker once to get
   `line_limit_price`; for a plain limit the price is in the setup.
5. **Exit** (`lib/exit.py`): the exit conditions (TP, SL, line exit, price
   exit) extracted into their own component. Position calls it.
6. **Position** (`lib/position.py`): the in-trade lifecycle (evaluate exits
   via Exit, close via Broker, close reconciliation, expiry cancel).
7. **Checker runner** (`lib/checker.py`): `run_checker`,
   `run_checker_cached`, `newest_closed_bar`, `interval_seconds_for`.
8. **Monitor slimming**: delete the dead code, leaving the orchestrator
   (`RunContext`, `run()`, `main()`, `discover_setups`, `process_setup` as a
   dispatcher). Move the label wrappers (`venue_label`, `realized_unit`,
   `supported_timeframes`, `checker_for`, `instrument_class_for`) to the
   instrument module or Reporter, wherever they are used.

## How to build

- Work in a scratch copy, NOT the live tree. Copy `bin/`, `lib/`, `tests/`,
  and both checker connectors (`bitunix/`, `ibkr/`) to
  `/tmp/monsplit_scratch`, build there, run the full suite there. Swap into
  the live tree ONLY if the full suite passes in scratch. Back up the live
  files you are about to replace first (to `/tmp/monsplit_backup_pre_swap`).
  If the suite does not pass, leave the live tree untouched and report what
  failed.
- The live tree is the LIVE trading system. Do not touch live state: no setup
  files created/modified/deleted, no orders placed, no exchange calls except
  through mocked/faked tests. The XRP short line-limit test
  (`xrp-short-30m-20261210`) is live and waiting; the monitor places its
  limit on its runs. Do not interfere with it.
- The monitor runs every 30 minutes at :01/:31 PT. Swap into the live tree
  BETWEEN runs, never during one. Check that no monitor process is running
  before swapping.
- No commits, no pushes to TPT, no PR. Leave the working tree uncommitted
  for review.
- No behavior change except W3 (placement at creation via `bin/place.py`),
  which is the intended fix. Every other workflow must produce the same
  orders, the same fills, and the same report as today. The monitor report
  format is frozen; do not change a single line of it.
- Do NOT delete tests. Retarget them to the new modules. The suite is 376
  tests across 19 files as of Dec 10 evening; it must be 376/376 (plus any
  new tests you add for Placement, Exit, and the CLI) with zero failed files.
  Add tests for: Placement guards + failure counting + dry-run; the
  `bin/place.py` CLI (dry-run and mocked placement); Exit conditions (TP, SL,
  line, price); Reporter goldens (byte-identical output before/after the
  move).
- Honor the user's setup intentions (Dec 9): limits snipe an entry (fixed level
  or the line); market entries get in quickly on a close over a condition;
  the future sequential-conditions pipeline must remain possible (do not
  design it out; the single-entry rule stays a property of the current
  single-stage schema).
- IBKR stays paused through the ignore flag. Do not re-enable it or change
  its handling.
- The `_BROKER_MOCK` module global is still in `monitor.py`. Leave it alone;
  it is a separate small follow-up, not part of this build.
- Update `SKILL.md` with a short section on the new components (one or two
  paragraphs, no rule changes). Do not renumber anything.
- Do NOT touch the journal, outbox, or TPT clone. Do NOT touch
  `~/workspace/skill.md` except for the short
  section above. Do NOT touch any setup files.

## Progress reporting

Append short progress lines to:
`~/workspace/monitor/hidden_files/claude-build-progress.log`
One line per meaningful step (e.g. "21:05 Store extracted, suite green",
"21:12 Placement done, 12 new tests"). Do not repeat "no update" lines.
A relay reads this file every 2 minutes and posts new progress to the user.

## When done, report back

- What was built (modules, CLI, what moved where).
- Full suite result in scratch AND in the live tree after the swap
  (test count, files, failures).
- Whether the swap happened and when (must be between monitor runs).
- Any departures from the design doc, with reasons.
- Anything not done, with the reason.
- Confirmation: nothing committed, nothing pushed, no live state touched, no
  setup file created, no order placed.
