import { describe, expect, test } from "bun:test";
import { cachedChartFresh } from "./chartcache";

// Mirrors core chart_store.py _cached_fresh: period-current +
// contiguous serves, anything else refetches.
const H4 = 14400;
const periodStart = Math.floor(1798000000 / H4) * H4;
const bars = (last: number, prevGap = H4) => [
  { time: last - prevGap },
  { time: last },
];
const nowMs = (periodStart + 3600) * 1000;

describe("durable chart cache freshness", () => {
  test("fetched inside the period, last bar is the live bar: fresh", () => {
    expect(
      cachedChartFresh("4h", (periodStart + 60) * 1000, bars(periodStart), nowMs),
    ).toBe(true);
  });

  test("fetched before the period started: refetch", () => {
    expect(
      cachedChartFresh("4h", (periodStart - 60) * 1000, bars(periodStart), nowMs),
    ).toBe(false);
  });

  test("last bar is not the current period (stale dataset): refetch", () => {
    expect(
      cachedChartFresh(
        "4h",
        (periodStart + 60) * 1000,
        bars(periodStart - H4),
        nowMs,
      ),
    ).toBe(false);
  });

  test("boundary-race gap before the live bar: refetch, never serve", () => {
    expect(
      cachedChartFresh(
        "4h",
        (periodStart + 60) * 1000,
        bars(periodStart, H4 * 2),
        nowMs,
      ),
    ).toBe(false);
  });

  test("empty dataset: refetch", () => {
    expect(cachedChartFresh("4h", nowMs, [], nowMs)).toBe(false);
  });
});
