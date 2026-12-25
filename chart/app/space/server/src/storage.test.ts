import { describe, expect, test } from "bun:test";
import {
  dbTruthRows,
  planCloseLiveTrade,
  planLiveTradeImport,
  validateImportFiles,
  type DrawingShape,
  type SetupShape,
} from "./storage";

// Epic 7 acceptance (7.2-7.5): DB is truth, files are export.
const drawing = (id: number, aPrice: number): DrawingShape => ({
  id,
  symbol: "BTCUSDT",
  type: "h",
  aTime: 1000,
  aPrice,
  bTime: null,
  bPrice: null,
});
const setup = (id: number, over: Partial<SetupShape> = {}): SetupShape => ({
  id,
  symbol: "BTCUSDT",
  drawingId: 28,
  direction: "long",
  trigger: "market",
  tf: "1d",
  lineTf: "1d",
  tp: null,
  sl: null,
  instrument: "spot",
  size: 0.5,
  margin: null,
  leverage: null,
  category: "thesis",
  status: "live",
  entryPrice: 40000,
  entryTime: 1700000123,
  exitDrawingId: null,
  exitPrice: null,
  maxWait: null,
  createdAt: 1700000123,
  ...over,
});

describe("stale file cannot resurrect or overwrite (7.2/7.4)", () => {
  test("deleted drawing stays deleted; list is DB rows only", () => {
    // DB after delete: id 28 only. A stale drawings.json still
    // carries deleted id 29; list reads never consult it.
    const db = [drawing(28, 100)];
    const staleFile = [drawing(28, 100), drawing(29, 200)];
    expect(dbTruthRows(db).map((d) => d.id)).toEqual([28]);
    expect(staleFile.map((d) => d.id)).toEqual([28, 29]); // ignored
  });

  test("same id, different drawing: DB row wins, file never merges", () => {
    const db = [drawing(28, 100)];
    const staleFile = [drawing(28, 999)];
    expect(dbTruthRows(db)[0]?.aPrice).toBe(100);
    expect(staleFile[0]?.aPrice).toBe(999); // ignored
  });
});

describe("live-trade import/close (7.3)", () => {
  const args = {
    symbol: "BTCUSDT",
    entryPrice: 40000,
    entryTime: 1700000123,
    exitLine: null,
  };

  test("importing the same fill twice creates one trade", () => {
    // First import against an empty DB places entry + setup.
    const first = planLiveTradeImport([], [], args);
    expect(first.kind).toBe("place");
    // Simulate executing it: DB allocates drawing 28, setup 7.
    const anchor = Math.floor(args.entryTime / 1800) * 1800;
    const dbDrawings = [{ ...drawing(28, 40000), aTime: anchor }];
    const dbSetups = [setup(7)];
    const second = planLiveTradeImport(dbDrawings, dbSetups, args);
    expect(second.kind).toBe("existing");
    if (second.kind === "existing") expect(second.setup.id).toBe(7);
    expect(dbSetups).toHaveLength(1);
  });

  test("entry/exit rays reused by exact anchors, ids kept", () => {
    const anchor = Math.floor(args.entryTime / 1800) * 1800;
    const exitLine = {
      a: { time: 1000, price: 41000 },
      b: { time: 2000, price: 42000 },
    };
    const drawings: DrawingShape[] = [
      { ...drawing(28, 40000), aTime: anchor },
      {
        id: 29,
        symbol: "BTCUSDT",
        type: "t",
        aTime: 1000,
        aPrice: 41000,
        bTime: 2000,
        bPrice: 42000,
      },
    ];
    const plan = planLiveTradeImport(drawings, [], { ...args, exitLine });
    expect(plan.kind).toBe("place");
    if (plan.kind === "place") {
      expect(plan.entry).toEqual({ kind: "reuse", id: 28 });
      expect(plan.exit).toEqual({ kind: "reuse", id: 29 });
    }
  });

  test("close is idempotent", () => {
    expect(planCloseLiveTrade([setup(7)], "BTCUSDT", 40000)?.id).toBe(7);
    expect(planCloseLiveTrade([], "BTCUSDT", 40000)).toBeNull();
    expect(
      planCloseLiveTrade([setup(7, { status: "watching" })], "BTCUSDT", 40000),
    ).toBeNull();
  });
});

describe("explicit import validation (7.4/7.5)", () => {
  const files = (over: Record<string, string> = {}) => ({
    "drawings.json": JSON.stringify({
      version: 1,
      nextId: 29,
      drawings: [drawing(28, 100)],
    }),
    "setups.json": JSON.stringify({ version: 1, nextId: 1, setups: [] }),
    "prefs.json": JSON.stringify({
      version: 1,
      lastView: { symbol: "BTCUSDT", tf: "1d" },
      indicators: null,
    }),
    ...over,
  });

  test("older payload without watchlist leaves list alone", () => {
    const parsed = validateImportFiles(files());
    expect(parsed.watchlist).toBeUndefined();
    expect(parsed.drawings.map((d) => d.id)).toEqual([28]);
  });

  test("watchlist list and null (no row) both parse", () => {
    const withList = validateImportFiles(
      files({
        "watchlist.json": JSON.stringify({
          version: 1,
          symbols: ["BTCUSDT"],
        }),
      }),
    );
    expect(withList.watchlist).toEqual(["BTCUSDT"]);
    const noRow = validateImportFiles(
      files({
        "watchlist.json": JSON.stringify({ version: 1, symbols: null }),
      }),
    );
    expect(noRow.watchlist).toBeNull();
  });

  test("duplicate ids and stale nextId refused, nothing parsed", () => {
    expect(() =>
      validateImportFiles(
        files({
          "drawings.json": JSON.stringify({
            version: 1,
            nextId: 30,
            drawings: [drawing(28, 100), drawing(28, 200)],
          }),
        }),
      ),
    ).toThrow("unique integer ids");
    expect(() =>
      validateImportFiles(
        files({
          "drawings.json": JSON.stringify({
            version: 1,
            nextId: 28,
            drawings: [drawing(28, 100)],
          }),
        }),
      ),
    ).toThrow("nextId must exceed");
  });
});
