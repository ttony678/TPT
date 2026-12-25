// Client watchlist helpers tests (Epic 4 W1+W2, Dec 25 2026).
// Tests the client-side pure logic in client/src/watchlist.ts
// (intentional copy of server/src/watchlist.ts — see header there).
import { describe, expect, test } from "bun:test";
import {
  applyWatchlistOp,
  WATCHLIST_CAP,
} from "./watchlist";

describe("applyWatchlistOp client", () => {
  const SEED = ["BTCUSDT", "ETHUSDT", "LTCUSDT"];
  test("add new symbol", () => {
    expect(applyWatchlistOp(SEED, { op: "add", symbol: "XRPUSDT" })).toEqual([
      ...SEED,
      "XRPUSDT",
    ]);
  });
  test("add duplicate no-op", () => {
    expect(applyWatchlistOp(SEED, { op: "add", symbol: "BTCUSDT" })).toBe(SEED);
  });
  test("remove present", () => {
    expect(applyWatchlistOp(SEED, { op: "remove", symbol: "ETHUSDT" })).toEqual([
      "BTCUSDT",
      "LTCUSDT",
    ]);
  });
  test("remove absent no-op", () => {
    expect(applyWatchlistOp(SEED, { op: "remove", symbol: "XRPUSDT" })).toBe(SEED);
  });
  test("move reorders", () => {
    expect(applyWatchlistOp(SEED, { op: "move", symbol: "LTCUSDT", toIndex: 0 })).toEqual([
      "LTCUSDT",
      "BTCUSDT",
      "ETHUSDT",
    ]);
  });
  test("cap 50", () => {
    const full = Array.from({ length: WATCHLIST_CAP }, (_, i) => `S${i}`);
    expect(applyWatchlistOp(full, { op: "add", symbol: "NEW" })).toBe(full);
  });
});
