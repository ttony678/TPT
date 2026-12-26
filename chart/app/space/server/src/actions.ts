// Chart Space actions: thin wrapper over the core chart engine and
// the core chart data store. Calculations, theme, and all chart
// user-data logic (drawings/setups/prefs/cache under
// $TPT_HOME/chart) come from core itself via the privileged host
// handler (./privileged.ts); nothing is ported or duplicated here.
// Wrapper concerns only: boundary validation, query invalidation,
// stale-while-error serving, and DB-first writes (Epic 7,
// Dec 25 2026: Space DB is the only truth, ids allocated in
// the DB, files are an export rendered when asked; see
// ./storage.ts and chart/README.md).
import {
defineAction,
z,
type ActionsModule,
type Ctx,
} from "@hatch/space-sdk";
import { and, asc, desc, eq, type SQL } from "drizzle-orm";
import type { AnySQLiteColumn } from "drizzle-orm/sqlite-core";
import { privileged } from "@space/privileged";
import * as schema from "./schema";
import { friendlyUpstreamError } from "./upstream-error";
import {
  dbTruthRows,
  planCloseLiveTrade,
  planLiveTradeImport,
  validateImportFiles,
  type ParsedImport,
} from "./storage";
import {
  symbolSchema,
  tfSchema,
  HISTORY_CHUNK,
  candleSchema,
  datasetSchema,
  themeSchema,
  historySchema,
  drawingSchema,
  togglesSchema,
  catalogEntrySchema,
  anchorSchema,
  setupSchema,
  chartResponseSchema,
  watchlistSchema,
  pricesSchema,
} from "./shapes";
import { type CacheRow, type ChartArgs, loadChartWith } from "./chartload";
import { SPACE_USER_ID } from "./user";
import { startupIndicatorGroups } from "./startup";
import { cachedChartFresh } from "./chartcache";
import { applyWatchlistOp, type WatchlistOp } from "./watchlist";

// Ellipsis management pane (Tony Dec 20 2026, read-only v1):
// one active TPT setup file, pre-worded by TPT's own journal
// helpers in the privileged reader. Display only; the chart's
// own setup copies (setups.json in $TPT_HOME/chart) are a
// different thing and never merge into this list.
//
// Setup overlay import (ADR-0029, Dec 20 2026): each row also
// carries numeric entry/TP/SL/exit geometry so the setup
// paints on the chart automatically. Geometry only: no size,
// margin, leverage, quantity, or P&L field exists in the
// shape. Optional on the row so a mirror imported before the
// contract still serves Manage (chart paints nothing for
// those rows; the stale label covers why).
const tptOverlayAnchorSchema = z.object({
  time: z.number().positive(),
  price: z.number().positive(),
});
const tptOverlayLineSchema = z.object({
  a: tptOverlayAnchorSchema,
  b: tptOverlayAnchorSchema,
});
const tptOverlaySchema = z.object({
  state: z.enum(["live", "watching"]),
  status: z.string().max(64),
  direction: z.enum(["long", "short"]),
  timeframe: z.string().max(16).nullable(),
  entryKind: z
    .enum(["line", "line_limit", "limit", "trigger_price", "market"])
    .nullable(),
  entryPrice: z.number().positive().nullable(),
  // Exact fill epoch seconds when the setup file records one;
  // null/absent today (TPT never persists the venue fill
  // time), so the chart anchors the live entry ray at the
  // entry line's initial anchor candle instead. Optional so
  // a mirror imported before this field still validates.
  entryTime: z.number().positive().nullable().optional(),
  entryLine: tptOverlayLineSchema.nullable(),
  lineLimitBufferPct: z.number().min(0).max(100).nullable(),
  tp: z.number().positive().nullable(),
  sl: z.number().positive().nullable(),
  exitPrice: z.number().positive().nullable(),
  exitLine: tptOverlayLineSchema.nullable(),
  exitTimeframe: z.string().max(16).nullable(),
});
const tptSetupSchema = z.object({
  id: z.string(),
  symbol: z.string(),
  chartSymbol: z.string().nullable(),
  venue: z.string(),
  direction: z.string(),
  status: z.string(),
  timeframe: z.string().nullable(),
  triggerText: z.string(),
  entryPriceText: z.string().nullable(),
  tpText: z.string().nullable(),
  tpPct: z.number().nullable(),
  slText: z.string().nullable(),
  exitText: z.string().nullable(),
  sizeText: z.string().nullable(),
  leverageText: z.string().nullable(),
  category: z.string().nullable(),
  origin: z.string().nullable(),
  createdAt: z.string().nullable(),
  expiresAt: z.string().nullable(),
  note: z.string().nullable(),
  overlay: tptOverlaySchema.nullable().optional(),
});
// listTptSetups response, nested in getStartup (Dec 22 2026).
const tptSetupsResponseSchema = z.object({
  setups: z.array(tptSetupSchema),
  unreadable: z.number(),
  asOf: z.string(),
  source: z.enum(["files", "mirror", "none"]),
  generatedAt: z.string().nullable(),
  sourceHash: z.string().nullable(),
  trigger: z.string().nullable(),
  error: z.string().nullable(),
});
// Chart data store status (Dec 20 2026 unwind): where the chart
// user files live and what they hold, shown in the Manage pane so
// the cutover from the Space DB is verifiable at a glance.
const storeStatusSchema = z.object({
  chartDir: z.string(),
  drawings: z.number(),
  setups: z.number(),
  cacheRows: z.number(),
  lastView: z
    .object({ symbol: z.string(), tf: z.string() })
    .passthrough()
    .nullable(),
  indicatorsSaved: z.boolean(),
  // Counts only, no timestamp: a wall-clock marker rewrote
  // prefs.json (and its mirror hash) on every re-seed/status/
  // export (Dec 20 2026). Legacy markers carrying "at" strip.
  migratedFromSpaceDb: z
    .object({
      drawings: z.number(),
      setups: z.number(),
    })
    .nullable(),
  files: z.record(z.string(), z.boolean()),
  // Mirror fingerprints (Dec 20 2026 host/VM bridge): sha256 per
  // mirrored file, null while absent. Compare with the VM sync
  // manifest to tell whether the exported mirror is current.
  hashes: z.object({
    "drawings.json": z.string().nullable(),
    "setups.json": z.string().nullable(),
    "prefs.json": z.string().nullable(),
    "watchlist.json": z.string().nullable().optional(),
  }),
});
// Host/VM bridge payloads: exact file contents + sha256. The
// Space host filesystem is separate from the VM, so these bytes
// are the only way chart files reach the real
// {{TPT_HOME}}/chart (agent writes + verifies via
// core chart_sync.py). cache.db never crosses: regenerable.
const mirrorFileSchema = z.object({
  content: z.string().nullable(),
  sha256: z.string().nullable(),
  bytes: z.number(),
});
const mirrorHashesSchema = z.object({
  "drawings.json": z.string().nullable(),
  "setups.json": z.string().nullable(),
  "prefs.json": z.string().nullable(),
  // Optional: older payloads without a watchlist leave the
  // current list alone (Epic 7.5).
  "watchlist.json": z.string().nullable().optional(),
});

// Every user-data query goes through here: rows belong to a
// user (user_id), and the Space has exactly one, Tony.
function mine(table: { userId: AnySQLiteColumn }, where?: SQL): SQL {
  const owner = eq(table.userId, SPACE_USER_ID);
  return where ? (and(owner, where) ?? owner) : owner;
}

type SetupRow = typeof schema.setups.$inferSelect;
function toSetup(row: SetupRow) {
  return {
    id: row.id,
    symbol: row.symbol,
    drawingId: row.drawingId,
    direction: row.direction,
    trigger: row.trigger,
    tf: row.tf,
    lineTf: row.lineTf,
    tp: row.tp,
    sl: row.sl,
    instrument: row.instrument,
    size: row.size,
    margin: row.margin,
    leverage: row.leverage,
    category: row.category,
    status: row.status,
    entryPrice: row.entryPrice,
    entryTime: row.entryTime,
    exitDrawingId: row.exitDrawingId,
    exitPrice: row.exitPrice,
    maxWait: row.maxWait,
    createdAt: row.createdAt.getTime() / 1000,
  };
}

type DrawingRow = typeof schema.drawings.$inferSelect;
function toDrawing(row: DrawingRow) {
  return {
    id: row.id,
    symbol: row.symbol,
    type: row.type,
    aTime: row.aTime,
    aPrice: row.aPrice,
    bTime: row.bTime,
    bPrice: row.bPrice,
  };
}

// DB snapshot for export/status (Epic 7.4): every user row,
// ids + timestamps preserved, watchlist as persisted list or
// null when no row exists (core seed applies). Core renders
// this into export files; nothing reads shadow files back.
async function dbSnapshot(ctx: Ctx) {
  const db = ctx.db<typeof schema>();
  const [drawings, setups, lastViewRows, prefsRows, watchRows] =
    await Promise.all([
      db
        .select()
        .from(schema.drawings)
        .where(mine(schema.drawings))
        .orderBy(asc(schema.drawings.id)),
      db
        .select()
        .from(schema.setups)
        .where(mine(schema.setups))
        .orderBy(asc(schema.setups.id)),
      db.select().from(schema.lastView).where(mine(schema.lastView, eq(schema.lastView.id, 1))),
      db
        .select()
        .from(schema.indicatorPrefs)
        .where(mine(schema.indicatorPrefs, eq(schema.indicatorPrefs.id, 1))),
      db.select().from(schema.watchlists).where(mine(schema.watchlists)).limit(1),
    ]);
  let indicators: unknown = null;
  const prefsRow = prefsRows[0];
  if (prefsRow) {
    try {
      indicators = JSON.parse(prefsRow.toggles);
    } catch {
      indicators = null;
    }
  }
  const view = lastViewRows[0];
  let watchlist: string[] | null = null;
  if (watchRows[0]) {
    const parsed: unknown = JSON.parse(watchRows[0].symbols);
    if (!Array.isArray(parsed) || parsed.some((x) => typeof x !== "string")) {
      throw new Error("Stored watchlist is unreadable; export refused.");
    }
    watchlist = parsed as string[];
  }
  return {
    drawings: drawings.map((r) => ({
      ...toDrawing(r),
      createdAtMs: r.createdAt.getTime(),
      updatedAtMs: r.updatedAt.getTime(),
    })),
    setups: setups.map((r) => {
      const { createdAt: _epoch, ...rest } = toSetup(r);
      return {
        ...rest,
        createdAtMs: r.createdAt.getTime(),
        updatedAtMs: r.updatedAt.getTime(),
      };
    }),
    lastView: view ? { symbol: view.symbol, tf: view.tf } : null,
    indicators,
    watchlist,
  };
}

type StoreOp =
  | "deriveSetup"
  | "renderExport"
  | "cacheGet"
  | "cachePut";

// Forward one op to core chart_store.py. Epic 7: core derives
// setup values, renders export files from a DB snapshot, and
// owns the regenerable candle cache. It no longer allocates
// ids or holds chart truth in files, and no seed snapshot
// rides along (two-way repair retired).
async function store<T>(
  ctx: Ctx,
  op: StoreOp,
  args: Record<string, unknown>,
): Promise<T> {
  const { result } = await ctx.executePrivileged(privileged.chartStore, {
    op,
    args,
  });
  return result as T;
}

// Epic 7.2: drawings save to the DB first and the DB
// allocates the id (autoincrement). No file picks an id, so a
// stale file can never overwrite another drawing by reusing
// its id. Explicit-id inserts below are import-restore only.
type DrawingShape = z.infer<typeof drawingSchema>;
async function insertDrawingDb(
  ctx: Ctx,
  symbol: string,
  type: "h" | "t",
  aTime: number,
  aPrice: number,
  bTime: number | null,
  bPrice: number | null,
): Promise<DrawingShape> {
  const now = new Date();
  const [row] = await ctx
    .db<typeof schema>()
    .insert(schema.drawings)
    .values({
      userId: SPACE_USER_ID,
      symbol,
      type,
      aTime,
      aPrice,
      bTime,
      bPrice,
      createdAt: now,
      updatedAt: now,
    })
    .returning();
  if (!row) throw new Error("Drawing save failed.");
  return toDrawing(row);
}

async function insertImportedDrawing(ctx: Ctx, d: DrawingShape) {
  const now = new Date();
  await ctx
    .db<typeof schema>()
    .insert(schema.drawings)
    .values({
      id: d.id,
      userId: SPACE_USER_ID,
      symbol: d.symbol,
      type: d.type,
      aTime: d.aTime,
      aPrice: d.aPrice,
      bTime: d.bTime,
      bPrice: d.bPrice,
      createdAt: now,
      updatedAt: now,
    })
    .onConflictDoUpdate({
      target: schema.drawings.id,
      set: {
        symbol: d.symbol,
        type: d.type,
        aTime: d.aTime,
        aPrice: d.aPrice,
        bTime: d.bTime,
        bPrice: d.bPrice,
        updatedAt: now,
      },
    });
}


// Last-view durability write-through (Dec 21 2026 bug: closed
// on BTC 1d, reopened on LTC 1d). Same shadow hazard as
// drawings: saveLastView wrote only shadow prefs.json, so a
// vanished shadow reseeded the stale DB row (LTC) on reopen.
// The DB row is written first and wins reads; the file copy
// is repaired from it. Logic + exact repro in ./lastview.ts.
async function writeThroughLastView(
  ctx: Ctx,
  view: { symbol: string; tf: z.infer<typeof tfSchema> },
) {
  const now = new Date();
  await ctx
    .db<typeof schema>()
    .insert(schema.lastView)
    .values({ id: 1, userId: SPACE_USER_ID, symbol: view.symbol, tf: view.tf, updatedAt: now })
    .onConflictDoUpdate({
      target: schema.lastView.id,
      set: { symbol: view.symbol, tf: view.tf, updatedAt: now },
    });
}

async function readDbLastView(ctx: Ctx) {
  const [row] = await ctx
    .db<typeof schema>()
    .select()
    .from(schema.lastView)
    .where(mine(schema.lastView, eq(schema.lastView.id, 1)))
    .limit(1);
  return row ? { symbol: row.symbol, tf: row.tf } : null;
}

// Durable state for every chart kind (Tony Dec 21 2026:
// "one truth, no shadow races"; rules in ./durable.ts).
// Indicator prefs + setup copies join drawings/last view:
// DB is truth, shadow files are working copy + mirror
// export only, mutations ack only after the DB write.
type TogglesShape = z.infer<typeof togglesSchema>;
async function writeThroughIndicatorPrefs(
  ctx: Ctx,
  toggles: Partial<TogglesShape>,
) {
  const now = new Date();
  await ctx
    .db<typeof schema>()
    .insert(schema.indicatorPrefs)
    .values({ id: 1, userId: SPACE_USER_ID, toggles: JSON.stringify(toggles), updatedAt: now })
    .onConflictDoUpdate({
      target: schema.indicatorPrefs.id,
      set: { toggles: JSON.stringify(toggles), updatedAt: now },
    });
}

async function readDbIndicatorPrefs(
  ctx: Ctx,
): Promise<Partial<TogglesShape> | null> {
  const [row] = await ctx
    .db<typeof schema>()
    .select()
    .from(schema.indicatorPrefs)
    .where(mine(schema.indicatorPrefs, eq(schema.indicatorPrefs.id, 1)))
    .limit(1);
  if (!row) return null;
  try {
    const parsed = togglesSchema.partial().safeParse(JSON.parse(row.toggles));
    return parsed.success ? parsed.data : null;
  } catch {
    return null;
  }
}

type SetupShape = z.infer<typeof setupSchema>;
async function insertImportedSetup(ctx: Ctx, setup: SetupShape) {
  const now = new Date();
  const created = new Date(setup.createdAt * 1000);
  const values = {
    id: setup.id,
    userId: SPACE_USER_ID,
    symbol: setup.symbol,
    drawingId: setup.drawingId,
    direction: setup.direction,
    trigger: setup.trigger,
    tf: setup.tf,
    lineTf: setup.lineTf,
    tp: setup.tp,
    sl: setup.sl,
    instrument: setup.instrument,
    size: setup.size,
    margin: setup.margin,
    leverage: setup.leverage,
    category: setup.category,
    status: setup.status,
    entryPrice: setup.entryPrice,
    entryTime: setup.entryTime,
    exitDrawingId: setup.exitDrawingId,
    exitPrice: setup.exitPrice,
    maxWait: setup.maxWait,
    createdAt: created,
    updatedAt: now,
  };
  const {
    id: _id,
    userId: _user,
    createdAt: _created,
    ...update
  } = values;
  await ctx
    .db<typeof schema>()
    .insert(schema.setups)
    .values(values)
    .onConflictDoUpdate({ target: schema.setups.id, set: update });
}

// Drawing delete/clear cascades in the DB: setup copy on the
// line goes, exit references clear.
async function deleteDbSetupsForDrawing(ctx: Ctx, drawingId: number) {
  const db = ctx.db<typeof schema>();
  await db
    .delete(schema.setups)
    .where(mine(schema.setups, eq(schema.setups.drawingId, drawingId)));
  await db
    .update(schema.setups)
    .set({ exitDrawingId: null, updatedAt: new Date() })
    .where(mine(schema.setups, eq(schema.setups.exitDrawingId, drawingId)));
}


// Whole-store import replacement (explicit restore only,
// hash- + shape-checked by the caller): replace DB state to
// match the imported files, ids preserved. Watchlist absent
// (older payload) leaves the current list alone; null clears
// the row back to the core seed; a list replaces it.
async function replaceDbFromImport(ctx: Ctx, parsed: ParsedImport) {
  const db = ctx.db<typeof schema>();
  await db.delete(schema.setups).where(mine(schema.setups));
  await db.delete(schema.drawings).where(mine(schema.drawings));
  for (const d of parsed.drawings) await insertImportedDrawing(ctx, d);
  for (const setup of parsed.setups) {
    await insertImportedSetup(ctx, setup);
  }
  if (parsed.lastView) {
    await writeThroughLastView(ctx, parsed.lastView);
  } else {
    await db.delete(schema.lastView).where(mine(schema.lastView));
  }
  if (parsed.indicators) {
    await writeThroughIndicatorPrefs(ctx, parsed.indicators);
  } else {
    await db.delete(schema.indicatorPrefs).where(mine(schema.indicatorPrefs));
  }
  if (parsed.watchlist === null) {
    await db.delete(schema.watchlists).where(mine(schema.watchlists));
  } else if (parsed.watchlist !== undefined) {
    await persistWatchlist(ctx, parsed.watchlist);
  }
}

// Core-derived setup values (status/sizing rules stay in
// core chart_store.py deriveSetup; Epic 7.3).
type SetupValues = Omit<SetupShape, "id" | "createdAt"> & {
  updatedAt: string;
};
async function deriveSetupValues(
  ctx: Ctx,
  args: Record<string, unknown>,
): Promise<SetupValues> {
  const { values } = await store<{ values: SetupValues }>(
    ctx,
    "deriveSetup",
    args,
  );
  return values;
}

// Save a setup copy DB-first: one per (symbol, drawingId),
// update keeps id + createdAt, insert lets the DB allocate.
async function saveSetupDb(
  ctx: Ctx,
  values: SetupValues,
  createdAtEpoch?: number,
): Promise<SetupShape> {
  const db = ctx.db<typeof schema>();
  const { updatedAt: _iso, ...rest } = values;
  const now = new Date();
  const [existing] = await db
    .select()
    .from(schema.setups)
    .where(
      mine(
        schema.setups,
        and(
          eq(schema.setups.symbol, values.symbol),
          eq(schema.setups.drawingId, values.drawingId),
        ),
      ),
    )
    .limit(1);
  if (existing) {
    const [row] = await db
      .update(schema.setups)
      .set({ ...rest, updatedAt: now })
      .where(mine(schema.setups, eq(schema.setups.id, existing.id)))
      .returning();
    if (!row) throw new Error("Setup save failed.");
    return toSetup(row);
  }
  const [row] = await db
    .insert(schema.setups)
    .values({
      ...rest,
      userId: SPACE_USER_ID,
      createdAt: createdAtEpoch
        ? new Date(createdAtEpoch * 1000)
        : now,
      updatedAt: now,
    })
    .returning();
  if (!row) throw new Error("Setup save failed.");
  return toSetup(row);
}


// ---- Startup loaders (Dec 22 2026 double-load fix) ----
// Cold start used to waterfall: getLastView + getIndicatorPrefs
// gated the chart query, then getChart / listDrawings /
// listSetups / listTptSetups landed one by one, each repainting
// its overlay over the already-painted chart (the "double
// load" Tony saw, worst on first open in a new period when
// getChart also refetches candles). getStartup below runs the
// same loaders server-side in one round trip; the client seeds
// the existing query caches from it and paints once, overlays
// included. The individual actions stay for polls/switches.
async function loadLastView(ctx: Ctx) {
  // DB only (Epic 7.4): no shadow-file read or backfill. The
  // live switch compares before/after counts first, so a
  // legacy file-only view is imported explicitly, never
  // silently adopted or dropped.
  const dbView = await readDbLastView(ctx).catch(() => null);
  return dbView ?? { symbol: "ETHUSDT", tf: "1d" as const };
}

async function loadIndicatorPrefs(ctx: Ctx) {
  const toggles = await readDbIndicatorPrefs(ctx).catch(() => null);
  return { toggles };
}

async function readChartCache(
  ctx: Ctx,
  key: string,
  tf: z.infer<typeof tfSchema>,
): Promise<CacheRow | null> {
  let cached: CacheRow | null = null;
  try {
    const { row } = await store<{ row: CacheRow | null }>(
      ctx,
      "cacheGet",
      { key, tf: tf },
    );
    cached = row;
  } catch {
    cached = null;
  }
  if (!cached?.fresh) {
    // Durable DB cache (Dec 22 2026 startup): the file cache
    // lives on the shadow tree and can vanish between
    // invokes, which made repeat opens refetch candles from
    // Bitunix inside the same period. putCache writes every
    // fetched payload here too; a sub-period-fresh DB row serves
    // exactly like a file-cache hit (chartcache.ts mirrors
    // core freshness), an older row stays stale-while-error.
    try {
      const [row] = await ctx
        .db<typeof schema>()
        .select()
        .from(schema.chartCache)
        .where(eq(schema.chartCache.key, key))
        .limit(1);
      if (row) {
        let fresh = false;
        try {
          const parsed = JSON.parse(row.payload) as {
            dataset?: { data?: { time: string | number }[] };
          };
          fresh = cachedChartFresh(
            tf,
            row.asOf.getTime(),
            parsed.dataset?.data ?? [],
            Date.now(),
          );
        } catch {
          fresh = false;
        }
        if (fresh || !cached) {
          cached = {
            payload: row.payload,
            asOfMs: row.asOf.getTime(),
            fresh,
          };
        }
      }
    } catch {
      // DB cache is an optimization; the file cache / fetch
      // path below still answers.
    }
  }
  return cached;
}

async function writeChartCache(ctx: Ctx, key: string, text: string) {
  try {
    await store(ctx, "cachePut", { key, payload: text });
  } catch {
    // Cache is regenerable; a failed write never fails the
    // chart Tony is looking at.
  }
  try {
    // Durable copy (see the DB-cache read above), bounded
    // like the file cache: 50 rows, oldest-fetch eviction.
    const db = ctx.db<typeof schema>();
    const now = new Date();
    await db
      .insert(schema.chartCache)
      .values({ key, payload: text, asOf: now })
      .onConflictDoUpdate({
        target: schema.chartCache.key,
        set: { payload: text, asOf: now },
      });
    const rows = await db
      .select({ key: schema.chartCache.key })
      .from(schema.chartCache)
      .orderBy(desc(schema.chartCache.asOf));
    for (const extra of rows.slice(50)) {
      await db
        .delete(schema.chartCache)
        .where(eq(schema.chartCache.key, extra.key));
    }
  } catch {
    // Same: never fail the chart over a cache write.
  }
}

// Core's starting five, memoized per process (never changes).
let seedMemo: Promise<string[]> | null = null;
function coreSeed(ctx: Ctx): Promise<string[]> {
  if (!seedMemo) {
    seedMemo = ctx
      .executePrivileged(privileged.coreWatchlist, { user: SPACE_USER_ID })
      .then((r) => r.symbols)
      .catch((e) => {
        seedMemo = null;
        throw e;
      });
  }
  return seedMemo;
}

// W1: DB row present = user's list; no row = core seed.
// An empty persisted array stays empty (never re-seed).
async function watchlistSymbols(ctx: Ctx): Promise<string[]> {
  const [row] = await ctx
    .db<typeof schema>()
    .select()
    .from(schema.watchlists)
    .where(mine(schema.watchlists))
    .limit(1);
  if (row) {
    try {
      const parsed = JSON.parse(row.symbols);
      if (Array.isArray(parsed)) return parsed;
    } catch { /* corrupt row: fall through to seed */ }
  }
  return coreSeed(ctx);
}

// Old tabs still read favorites off chart responses. Added after
// the shared cache, never in it; a failure means an empty pane
// there, never a failed chart.
function legacyFavorites(ctx: Ctx): Promise<string[]> {
  return watchlistSymbols(ctx).catch(() => []);
}

// W1: persist a watchlist (upsert).
async function persistWatchlist(ctx: Ctx, symbols: string[]) {
  const now = new Date();
  await ctx
    .db<typeof schema>()
    .insert(schema.watchlists)
    .values({
      userId: SPACE_USER_ID,
      symbols: JSON.stringify(symbols),
      updatedAt: now,
    })
    .onConflictDoUpdate({
      target: schema.watchlists.userId,
      set: { symbols: JSON.stringify(symbols), updatedAt: now },
    });
}

async function loadChart(ctx: Ctx, args: ChartArgs) {
  // Start the (memoized) watchlist call beside the chart load so
  // the first load of a process does not wait for it serially.
  const favorites = legacyFavorites(ctx);
  const chart = await loadChartWith(
    {
      readCache: (key, tf) => readChartCache(ctx, key, tf),
      writeCache: (key, payload) => writeChartCache(ctx, key, payload),
      runCore: (req) => ctx.executePrivileged(privileged.coreChart, req),
    },
    args,
  );
  return { ...chart, favorites: await favorites };
}

async function loadTptSetups(ctx: Ctx) {
  try {
    const { setups, unreadable, generatedAt, sourceHash, trigger } =
      await ctx.executePrivileged(privileged.tptSetups, {});
    return {
      setups,
      unreadable,
      asOf: new Date().toISOString(),
      source: "files" as const,
      generatedAt,
      sourceHash,
      trigger,
      error: null,
    };
  } catch (filesError) {
    // Host has no $TPT_HOME/setups (shadow home): fall back
    // to the mirrored contents, formatted by the same
    // reader. asOf is the import time, never dressed up as
    // a fresh file read.
    const [mirror] = await ctx
      .db<typeof schema>()
      .select()
      .from(schema.tptSetupsMirror)
      .where(mine(schema.tptSetupsMirror, eq(schema.tptSetupsMirror.id, 1)))
      .limit(1);
    if (mirror) {
      try {
        const parsed = z
          .object({
            setups: z.array(tptSetupSchema),
            unreadable: z.number(),
            // Freshness metadata (ADR-0028). Optional so a
            // mirror imported before the contract still
            // serves, labeled unknown/STALE by the pane
            // from the nulls, never dressed up as fresh.
            generatedAt: z.string().nullable().optional(),
            sourceHash: z.string().nullable().optional(),
            trigger: z.string().nullable().optional(),
          })
          .parse(JSON.parse(mirror.payload));
        return {
          setups: parsed.setups,
          unreadable: parsed.unreadable,
          asOf: mirror.importedAt.toISOString(),
          source: "mirror" as const,
          generatedAt: parsed.generatedAt ?? null,
          sourceHash: parsed.sourceHash ?? null,
          trigger: parsed.trigger ?? null,
          error: null,
        };
      } catch {
        // Corrupt mirror row: fall through to the files
        // error below rather than serving half a list.
      }
    }
    const detail =
      filesError instanceof Error ? filesError.message : String(filesError);
    return {
      setups: [],
      unreadable: 0,
      asOf: new Date().toISOString(),
      source: "none" as const,
      generatedAt: null,
      sourceHash: null,
      trigger: null,
      error: `${detail} No mirrored setups yet; sync TPT setups to bridge them from the VM.`,
    };
  }
}

async function loadDrawings(ctx: Ctx, symbol: string) {
  // DB rows only: a stale drawings.json cannot resurrect a
  // deleted drawing or overwrite another one (Epic 7.2/7.4).
  const rows = await ctx
    .db<typeof schema>()
    .select()
    .from(schema.drawings)
    .where(mine(schema.drawings, eq(schema.drawings.symbol, symbol)))
    .orderBy(asc(schema.drawings.id));
  return { drawings: dbTruthRows(rows.map(toDrawing)) };
}

async function loadSetups(ctx: Ctx, symbol: string) {
  const rows = await ctx
    .db<typeof schema>()
    .select()
    .from(schema.setups)
    .where(mine(schema.setups, eq(schema.setups.symbol, symbol)))
    .orderBy(asc(schema.setups.id));
  return { setups: dbTruthRows(rows.map(toSetup)) };
}

// Render the export files from the DB snapshot (core owns
// the file format; Epic 7.4/7.5). Watchlist always present:
// symbols null = no persisted row.
type ExportResult = {
  store: string;
  chartDir: string;
  exportedAt: string;
  files: Record<
    "drawings.json" | "setups.json" | "prefs.json" | "watchlist.json",
    { content: string; sha256: string; bytes: number }
  >;
  drawings: number;
  setups: number;
  watchlist: number | null;
  migratedFromSpaceDb: { drawings: number; setups: number };
};
async function renderDbExport(ctx: Ctx): Promise<ExportResult> {
  const snapshot = await dbSnapshot(ctx);
  return store<ExportResult>(
    ctx,
    "renderExport",
    snapshot as unknown as Record<string, unknown>,
  );
}

async function dbStatus(ctx: Ctx) {
  const [snapshot, exported, cacheRows] = await Promise.all([
    dbSnapshot(ctx),
    renderDbExport(ctx),
    ctx.db<typeof schema>().select({ key: schema.chartCache.key })
      .from(schema.chartCache),
  ]);
  return {
    chartDir: "space-db",
    drawings: exported.drawings,
    setups: exported.setups,
    cacheRows: cacheRows.length,
    lastView: snapshot.lastView,
    indicatorsSaved: snapshot.indicators !== null,
    migratedFromSpaceDb: exported.migratedFromSpaceDb,
    files: {
      "drawings.json": true,
      "setups.json": true,
      "prefs.json": true,
      "watchlist.json": true,
      "cache.db": cacheRows.length > 0,
    },
    hashes: {
      "drawings.json": exported.files["drawings.json"].sha256,
      "setups.json": exported.files["setups.json"].sha256,
      "prefs.json": exported.files["prefs.json"].sha256,
      "watchlist.json": exported.files["watchlist.json"].sha256,
    },
  };
}

export const Actions = {
  getLastView: defineAction({
    description:
      "Returns the last ticker and timeframe Tony was on, restored on open instead of resetting to ETH 1d (defaults ETHUSDT 1d before the first save). Space DB only; prefs.json is an export, never read back.",
    request: z.object({}),
    response: z.object({ symbol: z.string(), tf: tfSchema }),
    async handler(ctx) {
      return loadLastView(ctx);
    },
  }),

  saveLastView: defineAction({
    description:
      "Saves the ticker and timeframe Tony just switched to, in the Space DB, so the chart reopens where he left it.",
    request: z.object({ symbol: symbolSchema, tf: tfSchema }),
    response: z.object({ symbol: z.string(), tf: tfSchema }),
    async handler(ctx, args) {
      // No push: another open chart keeps its view, never yanked.
      // DB only (Epic 7.4); prefs.json is export, not a copy
      // maintained on every save.
      await writeThroughLastView(ctx, args);
      return args;
    },
  }),

  getIndicatorPrefs: defineAction({
    description:
      "Returns Tony's saved indicator toggle set (Midpoints/Opens/FVG/Trends/Positions/P&L), restored on open; null before the first flip, meaning core defaults. Space DB only; prefs.json is an export, never read back.",
    request: z.object({}),
    response: z.object({ toggles: togglesSchema.partial().nullable() }),
    async handler(ctx) {
      return loadIndicatorPrefs(ctx);
    },
  }),

  getStartup: defineAction({
    description:
      "One-round-trip cold start: last ticker/timeframe, indicator prefs, that view's chart payload, its drawings and setup copies, and the TPT setup overlay, loaded server-side in parallel so the chart paints once with overlays instead of waterfalling through six actions. A failed piece comes back null and the client falls back to that piece's own action.",
    privileged: [
      privileged.coreChart,
      privileged.coreWatchlist,
      privileged.chartStore,
      privileged.tptSetups,
    ],
    request: z.object({}),
    response: z.object({
      symbol: z.string(),
      tf: tfSchema,
      toggles: togglesSchema.partial().nullable(),
      chart: chartResponseSchema.nullable(),
      drawings: z
        .object({ drawings: z.array(drawingSchema) })
        .nullable(),
      setups: z.object({ setups: z.array(setupSchema) }).nullable(),
      tptSetups: tptSetupsResponseSchema.nullable(),
    }),
    async handler(ctx) {
      const [view, prefs] = await Promise.all([
        loadLastView(ctx),
        loadIndicatorPrefs(ctx),
      ]);
      const indicators = startupIndicatorGroups(prefs.toggles);
      // allSettled: one failing piece (e.g. Bitunix refusing
      // with no cache) must not sink the rest of startup; the
      // client seeds what landed and its per-piece queries
      // fetch/retry the nulls exactly as before.
      const [chart, drawings, setups, tptSetups] =
        await Promise.allSettled([
          loadChart(ctx, {
            symbol: view.symbol,
            tf: view.tf,
            force: false,
            indicators,
          }),
          loadDrawings(ctx, view.symbol),
          loadSetups(ctx, view.symbol),
          loadTptSetups(ctx),
        ]);
      const settled = <T,>(r: PromiseSettledResult<T>): T | null =>
        r.status === "fulfilled" ? r.value : null;
      return {
        symbol: view.symbol,
        tf: view.tf,
        toggles: prefs.toggles,
        chart: settled(chart),
        drawings: settled(drawings),
        setups: settled(setups),
        tptSetups: settled(tptSetups),
      };
    },
  }),

  saveIndicatorPrefs: defineAction({
    description:
      "Saves the full indicator toggle set Tony just flipped to, in the Space DB, so it restores on the next open.",
    // Partial accepted (Epic 9.4): a tab opened before a new
    // checkbox shipped saves without that key; merging over
    // the stored set keeps the new toggle's saved value.
    request: togglesSchema.partial(),
    response: z.object({ toggles: togglesSchema.partial() }),
    async handler(ctx, args) {
      // No push, like saveLastView: another open chart keeps
      // its toggles until reopened, never yanked mid-view.
      // Client saves serialize latest-wins (App.tsx).
      const stored = await readDbIndicatorPrefs(ctx);
      const toggles = { ...stored, ...args };
      await writeThroughIndicatorPrefs(ctx, toggles);
      return { toggles };
    },
  }),

  getChart: defineAction({
    description:
      "Runs the core chart engine ({{TPT_DIR}}/chart/core/analysis_chart.py) for a symbol/timeframe and returns its dataset (candles with live bar, only the selected indicator groups computed: FVGs, trend candidates, defended opens, theme), serving the last good cache from $TPT_HOME/chart/cache.db labeled stale if the engine or Bitunix fails. A toggle-on computes just the missing group from cached bars.",
    privileged: [
      privileged.coreChart,
      privileged.coreWatchlist,
      privileged.chartStore,
    ],
    request: z.object({
      symbol: symbolSchema,
      tf: tfSchema,
      force: z.boolean().optional(),
      // Selected server indicator groups; only these compute.
      // Absent = defaults (fvg+opens; trends off).
      indicators: z
        .array(z.enum(["fvg", "trends", "opens"]))
        .optional(),
    }),
    response: chartResponseSchema,
    async handler(ctx, args) {
      return loadChart(ctx, args);
    },
  }),

  getChartHistory: defineAction({
    description:
      "Chunked history prepend (Tony Dec 21 2026): fetches the older 180-bar chunk before the oldest loaded bar via core history_payload (Bitunix endTime), merges/dedupes with the loaded rows, computes only the selected indicator groups over the merged set (trends over the latest core window, debounced client-side), and returns the merged dataset plus added/exhausted/capped metadata. before=null recomputes the loaded rows only (toggle/bar-close with history loaded, no fetch).",
    privileged: [privileged.coreChart, privileged.coreWatchlist],
    request: z.object({
      symbol: symbolSchema,
      tf: tfSchema,
      before: z.number().int().positive().nullable(),
      indicators: z.array(z.enum(["fvg", "trends", "opens"])),
      rows: z.array(candleSchema).min(1).max(2200),
    }),
    response: z.object({
      symbol: z.string(),
      tf: tfSchema,
      dataset: datasetSchema,
      theme: themeSchema,
      // Old tabs only, same as chartResponseSchema.
      favorites: z.array(z.string()).optional(),
      precision: z.number().int().min(0).max(12),
      asOf: z.string(),
      stale: z.boolean(),
      error: z.string().nullable(),
      history: historySchema,
    }),
    async handler(ctx, args) {
      try {
        const result = await ctx.executePrivileged(
          privileged.coreChart,
          {
            symbol: args.symbol,
            tf: args.tf,
            limit: HISTORY_CHUNK,
            indicators: args.indicators,
            rows: args.rows,
            ...(args.before ? { before: args.before } : {}),
          },
        );
        const oldest = args.rows[0];
        const oldestEpoch =
          typeof oldest?.time === "number"
            ? oldest.time
            : Math.floor(Date.parse(String(oldest?.time)) / 1000);
        return {
          symbol: args.symbol,
          tf: args.tf,
          dataset: result.dataset,
          theme: result.theme,
          favorites: await legacyFavorites(ctx),
          precision: result.precision,
          asOf: new Date().toISOString(),
          stale: false,
          error: null,
          history: result.history ?? {
            added: 0,
            before: args.before ?? oldestEpoch,
            oldestEpoch,
            loaded: result.dataset.data.length,
            exhausted: false,
            capped: result.dataset.data.length >= 1980,
          },
        };
      } catch (e) {
        throw new Error(
          friendlyUpstreamError(
            e,
            `Couldn't load older ${args.symbol} ${args.tf} history.`,
          ),
        );
      }
    },
  }),

  getWatchlist: defineAction({
    description:
      "Returns the current user's watchlist symbols in display order. DB row present = user's real list; no row = core's starting five (seed). An empty persisted list stays empty (never re-seed).",
    privileged: [privileged.coreWatchlist],
    request: z.object({}),
    response: watchlistSchema,
    async handler(ctx) {
      return { symbols: await watchlistSymbols(ctx) };
    },
  }),

  updateWatchlist: defineAction({
    description:
      "Applies an add/remove/move op to the current user's watchlist, reading the latest stored list (or seed if none), applying the op, and persisting. Two devices cannot overwrite each other: each op reads the DB first. add: dedupe + cap 50 (no-op past cap). remove: absent no-op. move: clamp toIndex, absent no-op.",
    privileged: [privileged.coreWatchlist],
    request: z.union([
      z.object({ op: z.literal("add"), symbol: symbolSchema }),
      z.object({ op: z.literal("remove"), symbol: symbolSchema }),
      z.object({
        op: z.literal("move"),
        symbol: symbolSchema,
        toIndex: z.number().int(),
      }),
    ]),
    response: watchlistSchema,
    async handler(ctx, args) {
      const current = await watchlistSymbols(ctx);
      const next = applyWatchlistOp(current, args as WatchlistOp);
      await persistWatchlist(ctx, next);
      ctx.invalidateQueries({ queryKey: ["watchlist"] });
      return { symbols: next };
    },
  }),

  searchSymbols: defineAction({
    description:
      "Searches all Bitunix tickers in the core catalog (futures OPEN merged with spot open, ~895 symbols, favorites ranked first, then exact/prefix matches, spot before futures-only) and returns core-ranked results with name, price precision, and spot/futures flags; empty query returns Favorites, and a catalog failure returns the error with no results so the pane keeps Favorites.",
    privileged: [privileged.coreSearch],
    request: z.object({ query: z.string().max(30) }),
    response: z.object({
      results: z.array(catalogEntrySchema),
      total: z.number().int().nonnegative(),
      favorites: z.array(z.string()),
      count: z.number().int().nonnegative(),
      stale: z.boolean(),
      error: z.string().nullable(),
      asOf: z.string().nullable(),
    }),
    async handler(ctx, args) {
      try {
        const catalog = await ctx.executePrivileged(
          privileged.coreSearch,
          args,
        );
        // Core's catalog error is a raw fetch exception on a
        // stale/partial serve; same plain-words rule as the
        // chart (never urllib in the pane).
        return catalog.error
          ? { ...catalog, error: friendlyUpstreamError(catalog.error) }
          : catalog;
      } catch (e) {
        return {
          results: [],
          total: 0,
          favorites: [],
          count: 0,
          stale: true,
          error: friendlyUpstreamError(e),
          asOf: null,
        };
      }
    },
  }),

  getLivePrice: defineAction({
    description:
      "Returns the minimal 1s live tick for a symbol (core live_tick: Bitunix last price only, plus the single latest closed 30m bar when reconcile is set once per 30m close) so the forming candle updates without refetching the full chart; a failed tick returns price null with the error instead of a 500, and the client pauses while hidden and backs off on errors.",
    privileged: [privileged.coreLivePrice],
    request: z.object({ symbol: symbolSchema, reconcile: z.boolean() }),
    response: z.object({
      symbol: z.string(),
      price: z.number().positive().nullable(),
      sub: candleSchema.nullable(),
      asOf: z.string(),
      error: z.string().nullable(),
    }),
    async handler(ctx, args) {
      try {
        const tick = await ctx.executePrivileged(privileged.coreLivePrice, args);
        return {
          symbol: args.symbol,
          price: tick.price,
          sub: tick.sub,
          asOf: new Date().toISOString(),
          error: null,
        };
      } catch (e) {
        // Bitunix refusing a tick (403, timeout) is a stale
        // candle for a few seconds, not a server error: the
        // client treats price null as a failed tick and backs
        // off, same cadence as before, no 500 in the console.
        return {
          symbol: args.symbol,
          price: null,
          sub: null,
          asOf: new Date().toISOString(),
          error: friendlyUpstreamError(e),
        };
      }
    },
  }),

  getPrices: defineAction({
    description:
      "Returns last prices for up to 50 symbols, fetched together in one core process (core prices: a few at a time, one overall deadline). A failed, unknown, or futures-only symbol is null and never fails the rest. For the watchlist price column (W4).",
    privileged: [privileged.corePrices],
    request: z.object({ symbols: z.array(symbolSchema).min(1).max(50) }),
    response: pricesSchema,
    async handler(ctx, args) {
      const { prices } = await ctx.executePrivileged(
        privileged.corePrices,
        args,
      );
      return { prices, asOf: new Date().toISOString() };
    },
  }),

  listTptSetups: defineAction({
    description:
      "Lists Tony's active TPT setups (watching/retry/live) for the ellipsis management pane and the automatic chart overlay (ADR-0029: each row carries entry/TP/SL/exit geometry, no size or P&L), read-only: straight from the TPT setup files under $TPT_HOME/setups when the host can see them, else from the agent-mirrored setup rows in the Space DB (host and VM filesystems are separate), labeled mirrored with the import time plus generatedAt/sourceHash/trigger freshness metadata (ADR-0028; null on a pre-contract mirror, which the pane and chart label STALE/unknown, never fresh); no files and no mirror returns an empty list with the error so the pane tools still work.",
    privileged: [privileged.tptSetups],
    request: z.object({}),
    response: tptSetupsResponseSchema,
    async handler(ctx) {
      return loadTptSetups(ctx);
    },
  }),

  importTptSetups: defineAction({
    description:
      "Mirrors Tony's active TPT setup rows (formatted on the VM from $TPT_HOME/setups by scripts/tpt_setups_rows.py with TPT's journal helpers, passed verbatim including per-row overlay geometry, ADR-0029, and generated_at/source_hash/trigger freshness metadata, ADR-0028) into the Space DB so listTptSetups can show them in Manage and paint them on the chart on the host, whose filesystem cannot see the VM setup files; display only, never writes setup files or places trades. A payload without the metadata still imports (back-compat) and is labeled STALE/unknown by the pane.",
    request: z.object({
      setups: z.array(tptSetupSchema).max(200),
      unreadable: z.number().int().nonnegative(),
      generated_at: z.string().max(64).nullable().optional(),
      source_hash: z
        .string()
        .regex(/^[0-9a-f]{64}$/)
        .nullable()
        .optional(),
      trigger: z.string().max(32).nullable().optional(),
      // Camel aliases, coalesced below, so an agent that
      // re-keys the rows payload cannot drop the metadata.
      generatedAt: z.string().max(64).nullable().optional(),
      sourceHash: z
        .string()
        .regex(/^[0-9a-f]{64}$/)
        .nullable()
        .optional(),
    }),
    response: z.object({
      imported: z.number(),
      asOf: z.string(),
      generatedAt: z.string().nullable(),
      sourceHash: z.string().nullable(),
      trigger: z.string().nullable(),
    }),
    async handler(ctx, args) {
      const now = new Date();
      const generatedAt = args.generated_at ?? args.generatedAt ?? null;
      const sourceHash = args.source_hash ?? args.sourceHash ?? null;
      const trigger = args.trigger ?? null;
      const payload = JSON.stringify({
        setups: args.setups,
        unreadable: args.unreadable,
        generatedAt,
        sourceHash,
        trigger,
      });
      await ctx
        .db<typeof schema>()
        .insert(schema.tptSetupsMirror)
        .values({ id: 1, userId: SPACE_USER_ID, payload, importedAt: now })
        .onConflictDoUpdate({
          target: schema.tptSetupsMirror.id,
          set: { payload, importedAt: now },
        });
      ctx.invalidateQueries({ queryKey: ["tptSetups"] });
      return {
        imported: args.setups.length,
        asOf: now.toISOString(),
        generatedAt,
        sourceHash,
        trigger,
      };
    },
  }),

  requestTptSetupsSync: defineAction({
    description:
      "Asks Tony's agent to mirror the current TPT setups from the VM into the Space now (rows script over $TPT_HOME/setups, then importTptSetups, verifying the imported sourceHash matches the rows source_hash), so the Manage pane list and chart overlay match the real setups. Fired manually from the pane and automatically once when the chart or pane sees a stale mirror (ADR-0028/0029); server-side dedupe keeps one task in flight.",
    request: z.object({}),
    response: z.object({
      requested: z.boolean(),
      error: z.string().nullable(),
    }),
    async handler(ctx) {
      const result = await ctx.agent.spawnTask(
        [
          "TPT setups mirror sync (Space slug: chart). The Space",
          "host filesystem cannot see the VM's",
          "{{TPT_HOME}}/setups, so the Manage pane",
          "reads setup files mirrored into the Space DB and paints them as the chart overlay. Steps:",
          "1) Run: python3",
          "{{SPACE_DIR}}/scripts/tpt_setups_rows.py",
          "--trigger auto",
          "2) Invoke the chart Space action importTptSetups",
          "with that script's JSON output as its args, verbatim",
          "(generated_at/source_hash/trigger included).",
          "3) Invoke listTptSetups and verify its sourceHash",
          "matches the rows script's source_hash exactly; report",
          "the source, the hash, generatedAt, and each setup's",
          "symbol and status. A hash mismatch is a failed sync:",
          "report it, never call the mirror fresh. Never edit",
          "setup files during sync; this bridge is display-only.",
        ].join(" "),
        { dedupeKey: "chart-tpt-setups-sync" },
      );
      return result.ok
        ? { requested: true, error: null }
        : { requested: false, error: result.error };
    },
  }),

  getChartStoreStatus: defineAction({
    description:
      "Reports the Space DB chart counts (drawings/setups/watchlist, cache rows) and the export file hashes rendered from the DB for the Manage pane; a failure returns the error so the pane tools still work.",
    privileged: [privileged.chartStore],
    request: z.object({}),
    response: z.object({
      status: storeStatusSchema.nullable(),
      error: z.string().nullable(),
    }),
    async handler(ctx) {
      try {
        return { status: await dbStatus(ctx), error: null };
      } catch (e) {
        return {
          status: null,
          error: e instanceof Error ? e.message : String(e),
        };
      }
    },
  }),

  migrateChartStore: defineAction({
    description:
      "Legacy Manage-pane action, now a no-op status read: the Space DB is already the truth (Epic 7), files are rendered on export, and there is no seed/migration left to run. Returns the DB counts.",
    privileged: [privileged.chartStore],
    request: z.object({}),
    response: z.object({ status: storeStatusSchema }),
    async handler(ctx) {
      return { status: await dbStatus(ctx) };
    },
  }),

  exportChartFiles: defineAction({
    description:
      "Renders drawings.json/setups.json/prefs.json/watchlist.json contents plus sha256 hashes from the Space DB (the only truth) so the agent can write and verify the mirror in the real {{TPT_HOME}}/chart on the VM (host and VM filesystems are separate; cache.db is regenerable and never mirrored). Watchlist symbols null means no persisted list (core seed).",
    privileged: [privileged.chartStore],
    request: z.object({}),
    response: z.object({
      store: z.string(),
      chartDir: z.string(),
      exportedAt: z.string(),
      files: z.object({
        "drawings.json": mirrorFileSchema,
        "setups.json": mirrorFileSchema,
        "prefs.json": mirrorFileSchema,
        "watchlist.json": mirrorFileSchema,
      }),
      drawings: z.number(),
      setups: z.number(),
      watchlist: z.number().nullable(),
      migratedFromSpaceDb: z
        .object({
          drawings: z.number(),
          setups: z.number(),
        })
        .nullable(),
    }),
    async handler(ctx) {
      return renderDbExport(ctx);
    },
  }),

  importChartFiles: defineAction({
    description:
      "Explicit restore: replaces Space DB chart state with VM mirror drawings/setups/prefs (watchlist optional; absent leaves the current list alone), ids preserved, all-or-nothing, only when the current DB export hashes still match the supplied base hashes from the last sync manifest; divergence or a malformed file refuses and overwrites nothing.",
    privileged: [privileged.chartStore],
    request: z.object({
      files: z.object({
        "drawings.json": z.string(),
        "setups.json": z.string(),
        "prefs.json": z.string(),
        "watchlist.json": z.string().optional(),
      }),
      baseHashes: mirrorHashesSchema,
    }),
    response: z.object({
      hashes: mirrorHashesSchema,
      drawings: z.number(),
      setups: z.number(),
    }),
    async handler(ctx, args) {
      // Shape-check first: a malformed file changes nothing.
      const parsed = validateImportFiles(args.files);
      const current = await renderDbExport(ctx);
      const names = Object.keys(args.files) as (keyof typeof args.files)[];
      const diverged = names.filter(
        (name) =>
          current.files[name].sha256 !== args.baseHashes[name],
      );
      if (diverged.length) {
        throw new Error(
          `Chart data changed in the Space DB since the last sync (${diverged.join(", ")}); import refused, nothing overwritten. Export and reconcile first.`,
        );
      }
      await replaceDbFromImport(ctx, parsed);
      const after = await renderDbExport(ctx);
      ctx.invalidateQueries();
      return {
        hashes: Object.fromEntries(
          names.map((name) => [name, after.files[name].sha256]),
        ) as z.infer<typeof mirrorHashesSchema>,
        drawings: after.drawings,
        setups: after.setups,
      };
    },
  }),

  requestChartMirrorSync: defineAction({
    description:
      "Asks Tony's agent to mirror the host chart files into the real {{TPT_HOME}}/chart now (export, hash-verified write via core chart_sync.py, explicit import if the VM mirror is ahead, conflict surfaced never overwritten).",
    request: z.object({}),
    response: z.object({
      requested: z.boolean(),
      error: z.string().nullable(),
    }),
    async handler(ctx) {
      // The write to the VM filesystem is agent-only work; the
      // action itself cannot cross the host/VM split. Message
      // carries the slug and the deterministic script protocol,
      // no chart contents.
      const result = await ctx.agent.spawnTask(
        [
          "Chart mirror sync (Space slug: chart). The Space host",
          "filesystem is separate from the VM, so chart",
          "drawings/setups/prefs reach the real",
          "{{TPT_HOME}}/chart only through this",
          "explicit sync. Steps:",
          "1) Invoke the chart Space action exportChartFiles.",
          "2) Pipe its JSON result on stdin to:",
          "python3 {{TPT_DIR}}/chart/core/chart_sync.py apply-export",
          "3) Status synced or up-to-date: done; report the",
          "drawing/setup counts and short file hashes.",
          "4) Status vm-ahead: run",
          "python3 {{TPT_DIR}}/chart/core/chart_sync.py import-payload,",
          "invoke importChartFiles with that JSON as its args,",
          "then repeat steps 1-2 to refresh the sync manifest.",
          "5) Status conflict or error: overwrite nothing; tell",
          "Tony exactly which files diverged.",
          "Never hand-edit mirror files during sync. cache.db is",
          "regenerable and never mirrored.",
        ].join(" "),
        { dedupeKey: "chart-mirror-sync" },
      );
      return result.ok
        ? { requested: true, error: null }
        : { requested: false, error: result.error };
    },
  }),

  listDrawings: defineAction({
    description:
      "Lists saved Horizontal Ray and Trend Ray drawings for a symbol from the Space DB (the only truth; drawings.json is an export), anchors as time+price, oldest first.",
    request: z.object({ symbol: symbolSchema }),
    response: z.object({ drawings: z.array(drawingSchema) }),
    async handler(ctx, args) {
      return loadDrawings(ctx, args.symbol);
    },
  }),

  createDrawing: defineAction({
    description:
      "Saves one hand-drawn Horizontal Ray (one anchor) or Trend Ray (two anchors) for a symbol in the Space DB, which allocates the id.",
    request: z.object({
      symbol: symbolSchema,
      type: z.enum(["h", "t"]),
      a: anchorSchema,
      b: anchorSchema.nullable(),
    }),
    response: z.object({ drawing: drawingSchema }),
    async handler(ctx, args) {
      if (args.type === "t" && !args.b) {
        throw new Error("Trend Ray needs two anchors.");
      }
      const drawing = await insertDrawingDb(
        ctx,
        args.symbol,
        args.type,
        args.a.time,
        args.a.price,
        args.b?.time ?? null,
        args.b?.price ?? null,
      );
      ctx.invalidateQueries({ queryKey: ["drawings", args.symbol] });
      return { drawing };
    },
  }),

  // Agent markup (Dec 21 2026): one call, sequential DB
  // creates (unique ids), exact-price horizontals already on
  // the symbol are kept, never duplicated, so a retry is safe.
  createHorizontalLevels: defineAction({
    description:
      "Saves horizontal rays at the given prices for a symbol in one call, anchored at aTime, skipping exact-price horizontals that already exist so retries never duplicate a level.",
    request: z.object({
      symbol: symbolSchema,
      aTime: z.number().finite().positive(),
      prices: z.array(z.number().finite().positive()).min(1).max(20),
    }),
    response: z.object({
      drawings: z.array(drawingSchema),
      created: z.number().int().nonnegative(),
    }),
    async handler(ctx, args) {
      const rows = await ctx
        .db<typeof schema>()
        .select()
        .from(schema.drawings)
        .where(mine(schema.drawings, eq(schema.drawings.symbol, args.symbol)))
        .orderBy(asc(schema.drawings.id));
      const existing = new Set(
        rows.filter((r) => r.type === "h").map((r) => r.aPrice),
      );
      const made: DrawingShape[] = [];
      for (const price of args.prices) {
        if (existing.has(price)) continue;
        const drawing = await insertDrawingDb(
          ctx,
          args.symbol,
          "h",
          args.aTime,
          price,
          null,
          null,
        );
        existing.add(price);
        made.push(drawing);
      }
      ctx.invalidateQueries({ queryKey: ["drawings", args.symbol] });
      return { drawings: made, created: made.length };
    },
  }),

  updateDrawing: defineAction({
    description:
      "Moves a saved drawing's anchors after a drag in the Space DB, keeping its symbol and type.",
    request: z.object({
      id: z.number().int().positive(),
      a: anchorSchema,
      b: anchorSchema.nullable(),
    }),
    response: z.object({ drawing: drawingSchema }),
    async handler(ctx, args) {
      const [row] = await ctx
        .db<typeof schema>()
        .update(schema.drawings)
        .set({
          aTime: args.a.time,
          aPrice: args.a.price,
          bTime: args.b?.time ?? null,
          bPrice: args.b?.price ?? null,
          updatedAt: new Date(),
        })
        .where(mine(schema.drawings, eq(schema.drawings.id, args.id)))
        .returning();
      if (!row) throw new Error("That drawing no longer exists.");
      const drawing = toDrawing(row);
      ctx.invalidateQueries({
        queryKey: ["drawings", drawing.symbol],
      });
      return { drawing };
    },
  }),

  deleteDrawing: defineAction({
    description:
      "Deletes one saved drawing by id from the Space DB, cascading to its setup copy and clearing it as an exit line.",
    request: z.object({ id: z.number().int().positive() }),
    response: z.object({ ok: z.boolean(), remaining: z.number() }),
    async handler(ctx, args) {
      const db = ctx.db<typeof schema>();
      const [row] = await db
        .select()
        .from(schema.drawings)
        .where(mine(schema.drawings, eq(schema.drawings.id, args.id)))
        .limit(1);
      if (!row) return { ok: false, remaining: 0 };
      await db
        .delete(schema.drawings)
        .where(mine(schema.drawings, eq(schema.drawings.id, args.id)));
      await deleteDbSetupsForDrawing(ctx, args.id);
      const remainingRows = await db
        .select({ id: schema.drawings.id })
        .from(schema.drawings)
        .where(mine(schema.drawings, eq(schema.drawings.symbol, row.symbol)));
      ctx.invalidateQueries({
        queryKeys: [
          ["drawings", row.symbol],
          ["setups", row.symbol],
        ],
      });
      return { ok: true, remaining: remainingRows.length };
    },
  }),

  clearDrawings: defineAction({
    description:
      "Removes all saved drawings for a symbol (Remove X drawings) from the Space DB, with their setup copies.",
    request: z.object({ symbol: symbolSchema }),
    response: z.object({ removed: z.number() }),
    async handler(ctx, args) {
      const db = ctx.db<typeof schema>();
      const rows = await db
        .select({ id: schema.drawings.id })
        .from(schema.drawings)
        .where(mine(schema.drawings, eq(schema.drawings.symbol, args.symbol)));
      for (const r of rows) await deleteDbSetupsForDrawing(ctx, r.id);
      await db
        .delete(schema.setups)
        .where(mine(schema.setups, eq(schema.setups.symbol, args.symbol)));
      await db
        .delete(schema.drawings)
        .where(mine(schema.drawings, eq(schema.drawings.symbol, args.symbol)));
      ctx.invalidateQueries({
        queryKeys: [
          ["drawings", args.symbol],
          ["setups", args.symbol],
        ],
      });
      return { removed: rows.length };
    },
  }),

  listSetups: defineAction({
    description:
      "Lists saved watching/live chart setup copies for a symbol from the Space DB, each tied to its drawing so reanchoring the line updates the setup overlay.",
    request: z.object({ symbol: symbolSchema }),
    response: z.object({ setups: z.array(setupSchema) }),
    async handler(ctx, args) {
      return loadSetups(ctx, args.symbol);
    },
  }),

  saveSetup: defineAction({
    description:
      "Saves or updates the chart-local watching/live setup copy on a drawing in the Space DB (direction, trigger, spot quantity or futures margin+leverage, TP/SL, exit line or price); core derives status/sizing, the DB allocates the id; never places a trade.",
    privileged: [privileged.chartStore],
    request: z.object({
      symbol: symbolSchema,
      drawingId: z.number().int().positive(),
      direction: z.enum(["long", "short"]),
      trigger: z.enum(["close", "line_limit", "market"]),
      tf: tfSchema,
      lineTf: tfSchema,
      tp: z.number().positive().nullable(),
      sl: z.number().positive().nullable(),
      instrument: z.enum(["spot", "futures"]),
      size: z.number().positive().nullable(),
      margin: z.number().positive().nullable(),
      leverage: z.number().positive().nullable(),
      category: z.enum(["thesis", "reps"]),
      entryPrice: z.number().positive().nullable(),
      entryTime: z.number().finite().nullable(),
      exitDrawingId: z.number().int().positive().nullable(),
      exitPrice: z.number().positive().nullable(),
      maxWait: z
        .string()
        .regex(/^(\d+ (months?|weeks?|days?|hours?|minutes?))( \d+ (months?|weeks?|days?|hours?|minutes?))*$/)
        .nullable(),
      createdAt: z.number().positive().finite().optional(),
    }),
    response: z.object({ setup: setupSchema }),
    async handler(ctx, args) {
      const { createdAt, ...rest } = args;
      const values = await deriveSetupValues(ctx, rest);
      const setup = await saveSetupDb(ctx, values, createdAt);
      ctx.invalidateQueries({ queryKey: ["setups", args.symbol] });
      return { setup };
    },
  }),

  importLiveTrade: defineAction({
    description:
      "Places an already-live trade on the chart as a market-entry setup copy in the Space DB: entry horizontal ray anchored at the 30m bar containing the exact fill time, exit trend ray reused or created from its anchors, TP/SL and sizing recorded; idempotent for the same fill, and never places a venue trade.",
    privileged: [privileged.chartStore],
    request: z.object({
      symbol: symbolSchema,
      direction: z.enum(["long", "short"]),
      tf: tfSchema,
      lineTf: tfSchema,
      tp: z.number().positive().nullable(),
      sl: z.number().positive().nullable(),
      instrument: z.enum(["spot", "futures"]),
      size: z.number().positive().nullable(),
      margin: z.number().positive().nullable(),
      leverage: z.number().positive().nullable(),
      category: z.enum(["thesis", "reps"]),
      entryPrice: z.number().positive(),
      entryTime: z.number().finite().positive(),
      exitLine: z
        .object({ a: anchorSchema, b: anchorSchema })
        .nullable(),
      exitPrice: z.number().positive().nullable(),
      maxWait: z
        .string()
        .regex(/^(\d+ (months?|weeks?|days?|hours?|minutes?))( \d+ (months?|weeks?|days?|hours?|minutes?))*$/)
        .nullable(),
    }),
    response: z.object({
      setup: setupSchema,
      placed: z.boolean(),
      entryDrawingId: z.number(),
      exitDrawingId: z.number().nullable(),
    }),
    async handler(ctx, args) {
      const [drawings, setups] = await Promise.all([
        loadDrawings(ctx, args.symbol).then((r) => r.drawings),
        loadSetups(ctx, args.symbol).then((r) => r.setups),
      ]);
      const plan = planLiveTradeImport(drawings, setups, args);
      if (plan.kind === "existing") {
        return {
          setup: plan.setup,
          placed: false,
          entryDrawingId: plan.setup.drawingId,
          exitDrawingId: plan.setup.exitDrawingId,
        };
      }
      // Core validates/derives before any row is created
      // (provisional ids only for the exit!=entry check).
      const provisionalEntry =
        plan.entry.kind === "reuse" ? plan.entry.id : -1;
      const provisionalExit =
        plan.exit?.kind === "reuse" ? plan.exit.id : null;
      const values = await deriveSetupValues(ctx, {
        symbol: args.symbol,
        drawingId: provisionalEntry,
        direction: args.direction,
        trigger: "market",
        tf: args.tf,
        lineTf: args.lineTf,
        tp: args.tp,
        sl: args.sl,
        instrument: args.instrument,
        size: args.size,
        margin: args.margin,
        leverage: args.leverage,
        category: args.category,
        entryPrice: args.entryPrice,
        entryTime: args.entryTime,
        exitDrawingId: provisionalExit,
        exitPrice: args.exitLine ? null : args.exitPrice,
        maxWait: args.maxWait,
      });
      const entryDrawingId =
        plan.entry.kind === "reuse"
          ? plan.entry.id
          : (
              await insertDrawingDb(
                ctx,
                args.symbol,
                plan.entry.type,
                plan.entry.aTime,
                plan.entry.aPrice,
                plan.entry.bTime,
                plan.entry.bPrice,
              )
            ).id;
      let exitDrawingId: number | null = null;
      if (plan.exit) {
        exitDrawingId =
          plan.exit.kind === "reuse"
            ? plan.exit.id
            : (
                await insertDrawingDb(
                  ctx,
                  args.symbol,
                  plan.exit.type,
                  plan.exit.aTime,
                  plan.exit.aPrice,
                  plan.exit.bTime,
                  plan.exit.bPrice,
                )
              ).id;
      }
      const setup = await saveSetupDb(ctx, {
        ...values,
        drawingId: entryDrawingId,
        exitDrawingId,
      });
      ctx.invalidateQueries({
        queryKeys: [
          ["drawings", args.symbol],
          ["setups", args.symbol],
        ],
      });
      return { setup, placed: true, entryDrawingId, exitDrawingId };
    },
  }),

  closeLiveTrade: defineAction({
    description:
      "Closes the live trade overlay matching a symbol and entry price in the Space DB: removes its setup copy (entry ray, TP/SL axis labels, exit badge) and the entry horizontal ray placed for it, keeping Tony's own exit drawing; idempotent when no matching live setup remains, and never places a venue trade.",
    request: z.object({
      symbol: symbolSchema,
      entryPrice: z.number().positive(),
    }),
    response: z.object({
      closed: z.boolean(),
      setupId: z.number().nullable(),
      entryDrawingId: z.number().nullable(),
      exitDrawingId: z.number().nullable(),
    }),
    async handler(ctx, args) {
      const { setups } = await loadSetups(ctx, args.symbol);
      const live = planCloseLiveTrade(setups, args.symbol, args.entryPrice);
      if (!live) {
        return {
          closed: false,
          setupId: null,
          entryDrawingId: null,
          exitDrawingId: null,
        };
      }
      const db = ctx.db<typeof schema>();
      await db
        .delete(schema.setups)
        .where(mine(schema.setups, eq(schema.setups.id, live.id)));
      await db
        .delete(schema.drawings)
        .where(mine(schema.drawings, eq(schema.drawings.id, live.drawingId)));
      ctx.invalidateQueries({
        queryKeys: [
          ["drawings", args.symbol],
          ["setups", args.symbol],
        ],
      });
      return {
        closed: true,
        setupId: live.id,
        entryDrawingId: live.drawingId,
        exitDrawingId: live.exitDrawingId,
      };
    },
  }),

  deleteSetup: defineAction({
    description:
      "Deletes one saved chart setup copy by id from the Space DB, keeping its drawing.",
    request: z.object({ id: z.number().int().positive() }),
    response: z.object({ ok: z.boolean() }),
    async handler(ctx, args) {
      const db = ctx.db<typeof schema>();
      const [row] = await db
        .select()
        .from(schema.setups)
        .where(mine(schema.setups, eq(schema.setups.id, args.id)))
        .limit(1);
      if (!row) return { ok: false };
      await db
        .delete(schema.setups)
        .where(mine(schema.setups, eq(schema.setups.id, args.id)));
      ctx.invalidateQueries({ queryKey: ["setups", row.symbol] });
      return { ok: true };
    },
  }),
} satisfies ActionsModule;
