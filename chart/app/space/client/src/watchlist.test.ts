// Client watchlist helpers tests (Epic 4 W2-W5, Dec 25 2026).
// Tests the client-side pure logic in client/src/watchlist.ts
// (intentional copy of server/src/watchlist.ts — see header there).
import { describe, expect, test } from "bun:test";
import {
  formatWatchlistPrice,
  moveItem,
  sortSymbols,
  nextSortMode,
  type SortMode,
} from "./watchlist";

describe("formatWatchlistPrice client", () => {
  test("BTC-sized price: no decimals, comma grouped", () => {
    expect(formatWatchlistPrice(94850)).toBe("94,850");
  });
  test("ETH-sized price: 2 decimals", () => {
    expect(formatWatchlistPrice(3456.78)).toBe("3,456.78");
  });
  test("PEPE-like tiny price: enough decimals", () => {
    const r = formatWatchlistPrice(0.00001234);
    expect(Number(r)).toBeCloseTo(0.00001234, 5);
    expect(r).not.toBe("0.00");
  });
  test("MES1!/null shows dash", () => {
    expect(formatWatchlistPrice(null)).toBe("\u2014");
  });
  test("Infinity shows dash", () => {
    expect(formatWatchlistPrice(Infinity)).toBe("\u2014");
  });
});

describe("moveItem client", () => {
  const list = ["A", "B", "C", "D"];
  test("move first to last", () => {
    expect(moveItem(list, 0, 3)).toEqual(["B", "C", "D", "A"]);
  });
  test("move last to first", () => {
    expect(moveItem(list, 3, 0)).toEqual(["D", "A", "B", "C"]);
  });
  test("no-op same index", () => {
    expect(moveItem(list, 1, 1)).toEqual(list);
  });
});

describe("sortSymbols client", () => {
  const list = ["XRPUSDT", "BTCUSDT", "ETHUSDT"];
  test("az", () => {
    expect(sortSymbols(list, "az")).toEqual(["BTCUSDT", "ETHUSDT", "XRPUSDT"]);
  });
  test("za", () => {
    expect(sortSymbols(list, "za")).toEqual(["XRPUSDT", "ETHUSDT", "BTCUSDT"]);
  });
  test("saved preserves order", () => {
    expect(sortSymbols(list, "saved")).toEqual(list);
  });
});

describe("nextSortMode client", () => {
  test("full cycle", () => {
    let m: SortMode = "saved";
    m = nextSortMode(m);
    expect(m).toBe("az");
    m = nextSortMode(m);
    expect(m).toBe("za");
    m = nextSortMode(m);
    expect(m).toBe("saved");
  });
});
