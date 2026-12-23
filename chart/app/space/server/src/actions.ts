// Chart Space actions: thin wrapper over the core chart engine and
// the core chart data store. Calculations, theme, and all chart
// user-data logic (drawings/setups/prefs/cache under
// $TPT_HOME/chart) come from core itself via the privileged host
// handler (./privileged.ts); nothing is ported or duplicated here.
// Wrapper concerns only: boundary validation, query invalidation,
// stale-while-error serving, and the one-time Space DB seed +
// read-only DB fallback until the file cutover is verified
// (Dec 20 2026 unwind, core ADR chart-data-home). See SYNC.md.
import {
defineAction,
z,
type ActionsModule,
type Ctx,
} from "@hatch/space-sdk";
import { asc, desc, eq } from "drizzle-orm";
import { privileged } from "@space/privileged";
import * as schema from "./schema";
import { friendlyUpstreamError } from "./upstream-error";
import { getDurableLastView, saveDurableLastView } from "./lastview";
import { getDurable, mergeDurableRows, saveDurable } from "./durable";
import { startupIndicatorGroups } from "./startup";
import { cachedChartFresh } from "./chartcache";

// "!" allowed for futures favorites like MES1! (core FAVORITES).
const symbolSchema = z
  .string()
  .trim()
  .toUpperCase()
  .regex(/^[A-Z0-9!]{2,20}$/, "Symbol like ETHUSDT or MES1!");
const tfSchema = z.enum(["30m", "1h", "4h", "1d", "1w"]);
// v3 commit: 180 bars. Core CLI default stays 90 (backlog item 9 unpicked).
const LIMIT = 180;
const HISTORY_CHUNK = 180;

const candleSchema = z.object({
  time: z.union([z.string(), z.number()]),
  open: z.number(),
  high: z.number(),
  low: z.number(),
  close: z.number(),
});
const datasetSchema = z.object({
  data: z.array(candleSchema),
  fvg: z.array(
    z.object({
      start: z.union([z.string(), z.number()]),
      end: z.union([z.string(), z.number()]),
      lo: z.number(),
      hi: z.number(),
      bull: z.boolean(),
      mitigated: z.boolean(),
    }),
  ),
  lines: z.array(
    z.object({
      kind: z.enum(["high", "low"]),
      touches: z.number(),
      broken: z.boolean(),
      invalidated: z.boolean(),
      x1: z.union([z.string(), z.number()]),
      y1: z.number(),
      x2: z.union([z.string(), z.number()]),
      y2: z.number(),
      slope: z.number(),
    }),
  ),
  opens: z.array(
    z.object({
      start: z.union([z.string(), z.number()]),
      idx: z.number(),
      price: z.number(),
      bull: z.boolean(),
    }),
  ),
  color: z.string(),
  // Lazy indicators (Tony Dec 20 2026): groups core actually
  // computed for barKey. Optional so pre-lazy cached payloads
  // (all groups computed) still parse; absent = all computed.
  computedIndicators: z
    .array(z.enum(["fvg", "trends", "opens"]))
    .optional(),
  barKey: z.string().optional(),
});
const themeSchema = z.record(
  z.string(),
  z.object({ hex: z.string(), opacity: z.number() }),
);
const historySchema = z.object({
  added: z.number().int().nonnegative(),
  before: z.number().int().positive(),
  oldestEpoch: z.number().int().positive(),
  loaded: z.number().int().nonnegative(),
  exhausted: z.boolean(),
  capped: z.boolean(),
});
const drawingSchema = z.object({
  id: z.number(),
  symbol: z.string(),
  type: z.enum(["h", "t"]),
  aTime: z.number(),
  aPrice: z.number(),
  bTime: z.number().nullable(),
  bPrice: z.number().nullable(),
});
// Indicator toggles (Tony Dec 20 2026): full set saved on
// every flip; defaults live client-side (core defaults), so
// get returns null until the first flip and partial for a
// set saved before a toggle existed.
const togglesSchema = z.object({
  midpoints: z.boolean(),
  opens: z.boolean(),
  fvg: z.boolean(),
  fvgInvalidated: z.boolean(),
  activeTrends: z.boolean(),
  brokenTrends: z.boolean(),
  invalidatedTrends: z.boolean(),
  positions: z.boolean(),
  pnlQty: z.boolean(),
  // One-time trends-off default migration marker (Dec 21
  // 2026): absent on pre-change saves, whose trend toggles
  // reset off once; set on the next flip save.
  trendsDefaultOffV1: z.boolean().optional(),
});
// One Bitunix catalog entry (core search_catalog): futures OPEN
// merged with spot open; futures-only entries load into the
// honest no-spot-candles error, never a fake chart.
const catalogEntrySchema = z.object({
  symbol: z.string(),
  base: z.string(),
  quote: z.string(),
  name: z.string().nullable(),
  precision: z.number().int().min(0).max(12),
  spot: z.boolean(),
  futures: z.boolean(),
  favorite: z.boolean(),
});
const anchorSchema = z.object({
  time: z.number().finite(),
  price: z.number().finite().positive(),
});

const setupSchema = z.object({
  id: z.number(),
  symbol: z.string(),
  drawingId: z.number(),
  direction: z.enum(["long", "short"]),
  trigger: z.enum(["close", "line_limit", "market"]),
  tf: tfSchema,
  lineTf: tfSchema,
  tp: z.number().nullable(),
  sl: z.number().nullable(),
  instrument: z.enum(["spot", "futures"]),
  size: z.number().nullable(),
  margin: z.number().nullable(),
  leverage: z.number().nullable(),
  category: z.enum(["thesis", "reps"]),
  status: z.enum(["watching", "live"]),
  entryPrice: z.number().nullable(),
  entryTime: z.number().nullable(),
  exitDrawingId: z.number().nullable(),
  exitPrice: z.number().nullable(),
  // Expiry: max_wait duration from created ("2 days" etc.),
  // null = timeframe default. createdAt is epoch seconds.
  maxWait: z.string().nullable(),
  createdAt: z.number(),
});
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
// Shared response shapes: getStartup returns these nested so
// the client can seed the getChart/listTptSetups query caches
// verbatim (Dec 22 2026 startup batch).
const chartResponseSchema = z.object({
  symbol: z.string(),
  tf: tfSchema,
  dataset: datasetSchema,
  theme: themeSchema,
  favorites: z.array(z.string()),
  precision: z.number().int().min(0).max(12),
  asOf: z.string(),
  stale: z.boolean(),
  error: z.string().nullable(),
});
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
});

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

// One-time migration seed (Dec 20 2026 unwind): snapshot of the
// Space DB tables, sent with store ops until cutover is verified.
// Core chart_store.py applies it per absent file only (ids
// preserved), then ignores it; the DB serves reads as a fallback
// when the files are unreachable. Exceptions: drawings and
// last_view write through to the DB on every mutation (Dec 21
// 2026 durability bugs, shadow files are not durable).
// Remove this snapshot + fallback once prod counts are verified.
async function seedSnapshot(ctx: Ctx) {
  const db = ctx.db<typeof schema>();
  const [drawings, setups, lastViewRows, prefsRows] = await Promise.all([
    db.select().from(schema.drawings).orderBy(asc(schema.drawings.id)),
    db.select().from(schema.setups).orderBy(asc(schema.setups.id)),
    db.select().from(schema.lastView).where(eq(schema.lastView.id, 1)),
    db
      .select()
      .from(schema.indicatorPrefs)
      .where(eq(schema.indicatorPrefs.id, 1)),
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
  };
}

type StoreOp =
  | "getLastView"
  | "saveLastView"
  | "getIndicatorPrefs"
  | "saveIndicatorPrefs"
  | "listDrawings"
  | "createDrawing"
  | "updateDrawing"
  | "deleteDrawing"
  | "clearDrawings"
  | "listSetups"
  | "saveSetup"
  | "deleteSetup"
  | "importLiveTrade"
  | "closeLiveTrade"
  | "cacheGet"
  | "cachePut"
  | "status"
  | "exportFiles"
  | "importFiles";

// Forward one op to core chart_store.py over $TPT_HOME/chart.
// Cache ops skip the seed (cache is regenerable, never seeded).
async function store<T>(
  ctx: Ctx,
  op: StoreOp,
  args: Record<string, unknown>,
): Promise<T> {
  const seed =
    op === "cacheGet" || op === "cachePut"
      ? undefined
      : await seedSnapshot(ctx);
  const { result } = await ctx.executePrivileged(privileged.chartStore, {
    op,
    args,
    ...(seed ? { seed } : {}),
  });
  return result as T;
}

// Drawing durability write-through (Dec 21 2026 bug:
// createDrawing kept returning id 29, listDrawings showed only
// id 28, horizontals never persisted). The privileged host
// filesystem is a shadow tree and is not guaranteed durable
// across invokes: when drawings.json is absent, core reseeds
// it from the Space DB snapshot above, so nextId recomputes
// as max(db id)+1 every time and the created row vanishes
// with the shadow file. The Space DB is the durable store, so
// every drawing mutation also writes through to it; the next
// seed then carries the row and nextId advances. File store
// stays the core-owned working copy + mirror export source.
type DrawingShape = z.infer<typeof drawingSchema>;
async function writeThroughDrawing(ctx: Ctx, d: DrawingShape) {
  const now = new Date();
  await ctx
    .db<typeof schema>()
    .insert(schema.drawings)
    .values({
      id: d.id,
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
    .values({ id: 1, symbol: view.symbol, tf: view.tf, updatedAt: now })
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
    .where(eq(schema.lastView.id, 1))
    .limit(1);
  return row ? { symbol: row.symbol, tf: row.tf } : null;
}

// Durable state for every chart kind (Tony Dec 21 2026:
// "one truth, no shadow races"; rules in ./durable.ts).
// Indicator prefs + setup copies join drawings/last view:
// DB is truth, shadow files are working copy + mirror
// export only, mutations ack only after the DB write.
type TogglesShape = z.infer<typeof togglesSchema>;
async function writeThroughIndicatorPrefs(ctx: Ctx, toggles: TogglesShape) {
  const now = new Date();
  await ctx
    .db<typeof schema>()
    .insert(schema.indicatorPrefs)
    .values({ id: 1, toggles: JSON.stringify(toggles), updatedAt: now })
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
    .where(eq(schema.indicatorPrefs.id, 1))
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
async function writeThroughSetup(ctx: Ctx, setup: SetupShape) {
  const now = new Date();
  const created = new Date(setup.createdAt * 1000);
  const values = {
    id: setup.id,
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
  const { id: _id, createdAt: _created, ...update } = values;
  await ctx
    .db<typeof schema>()
    .insert(schema.setups)
    .values(values)
    .onConflictDoUpdate({ target: schema.setups.id, set: update });
}

// Drawing delete/clear cascades in the DB too, or a reseeded
// shadow file resurrects the setup copy / exit reference.
async function deleteDbSetupsForDrawing(ctx: Ctx, drawingId: number) {
  const db = ctx.db<typeof schema>();
  await db
    .delete(schema.setups)
    .where(eq(schema.setups.drawingId, drawingId));
  await db
    .update(schema.setups)
    .set({ exitDrawingId: null, updatedAt: new Date() })
    .where(eq(schema.setups.exitDrawingId, drawingId));
}


// Whole-store import replacement: parse the imported mirror
// files (core already validated + wrote them) and replace
// the durable DB state to match, ids preserved.
async function replaceDbFromImport(
  ctx: Ctx,
  files: Record<"drawings.json" | "setups.json" | "prefs.json", string>,
) {
  const drawingsFile = JSON.parse(files["drawings.json"]) as {
    drawings?: unknown[];
  };
  const setupsFile = JSON.parse(files["setups.json"]) as {
    setups?: Record<string, unknown>[];
  };
  const prefsFile = JSON.parse(files["prefs.json"]) as {
    lastView?: { symbol: string; tf: z.infer<typeof tfSchema> } | null;
    indicators?: TogglesShape | null;
  };
  const db = ctx.db<typeof schema>();
  await db.delete(schema.setups);
  await db.delete(schema.drawings);
  for (const raw of drawingsFile.drawings ?? []) {
    const parsed = drawingSchema.safeParse(raw);
    if (parsed.success) await writeThroughDrawing(ctx, parsed.data);
  }
  for (const raw of setupsFile.setups ?? []) {
    // File rows carry createdAt ISO; public shape is epoch s.
    const createdAt =
      typeof raw.createdAt === "string"
        ? Date.parse(raw.createdAt) / 1000
        : raw.createdAt;
    const parsed = setupSchema.safeParse({ ...raw, createdAt });
    if (parsed.success) await writeThroughSetup(ctx, parsed.data);
  }
  if (prefsFile.lastView) {
    await writeThroughLastView(ctx, prefsFile.lastView);
  } else {
    await db.delete(schema.lastView);
  }
  if (prefsFile.indicators) {
    await writeThroughIndicatorPrefs(ctx, prefsFile.indicators);
  } else {
    await db.delete(schema.indicatorPrefs);
  }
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
  // DB row present = answer, no shadow-file read: DB is truth
  // (Dec 21 2026) and the file copy is repaired on the next
  // save, so the startup gate no longer spawns chart_store.py
  // (plus a full seed snapshot) just to confirm the DB. The
  // durable path below still handles the legacy file-only
  // value (backfill once) and the no-save-yet default.
  const dbView = await readDbLastView(ctx).catch(() => null);
  if (dbView) return dbView;
  // Durable DB row wins; a stale/reseeded shadow prefs
  // copy is repaired from it, never the other way round.
  return getDurableLastView({
    readDb: () => readDbLastView(ctx),
    readFile: () =>
      store<{ symbol: string; tf: z.infer<typeof tfSchema> }>(
        ctx,
        "getLastView",
        {},
      ),
    repairFile: (view) => store(ctx, "saveLastView", view),
    fallback: { symbol: "ETHUSDT", tf: "1d" as const },
  });
}

async function loadIndicatorPrefs(ctx: Ctx) {
  // Same DB-first fast path as loadLastView.
  const dbToggles = await readDbIndicatorPrefs(ctx).catch(() => null);
  if (dbToggles) return { toggles: dbToggles };
  const toggles = await getDurable<Partial<TogglesShape> | null>({
    readDb: () => readDbIndicatorPrefs(ctx),
    readFile: async () => {
      const got = await store<{
        toggles: Record<string, unknown> | null;
      }>(ctx, "getIndicatorPrefs", {});
      if (!got.toggles) return null;
      const parsed = togglesSchema.partial().safeParse(got.toggles);
      return parsed.success ? parsed.data : null;
    },
    repairFile: (t) =>
      t ? store(ctx, "saveIndicatorPrefs", t) : Promise.resolve(),
    // Legacy file-only set backfills the DB once; a
    // partial legacy set is stored as-is (client merges
    // defaults), never padded here.
    backfillDb: (t) =>
      t
        ? writeThroughIndicatorPrefs(ctx, t as TogglesShape)
        : Promise.resolve(),
    equals: (a, b) => {
      const canon = (v: unknown) =>
        JSON.stringify(v, Object.keys(v ?? {}).sort());
      return canon(a) === canon(b);
    },
    fallback: null,
  });
  return { toggles };
}

type ChartArgs = {
  symbol: string;
  tf: z.infer<typeof tfSchema>;
  force?: boolean;
  indicators?: ("fvg" | "trends" | "opens")[];
};
async function loadChart(ctx: Ctx, args: ChartArgs) {
  const key = `${args.symbol}:${args.tf}`;
  type CacheRow = { payload: string; asOfMs: number; fresh: boolean };
  let cached: CacheRow | null = null;
  try {
    const { row } = await store<{ row: CacheRow | null }>(
      ctx,
      "cacheGet",
      { key, tf: args.tf },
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
    // fetched payload here too; a period-fresh DB row serves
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
            args.tf,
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
  // Lazy indicators: selected groups only. The cache row
  // (one per symbol+tf, period-current) records which
  // groups were computed for its barKey; a superset hit
  // serves stripped to the selection with no core run, a
  // missing group computes from the cached bars alone
  // (toggle-on), and a new bar (cache no longer fresh)
  // refetches candles computing only the selection.
  const ALL_GROUPS = ["fvg", "trends", "opens"] as const;
  type Group = (typeof ALL_GROUPS)[number];
  const selected: Group[] = args.indicators
    ? ALL_GROUPS.filter((g) => args.indicators?.includes(g))
    : ["fvg", "opens"];
  type Dataset = z.infer<typeof datasetSchema>;
  const computedOf = (ds: Dataset): Group[] =>
    ds.computedIndicators
      ? ALL_GROUPS.filter((g) => ds.computedIndicators?.includes(g))
      : [...ALL_GROUPS]; // pre-lazy payload: all computed
  const stripTo = (ds: Dataset, groups: Group[]): Dataset => ({
    ...ds,
    fvg: groups.includes("fvg") ? ds.fvg : [],
    lines: groups.includes("trends") ? ds.lines : [],
    opens: groups.includes("opens") ? ds.opens : [],
    computedIndicators: groups,
  });
  const mergeGroups = (base: Dataset, extra: Dataset): Dataset => {
    const union = ALL_GROUPS.filter(
      (g) =>
        computedOf(base).includes(g) || computedOf(extra).includes(g),
    );
    return {
      ...base,
      fvg: computedOf(extra).includes("fvg") ? extra.fvg : base.fvg,
      lines: computedOf(extra).includes("trends")
        ? extra.lines
        : base.lines,
      opens: computedOf(extra).includes("opens")
        ? extra.opens
        : base.opens,
      computedIndicators: union,
      barKey: base.barKey ?? extra.barKey,
    };
  };
  const parseCached = () => {
    if (!cached) return null;
    try {
      const parsed = JSON.parse(cached.payload) as {
        dataset?: Dataset;
        theme?: z.infer<typeof themeSchema>;
        favorites?: string[];
        precision?: number;
      };
      if (!parsed.dataset || !parsed.theme) return null;
      const lastClose =
        parsed.dataset.data[parsed.dataset.data.length - 1]?.close;
      const precision =
        typeof parsed.precision === "number"
          ? parsed.precision
          : lastClose && lastClose > 0
            ? Math.max(
                2,
                Math.min(10, Math.ceil(-Math.log10(lastClose)) + 3),
              )
            : 2;
      return {
        dataset: parsed.dataset,
        theme: parsed.theme,
        favorites: parsed.favorites ?? [],
        precision,
        legacy: typeof parsed.precision !== "number",
        asOf: new Date(cached.asOfMs).toISOString(),
      };
    } catch {
      return null;
    }
  };
  const putCache = async (payload: {
    dataset: Dataset;
    theme: z.infer<typeof themeSchema>;
    favorites: string[];
    precision: number;
  }) => {
    const text = JSON.stringify(payload);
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
  };
  // Period-current cache serves without re-running core;
  // freshness + contiguity are judged in chart_store.py.
  if (!args.force && cached?.fresh) {
    const hit = parseCached();
    if (hit && !hit.legacy) {
      const missing = selected.filter(
        (g) => !computedOf(hit.dataset).includes(g),
      );
      if (missing.length === 0) {
        const { legacy: _legacy, ...rest } = hit;
        return {
          symbol: args.symbol,
          tf: args.tf,
          ...rest,
          dataset: stripTo(hit.dataset, selected),
          stale: false,
          error: null,
        };
      }
      // Toggle-on inside the period: compute only the
      // missing group(s) from cached bars, merge, and
      // cache the union so the next flip is a hit.
      try {
        const extra = await ctx.executePrivileged(
          privileged.coreChart,
          {
            symbol: args.symbol,
            tf: args.tf,
            limit: LIMIT,
            indicators: missing,
            rows: hit.dataset.data,
          },
        );
        if (
          hit.dataset.barKey &&
          extra.dataset.barKey !== hit.dataset.barKey
        ) {
          throw new Error("bar rolled during toggle-on compute");
        }
        const merged = mergeGroups(hit.dataset, extra.dataset);
        await putCache({
          dataset: merged,
          theme: hit.theme,
          favorites: hit.favorites,
          precision: hit.precision,
        });
        const { legacy: _legacy, ...rest } = hit;
        return {
          symbol: args.symbol,
          tf: args.tf,
          ...rest,
          dataset: stripTo(merged, selected),
          stale: false,
          error: null,
        };
      } catch {
        // Missing group stays empty under the stale label
        // below via the full-fetch path; never invented.
      }
    }
  }
  try {
    const { dataset, theme, favorites, precision } =
      await ctx.executePrivileged(privileged.coreChart, {
        symbol: args.symbol,
        tf: args.tf,
        limit: LIMIT,
        indicators: selected,
      });
    const asOf = new Date();
    // Same closed bar as the cache row: keep already-
    // computed unselected groups in storage (toggle back
    // on stays a hit); a new barKey discards them.
    const hit = parseCached();
    const stored =
      hit &&
      hit.dataset.barKey &&
      dataset.barKey === hit.dataset.barKey
        ? mergeGroups(dataset, hit.dataset)
        : dataset;
    await putCache({ dataset: stored, theme, favorites, precision });
    return {
      symbol: args.symbol,
      tf: args.tf,
      dataset: stripTo(dataset, selected),
      theme,
      favorites,
      precision,
      asOf: asOf.toISOString(),
      stale: false,
      error: null,
    };
  } catch (e) {
    const hit = parseCached();
    if (hit) {
      const { legacy: _legacy, ...rest } = hit;
      const available = selected.filter((g) =>
        computedOf(hit.dataset).includes(g),
      );
      return {
        symbol: args.symbol,
        tf: args.tf,
        ...rest,
        dataset: stripTo(hit.dataset, available),
        stale: true,
        // Plain words only (Dec 20 2026 screenshot): the
        // raw urllib exception never reaches the chart;
        // the stale cache stays up under a banner.
        error: friendlyUpstreamError(e),
      };
    }
    throw new Error(
      friendlyUpstreamError(
        e,
        `Couldn't load ${args.symbol} ${args.tf}.`,
      ),
    );
  }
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
      .where(eq(schema.tptSetupsMirror.id, 1))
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
  const rows = await ctx
    .db<typeof schema>()
    .select()
    .from(schema.drawings)
    .where(eq(schema.drawings.symbol, symbol))
    .orderBy(asc(schema.drawings.id));
  const dbDrawings = rows.map(toDrawing);
  try {
    const { drawings } = await store<{
      drawings: z.infer<typeof drawingSchema>[];
    }>(ctx, "listDrawings", { symbol });
    // DB is truth: union by id, DB row wins a clash,
    // file-only legacy rows backfill the DB once.
    const { rows, fileOnly } = mergeDurableRows(drawings, dbDrawings);
    for (const d of fileOnly) await writeThroughDrawing(ctx, d);
    return { drawings: rows };
  } catch {
    return { drawings: dbDrawings };
  }
}

async function loadSetups(ctx: Ctx, symbol: string) {
  const rows = await ctx
    .db<typeof schema>()
    .select()
    .from(schema.setups)
    .where(eq(schema.setups.symbol, symbol))
    .orderBy(asc(schema.setups.id));
  const dbSetups = rows.map(toSetup);
  try {
    const { setups } = await store<{ setups: SetupShape[] }>(
      ctx,
      "listSetups",
      { symbol },
    );
    const merged = mergeDurableRows(setups, dbSetups);
    for (const setup of merged.fileOnly) {
      await writeThroughSetup(ctx, setup);
    }
    return { setups: merged.rows };
  } catch {
    return { setups: dbSetups };
  }
}


export const Actions = {
  getLastView: defineAction({
    description:
      "Returns the last ticker and timeframe Tony was on, restored on open instead of resetting to ETH 1d (defaults ETHUSDT 1d before the first save). The durable Space DB row wins over the shadow prefs.json copy, which is repaired from it.",
    privileged: [privileged.chartStore],
    request: z.object({}),
    response: z.object({ symbol: z.string(), tf: tfSchema }),
    async handler(ctx) {
      return loadLastView(ctx);
    },
  }),

  saveLastView: defineAction({
    description:
      "Saves the ticker and timeframe Tony just switched to, durable Space DB first then $TPT_HOME/chart/prefs.json, so the chart reopens where he left it even if the shadow file vanishes.",
    privileged: [privileged.chartStore],
    request: z.object({ symbol: symbolSchema, tf: tfSchema }),
    response: z.object({ symbol: z.string(), tf: tfSchema }),
    async handler(ctx, args) {
      // No push: another open chart keeps its view, never yanked.
      // DB first (durable), shadow prefs file second.
      return saveDurableLastView(args, {
        writeDb: (view) => writeThroughLastView(ctx, view),
        writeFile: (view) => store(ctx, "saveLastView", view),
      });
    },
  }),

  getIndicatorPrefs: defineAction({
    description:
      "Returns Tony's saved indicator toggle set (Midpoints/Opens/FVG/Trends/Positions/P&L), restored on open; null before the first flip, meaning core defaults. The durable Space DB row wins over the shadow prefs.json copy, which is repaired from it.",
    privileged: [privileged.chartStore],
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
      "Saves the full indicator toggle set Tony just flipped to, durable Space DB first then $TPT_HOME/chart/prefs.json, so it restores on the next open even if the shadow file vanishes.",
    privileged: [privileged.chartStore],
    request: togglesSchema,
    response: z.object({ toggles: togglesSchema }),
    async handler(ctx, args) {
      // No push, like saveLastView: another open chart keeps
      // its toggles until reopened, never yanked mid-view.
      // Client saves serialize latest-wins (App.tsx).
      const toggles = await saveDurable(args, {
        writeDb: (t) => writeThroughIndicatorPrefs(ctx, t),
        writeFile: (t) => store(ctx, "saveIndicatorPrefs", t),
      });
      return { toggles };
    },
  }),

  getChart: defineAction({
    description:
      "Runs the core chart engine ({{TPT_DIR}}/chart/core/analysis_chart.py) for a symbol/timeframe and returns its dataset (candles with live bar, only the selected indicator groups computed: FVGs, trend candidates, defended opens, theme), serving the last good cache from $TPT_HOME/chart/cache.db labeled stale if the engine or Bitunix fails. A toggle-on computes just the missing group from cached bars.",
    privileged: [privileged.coreChart, privileged.chartStore],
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
    privileged: [privileged.coreChart],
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
      favorites: z.array(z.string()),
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
          favorites: result.favorites,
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

  searchSymbols: defineAction({
    description:
      "Searches all Bitunix tickers in the core catalog (futures OPEN merged with spot open, ~895 symbols, favorites pinned, spot before futures-only) and returns core-ranked results with name, price precision, and spot/futures flags; empty query returns Favorites, and a catalog failure returns the error with no results so the pane keeps Favorites.",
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
        .values({ id: 1, payload, importedAt: now })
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
      "Reports where the chart user files live ($TPT_HOME/chart) and what they hold (drawings/setups/cache counts, migration marker) for the Manage pane; a store failure returns the error so the pane tools still work.",
    privileged: [privileged.chartStore],
    request: z.object({}),
    response: z.object({
      status: storeStatusSchema.nullable(),
      error: z.string().nullable(),
    }),
    async handler(ctx) {
      try {
        const status = await store<z.infer<typeof storeStatusSchema>>(
          ctx,
          "status",
          {},
        );
        return { status, error: null };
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
      "Exports the Space DB chart data (drawings, setup copies, prefs, last view) into $TPT_HOME/chart files once, ids preserved, and returns the file counts with the migration marker; idempotent, files already present are never overwritten.",
    privileged: [privileged.chartStore],
    request: z.object({}),
    response: z.object({ status: storeStatusSchema }),
    async handler(ctx) {
      const status = await store<z.infer<typeof storeStatusSchema>>(
        ctx,
        "status",
        {},
      );
      return { status };
    },
  }),

  exportChartFiles: defineAction({
    description:
      "Exports the exact drawings.json/setups.json/prefs.json contents plus sha256 hashes from the Space host chart store so the agent can write and verify the mirror in the real {{TPT_HOME}}/chart on the VM (host and VM filesystems are separate; cache.db is regenerable and never mirrored).",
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
      }),
      drawings: z.number(),
      setups: z.number(),
      migratedFromSpaceDb: z
        .object({
          drawings: z.number(),
          setups: z.number(),
        })
        .nullable(),
    }),
    async handler(ctx) {
      // Seed rides along (store()): a first export materializes
      // the host files from the Space DB snapshot before reading
      // them, so the mirror never exports empty-by-accident.
      return store(ctx, "exportFiles", {});
    },
  }),

  importChartFiles: defineAction({
    description:
      "Imports VM mirror drawings/setups/prefs contents back into the Space host chart store, all-or-nothing, only when current host hashes still match the supplied base hashes from the last sync manifest; divergence refuses and overwrites nothing.",
    privileged: [privileged.chartStore],
    request: z.object({
      files: z.object({
        "drawings.json": z.string(),
        "setups.json": z.string(),
        "prefs.json": z.string(),
      }),
      baseHashes: mirrorHashesSchema,
    }),
    response: z.object({
      hashes: mirrorHashesSchema,
      drawings: z.number(),
      setups: z.number(),
    }),
    async handler(ctx, args) {
      const result = await store<{
        hashes: z.infer<typeof mirrorHashesSchema>;
        drawings: number;
        setups: number;
      }>(ctx, "importFiles", args);
      // DB is truth, so an import replaces it too; otherwise
      // the next read would repair the imported files back
      // to the pre-import DB state.
      await replaceDbFromImport(ctx, args.files);
      // Whole-store replacement: every symbol's drawings/setups
      // and prefs may have changed. Rare, agent-driven.
      ctx.invalidateQueries();
      return result;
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
      "Lists saved Horizontal Ray and Trend Ray drawings for a symbol from $TPT_HOME/chart/drawings.json, anchors as time+price, oldest first.",
    privileged: [privileged.chartStore],
    request: z.object({ symbol: symbolSchema }),
    response: z.object({ drawings: z.array(drawingSchema) }),
    async handler(ctx, args) {
      return loadDrawings(ctx, args.symbol);
    },
  }),

  createDrawing: defineAction({
    description:
      "Saves one hand-drawn Horizontal Ray (one anchor) or Trend Ray (two anchors) for a symbol in $TPT_HOME/chart/drawings.json.",
    privileged: [privileged.chartStore],
    request: z.object({
      symbol: symbolSchema,
      type: z.enum(["h", "t"]),
      a: anchorSchema,
      b: anchorSchema.nullable(),
    }),
    response: z.object({ drawing: drawingSchema }),
    async handler(ctx, args) {
      const result = await store<{
        drawing: z.infer<typeof drawingSchema>;
      }>(ctx, "createDrawing", args);
      await writeThroughDrawing(ctx, result.drawing);
      // Push, targeted (Dec 20 2026): every open chart refetches
      // only this symbol's drawings, never the full chart query.
      ctx.invalidateQueries({ queryKey: ["drawings", args.symbol] });
      return result;
    },
  }),

  // Agent markup (Dec 21 2026): Tony asked for BTC horizontal
  // levels marked up in one go. One call, sequential creates
  // (unique ids via the write-through above), exact-price
  // horizontals already on the symbol are kept, never
  // duplicated, so a retry is safe.
  createHorizontalLevels: defineAction({
    description:
      "Saves horizontal rays at the given prices for a symbol in one call, anchored at aTime, skipping exact-price horizontals that already exist so retries never duplicate a level.",
    privileged: [privileged.chartStore],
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
        .where(eq(schema.drawings.symbol, args.symbol))
        .orderBy(asc(schema.drawings.id));
      const existing = new Set(
        rows.filter((r) => r.type === "h").map((r) => r.aPrice),
      );
      try {
        const { drawings } = await store<{
          drawings: z.infer<typeof drawingSchema>[];
        }>(ctx, "listDrawings", { symbol: args.symbol });
        for (const d of drawings) {
          if (d.type === "h") existing.add(d.aPrice);
        }
      } catch {
        // DB set above still dedupes the durable rows.
      }
      const made: DrawingShape[] = [];
      for (const price of args.prices) {
        if (existing.has(price)) continue;
        const result = await store<{ drawing: DrawingShape }>(
          ctx,
          "createDrawing",
          {
            symbol: args.symbol,
            type: "h",
            a: { time: args.aTime, price },
            b: null,
          },
        );
        await writeThroughDrawing(ctx, result.drawing);
        existing.add(price);
        made.push(result.drawing);
      }
      ctx.invalidateQueries({ queryKey: ["drawings", args.symbol] });
      return { drawings: made, created: made.length };
    },
  }),

  updateDrawing: defineAction({
    description:
      "Moves a saved drawing's anchors after a drag in $TPT_HOME/chart/drawings.json, keeping its symbol and type.",
    privileged: [privileged.chartStore],
    request: z.object({
      id: z.number().int().positive(),
      a: anchorSchema,
      b: anchorSchema.nullable(),
    }),
    response: z.object({ drawing: drawingSchema }),
    async handler(ctx, args) {
      const result = await store<{
        drawing: z.infer<typeof drawingSchema>;
      }>(ctx, "updateDrawing", args);
      await writeThroughDrawing(ctx, result.drawing);
      ctx.invalidateQueries({
        queryKey: ["drawings", result.drawing.symbol],
      });
      return result;
    },
  }),

  deleteDrawing: defineAction({
    description:
      "Deletes one saved drawing by id from $TPT_HOME/chart/drawings.json, cascading to its setup copy and clearing it as an exit line.",
    privileged: [privileged.chartStore],
    request: z.object({ id: z.number().int().positive() }),
    response: z.object({ ok: z.boolean(), remaining: z.number() }),
    async handler(ctx, args) {
      const result = await store<{
        ok: boolean;
        remaining: number;
        symbol: string | null;
      }>(ctx, "deleteDrawing", args);
      // Durable delete too, or the next reseed resurrects it.
      await ctx
        .db<typeof schema>()
        .delete(schema.drawings)
        .where(eq(schema.drawings.id, args.id));
      await deleteDbSetupsForDrawing(ctx, args.id);
      // Deleting a line can cascade to its setup / clear an exit.
      if (result.symbol) {
        ctx.invalidateQueries({
          queryKeys: [
            ["drawings", result.symbol],
            ["setups", result.symbol],
          ],
        });
      }
      return { ok: result.ok, remaining: result.remaining };
    },
  }),

  clearDrawings: defineAction({
    description:
      "Removes all saved drawings for a symbol (Remove X drawings) from $TPT_HOME/chart/drawings.json, with their setup copies.",
    privileged: [privileged.chartStore],
    request: z.object({ symbol: symbolSchema }),
    response: z.object({ removed: z.number() }),
    async handler(ctx, args) {
      const result = await store<{ removed: number }>(
        ctx,
        "clearDrawings",
        args,
      );
      const db = ctx.db<typeof schema>();
      await db
        .delete(schema.drawings)
        .where(eq(schema.drawings.symbol, args.symbol));
      await db
        .delete(schema.setups)
        .where(eq(schema.setups.symbol, args.symbol));
      ctx.invalidateQueries({
        queryKeys: [
          ["drawings", args.symbol],
          ["setups", args.symbol],
        ],
      });
      return result;
    },
  }),

  listSetups: defineAction({
    description:
      "Lists saved watching/live chart setup copies for a symbol, each tied to its drawing so reanchoring the line updates the setup overlay. Durable Space DB rows win over the shadow setups.json copy.",
    privileged: [privileged.chartStore],
    request: z.object({ symbol: symbolSchema }),
    response: z.object({ setups: z.array(setupSchema) }),
    async handler(ctx, args) {
      return loadSetups(ctx, args.symbol);
    },
  }),

  saveSetup: defineAction({
    description:
      "Saves or updates the chart-local watching/live setup copy on a drawing in $TPT_HOME/chart/setups.json (direction, trigger, spot quantity or futures margin+leverage, TP/SL, exit line or price); never places a trade.",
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
      // No status input: derived from entryPrice (filled = live,
      // blank = watching), never picked. Derivation is core's.
      entryPrice: z.number().positive().nullable(),
      entryTime: z.number().finite().nullable(),
      exitDrawingId: z.number().int().positive().nullable(),
      exitPrice: z.number().positive().nullable(),
      maxWait: z
        .string()
        .regex(/^(\d+ (months?|weeks?|days?|hours?|minutes?))( \d+ (months?|weeks?|days?|hours?|minutes?))*$/)
        .nullable(),
      // Undo restore only (Dec 20 2026): recreating a deleted
      // setup keeps its original created time so expiry does
      // not extend. Omitted = now on insert, unchanged on
      // update. Epoch seconds.
      createdAt: z.number().positive().finite().optional(),
    }),
    response: z.object({ setup: setupSchema }),
    async handler(ctx, args) {
      const result = await store<{ setup: SetupShape }>(
        ctx,
        "saveSetup",
        args,
      );
      // Ack only after the durable DB write lands.
      await writeThroughSetup(ctx, result.setup);
      ctx.invalidateQueries({ queryKey: ["setups", args.symbol] });
      return result;
    },
  }),

  importLiveTrade: defineAction({
    description:
      "Places an already-live trade on the chart as a market-entry setup copy in $TPT_HOME/chart: entry horizontal ray anchored at the 30m bar containing the exact fill time, exit trend ray reused or created from its anchors, TP/SL and sizing recorded; idempotent for the same fill, and never places a venue trade.",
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
      // Exact fill timestamp, epoch seconds. The entry ray
      // anchors at the start of its 30m bar (closest bar to
      // when the trade was made); the fill marker itself
      // renders at the exact time inside the bar.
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
      const result = await store<{
        setup: SetupShape;
        placed: boolean;
        entryDrawingId: number;
        exitDrawingId: number | null;
      }>(ctx, "importLiveTrade", args);
      await writeThroughSetup(ctx, result.setup);
      // Entry/exit rays core created or reused write through
      // too, or a shadow reset drops the overlay geometry.
      try {
        const { drawings } = await store<{ drawings: DrawingShape[] }>(
          ctx,
          "listDrawings",
          { symbol: args.symbol },
        );
        for (const d of drawings) {
          if (
            d.id === result.entryDrawingId ||
            d.id === result.exitDrawingId
          ) {
            await writeThroughDrawing(ctx, d);
          }
        }
      } catch {
        // Setup row is durable; rays reseed from it only via
        // drawingId, so a failed ray write-through surfaces
        // on the next listDrawings backfill instead.
      }
      ctx.invalidateQueries({
        queryKeys: [
          ["drawings", args.symbol],
          ["setups", args.symbol],
        ],
      });
      return result;
    },
  }),

  closeLiveTrade: defineAction({
    description:
      "Closes the live trade overlay matching a symbol and entry price in $TPT_HOME/chart: removes its setup copy (entry ray, TP/SL axis labels, exit badge) and the entry horizontal ray placed for it, keeping Tony's own exit drawing; idempotent when no matching live setup remains, and never places a venue trade.",
    privileged: [privileged.chartStore],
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
      const result = await store<{
        closed: boolean;
        setupId: number | null;
        entryDrawingId: number | null;
        exitDrawingId: number | null;
      }>(ctx, "closeLiveTrade", args);
      const db = ctx.db<typeof schema>();
      if (result.setupId !== null) {
        await db
          .delete(schema.setups)
          .where(eq(schema.setups.id, result.setupId));
      }
      if (result.entryDrawingId !== null) {
        await db
          .delete(schema.drawings)
          .where(eq(schema.drawings.id, result.entryDrawingId));
      }
      ctx.invalidateQueries({
        queryKeys: [
          ["drawings", args.symbol],
          ["setups", args.symbol],
        ],
      });
      return result;
    },
  }),

  deleteSetup: defineAction({
    description:
      "Deletes one saved chart setup copy by id from $TPT_HOME/chart/setups.json, keeping its drawing.",
    privileged: [privileged.chartStore],
    request: z.object({ id: z.number().int().positive() }),
    response: z.object({ ok: z.boolean() }),
    async handler(ctx, args) {
      const result = await store<{ ok: boolean; symbol: string | null }>(
        ctx,
        "deleteSetup",
        args,
      );
      await ctx
        .db<typeof schema>()
        .delete(schema.setups)
        .where(eq(schema.setups.id, args.id));
      if (result.symbol) {
        ctx.invalidateQueries({ queryKey: ["setups", result.symbol] });
      }
      return { ok: result.ok };
    },
  }),
} satisfies ActionsModule;
