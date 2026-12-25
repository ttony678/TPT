// Epic 7 storage (Dec 25 2026): the Space DB is the only
// truth for drawings, setup copies, prefs, last view and the
// watchlist. Files under $TPT_HOME/chart are an export rendered
// from the DB when asked (core renderExport), never read back
// as truth: a stale file cannot resurrect a deleted drawing,
// overwrite another drawing by reusing its id, or backfill a
// row the DB does not have. The only way file contents enter
// the DB is the explicit, hash-guarded importChartFiles
// restore (validateImportFiles below), which replaces state
// wholesale with ids preserved.
//
// Pure planners live here so the rules are testable without a
// DB; actions.ts executes a plan against the DB, allocating
// ids there (autoincrement), never in a file.
import { drawingSchema, setupSchema, tfSchema, togglesSchema } from "./shapes";
import { z } from "@hatch/space-sdk";

export type DrawingShape = z.infer<typeof drawingSchema>;
export type SetupShape = z.infer<typeof setupSchema>;

// List reads are DB rows only, oldest first. There is no file
// argument to merge: that two-way repair is retired (7.4).
export function dbTruthRows<R extends { id: number }>(dbRows: R[]): R[] {
  return [...dbRows].sort((a, b) => a.id - b.id);
}

export interface LiveTradeArgs {
  symbol: string;
  entryPrice: number;
  entryTime: number;
  exitLine: {
    a: { time: number; price: number };
    b: { time: number; price: number };
  } | null;
}

export type DrawingPlan =
  | { kind: "reuse"; id: number }
  | {
      kind: "create";
      type: "h" | "t";
      aTime: number;
      aPrice: number;
      bTime: number | null;
      bPrice: number | null;
    };

export type LiveTradePlan =
  | { kind: "existing"; setup: SetupShape }
  | {
      kind: "place";
      entry: DrawingPlan;
      exit: DrawingPlan | null;
      // Setup copy already on the entry drawing: update it in
      // place (id + createdAt kept), never a second copy.
      existingSetupId: number | null;
    };

// Importing the same fill twice creates one chart trade
// (7.3): same symbol + live + entryPrice + entryTime returns
// the existing copy untouched. Entry/exit rays are reused by
// exact anchors, else created (DB allocates their ids).
export function planLiveTradeImport(
  drawings: DrawingShape[],
  setups: SetupShape[],
  args: LiveTradeArgs,
): LiveTradePlan {
  const same = setups.find(
    (s) =>
      s.symbol === args.symbol &&
      s.status === "live" &&
      s.entryPrice === args.entryPrice &&
      s.entryTime === args.entryTime,
  );
  if (same) return { kind: "existing", setup: same };
  const anchorTime = Math.floor(args.entryTime / 1800) * 1800;
  const entryRow = drawings.find(
    (d) =>
      d.symbol === args.symbol &&
      d.type === "h" &&
      d.aTime === anchorTime &&
      d.aPrice === args.entryPrice,
  );
  const entry: DrawingPlan = entryRow
    ? { kind: "reuse", id: entryRow.id }
    : {
        kind: "create",
        type: "h",
        aTime: anchorTime,
        aPrice: args.entryPrice,
        bTime: null,
        bPrice: null,
      };
  let exit: DrawingPlan | null = null;
  if (args.exitLine) {
    const { a, b } = args.exitLine;
    const exitRow = drawings.find(
      (d) =>
        d.symbol === args.symbol &&
        d.type === "t" &&
        d.aTime === a.time &&
        d.aPrice === a.price &&
        d.bTime === b.time &&
        d.bPrice === b.price,
    );
    exit = exitRow
      ? { kind: "reuse", id: exitRow.id }
      : {
          kind: "create",
          type: "t",
          aTime: a.time,
          aPrice: a.price,
          bTime: b.time,
          bPrice: b.price,
        };
  }
  const existingSetup =
    entry.kind === "reuse"
      ? setups.find(
          (s) => s.symbol === args.symbol && s.drawingId === entry.id,
        )
      : undefined;
  return {
    kind: "place",
    entry,
    exit,
    existingSetupId: existingSetup?.id ?? null,
  };
}

// Close is idempotent: no matching live copy = nothing to do,
// never an error and never a second delete.
export function planCloseLiveTrade(
  setups: SetupShape[],
  symbol: string,
  entryPrice: number,
): SetupShape | null {
  return (
    setups.find(
      (s) =>
        s.symbol === symbol &&
        s.status === "live" &&
        s.entryPrice === entryPrice,
    ) ?? null
  );
}

export interface ImportFiles {
  "drawings.json": string;
  "setups.json": string;
  "prefs.json": string;
  // Absent (older export/backup) = leave the current
  // watchlist alone. Present with symbols:null = no persisted
  // row (core seed applies). Present list = that list.
  "watchlist.json"?: string;
}

export interface ParsedImport {
  drawings: DrawingShape[];
  setups: SetupShape[];
  lastView: { symbol: string; tf: z.infer<typeof tfSchema> } | null;
  indicators: z.infer<typeof togglesSchema> | null;
  watchlist: string[] | null | undefined;
}

function parseJsonObject(name: string, content: string): Record<string, unknown> {
  let data: unknown;
  try {
    data = JSON.parse(content);
  } catch {
    throw new Error(`${name} is not valid JSON; import refused.`);
  }
  if (!data || typeof data !== "object" || Array.isArray(data)) {
    throw new Error(`${name} is not a JSON object; import refused.`);
  }
  return data as Record<string, unknown>;
}

function parseRows<T extends { id: number }>(
  name: string,
  key: string,
  data: Record<string, unknown>,
  parse: (raw: unknown) => T | null,
): T[] {
  const rows = data[key];
  const nextId = data["nextId"];
  if (!Array.isArray(rows) || typeof nextId !== "number" || !Number.isInteger(nextId)) {
    throw new Error(`${name} lacks ${key} list / nextId; import refused.`);
  }
  const parsed: T[] = [];
  for (const raw of rows) {
    const row = parse(raw);
    if (!row || !Number.isInteger(row.id)) {
      throw new Error(`${name} has an unreadable row; import refused.`);
    }
    parsed.push(row);
  }
  const ids = parsed.map((r) => r.id);
  if (new Set(ids).size !== ids.length) {
    throw new Error(`${name} rows need unique integer ids; import refused.`);
  }
  if (ids.length && nextId <= Math.max(...ids)) {
    throw new Error(`${name} nextId must exceed every row id; import refused.`);
  }
  return parsed;
}

// Validate an explicit restore payload before anything is
// written. Unlike the retired two-way repair, a bad or stale
// file changes nothing: the caller hash-checks first, this
// shape-checks, then the DB is replaced wholesale.
export function validateImportFiles(files: ImportFiles): ParsedImport {
  const drawings = parseRows(
    "drawings.json",
    "drawings",
    parseJsonObject("drawings.json", files["drawings.json"]),
    (raw) => {
      const p = drawingSchema.safeParse(raw);
      return p.success ? p.data : null;
    },
  );
  const setups = parseRows(
    "setups.json",
    "setups",
    parseJsonObject("setups.json", files["setups.json"]),
    (raw) => {
      if (!raw || typeof raw !== "object") return null;
      const r = raw as Record<string, unknown>;
      // File rows carry createdAt ISO; public shape is epoch s.
      const createdAt =
        typeof r["createdAt"] === "string"
          ? Date.parse(r["createdAt"]) / 1000
          : r["createdAt"];
      const p = setupSchema.safeParse({ ...r, createdAt });
      return p.success ? p.data : null;
    },
  );
  const prefs = parseJsonObject("prefs.json", files["prefs.json"]);
  const viewParsed = z
    .object({ symbol: z.string(), tf: tfSchema })
    .nullable()
    .safeParse(prefs["lastView"] ?? null);
  if (!viewParsed.success) {
    throw new Error("prefs.json lastView is unreadable; import refused.");
  }
  const togglesParsed = togglesSchema
    .nullable()
    .safeParse(prefs["indicators"] ?? null);
  if (!togglesParsed.success) {
    throw new Error("prefs.json indicators are unreadable; import refused.");
  }
  let watchlist: string[] | null | undefined = undefined;
  if (files["watchlist.json"] !== undefined) {
    const data = parseJsonObject("watchlist.json", files["watchlist.json"]);
    const symbols = data["symbols"];
    if (
      symbols !== null &&
      (!Array.isArray(symbols) ||
        symbols.some((x) => typeof x !== "string"))
    ) {
      throw new Error(
        "watchlist.json symbols must be a list of strings or null; import refused.",
      );
    }
    watchlist = symbols as string[] | null;
  }
  return {
    drawings,
    setups,
    lastView: viewParsed.data,
    indicators: togglesParsed.data,
    watchlist,
  };
}
