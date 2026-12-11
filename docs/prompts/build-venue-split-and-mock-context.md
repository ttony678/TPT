# Build: venue module split + mocks into RunContext

Two refactor pieces deliberately skipped Dec 9 as too risky. The Dec 10
Broker/Entry work removed the blocker (tests no longer patch
`monitor.bitunix_*` / `monitor.ibkr_*`), so do them now, as one build.

## Part A: split the venue API wrappers out of monitor.py

### Current state (verified Dec 10, 19:12 PT)

- `monitor.py` holds the raw transports: `bitunix_signer` (~398),
  `ibkr_gateway` (~309), `ibkr_gateway_post_with_reply` (~371). They
  read the `_VENUE_MOCK` global (lines ~315, ~404) and shell out over
  SSH to hobby-vm.
- The thin adapters `place_ibkr_bracket`, `place_bitunix_market`,
  `place_bitunix_limit`, `close_ibkr_market`, `close_bitunix_market`,
  `cancel_ibkr_order`, `cancel_bitunix_order`, `cancel_ibkr_tp`,
  `cancel_bitunix_tpsl` (~1130-1187) and the readers
  `ibkr_account_id`, `ibkr_ledger`, `ibkr_order_status`,
  `bitunix_positions`, `bitunix_order_detail`, `bitunix_pending_tpsl`,
  `bitunix_history_positions` (~890-944) are DEAD in monitor.py: each
  appears exactly once (its own def), zero callers in monitor.py, zero
  in lib/broker.py. The flows call the Broker directly. Only two test
  references exist (`place_bitunix_limit`, `cancel_bitunix_order`).
- `lib/broker.py` does NOT import monitor. It takes `ops` and resolves
  transports at call time (`ops.bitunix_signer`, `ops.ibkr_gateway`,
  `ops.ibkr_gateway_post_with_reply`).
- `RunContext.broker_for(setup)` passes `ops=sys.modules[__name__]`
  (the monitor module itself). That is the coupling that blocks the
  move: the Broker resolves transports from the monitor namespace.
- Scaffolding that exists only to serve the thin adapters:
  `default_broker`, `_DEFAULT_BROKERS`, `venue_broker`,
  `broker_for_setup` (~1094-1125). `broker_for_setup(ctx, setup)` IS
  used by flows (e.g. `process_in_trade`); `venue_broker` and
  `default_broker` serve only the thin adapters.
- The run-start connection check (~638-642) calls `ibkr_gateway` and
  `bitunix_signer` directly. It is a health check, not execution.

### Target

- New `lib/venue.py`: the raw transports (`bitunix_signer`,
  `ibkr_gateway`, `ibkr_gateway_post_with_reply`) plus the SSH/connection
  helpers they use. Nothing else moves there unless it is genuinely
  transport-level.
- `RunContext.broker_for` passes `ops=venue` (the venue module) instead
  of `ops=sys.modules[__name__]`. The Broker's transport resolution is
  unchanged, only the source module changes.
- The run-start connection check reaches the transports through the
  venue module (health check, not execution; it may call the venue
  module directly).
- Delete the dead thin adapters and dead readers from monitor.py, and
  delete the scaffolding that exists only for them (`venue_broker`,
  `default_broker`, `_DEFAULT_BROKERS`) IF nothing else uses them.
  Keep `broker_for_setup(ctx, setup)` if flows still use it (they do);
  it should delegate to `ctx.broker_for` and keep its fallback only if
  a caller actually needs a ctx without the Broker wiring.
- Retarget the two test references (`place_bitunix_limit`,
  `cancel_bitunix_order`) to the Broker's `place_limit` /
  `cancel_order`. Do NOT delete those tests. The
  `place_bitunix_limit` test exists to prove price is required; after
  the move that proof should live on the Broker's `place_limit`
  (which already requires price).
- `monitor.py` keeps only the run loop, state machine, report, and
  flow logic. It must not import the venue module for execution (the
  Broker owns that); the only venue-module use in monitor.py is the
  run-start health check, if that is where it lands.

## Part B: move _CHECKER_MOCK / _VENUE_MOCK into RunContext

### Current state (verified Dec 10, 19:12 PT)

- Globals `_CHECKER_MOCK = None` / `_VENUE_MOCK = None` at
  monitor.py:186-187.
- Read in the transports (`ibkr_gateway` ~315, `bitunix_signer` ~404)
  and in `run_checker` (~436-449). Written only by `main()` from CLI
  args `--mock-checker` / `--mock-venue` (~3030-3034) and by tests.
- `run_checker(venue, setup_path, anchor_check=False)` (~429) takes no
  ctx. `run_checker_cached(ctx, venue, setup_id)` (~1612) takes a ctx
  and calls `run_checker(venue, path)`.
- Tests in 6 files set the globals directly:
  `test_broker.py`, `test_entry_refactor.py`, `test_instrument.py`,
  `test_line_limit.py`, `test_line_wait_branch.py`,
  `test_trade_images.py`.
- Established pattern to follow: `_BROKER_MOCK` (~1097) seeds
  `ctx.brokers` in `RunContext.__init__` (~1037-1039). Tests inject a
  fake Broker by setting `ctx.brokers[venue]` before the flow runs.

### Target

- `RunContext` carries `checker_mock` and `venue_mock` (one per run),
  seeded the same way `_BROKER_MOCK` seeds brokers, or passed from
  `main()` through `run()` into the RunContext. Either is fine; pick
  the one that keeps production paths reading from ctx, not from a
  module global.
- The transports (now in lib/venue.py) must read the venue mock from
  the run, not from a module global. The Broker is created per-run via
  RunContext, so the venue mock can travel with the Broker (via the
  `ops` / `**transport` injection the Broker already supports) or via
  a per-run venue client. Do NOT just move the global from monitor.py
  to venue.py; that is the same problem in a new file.
- `run_checker` takes the ctx (or the mock) so it reads
  `ctx.checker_mock` instead of the global. Update all callers
  (`run_checker_cached`, any direct callers, tests).
- Tests set the mocks on the ctx (or pass them through the new
  injection point) instead of the module globals. No tests deleted;
  retarget the 6 files' mock setup to the new mechanism.
- After the move, `monitor.py` must contain no `_CHECKER_MOCK` /
  `_VENUE_MOCK` global reads in production paths. `main()` still
  accepts `--mock-checker` / `--mock-venue` and feeds them into the
  run; the CLI surface is unchanged.

## Constraints (hard)

- No behavior change. Same checker output, same entries/exits, same
  report format, same dry-run behavior, same IBKR-paused behavior.
  The monitor must still run from the live workspace paths.
- Do NOT delete any test. Retarget tests to the new mechanism; adjust
  as needed but keep the intended behavior each test proves.
- Honor setup intentions (Dec 9, the user): limits are snipes, market
  entries are for getting in quickly, and a future pipeline of
  sequential conditions must stay possible. Do not design that out.
- Do NOT commit, push to TPT, create a setup file, place an order, or
  touch live trading state. Exchange calls in tests stay mocked/faked.
- Do NOT touch the journal, outbox, or TPT clone. This is the live
  trading core only: `bin/monitor.py`, `lib/`, `tests/`, and the skill
  doc if a section needs a short note.
- Build in a scratch copy and swap into the live tree ONLY if the full
  suite passes in the scratch copy first. The live monitor runs every
  30 minutes from this tree; never edit the live files mid-run.
  Back up the live files before swapping, and verify the live tree
  after the swap.

## Verification (must all pass before you report done)

- Full trading-core suite: 376 tests across 19 files, all passing.
  Baseline is 376/376; zero tests deleted (count before and after).
- `grep` proves: zero `monitor.bitunix_*` / `monitor.ibkr_*` patch
  references in test sources (already zero; keep it zero); zero
  `_CHECKER_MOCK` / `_VENUE_MOCK` references in `bin/monitor.py`
  production paths (the names may survive only in a comment noting
  the old location, or not at all); zero callers of the deleted thin
  adapters/readers left behind.
- The two retargeted tests (`place_bitunix_limit` price-required,
  `cancel_bitunix_order`) pass against the Broker and still prove what
  they proved before.
- A mocked end-to-end run (mock checker + mock venue through the new
  ctx mechanism) places an entry and reports it, proving the mocks
  still flow through a full run.
- `python3 -m py_compile` passes on every changed file. `monitor.py
  --help` starts cleanly.
- Confirm: nothing committed, nothing pushed, no setup file created,
  no order placed, no live state touched. Report the backup location
  of the pre-swap live files.
