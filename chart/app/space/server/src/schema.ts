// Chart Space schema. Since Dec 21 2026 (Tony: "one truth, no
// shadow races") these tables ARE the truth for drawings,
// setups, indicator_prefs, and last_view: every mutation
// writes the DB first, reads trust the DB, and the
// $TPT_HOME/chart/*.json shadow files are mirror copies
// repaired from the DB (server/src/durable.ts; core
// chart_store.py owns the file format, ADR chart-data-home).
// Only tpt_setups_mirror (below) is a live bridge copy,
// written by importTptSetups. Storage rules: chart/README.md.
import { integer, real, sqliteTable, text } from "drizzle-orm/sqlite-core";
import { SPACE_USER_ID } from "./user";

// user_id (Tony Dec 23 2026): on every table holding user data.
// chart_cache has none: candles are public and shared.

export const drawings = sqliteTable("drawings", {
  id: integer("id").primaryKey({ autoIncrement: true }),
  userId: text("user_id").notNull().default(SPACE_USER_ID),
  symbol: text("symbol").notNull(),
  type: text("type", { enum: ["h", "t"] }).notNull(),
  aTime: real("a_time").notNull(),
  aPrice: real("a_price").notNull(),
  bTime: real("b_time"),
  bPrice: real("b_price"),
  createdAt: integer("created_at", { mode: "timestamp_ms" })
    .notNull()
    .$defaultFn(() => new Date()),
  updatedAt: integer("updated_at", { mode: "timestamp_ms" })
    .notNull()
    .$defaultFn(() => new Date()),
});

// Last ticker + timeframe Tony was on (Dec 19 2026): singleton
// row id=1, restored on open instead of resetting to ETH 1d.
// Server-side like drawings/setups so it syncs across devices.
export const lastView = sqliteTable("last_view", {
  id: integer("id").primaryKey(),
  userId: text("user_id").notNull().default(SPACE_USER_ID),
  symbol: text("symbol").notNull(),
  tf: text("tf", { enum: ["30m", "1h", "4h", "1d", "1w"] }).notNull(),
  updatedAt: integer("updated_at", { mode: "timestamp_ms" })
    .notNull()
    .$defaultFn(() => new Date()),
});

// Indicator toggle prefs (Tony Dec 20 2026): singleton row
// id=1 holding the full toggle set as JSON, saved on every
// flip and restored on open so e.g. Trends off stays off
// across restarts. No row = core defaults (client-side).
// Server-side like last_view so it syncs across devices.
export const indicatorPrefs = sqliteTable("indicator_prefs", {
  id: integer("id").primaryKey(),
  userId: text("user_id").notNull().default(SPACE_USER_ID),
  toggles: text("toggles").notNull(),
  updatedAt: integer("updated_at", { mode: "timestamp_ms" })
    .notNull()
    .$defaultFn(() => new Date()),
});

export const chartCache = sqliteTable("chart_cache", {
  key: text("key").primaryKey(),
  payload: text("payload").notNull(),
  asOf: integer("as_of", { mode: "timestamp_ms" }).notNull(),
});

// Saved watching/live setups (setup overlay, Dec 18 2026): one per
// drawing, tied by drawing_id so reanchoring the line updates the
// setup. Chart-local record only; saving never places a trade.
// Exit is another drawing (existing/drawn) or a typed price.
// Instrument polymorphic (Dec 18 2026): spot sizes by size
// (quantity) only; futures sizes by margin + leverage, size null.
// Rows saved before instrument existed default to spot.
// Expiry (Dec 18 2026): max_wait is a duration from created_at
// ("2 days" / "2 weeks" / "2 months", TPT parse_max_wait shape);
// null = timeframe default (1w 2 months, 1d 2 weeks, intraday
// 2 days). The calendar picker converts a date to this duration.
// Live trade (Dec 20 2026): trigger "market" is a position
// entered at market (no line wait; requires entry price+time),
// entry_time is the exact fill timestamp in epoch seconds so
// the fill marker anchors inside its bar on every timeframe
// (30m shows it closest to when the trade was made), not the
// start of whatever candle was open when the form saved.
export const setups = sqliteTable("setups", {
  id: integer("id").primaryKey({ autoIncrement: true }),
  userId: text("user_id").notNull().default(SPACE_USER_ID),
  symbol: text("symbol").notNull(),
  drawingId: integer("drawing_id").notNull(),
  direction: text("direction", { enum: ["long", "short"] }).notNull(),
  trigger: text("trigger", { enum: ["close", "line_limit", "market"] }).notNull(),
  tf: text("tf", { enum: ["30m", "1h", "4h", "1d", "1w"] }).notNull(),
  lineTf: text("line_tf", { enum: ["30m", "1h", "4h", "1d", "1w"] }).notNull(),
  tp: real("tp"),
  sl: real("sl"),
  instrument: text("instrument", { enum: ["spot", "futures"] })
    .notNull()
    .default("spot"),
  size: real("size"),
  margin: real("margin"),
  leverage: real("leverage"),
  category: text("category", { enum: ["thesis", "reps"] }).notNull(),
  status: text("status", { enum: ["watching", "live"] }).notNull(),
  entryPrice: real("entry_price"),
  entryTime: real("entry_time"),
  exitDrawingId: integer("exit_drawing_id"),
  exitPrice: real("exit_price"),
  maxWait: text("max_wait"),
  createdAt: integer("created_at", { mode: "timestamp_ms" })
    .notNull()
    .$defaultFn(() => new Date()),
  updatedAt: integer("updated_at", { mode: "timestamp_ms" })
    .notNull()
    .$defaultFn(() => new Date()),
});

// TPT setups mirror (Dec 20 2026 bridge): the privileged
// host fs is not the VM fs, so neither $TPT_HOME/setups nor
// the TPT repo exists on the host and listTptSetups broke
// after the TPT_HOME cutover/repoint. The agent pushes setup
// rows formatted on the VM (scripts/tpt_setups_rows.py, TPT
// journal helpers) into this singleton row; listTptSetups
// serves them labeled mirrored with the import time when the
// host reader finds no setup files. The payload also carries
// generatedAt/sourceHash/trigger freshness metadata (ADR-0028;
// absent on pre-contract imports, labeled STALE/unknown).
// Display only:
// the VM setup files stay truth, this copy never writes back.
// Real $TPT_HOME/setups on the host, when it exists, wins.
// Per-user watchlist (Epic 4 W1, Dec 25 2026): ordered symbol
// list, JSON array in a TEXT column. No row = core's starting
// five (seed); an empty persisted array stays empty (never
// re-seed). One row per user; the Space has one user.
export const watchlists = sqliteTable("watchlists", {
  userId: text("user_id").primaryKey(),
  symbols: text("symbols").notNull(),
  updatedAt: integer("updated_at", { mode: "timestamp_ms" })
    .notNull()
    .$defaultFn(() => new Date()),
});

export const tptSetupsMirror = sqliteTable("tpt_setups_mirror", {
  id: integer("id").primaryKey(),
  userId: text("user_id").notNull().default(SPACE_USER_ID),
  payload: text("payload").notNull(),
  importedAt: integer("imported_at", { mode: "timestamp_ms" })
    .notNull()
    .$defaultFn(() => new Date()),
});
