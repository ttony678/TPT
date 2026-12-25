// Watchlist op logic tests (Epic 4 W1, Dec 25 2026).
import { describe, expect, test } from "bun:test";
import {
  WATCHLIST_CAP,
  applyWatchlistOp,
  sortSymbols,
  nextSortMode,
  moveItem,
  formatWatchlistPrice,
} from "./watchlist";

const SEED = ["BTCUSDT", "ETHUSDT", "LTCUSDT", "XRPUSDT", "MES1!"];

describe("applyWatchlistOp add", () => {
  test("adds a new symbol to the end", () => {
    expect(applyWatchlistOp(SEED, { op: "add", symbol: "DOGEUSDT" })).toEqual([
      ...SEED,
      "DOGEUSDT",
    ]);
  });
  test("dedupe: already present is a no-op", () => {
    const result = applyWatchlistOp(SEED, { op: "add", symbol: "BTCUSDT" });
    expect(result).toEqual(SEED);
  });
  test("cap: adding the 51st symbol is a no-op", () => {
    const full = Array.from({ length: WATCHLIST_CAP }, (_, i) => `SYM${i}`);
    expect(full.length).toBe(50);
    const result = applyWatchlistOp(full, { op: "add", symbol: "OVERFLOW" });
    expect(result).toEqual(full);
    expect(result.length).toBe(50);
  });
  test("adding to an empty list works", () => {
    expect(applyWatchlistOp([], { op: "add", symbol: "BTCUSDT" })).toEqual([
      "BTCUSDT",
    ]);
  });
});

describe("applyWatchlistOp remove", () => {
  test("removes a present symbol", () => {
    expect(applyWatchlistOp(SEED, { op: "remove", symbol: "LTCUSDT" })).toEqual(
      ["BTCUSDT", "ETHUSDT", "XRPUSDT", "MES1!"],
    );
  });
  test("absent symbol is a no-op", () => {
    expect(applyWatchlistOp(SEED, { op: "remove", symbol: "DOGEUSDT" })).toEqual(SEED);
  });
  test("removing the last symbol yields empty", () => {
    expect(applyWatchlistOp(["BTCUSDT"], { op: "remove", symbol: "BTCUSDT" })).toEqual([]);
  });
});

describe("applyWatchlistOp move", () => {
  test("moves a symbol to a new index", () => {
    expect(applyWatchlistOp(SEED, { op: "move", symbol: "MES1!", toIndex: 0 })).toEqual([
      "MES1!",
      "BTCUSDT",
      "ETHUSDT",
      "LTCUSDT",
      "XRPUSDT",
    ]);
  });
  test("move to same position is a no-op", () => {
    expect(applyWatchlistOp(SEED, { op: "move", symbol: "BTCUSDT", toIndex: 0 })).toEqual(SEED);
  });
  test("absent symbol is a no-op", () => {
    expect(applyWatchlistOp(SEED, { op: "move", symbol: "DOGEUSDT", toIndex: 0 })).toEqual(SEED);
  });
  test("toIndex clamped to bounds", () => {
    expect(applyWatchlistOp(SEED, { op: "move", symbol: "BTCUSDT", toIndex: 100 })).toEqual([
      "ETHUSDT",
      "LTCUSDT",
      "XRPUSDT",
      "MES1!",
      "BTCUSDT",
    ]);
    expect(applyWatchlistOp(SEED, { op: "move", symbol: "MES1!", toIndex: -5 })).toEqual([
      "MES1!",
      "BTCUSDT",
      "ETHUSDT",
      "LTCUSDT",
      "XRPUSDT",
    ]);
  });
  test("move middle to middle", () => {
    expect(applyWatchlistOp(SEED, { op: "move", symbol: "ETHUSDT", toIndex: 3 })).toEqual([
      "BTCUSDT",
      "LTCUSDT",
      "XRPUSDT",
      "ETHUSDT",
      "MES1!",
    ]);
  });
});

describe("sortSymbols", () => {
  test("saved returns original order", () => {
    expect(sortSymbols(SEED, "saved")).toEqual(SEED);
  });
  test("az sorts alphabetically", () => {
    expect(sortSymbols(SEED, "az")).toEqual([
      "BTCUSDT",
      "ETHUSDT",
      "LTCUSDT",
      "MES1!",
      "XRPUSDT",
    ]);
  });
  test("za sorts reverse alphabetically", () => {
    expect(sortSymbols(SEED, "za")).toEqual([
      "XRPUSDT",
      "MES1!",
      "LTCUSDT",
      "ETHUSDT",
      "BTCUSDT",
    ]);
  });
  test("empty list stays empty", () => {
    expect(sortSymbols([], "az")).toEqual([]);
  });
});

describe("nextSortMode", () => {
  test("cycles saved -> az -> za -> saved", () => {
    expect(nextSortMode("saved")).toBe("az");
    expect(nextSortMode("az")).toBe("za");
    expect(nextSortMode("za")).toBe("saved");
  });
});

describe("moveItem", () => {
  test("moves forward", () => {
    expect(moveItem(SEED, 0, 3)).toEqual([
      "ETHUSDT",
      "LTCUSDT",
      "XRPUSDT",
      "BTCUSDT",
      "MES1!",
    ]);
  });
  test("moves backward", () => {
    expect(moveItem(SEED, 3, 1)).toEqual([
      "BTCUSDT",
      "XRPUSDT",
      "ETHUSDT",
      "LTCUSDT",
      "MES1!",
    ]);
  });
  test("same index is a no-op", () => {
    expect(moveItem(SEED, 2, 2)).toEqual(SEED);
  });
  test("out of bounds from is a no-op", () => {
    expect(moveItem(SEED, -1, 0)).toEqual(SEED);
    expect(moveItem(SEED, 10, 0)).toEqual(SEED);
  });
  test("toIndex clamped", () => {
    expect(moveItem(SEED, 0, 100)).toEqual([
      "ETHUSDT",
      "LTCUSDT",
      "XRPUSDT",
      "MES1!",
      "BTCUSDT",
    ]);
  });
});

describe("formatWatchlistPrice", () => {
  test("null/undefined/NaN shows dash", () => {
    expect(formatWatchlistPrice(null)).toBe("\u2014");
    expect(formatWatchlistPrice(undefined)).toBe("\u2014");
    expect(formatWatchlistPrice(NaN)).toBe("\u2014");
  });
  test("large price: no decimals", () => {
    const r = formatWatchlistPrice(94850);
    expect(r).toBe("94,850");
  });
  test("medium price: 2 decimals", () => {
    expect(formatWatchlistPrice(3456.78)).toBe("3,456.78");
  });
  test("small price: enough significant digits", () => {
    const r = formatWatchlistPrice(0.00001234);
    expect(r).not.toBe("0.00");
    expect(Number(r)).toBeCloseTo(0.00001234, 5);
  });
  test("price exactly 1", () => {
    expect(formatWatchlistPrice(1)).toBe("1.00");
  });
  test("price 0.5", () => {
    const r = formatWatchlistPrice(0.5);
    expect(Number(r)).toBeCloseTo(0.5, 4);
  });
});
