import { describe, expect, test } from "bun:test";
import {
  clampRsiCursorValue,
  computeRsi,
  computeRsiAvg,
  formatRsi,
  glideRsiCursorValue,
  lastRsiValue,
  parseRsiCollapsed,
  rsiCursorTarget,
  rsiScaleRange,
  rsiVisibleScaleRange,
  RSI_WARMUP_BARS,
  shouldWarmupRsi,
} from "./rsi";

// Deterministic wiggly closes (no RNG): a trend plus two
// sine waves, always positive.
function sampleCloses(n: number): number[] {
  return Array.from({ length: n }, (_, i) =>
    100 + i * 0.05 + Math.sin(i / 7) * 6 + Math.sin(i / 2.3) * 2,
  );
}

describe("computeRsi (Wilder 14, TradingView ta.rsi construction)", () => {
  test("too little history shows no line, never a made-up one", () => {
    expect(computeRsi([])).toEqual([]);
    expect(computeRsi(sampleCloses(14))).toEqual(
      new Array(14).fill(null),
    );
    const rsi = computeRsi(sampleCloses(15));
    expect(rsi.slice(0, 14)).toEqual(new Array(14).fill(null));
    expect(rsi[14]).not.toBeNull();
  });

  test("seed is the simple average of the first 14 changes", () => {
    // Changes alternate +2, -1 seven times: gains sum 14,
    // losses sum 7, avgGain 1, avgLoss 0.5, RS 2.
    const closes = [100];
    for (let i = 0; i < 7; i++) {
      closes.push((closes[closes.length - 1] as number) + 2);
      closes.push((closes[closes.length - 1] as number) - 1);
    }
    const rsi = computeRsi(closes);
    expect(rsi[14]).toBeCloseTo(100 - 100 / 3, 10);
  });

  test("Wilder smoothing after the seed, not a simple average", () => {
    const closes = [100];
    for (let i = 0; i < 7; i++) {
      closes.push((closes[closes.length - 1] as number) + 2);
      closes.push((closes[closes.length - 1] as number) - 1);
    }
    closes.push((closes[closes.length - 1] as number) + 2);
    closes.push((closes[closes.length - 1] as number) - 1);
    const rsi = computeRsi(closes);
    // +2: avgGain (13+2)/14, avgLoss (6.5+0)/14, RS 15/6.5.
    expect(rsi[15]).toBeCloseTo(100 - 100 / (1 + 15 / 6.5), 10);
    // -1: avgGain (15/14*13)/14, avgLoss (6.5/14*13+1)/14.
    const avgGain = (15 / 14) * (13 / 14);
    const avgLoss = ((6.5 / 14) * 13 + 1) / 14;
    expect(rsi[16]).toBeCloseTo(
      100 - 100 / (1 + avgGain / avgLoss),
      10,
    );
    // A Cutler (SMA) RSI over the same window would read
    // gains 15 / losses 6 at index 15; Wilder must differ.
    expect(Math.abs((rsi[15] as number) - (100 - 100 / (1 + 15 / 6)))).toBeGreaterThan(0.5);
  });

  test("monotonic up is 100, down is 0, flat is 50", () => {
    const up = Array.from({ length: 40 }, (_, i) => 100 + i);
    const down = Array.from({ length: 40 }, (_, i) => 140 - i);
    const flat = new Array(40).fill(100);
    expect(lastRsiValue(computeRsi(up))).toBe(100);
    expect(lastRsiValue(computeRsi(down))).toBe(0);
    expect(lastRsiValue(computeRsi(flat))).toBe(50);
  });

  test("values stay inside 0..100 on a wiggly series", () => {
    for (const v of computeRsi(sampleCloses(300))) {
      if (v !== null) {
        expect(v).toBeGreaterThanOrEqual(0);
        expect(v).toBeLessThanOrEqual(100);
      }
    }
  });

  test("deep history converges: 500 bars match 900 within noise", () => {
    // The warmup contract: RSI from the background-fetched
    // ~500 bars is TradingView's deep-history value; the
    // 180-bar first paint is already close and only shifts
    // slightly when the deep fetch lands.
    const closes = sampleCloses(900);
    const deep = lastRsiValue(computeRsi(closes)) as number;
    const warm = lastRsiValue(
      computeRsi(closes.slice(-RSI_WARMUP_BARS)),
    ) as number;
    const firstPaint = lastRsiValue(
      computeRsi(closes.slice(-180)),
    ) as number;
    expect(Math.abs(warm - deep)).toBeLessThan(0.01);
    expect(Math.abs(firstPaint - deep)).toBeLessThan(0.5);
  });

  test("live candle: changing only the last close moves only the last value", () => {
    const closes = sampleCloses(120);
    const before = computeRsi(closes);
    const ticked = [...closes];
    ticked[ticked.length - 1] = (ticked[ticked.length - 1] as number) * 1.05;
    const after = computeRsi(ticked);
    expect(after.slice(0, -1)).toEqual(before.slice(0, -1));
    expect(after[after.length - 1]).not.toBe(before[before.length - 1]);
    expect(after[after.length - 1] as number).toBeGreaterThan(
      before[before.length - 1] as number,
    );
  });
});

describe("computeRsiAvg (14-period simple average of RSI)", () => {
  test("first average at index 27, mean of RSI 14..27", () => {
    const rsi = computeRsi(sampleCloses(60));
    const avg = computeRsiAvg(rsi);
    expect(avg.slice(0, 27)).toEqual(new Array(27).fill(null));
    const window = rsi.slice(14, 28) as number[];
    const mean = window.reduce((a, b) => a + b, 0) / 14;
    expect(avg[27]).toBeCloseTo(mean, 10);
  });

  test("plain SMA over a known ramp, nulls never partially averaged", () => {
    const ramp = Array.from({ length: 28 }, (_, i) => i + 1);
    const avg = computeRsiAvg(ramp);
    expect(avg[12]).toBeNull();
    expect(avg[13]).toBeCloseTo(7.5, 10);
    expect(avg[27]).toBeCloseTo(21.5, 10);
    const withNulls: (number | null)[] = [
      ...new Array(14).fill(null),
      ...ramp,
    ];
    const avg2 = computeRsiAvg(withNulls);
    expect(avg2[26]).toBeNull();
    expect(avg2[27]).toBeCloseTo(7.5, 10);
  });

  test("too little history: average stays null", () => {
    const avg = computeRsiAvg(computeRsi(sampleCloses(27)));
    expect(lastRsiValue(avg)).toBeNull();
  });
});

describe("warmup + collapse helpers", () => {
  test("warmup only while RSI on, short of target, not exhausted", () => {
    expect(
      shouldWarmupRsi({ enabled: true, loaded: 180, exhausted: false }),
    ).toBe(true);
    expect(
      shouldWarmupRsi({ enabled: false, loaded: 180, exhausted: false }),
    ).toBe(false);
    expect(
      shouldWarmupRsi({
        enabled: true,
        loaded: RSI_WARMUP_BARS,
        exhausted: false,
      }),
    ).toBe(false);
    expect(
      shouldWarmupRsi({ enabled: true, loaded: 180, exhausted: true }),
    ).toBe(false);
    expect(
      shouldWarmupRsi({ enabled: true, loaded: 10, exhausted: false }),
    ).toBe(false);
  });

  test("collapsed flag parses only the stored 1", () => {
    expect(parseRsiCollapsed("1")).toBe(true);
    expect(parseRsiCollapsed("0")).toBe(false);
    expect(parseRsiCollapsed(null)).toBe(false);
    expect(parseRsiCollapsed("yes")).toBe(false);
  });

  test("formatRsi is two decimals, dash for missing", () => {
    expect(formatRsi(51.462)).toBe("51.46");
    expect(formatRsi(50.7)).toBe("50.70");
    expect(formatRsi(null)).toBe("—");
  });
});

describe("free RSI-pane cursor (Tony Dec 24 2026)", () => {
  const rsiValues: (number | null)[] = [null, null, 40, 51.46, 53.44];
  const rsiAvgValues: (number | null)[] = [null, null, null, 50.76, 50.9];
  const base = {
    showCursor: true,
    barCount: 5,
    rsiValues,
    rsiAvgValues,
    currentRsi: 53.44,
    currentAvg: 50.9,
  };

  test("free value wins over RSI/Avg, legend still reads the cursor bar", () => {
    const t = rsiCursorTarget({ ...base, hoverIdx: 3, freeValue: 73.2 });
    expect(t.idx).toBe(3);
    expect(t.crosshairValue).toBe(73.2);
    expect(t.free).toBe(true);
    expect(t.legendRsi).toBe(51.46);
    expect(t.legendAvg).toBe(50.76);
  });

  test("vertical-only move on the same bar never snaps back to the line", () => {
    for (const freeValue of [10, 51.46, 50.76, 90]) {
      const t = rsiCursorTarget({ ...base, hoverIdx: 3, freeValue });
      expect(t.crosshairValue).toBe(freeValue);
      expect(t.legendRsi).toBe(51.46);
    }
  });

  test("main-pane cursor (no free value) keeps the bar-RSI readout", () => {
    const t = rsiCursorTarget({ ...base, hoverIdx: 3, freeValue: null });
    expect(t.crosshairValue).toBe(51.46);
    expect(t.free).toBe(false);
    expect(t.legendRsi).toBe(51.46);
    expect(t.legendAvg).toBe(50.76);
  });

  test("future and warmup bars: free crosshair stands, legend blanks", () => {
    const future = rsiCursorTarget({ ...base, hoverIdx: 9, freeValue: 62 });
    expect(future.idx).toBe(9);
    expect(future.crosshairValue).toBe(62);
    expect(future.legendRsi).toBeNull();
    expect(future.legendAvg).toBeNull();
    const warmup = rsiCursorTarget({ ...base, hoverIdx: 1, freeValue: 62 });
    expect(warmup.crosshairValue).toBe(62);
    expect(warmup.legendRsi).toBeNull();
    // Main-origin on those bars still shows no RSI crosshair.
    expect(
      rsiCursorTarget({ ...base, hoverIdx: 9, freeValue: null })
        .crosshairValue,
    ).toBeNull();
    expect(
      rsiCursorTarget({ ...base, hoverIdx: 1, freeValue: null })
        .crosshairValue,
    ).toBeNull();
  });

  test("no cursor up: legend reads live, no crosshair", () => {
    for (const args of [
      { ...base, hoverIdx: null, freeValue: 62 },
      { ...base, showCursor: false, hoverIdx: 3, freeValue: 62 },
    ]) {
      const t = rsiCursorTarget(args);
      expect(t.idx).toBeNull();
      expect(t.crosshairValue).toBeNull();
      expect(t.legendRsi).toBe(53.44);
      expect(t.legendAvg).toBe(50.9);
    }
  });

  test("free value clamps to the 0-100 scale, junk is no value", () => {
    expect(clampRsiCursorValue(104.3)).toBe(100);
    expect(clampRsiCursorValue(-8)).toBe(0);
    expect(clampRsiCursorValue(51.46)).toBe(51.46);
    expect(clampRsiCursorValue(null)).toBeNull();
    expect(clampRsiCursorValue(Number.NaN)).toBeNull();
    const t = rsiCursorTarget({ ...base, hoverIdx: 3, freeValue: 140 });
    expect(t.crosshairValue).toBe(100);
  });

  test("scale always includes the 20/80 guides, expanding past them", () => {
    // Flat near 50: tightest range that keeps both guides
    // visible, a small margin past each.
    expect(rsiScaleRange(50, 50)).toEqual({ minValue: 18, maxValue: 82 });
    expect(rsiScaleRange(48, 52)).toEqual({ minValue: 18, maxValue: 82 });
    // Data touching the guides: 10% padding beyond them.
    const wide = rsiScaleRange(20, 80);
    expect(wide.minValue).toBeCloseTo(14, 10);
    expect(wide.maxValue).toBeCloseTo(86, 10);
    // Past one guide only: that side expands to the data,
    // the other guide still shows.
    expect(rsiScaleRange(82, 88)).toEqual({ minValue: 18, maxValue: 90 });
    expect(rsiScaleRange(12, 18)).toEqual({ minValue: 10, maxValue: 82 });
    // Full-range data stays inside 0-100, guides included.
    const full = rsiScaleRange(2, 98);
    expect(full.minValue).toBe(0);
    expect(full.maxValue).toBe(100);
    expect(rsiScaleRange(Number.NaN, 50)).toEqual({
      minValue: 0,
      maxValue: 100,
    });
    // Every range strictly contains both guides and the data.
    for (const [min, max] of [
      [0, 0],
      [0, 50],
      [50, 100],
      [100, 100],
      [5, 95],
      [30, 85],
      [15, 70],
    ] as [number, number][]) {
      const range = rsiScaleRange(min, max);
      expect(range.minValue).toBeLessThan(20);
      expect(range.maxValue).toBeGreaterThan(80);
      expect(range.minValue).toBeLessThanOrEqual(min);
      expect(range.maxValue).toBeGreaterThanOrEqual(max);
    }
  });

  test("visible scale reads only bars in view, Avg only when shown", () => {
    const rsi: (number | null)[] = [null, 10, 45, 55, 90];
    const avg: (number | null)[] = [null, null, 40, 60, 85];
    // Bars 2-3 in view: RSI 45-55, guides anchor the range.
    expect(rsiVisibleScaleRange(rsi, null, 2, 3)).toEqual({
      minValue: 18,
      maxValue: 82,
    });
    // Avg inside the guides does not widen past them; Avg
    // past a guide expands that side.
    expect(rsiVisibleScaleRange(rsi, avg, 2, 3)).toEqual({
      minValue: 18,
      maxValue: 82,
    });
    const avgPast = rsiVisibleScaleRange(
      rsi,
      [null, null, 15, 85, null],
      2,
      3,
    );
    expect(avgPast.minValue).toBeLessThan(15);
    expect(avgPast.maxValue).toBeGreaterThan(85);
    // Future-only / warmup-only view keeps full scale.
    expect(rsiVisibleScaleRange(rsi, avg, 10, 40)).toEqual({
      minValue: 0,
      maxValue: 100,
    });
    expect(rsiVisibleScaleRange(rsi, avg, 0, 0)).toEqual({
      minValue: 0,
      maxValue: 100,
    });
    // Fractional range reaching into the future clamps to data.
    const tail = rsiVisibleScaleRange(rsi, null, 3.4, 30);
    expect(tail.maxValue).toBeGreaterThan(90);
    expect(tail.minValue).toBeLessThan(20);
  });

  test("glide moves the value by finger travel, clamped", () => {
    // 2px per RSI unit: finger up 20px raises the value 10.
    expect(glideRsiCursorValue(50, -20, 2)).toBe(60);
    expect(glideRsiCursorValue(50, 20, 2)).toBe(40);
    expect(glideRsiCursorValue(95, -40, 2)).toBe(100);
    expect(glideRsiCursorValue(5, 40, 2)).toBe(0);
    expect(glideRsiCursorValue(50, -20, 0)).toBe(50);
  });
});
