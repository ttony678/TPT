// Wire shapes shared by both chart servers: the Space
// (actions.ts) and the hosted app (NomsOps apps/chart, which
// syncs this file verbatim). No storage, no TPT, no host glue
// here, so one client can talk to either server.
// Epic 9.3: each data shape is defined once, here. The one
// deliberate exception is privileged.ts, whose inline copy of
// the core chart response must stay inline because the Space
// platform AST-copies definePrivilegedContracts into
// .generated/privileged.contract.ts (imported identifiers
// would not resolve there); change both together.
import { z } from "@hatch/space-sdk";

// "!" allowed for futures favorites like MES1! (core FAVORITES).
export const symbolSchema = z
  .string()
  .trim()
  .toUpperCase()
  .regex(/^[A-Z0-9!]{2,20}$/, "Symbol like ETHUSDT or MES1!");
export const tfSchema = z.enum(["30m", "1h", "4h", "1d", "1w"]);
// v3 commit: 180 bars. Core CLI default stays 90 (backlog item 9 unpicked).
export const LIMIT = 180;
export const HISTORY_CHUNK = 180;

export const candleSchema = z.object({
  time: z.union([z.string(), z.number()]),
  open: z.number(),
  high: z.number(),
  low: z.number(),
  close: z.number(),
});
export const datasetSchema = z.object({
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
export const themeSchema = z.record(
  z.string(),
  z.object({ hex: z.string(), opacity: z.number() }),
);
export const historySchema = z.object({
  added: z.number().int().nonnegative(),
  before: z.number().int().positive(),
  oldestEpoch: z.number().int().positive(),
  loaded: z.number().int().nonnegative(),
  exhausted: z.boolean(),
  capped: z.boolean(),
});
export const drawingSchema = z.object({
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
// Epic 9.4: one key list. Adding a checkbox = one entry here
// plus one TOGGLE_DEFS entry in client prefs.ts (label +
// default); shapes.test.ts pins the lists equal. Saves accept
// partial sets merged over the stored set, so a tab opened
// before a new checkbox shipped can still save its choices
// without resetting the new toggle.
export const TOGGLE_KEYS = [
  "midpoints",
  "opens",
  "fvg",
  "fvgInvalidated",
  "activeTrends",
  "brokenTrends",
  "invalidatedTrends",
  "positions",
  "pnlQty",
  // RSI pane + average (Dec 24 2026): client-computed, saved
  // with the set like every toggle; absent on older saves,
  // whose partial parse falls back to client defaults.
  "rsi",
  "rsiAvg",
] as const;
export const togglesSchema = z.object({
  ...Object.fromEntries(TOGGLE_KEYS.map((k) => [k, z.boolean()])),
  // One-time trends-off default migration marker (Dec 21
  // 2026): absent on pre-change saves, whose trend toggles
  // reset off once; set on the next flip save.
  trendsDefaultOffV1: z.boolean().optional(),
} as Record<(typeof TOGGLE_KEYS)[number], z.ZodBoolean> & {
  trendsDefaultOffV1: z.ZodOptional<z.ZodBoolean>;
});
// One Bitunix catalog entry (core search_catalog): futures OPEN
// merged with spot open; futures-only entries load into the
// honest no-spot-candles error, never a fake chart.
export const catalogEntrySchema = z.object({
  symbol: z.string(),
  base: z.string(),
  quote: z.string(),
  name: z.string().nullable(),
  precision: z.number().int().min(0).max(12),
  spot: z.boolean(),
  futures: z.boolean(),
  favorite: z.boolean(),
});
export const anchorSchema = z.object({
  time: z.number().finite(),
  price: z.number().finite().positive(),
});

export const setupSchema = z.object({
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

// Shared response shapes: getStartup returns these nested so
// the client can seed the getChart/listTptSetups query caches
// verbatim (Dec 22 2026 startup batch).
export const chartResponseSchema = z.object({
  symbol: z.string(),
  tf: tfSchema,
  dataset: datasetSchema,
  theme: themeSchema,
  // Optional first, deleted in a later release: old tabs still
  // read it, the new client reads getWatchlist instead.
  favorites: z.array(z.string()).optional(),
  precision: z.number().int().min(0).max(12),
  asOf: z.string(),
  stale: z.boolean(),
  error: z.string().nullable(),
});

// One user's watchlist (getWatchlist), separate from the shared
// chart payload.
export const watchlistSchema = z.object({ symbols: z.array(z.string()) });

// Batched last prices (getPrices): null = no price for that
// symbol (failed, unknown, or futures-only).
export const pricesSchema = z.object({
  prices: z.record(z.string(), z.number().positive().nullable()),
  asOf: z.string(),
});
