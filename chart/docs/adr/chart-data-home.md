# Chart data home: $TPT_HOME/chart, never the Space DB
Tony Dec 20 2026: unwind Space-accumulated code/data before the
TPT move; minimum logic outside core (space-wraps-core).

Layout (user files, outside every repo; no chart/data in repo):
$TPT_HOME/chart/{drawings.json,setups.json,prefs.json,cache.db}
- drawings/setups: all symbols, stable ids, setups reference
  drawing ids; prefs: last view + indicator toggles; cache.db:
  regenerable stale-while-error candle cache, cap 50 rows.
- Store logic core chart_store.py (CRUD, status derivation,
  instrument sizing, delete cascades, live-trade import/close,
  cache freshness/eviction, atomic writes, file lock). Space
  actions validate boundary shape, call store via privileged
  host, invalidate queries. Nothing else.
- Home resolution mirrors TPT lib/paths.py (TPT_HOME env, else
  ~/tpt_user_files) plus deployment guard ~/workspace/
  tpt_user_files when host env lacks TPT_HOME. Guard dies when
  chart moves into TPT repo chart/{core,app,tests} and imports
  lib/paths.py; file layout unchanged by that move.
- Migration: Space DB snapshot seeds each file only while absent
  (ids preserved, counts in prefs migratedFromSpaceDb), then DB
  is read-only fallback for reads if files unreachable. Seed
  plumbing removed after cutover verified in prod. Cache not
  seeded, refills on fetch.
- TPT setup files ($TPT_HOME/setups) stay truth for trades;
  chart setups.json is the chart-local overlay copy, never merged.

Host/VM split + mirror bridge (Dec 20 2026, Tony: "How to fix"):
the Space privileged host filesystem is not the VM filesystem.
Host writes to ~/workspace/tpt_user_files/chart landed in a shadow
tree; the real VM chart/ stayed empty while status reported
"migrated". Reads that worked (Manage LTC) were a bridged/stale
view, not proof of shared writes. No silent dual-home:
- Operational truth for the chart UI until the chart is hosted
  from TPT itself: the Space host store files (seeded once from
  the Space DB, DB then read-only fallback/seed source only).
- VM $TPT_HOME/chart is an exported mirror and the future home.
  TPT/other apps read it; nobody edits it independently except
  through the explicit import path below.
- Bridge: exportChartFiles returns exact drawings/setups/prefs
  contents + sha256 (cache.db excluded, regenerable host-local);
  core chart_sync.py apply-export writes the mirror hash-verified
  under a 3-way manifest check (chart/.sync-manifest.json):
  host-only change syncs, VM-only change reports vm-ahead,
  both-changed is a conflict that overwrites nothing.
  importChartFiles writes mirror contents back only when host
  hashes still match the manifest base hashes.
- Ongoing sync is explicit, not scheduled: Manage pane "Sync
  mirror to tpt_user_files" spawns the agent task running the
  export/apply protocol; parent/chat can run the same steps any
  time. Staleness is detectable (pane hash fingerprints vs
  manifest, chart_sync.py check), never silent.
- End state unchanged: chart hosted from TPT repo reads/writes
  $TPT_HOME/chart directly and the bridge + seed plumbing delete.

Stable seed marker (Dec 20 2026, Tony: "weird errors that I need
to retry"): migratedFromSpaceDb carried a wall-clock "at", so
every status/export that re-materialized prefs from the seed
rewrote prefs.json and churned its mirror hash, reading as a
fresh change/conflict each sync. Marker is counts only now;
re-seeding the same DB snapshot reproduces byte-identical
drawings/setups/prefs (seed row timestamps come from the DB,
epoch fallback never now). Prefs saved before the seed ran get
the marker completed once, saved view/toggles preserved, so
Manage cannot stick on "not migrated" with a no-op Migrate
retry; a legacy marker still carrying "at" is left untouched
(no read-op rewrite). Same-value lastView/indicator saves are
no-ops for the same reason. Test:
test_seed_marker_stable_no_hash_churn (two exports + fresh-home
re-seed identical hashes).

Packaging note (Dec 20 2026, TPT ADR-0026): core moved into
the TPT repo (chart/core, chart/tests); home resolution now
delegates to lib/paths.py and the ~/workspace/tpt_user_files
deployment guard is deleted. A verbatim Space copy mirrors
env-or-generic-default semantics for its shadow tree only.
File layout unchanged; bridge/seed end state as above.

Platform fact (verified Dec 20, 2026): each Space runs on a separate
host/container with its own filesystem and DB, not the agent VM
filesystem. Same absolute paths are shadow copies. Symlinks resolve
inside the Space host and never reach VM user files. Bridges must
export/import explicitly with hashes and conflict handling until a
shared mount or hosted server exists. Setting the same `TPT_HOME`
string in a Space does not share files.

Drawing durability write-through (Dec 21 2026 bug:
createDrawing kept returning id 29, listDrawings BTC showed
only id 28, horizontals never persisted): the host shadow
drawings.json is not durable across invokes; absent file
reseeds from the Space DB snapshot, nextId recomputes
max(db id)+1, created row vanishes with the shadow file.
Fix: every drawing mutation (create/update/delete/clear)
writes through to the durable Space DB, listDrawings merges
DB rows the file lost, and core _drawings() repairs a stale
nextId ahead of max(id) so allocation never reuses an id.
File store remains core working copy + mirror export source.

Last-view durability write-through (Dec 21 2026 bug: Tony
closed on BTC 1d and reopened on LTC 1d): same shadow hazard
as drawings, plus a client race. saveLastView wrote only the
shadow prefs.json, so a vanished shadow reseeded the stale DB
row (LTC) on reopen; and the client's 700ms save debounce let
a quick close kill the app before the save request started.
Fix: client saves start immediately on pick, serialized
latest-wins (LastViewSaver, perf.ts); server writes the
durable Space DB row first, then the shadow file, and reads
trust the DB row and repair a stale file copy from it
(server/src/lastview.ts, exact close/reopen tests both
layers). Indicator prefs and setups still share the shadow
hazard and are not write-through yet.

Durable state, DB only truth (Tony Dec 21 2026, "one truth,
no shadow races"): the drawings + last-view write-throughs
generalize to every chart state kind. Space DB is the only
truth for drawings, chart setup copies, indicator prefs, and
last view; host shadow files are working copy + mirror/export
only, never read back as truth over the DB.
- Save: DB first (indicator prefs, last view), or ack only
  after the DB write lands when core allocates/derives first
  (drawings, setups); file second, file failure repaired on
  next read. Client saves start immediately, serialized
  latest-wins (last view + indicator prefs, LastViewSaver).
- Read: DB wins, stale/reseeded file repaired from DB.
  File-only legacy values/rows (pre-write-through) backfill
  the DB once on read/list, then DB is truth.
- List: union by id, DB row wins a clash. Deletes remove DB
  rows too, including drawing-delete setup cascades and
  closeLiveTrade, so a reseeded file cannot resurrect them.
- importChartFiles replaces DB state to match the imported
  mirror, else DB-truth reads would repair the import away.
- Favorites are not state: core FAVORITES is a constant;
  nothing persists until favorites become editable, at which
  point they follow these same rules.
- Rules + shadow-reset tests: server/src/durable.ts,
  durable.test.ts (prefs flip, legacy backfill, setup clash,
  drawing delete/create across reseed). End state unchanged:
  hosted chart deletes the shadow/bridge entirely.

Epic 7 storage, one home (Dec 25 2026, Tony: "Merge
watchlists, deploy prod, continue"; live switch gated on his
approval with before/after counts + backup location): the
Space DB is the only truth and files become an export. This
supersedes the file-first allocation and two-way repair above:
- Drawings/setup copies save DB-first; the DB allocates ids
  (autoincrement). Core still derives setup status/sizing
  (`deriveSetup`, no file touched) and renders export files
  from a DB snapshot (`renderExport`, ids preserved).
- Lists/reads are DB rows only. `mergeDurableRows` union +
  file-only backfill is retired, so a stale file cannot
  resurrect a deleted drawing or overwrite another drawing
  by reusing its id (the 7.1 pinned risk, now closed by test).
- Live-trade import/close plan against DB rows
  (`server/src/storage.ts`): same fill twice = one copy,
  close idempotent, exit drawing kept.
- Export includes `watchlist.json` (symbols null = no
  persisted row, core seed). Import/backup payloads without
  it leave the current list alone; present-null clears to
  seed. `backup_chart.py --restore` verifies manifest hashes
  before writing and writes only carried files.
- Legacy core file ops remain for older wrappers/tests; Space
  actions no longer call them for chart state. Candle cache
  stays regenerable in both homes.
- Live-switch gate: before counts (old merged export) and
  after counts (DB export) plus backup location shown to
  Tony; any file-only legacy row is imported explicitly
  first, never silently adopted or dropped.
