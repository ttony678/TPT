# Chart core

The analysis chart engine, packaged in the TPT repo (Tony,
Dec 20 2026; ADR-0026). Initial hosting is baked into the agent
VM: another Muse clones TPT, bootstraps a `TPT_HOME`, and creates
its own Space on top of this core. Later the chart can be hosted
as a web app + server outside a Space; it reads the same core and
the same user files, so that move changes hosting, not layout.

## Layout

```text
chart/
  core/
    analysis_chart.py   engine: the ONE calculation source
    chart_store.py      user-data store over $TPT_HOME/chart
    chart_sync.py       host/VM mirror bridge (hash-guarded)
    theme.json          all chart colors
    vendor/             TradingView Lightweight Charts 4.2.0
                        (Apache-2.0, vendored, no CDN)
    ports/pine/         TradingView Pine port of midpoint/FVG
  app/                  Space wrapper template (UI shell, panes,
                        gestures, actions, sync bridges) +
                        template.py package|install|check;
                        chart/app/README.md is the copy sequence
  bootstrap.py          init | doctor (fresh-clone entry point)
  tests/                core tests + fixtures
  docs/adr/             chart decision records
  PINS.md               named known-good chart versions
```

There is no `chart/data/` in the repo, ever. User files live
under `$TPT_HOME/chart/` (ADR-0025):

```text
$TPT_HOME/chart/   (export mirror; the Space DB is truth, Epic 7)
  drawings.json   hand-drawn rays, all symbols, stable ids
  setups.json     chart-local setup copies (overlay; the TPT
                  setup files under $TPT_HOME/setups stay truth)
  prefs.json      last view + indicator toggles
  watchlist.json  persisted watchlist (symbols null = core seed)
  cache.db        candle cache, regenerable, capped
  catalog.json    ticker catalog cache, regenerable
  .sync-manifest.json  host/VM bridge hashes (when bridged)
```

## Bootstrap (fresh clone)

Whole-system setup (layout, credentials boundaries, Space
creation, schedules) starts at `BOOTSTRAP.md` and
`execution/bootstrap.py init|doctor|ai-brief` (ADR-0027); this
section is the chart-scoped piece it delegates to.

```bash
export TPT_HOME=~/tpt_user_files   # or your deployment's home
python3 chart/bootstrap.py init    # creates $TPT_HOME/chart dirs
python3 chart/bootstrap.py doctor  # read-only health + fingerprints
# No standalone HTML CLI: the UI is App.tsx + client modules in
# the Space/hosted app (docs/adr/render-removal.md).
```

`init` creates directories only, never `drawings.json` /
`setups.json` / `prefs.json`: the store creates them on demand,
and an empty file would block a Space seed migration (seed
applies per file only while absent). Re-running is a no-op.
`doctor` verifies the packaged core, reports the resolved home
and user-file state, refuses a repo `chart/data/`, and prints
sha256 fingerprints of the core files, and verifies every
`chart/app/TEMPLATE.json` manifest hash byte-identical to disk.

Home resolution is `lib/paths.py` (ADR-0025): `TPT_HOME` env when
set, else `~/tpt_user_files`. There is no deployment-path guard:
a deployment whose home is not the generic default sets
`TPT_HOME` in every VM process that runs core. Platform fact (verified Dec 20, 2026): each Space runs on a separate
host/container with its own filesystem and DB, not the agent VM
filesystem. Same absolute paths are shadow copies. Symlinks resolve
inside the Space host and never reach VM user files. Bridges must
export/import explicitly with hashes and conflict handling until a
shared mount or hosted server exists. Setting the same `TPT_HOME`
string in a Space does not share files.

## Recreating the Space: install the app template

Do not rebuild the wrapper from this spec: the Dec 20 2026
fresh-clone POC did, and the chrome came back different with the
make-setup pane missing. The reference wrapper ships as code in
`chart/app/` (template source, manifest, reference screenshots).
Create a TypeScript Space through the Muse builder, then
`python3 chart/app/template.py install --target <space source>
--force --tpt-dir <clone> --tpt-home <deployment home>
--space-dir <space source>`, add the template's dependencies
through the platform, run the installed `scripts/sync-core.sh`,
build/audit, and compare against `chart/app/screenshots/`. Full
sequence, placeholders, and bridge wiring: `chart/app/README.md`.
Wrapper changes land in the live Space first, then re-package
(`template.py package`) in the same PR; `template.py check` and
doctor both verify the template manifest hashes byte-identical.

## One calculation source, one UI source, Space wrapper sync

Core (`chart/core/analysis_chart.py`) is the only calculation
source; App.tsx + client modules are the only UI source
(`docs/adr/render-removal.md`, Dec 25 2026: render() and the
standalone HTML page deleted after Phase 1 test migration).
A Chart Space is a lightweight wrapper, never a fork:

- Dataset, theme, watchlist, catalog search, live tick, batched
  last prices (`getPrices`, null per failed symbol), and all
  store business rules come from core functions verbatim
  (`chart_payload`, `live_tick`, `prices`, `search_catalog`,
  `THEME`, `watchlist`, `chart_store.handle`). The wrapper validates
  boundary shape and forwards; it re-declares none of it.
- The watchlist is per user (`getWatchlist`; a stub returning the
  starting five until real lists are saved). Chart responses
  still carry an optional `favorites` for old tabs, added after
  the cache: the shared saved chart data never holds it.
- The client is shared byte-identical by template, Space, and
  hosted; the `TEMPLATE.json` per-file sha256 manifest is the
  sync proof (`template.py check` and `bootstrap.py doctor` both
  verify every hash against disk). No PORTED_FROM stamp.
- Core location: a verbatim synced copy inside the Space (the
  platform fact above means the live clone is not mounted into
  the Space host; only a future shared mount could change this)
  (`server/src/core/`: `analysis_chart.py`, `theme.json`,
  `chart_store.py`, `vendor/lightweight-charts-4.2.0.standalone.js`),
  byte-identical, never edited by hand. The wrapper's sync script
  copies those files from the clone and `cmp`-checks every file;
  `doctor` fingerprints prove the copy matches this core.
- Calculation changes land in core first, then sync the wrapper
  the same turn. A calculation fix made only in the wrapper is
  a bug; UI changes land in the client and re-package.
- The synced copy has no repo around it, so `chart_store`
  mirrors `lib/paths.py` semantics inline there. A `TPT_HOME`
  value in the Space host only names the Space-local shadow
  tree; it never points at VM files.
- Storage, one home (Epic 7, Dec 25 2026): the Space DB is the
  only truth for drawings, setup copies, prefs, last view and
  the watchlist; the DB allocates ids. Files are an export
  rendered from the DB when asked (core `renderExport`), never
  read back as truth: a stale file cannot resurrect a deleted
  drawing or overwrite another by id, and the two-way
  union/backfill repair is retired. The only way file contents
  enter the DB is the explicit hash-guarded `importChartFiles`
  restore (ids preserved; an older payload without
  `watchlist.json` leaves the current list alone). Host/VM
  bridge: the VM `$TPT_HOME/chart` files are that export's
  hash-guarded mirror (`chart_sync.py apply-export |
  import-payload | check`; conflict overwrites nothing).
  Backup/restore: `chart/backup_chart.py` (watchlist included;
  restore verifies manifest hashes and writes only carried
  files). See `docs/adr/chart-data-home.md` (Epic 7 section).
- Automatic TPT overlay (ADR-0029): active setups paint
  entry/TP/SL/exit on the chart without a hand-saved copy.
  `lib/setup_overlay.py` is the one extractor (geometry only,
  no size/P&L); core `tpt_overlay_payload` builds the payload
  from `$TPT_HOME/setups` (missing home labeled STALE) and the
  client paints it. Watching thin white ray +
  Wait C-/C+ pill (direction fill, right edge left of the
  anchor), live solid direction ray anchored at its candle
  + blue axis entry price, exit gunmetal C-/C+. The Space port consumes the same geometry from the
  mirror rows below.
- Lazy indicators (Tony Dec 20 2026; `docs/adr/lazy-indicators.md`):
  only selected groups compute. Core `dataset()` takes the
  selected server groups (`fvg`/`trends`/`opens`; sub-toggles
  share a group) and stamps `computedIndicators` + `barKey`
  (closed-bar identity: count + last closed time + OHLC
  fingerprint). Cache keyed symbol/timeframe/barKey/group in
  core (`IndicatorCache`), in the Space dataset-cache row
  (toggle-on computes just the missing group from cached
  bars; a new bar refetches computing only the selection),
  and client-side for midpoints (`MidDotsCache`); the client
  computes a group on toggle-on. Trends off took a
  181-bar dataset from ~35ms to ~0.7ms, and trends are off
  by default since Dec 21 2026 (one-time prefs migration).
- Chunked history (Tony Dec 21 2026; `docs/adr/history-prepend.md`):
  initial load stays 180 bars; panning within 30 bars of the
  left edge prepends older 180-bar chunks via core
  `history_payload` (Bitunix `endTime` pagination,
  merge/dedupe by epoch, selected groups over merged rows)
  up to 1980 loaded bars. Range shifts by the added count,
  drawings remap by anchor time, chunks cache per
  symbol/tf/before/selection/bar, loaded history survives
  toggle/bar-close refetches, symbol/TF switch resets it.
  Trend compute bounds to the latest 540 bars and left-edge
  loads debounce 250ms while trends are selected.
- Future projection + slot snap (Tony Dec 23 2026;
  `docs/adr/future-projection.md`): 500 dated future bar
  slots ride as whitespace on a separate invisible series
  (never the candle series, whose live `update()` would
  throw), so axis dates and grid run past the live bar and
  rays, active trends, setup lines, and unmitigated FVG
  project to the price axis. Every cursor and anchor
  stands on a slot center; a future slot shows its bar
  start in the date pill, blanks OHLC, and never price
  snaps. Future anchor times remap by extrapolation, never
  clamping to the live bar. >> shows only 15+ bars back
  in history, never while projecting.
- RSI pane (Tony Dec 24 2026; `docs/adr/rsi-pane.md`):
  collapsible quarter-height pane under the price chart,
  white Wilder 14 plus yellow 14-SMA Avg, dashed guides at
  20/50/80 with 20 and 80 always in view. Off by default,
  computed client-side only while on; the client deep-fetches
  ~500 older closes (core `rsi_warmup`) so values converge.
- Slide to pick (Tony Dec 24 2026; `docs/adr/slide-to-pick.md`):
  on phones, press the ticker or a timeframe control, slide up
  the column, release to switch once. 1w and favorite #1 sit
  nearest the thumb, "All tickers" on top opens the search.
  Sliding away cancels; taps and desktop are unchanged.
- Ticker search (`docs/adr/ticker-catalog.md`): matching
  favorites rank first; typing a letter on the chart opens
  the search with it entered.
- Setup mirror (Manage pane + overlay, ADR-0028): the Space host cannot
  see VM `$TPT_HOME/setups`, so active setup rows cross via the
  explicit bridge `scripts/tpt_setups_rows.py` (VM) ->
  `importTptSetups` (Space DB) -> `listTptSetups`, carrying
  `generated_at`/`source_hash`/`trigger` freshness metadata
  (`lib/setup_mirror.py` canonical hash). The monitor handoff
  and create/edit/close results announce `setup_mirror
  .refresh_needed`; the agent re-mirrors the same turn and
  verifies the imported hash matches. The pane labels a mirror
  older than 35 minutes (or unknown hash/age) STALE and
  auto-requests one sync on open. Display-only; setup files
  stay truth.

## Tests

```bash
python3 chart/tests/test_analysis_chart.py   # engine
bun test chart/tests                         # client paint/behavior
bun test chart/app/space/client/src          # client modules
python3 chart/tests/test_chart_store.py      # store rules
python3 chart/tests/test_chart_sync.py       # mirror bridge
python3 chart/tests/test_bootstrap.py        # init/doctor
python3 chart/tests/test_app_template.py     # wrapper template
python3 chart/tests/test_lazy_indicators.py  # lazy indicators
python3 chart/tests/test_history_prepend.py  # chunked history
```

The Python engine tests are offline (network faked/stubbed);
client tests run the real client modules/paint harness on fixed
bars, no network.
Decisions live in `docs/adr/`; read them before chart work and
append/update an ADR the same turn as any new decision.
