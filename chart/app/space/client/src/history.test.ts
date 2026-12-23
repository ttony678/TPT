import { describe, expect, test } from "bun:test";
import {
  currentBarsRange,
  defaultVisibleBars,
  HISTORY_MAX_BARS,
  historyCacheKey,
  isScrolledBack,
  RETURN_BUTTON_AFTER_BARS,
  mergeHistoryRows,
  netHistoryShift,
  nextHistoryLimit,
  resolveOpenIndexes,
  resetViewRange,
  shiftRangeByAdded,
  shouldLoadHistory,
  type HistoryCandle,
} from "./history";

const bar = (time: number, close = time): HistoryCandle => ({
  time,
  open: close,
  high: close,
  low: close,
  close,
});

describe("chunked history prepend", () => {
  test("left edge only, never while loading/exhausted/capped", () => {
    const base = { loaded: 180, loading: false, exhausted: false };
    expect(shouldLoadHistory({ ...base, rangeFrom: 29 })).toBe(true);
    expect(shouldLoadHistory({ ...base, rangeFrom: 30 })).toBe(false);
    expect(shouldLoadHistory({ ...base, rangeFrom: null })).toBe(false);
    expect(
      shouldLoadHistory({ ...base, rangeFrom: 0, loading: true }),
    ).toBe(false);
    expect(
      shouldLoadHistory({ ...base, rangeFrom: 0, exhausted: true }),
    ).toBe(false);
    expect(
      shouldLoadHistory({
        ...base,
        rangeFrom: 0,
        loaded: HISTORY_MAX_BARS,
      }),
    ).toBe(false);
  });

  test("chunk limit shrinks at the cap", () => {
    expect(nextHistoryLimit(180)).toBe(180);
    expect(nextHistoryLimit(HISTORY_MAX_BARS - 10)).toBe(10);
    expect(nextHistoryLimit(HISTORY_MAX_BARS)).toBe(0);
  });

  test("merge dedupes by epoch, loaded row wins, added counts net new", () => {
    const existing = [bar(300, 3), bar(400, 4)];
    const older = [bar(100), bar(200), bar(300, 99)];
    const merged = mergeHistoryRows(existing, older);
    expect(merged.rows.map((r) => r.time)).toEqual([100, 200, 300, 400]);
    expect(merged.rows[2]?.close).toBe(3);
    expect(merged.added).toBe(2);
    expect(merged.capped).toBe(false);
  });

  test("merge caps keeping newest bars", () => {
    const merged = mergeHistoryRows(
      [bar(3), bar(4)],
      [bar(1), bar(2)],
      3,
    );
    expect(merged.rows.map((r) => r.time)).toEqual([2, 3, 4]);
    expect(merged.added).toBe(1);
    expect(merged.capped).toBe(true);
  });

  test("range shifts by added so the view does not jump", () => {
    expect(shiftRangeByAdded({ from: 5, to: 65 }, 180)).toEqual({
      from: 185,
      to: 245,
    });
  });

  test(">> hidden at current and in the future, shows 15+ bars back", () => {
    // Current position: 180 loaded, range ends at 182 (+2 offset).
    expect(RETURN_BUTTON_AFTER_BARS).toBe(15);
    expect(isScrolledBack({ from: 120, to: 182 }, 180)).toBe(false);
    // Small nudge back stays clean; at 15 bars back it shows.
    expect(isScrolledBack({ from: 106, to: 168 }, 180)).toBe(false);
    expect(isScrolledBack({ from: 105, to: 167 }, 180)).toBe(true);
    expect(isScrolledBack({ from: 60, to: 122 }, 180)).toBe(true);
    // Projected into the future: never shows, however far.
    expect(isScrolledBack({ from: 180, to: 242 }, 180)).toBe(false);
    expect(isScrolledBack({ from: 620, to: 682 }, 180)).toBe(false);
    expect(isScrolledBack(null, 180)).toBe(false);
    expect(isScrolledBack({ from: 0, to: 10 }, 0)).toBe(false);
  });

  test(">> preserves zoom, shifts to current bars +2 offset", () => {
    expect(currentBarsRange({ from: 10, to: 70 }, 360, true)).toEqual({
      from: 302,
      to: 362,
    });
    // Width clamps to the 4..500 zoom bounds.
    expect(currentBarsRange({ from: 0, to: 900 }, 360, false)).toEqual({
      from: -138,
      to: 362,
    });
    expect(currentBarsRange(null, 360, true)).toEqual({
      from: 300,
      to: 362,
    });
  });

  test("Reset View: current bars at default count, mobile/desktop", () => {
    expect(defaultVisibleBars(true, 1980)).toBe(60);
    expect(defaultVisibleBars(false, 1980)).toBe(180);
    expect(defaultVisibleBars(false, 90)).toBe(90);
    expect(resetViewRange(true, 1980)).toEqual({ from: 1920, to: 1982 });
    expect(resetViewRange(false, 1980)).toEqual({ from: 1800, to: 1982 });
    expect(resetViewRange(false, 90)).toEqual({ from: 0, to: 92 });
  });

  test("opens resolve by start epoch across prepend/toggle row sets", () => {
    // Base payload opens idx is relative to 180 base rows;
    // merged history rows prepend 180 older bars. Epoch
    // identity lands on the same candle either way, and a
    // chunk payload (already merged idx) is not shifted again.
    const epochs = Array.from({ length: 360 }, (_, i) => 1000 + i * 100);
    const baseOpen = { start: 1000 + 200 * 100, idx: 20 };
    const mergedOpen = { start: 1000 + 200 * 100, idx: 200 };
    expect(resolveOpenIndexes([baseOpen], epochs)).toEqual([200]);
    expect(resolveOpenIndexes([mergedOpen], epochs)).toEqual([200]);
    expect(resolveOpenIndexes([{ start: 999 }], epochs)).toEqual([-1]);
    expect(
      resolveOpenIndexes([{ start: "1970-01-01T00:20:00Z" }], [1200]),
    ).toEqual([0]);
  });

  test("range shifts only by net new bars, never on toggle re-merge", () => {
    expect(netHistoryShift(true, 180, 360)).toBe(180); // chunk
    expect(netHistoryShift(true, 360, 360)).toBe(0); // toggle/base
    expect(netHistoryShift(true, 360, 540)).toBe(180); // next chunk
    expect(netHistoryShift(false, 180, 360)).toBe(0); // symbol/TF
    expect(netHistoryShift(true, 360, 180)).toBe(0);
  });

  test("cache key separates symbol/tf/before/selection/bar", () => {
    const base = {
      symbol: "ETHUSDT",
      tf: "1d",
      before: 100,
      indicatorKey: "fvg,opens",
      barKey: "180:x",
      loaded: 180,
    };
    expect(historyCacheKey(base)).toBe(historyCacheKey({ ...base }));
    expect(historyCacheKey({ ...base, before: 90 })).not.toBe(
      historyCacheKey(base),
    );
    expect(historyCacheKey({ ...base, indicatorKey: "fvg,trends,opens" })).not.toBe(
      historyCacheKey(base),
    );
    expect(historyCacheKey({ ...base, symbol: "BTCUSDT" })).not.toBe(
      historyCacheKey(base),
    );
  });
});
