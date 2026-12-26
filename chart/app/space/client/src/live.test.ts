// 1s tick merge sequences (Tony Dec 20 2026): minimal data,
// forming candle only, rollover asks for the full dataset,
// reconcile bar exacts high/low once per 30m close, error
// backoff doubles to a 30s cap.
import { describe, expect, test } from "bun:test";
import {
  applyTick,
  candleCountdownText,
  chartRetryDelayMs,
  LIVE_TICK_MAX_BACKOFF_MS,
  LIVE_TICK_MS,
  msUntilDatasetStale,
  msUntilNextPeriod,
  needsFullRetry,
  periodStart,
  tickDelayMs,
} from "./live";

// Sun Dec 20 2026 08:03 UTC.
const NOW = Date.UTC(2026, 11, 20, 8, 3) / 1000;
const DAY = Date.UTC(2026, 11, 20) / 1000;

describe("period math mirrors core with_live", () => {
  test("daily and intraday starts are UTC aligned", () => {
    expect(periodStart("1d", NOW)).toBe(DAY);
    expect(periodStart("30m", NOW)).toBe(Date.UTC(2026, 11, 20, 8) / 1000);
    expect(periodStart("4h", NOW)).toBe(Date.UTC(2026, 11, 20, 8) / 1000);
  });
  test("weekly start is epoch-aligned Thursday, like core", () => {
    expect(periodStart("1w", NOW)).toBe(Date.UTC(2026, 11, 17) / 1000);
  });
  test("ms until next period", () => {
    expect(msUntilNextPeriod("30m", NOW * 1000)).toBe(27 * 60 * 1000);
  });
  test("dataset goes stale at the next 30m boundary, not period end", () => {
    // NOW is 08:03 UTC: 27m to the 08:30 sub-bar close even
    // on 1d/1w, so a reopened page refetches live extremes.
    expect(msUntilDatasetStale("1d", NOW * 1000)).toBe(27 * 60 * 1000);
    expect(msUntilDatasetStale("1w", NOW * 1000)).toBe(27 * 60 * 1000);
    expect(msUntilDatasetStale("30m", NOW * 1000)).toBe(27 * 60 * 1000);
  });
});

describe("applyTick", () => {
  const live = { epoch: DAY, open: 47075, high: 47100, low: 46400, close: 46556 };
  test("tick moves close and extends high/low only", () => {
    expect(applyTick(live, "1d", NOW, 47200, null)).toEqual({
      kind: "merge",
      high: 47200,
      low: 46400,
      close: 47200,
    });
    expect(applyTick(live, "1d", NOW, 46300, null)).toEqual({
      kind: "merge",
      high: 47100,
      low: 46300,
      close: 46300,
    });
    expect(applyTick(live, "1d", NOW, 46600, null)).toEqual({
      kind: "merge",
      high: 47100,
      low: 46400,
      close: 46600,
    });
  });
  test("reconcile sub-bar exacts high/low inside the period", () => {
    const sub = { epoch: Date.UTC(2026, 11, 20, 7, 30) / 1000, high: 47300, low: 46200 };
    expect(applyTick(live, "1d", NOW, 46600, sub)).toEqual({
      kind: "merge",
      high: 47300,
      low: 46200,
      close: 46600,
    });
  });
  test("prior-period sub-bar never widens a fresh 30m candle", () => {
    const start = Date.UTC(2026, 11, 20, 8) / 1000;
    const fresh = { epoch: start, open: 46556, high: 46556, low: 46556, close: 46556 };
    const sub = { epoch: start - 1800, high: 46625, low: 46450 };
    expect(applyTick(fresh, "30m", NOW, 46521, sub)).toEqual({
      kind: "merge",
      high: 46556,
      low: 46521,
      close: 46521,
    });
  });
  test("closed live candle rolls over instead of taking the price", () => {
    const yesterday = { ...live, epoch: DAY - 86400 };
    expect(applyTick(yesterday, "1d", NOW, 46600, null)).toEqual({
      kind: "rollover",
    });
  });
  test("future live candle and bad prices skip", () => {
    expect(applyTick({ ...live, epoch: DAY + 86400 }, "1d", NOW, 46600, null)).toEqual({
      kind: "skip",
    });
    expect(applyTick(live, "1d", NOW, 0, null)).toEqual({ kind: "skip" });
    expect(applyTick(live, "1d", NOW, Number.NaN, null)).toEqual({ kind: "skip" });
  });
});

describe("needsFullRetry", () => {
  test("contiguous fresh payload needs no retry", () => {
    expect(needsFullRetry([DAY - 86400, DAY], "1d", NOW)).toBe(false);
  });
  test("boundary race: synthesized live over a missing bar retries", () => {
    expect(needsFullRetry([DAY - 2 * 86400, DAY], "1d", NOW)).toBe(true);
    expect(needsFullRetry([DAY - 86400], "1d", NOW)).toBe(true);
  });
  test("weekly Monday-to-Thursday gap is normal, missing week retries", () => {
    const mon = Date.UTC(2026, 11, 7) / 1000;
    const thu = Date.UTC(2026, 11, 17) / 1000;
    expect(needsFullRetry([mon, thu], "1w", NOW)).toBe(false);
    expect(needsFullRetry([mon - 7 * 86400, thu], "1w", NOW)).toBe(true);
  });
});

describe("tickDelayMs", () => {
  test("healthy tick is 1s", () => {
    expect(LIVE_TICK_MS).toBe(1_000);
    expect(tickDelayMs(0)).toBe(1_000);
  });
  test("consecutive failures double the delay", () => {
    expect(tickDelayMs(1)).toBe(2_000);
    expect(tickDelayMs(2)).toBe(4_000);
    expect(tickDelayMs(3)).toBe(8_000);
    expect(tickDelayMs(4)).toBe(16_000);
  });
  test("backoff caps at 30s and bad counts fall back to 1s", () => {
    expect(tickDelayMs(5)).toBe(LIVE_TICK_MAX_BACKOFF_MS);
    expect(tickDelayMs(20)).toBe(30_000);
    expect(tickDelayMs(-1)).toBe(1_000);
    expect(tickDelayMs(Number.NaN)).toBe(1_000);
  });
});

describe("chartRetryDelayMs", () => {
  test("refused dataset fetch backs off 15s to a 120s cap", () => {
    expect(chartRetryDelayMs(1)).toBe(15_000);
    expect(chartRetryDelayMs(2)).toBe(30_000);
    expect(chartRetryDelayMs(3)).toBe(60_000);
    expect(chartRetryDelayMs(4)).toBe(120_000);
    expect(chartRetryDelayMs(9)).toBe(120_000);
    expect(chartRetryDelayMs(0)).toBe(15_000);
    expect(chartRetryDelayMs(Number.NaN)).toBe(15_000);
  });
});

describe("candleCountdownText", () => {
  test("HH:MM:SS under a day, day count for the weekly bar", () => {
    // NOW is 08:03 UTC: 1h closes 09:00, 1d at midnight,
    // 1w (epoch Thursday) Sun Dec 20 + 4d = Thu Dec 24 00:00.
    expect(candleCountdownText("1h", NOW * 1000)).toBe("00:57:00");
    expect(candleCountdownText("1d", NOW * 1000)).toBe("15:57:00");
    expect(candleCountdownText("1w", NOW * 1000)).toBe("3d 15:57:00");
    expect(candleCountdownText("30m", NOW * 1000)).toBe("00:27:00");
  });
  test("never reads zero while the bar is still forming", () => {
    const closeMs = Date.UTC(2026, 11, 20, 9);
    expect(candleCountdownText("1h", closeMs - 1)).toBe("00:00:01");
    expect(candleCountdownText("1h", closeMs - 999)).toBe("00:00:01");
  });
  test("counts to the same close the rollover uses", () => {
    expect(msUntilNextPeriod("1h", NOW * 1000)).toBe(57 * 60_000);
    expect(candleCountdownText("4h", NOW * 1000)).toBe("03:57:00");
  });
});
